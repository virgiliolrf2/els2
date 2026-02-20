"""Tests for elysium_db.py - CRUD operations using SQLite in-memory."""
import sys
import os
import time
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Force SQLite mode by not setting DATABASE_URL
if "DATABASE_URL" in os.environ:
    del os.environ["DATABASE_URL"]

from elysium_db import ElysiumDB


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Create a fresh SQLite-backed ElysiumDB for each test."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db = ElysiumDB()
    db.db_path = str(tmp_path / "test.db")
    import sqlite3

    def dict_factory(cursor, row):
        d = {}
        for idx, col in enumerate(cursor.description):
            d[col[0]] = row[idx]
        return d

    db.conn = sqlite3.connect(db.db_path, check_same_thread=False)
    db.conn.row_factory = dict_factory
    db.init_db()
    return db


class TestUserCRUD:
    def test_register_user(self, db):
        result = db.register_user("test@example.com", "hash123", "wallet1", time.time())
        assert result == "wallet1"

    def test_register_duplicate_email(self, db):
        db.register_user("test@example.com", "hash123", "wallet1", time.time())
        result = db.register_user("test@example.com", "hash456", "wallet2", time.time())
        assert result is None

    def test_get_user_by_email(self, db):
        db.register_user("test@example.com", "hash123", "wallet1", time.time())
        user = db.get_user_by_email("test@example.com")
        assert user is not None
        assert user["email"] == "test@example.com"
        assert user["wallet_id"] == "wallet1"

    def test_get_nonexistent_user(self, db):
        user = db.get_user_by_email("nobody@example.com")
        assert user is None

    def test_update_user_balance(self, db):
        db.register_user("test@example.com", "hash123", "wallet1", time.time())
        db.update_user_balance("test@example.com", 10.0)
        user = db.get_user_by_email("test@example.com")
        assert user["balance"] == 10.0

    def test_get_user_balance(self, db):
        db.register_user("test@example.com", "hash123", "wallet1", time.time())
        db.update_user_balance_by_wallet("wallet1", 25.5)
        balance = db.get_user_balance("wallet1")
        assert balance == 25.5


class TestWorkerCRUD:
    def test_update_worker_credit(self, db):
        db.update_worker_credit("worker1", 10, 0.5, public_key="pk1", hardware_specs="RTX 4090")
        worker = db.get_worker("worker1")
        assert worker is not None
        assert worker["worker_id"] == "worker1"

    def test_get_active_workers(self, db):
        db.update_worker_credit("worker1", 0, 0, public_key="pk1")
        workers = db.get_active_workers(timeout=300)
        assert len(workers) >= 1


class TestWithdrawals:
    def test_create_withdrawal(self, db):
        db.create_withdrawal("wallet1", "0xAddr", 10.0)
        pending = db.get_pending_withdrawals()
        assert len(pending) == 1
        assert pending[0]["amount"] == 10.0

    def test_update_withdrawal_status(self, db):
        db.create_withdrawal("wallet1", "0xAddr", 10.0)
        pending = db.get_pending_withdrawals()
        tx_id = pending[0]["id"]
        db.update_withdrawal_status(tx_id, "PAID", "0xhash123")
        remaining = db.get_pending_withdrawals()
        assert len(remaining) == 0


class TestClientJobs:
    def test_create_and_get_job(self, db):
        db.create_client_job("job1", "wallet1", "llama-7b", "data.json", "default", 1, 2, 2e-4)
        job = db.get_client_job("job1")
        assert job is not None
        assert job["model"] == "llama-7b"
        assert job["status"] == "PENDING"

    def test_update_job_status(self, db):
        db.create_client_job("job1", "wallet1", "llama-7b", "data.json", "default", 1, 2, 2e-4)
        db.update_job_status("job1", "ACTIVE", progress=50, current_loss=0.5)
        job = db.get_client_job("job1")
        assert job["status"] == "ACTIVE"
        assert job["progress"] == 50

    def test_get_user_jobs(self, db):
        db.create_client_job("job1", "wallet1", "llama-7b", "data.json", "default", 1, 2, 2e-4)
        db.create_client_job("job2", "wallet1", "mistral-7b", "data.json", "default", 1, 2, 2e-4)
        jobs = db.get_user_jobs("wallet1")
        assert len(jobs) == 2


class TestAPIKeys:
    def test_create_and_get_api_key(self, db):
        db.create_api_key("hash1", "els_", "test@example.com", "wallet1", "My Key")
        key = db.get_api_key_by_hash("hash1")
        assert key is not None
        assert key["name"] == "My Key"

    def test_delete_api_key(self, db):
        db.create_api_key("hash1", "els_", "test@example.com", "wallet1", "My Key")
        key = db.get_api_key_by_hash("hash1")
        db.delete_api_key(key["id"], "wallet1")
        deleted = db.get_api_key_by_hash("hash1")
        assert deleted is None
