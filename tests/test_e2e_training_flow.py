"""
E2E Integration Test: Full Training Flow
=========================================
Upload dataset → Create job → Worker heartbeat → Execute tasks →
Submit checkpoint → Download trained weights.

Run:
    ELYSIUM_TEST=1 python -m pytest tests/test_e2e_training_flow.py -v
"""

import os
import sys
import json
import time
import uuid
import base64
import zlib
import tarfile
import io
import tempfile

# Must be set BEFORE importing elysium_master (disables WSL bootloader + hivemind check)
os.environ["ELYSIUM_TEST"] = "1"
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_fake")
os.environ.setdefault("STRIPE_PUBLIC_KEY", "pk_test_fake")

import pytest

# ---------------------------------------------------------------------------
# Add project root to path so imports work when running from tests/
# ---------------------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def master():
    """Import elysium_master once, init a fresh SQLite DB, return module ref."""
    import elysium_master as m

    # Force SQLite in-memory for isolation
    import sqlite3

    def _dict_factory(cursor, row):
        return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = _dict_factory
    m.DB.type = "SQLITE"
    m.DB.conn = conn
    m.DB._dict_factory = _dict_factory
    import threading
    m.DB._sqlite_lock = threading.RLock()
    m.DB.pool = None  # Ensure no Postgres pool is used
    m.DB.init_db()

    # Disable mTLS middleware in tests (it aborts 401 for /api/job/ routes)
    m._mtls_middleware = None

    # Use a temp dir for storage so we don't pollute real storage
    _tmpdir = tempfile.mkdtemp(prefix="elysium_test_")
    from pathlib import Path
    m.STORAGE_DIR = Path(_tmpdir)
    m.CLIENT_DATASETS_DIR = m.STORAGE_DIR / "datasets"
    m.CLIENT_DATASETS_DIR.mkdir(parents=True, exist_ok=True)

    yield m

    # Cleanup temp storage
    import shutil
    shutil.rmtree(_tmpdir, ignore_errors=True)


@pytest.fixture(scope="module")
def client(master):
    """Flask test client."""
    master.app.config["TESTING"] = True
    return master.app.test_client()


@pytest.fixture(scope="module")
def test_user(master):
    """Create a test user with enough credits."""
    email = f"testuser_{uuid.uuid4().hex[:6]}@test.com"
    wallet_id = f"W_{uuid.uuid4().hex[:12]}"
    pw_hash = "fakehash_not_used_in_tests"
    master.DB.register_user(email, pw_hash, wallet_id, time.time())

    # Give user 1000 credits and a pro plan (no model size restrictions)
    with master.DB.get_cursor(commit=True) as cur:
        cur.execute(
            master.DB._fix_query("UPDATE users SET balance=%s, plan=%s WHERE email=%s"),
            (1000.0, "pro", email),
        )

    return {"email": email, "wallet_id": wallet_id}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _set_session(client, master, email):
    """Inject user_id into the Flask session for authentication."""
    with client.session_transaction() as sess:
        sess["user_id"] = email


def _make_jsonl_content(n=10):
    """Generate a small JSONL dataset for SFT training."""
    lines = []
    samples = [
        ("What is 2+2?", "4"),
        ("Capital of France?", "Paris"),
        ("Largest planet?", "Jupiter"),
        ("What color is the sky?", "Blue"),
        ("Who wrote Hamlet?", "Shakespeare"),
        ("Boiling point of water in Celsius?", "100"),
        ("Speed of light in m/s?", "299792458"),
        ("Chemical symbol for gold?", "Au"),
        ("Smallest prime number?", "2"),
        ("Year Python was created?", "1991"),
    ]
    for i in range(n):
        inst, out = samples[i % len(samples)]
        lines.append(json.dumps({"instruction": inst, "output": out}))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tests — ordered as a flow via pytest-ordering markers or simple naming
# ---------------------------------------------------------------------------

class TestE2ETrainingFlow:
    """Full end-to-end training lifecycle test."""

    # Shared state across test methods (populated step by step)
    _dataset_filename = None
    _job_id = None
    _worker_id = None
    _worker_token = None

    # ------------------------------------------------------------------
    # Step 1: Verify user setup
    # ------------------------------------------------------------------
    def test_step1_user_exists(self, master, test_user):
        """User was created in the DB with credits."""
        user = master.DB.get_user_by_email(test_user["email"])
        assert user is not None, "User should exist in DB"
        assert float(user["balance"]) == 1000.0
        assert user["wallet_id"] == test_user["wallet_id"]

    # ------------------------------------------------------------------
    # Step 2: Upload dataset
    # ------------------------------------------------------------------
    def test_step2_upload_dataset(self, client, master, test_user):
        _set_session(client, master, test_user["email"])

        content = _make_jsonl_content(10)
        data = {
            "file": (io.BytesIO(content.encode("utf-8")), "train_data.jsonl"),
        }
        resp = client.post(
            "/api/client/datasets/upload",
            data=data,
            content_type="multipart/form-data",
        )
        assert resp.status_code == 200, f"Upload failed: {resp.get_json()}"
        body = resp.get_json()
        assert body["success"] is True
        assert body["filename"] == "train_data.jsonl"

        TestE2ETrainingFlow._dataset_filename = body["filename"]

        # Verify file on disk
        fpath = master.CLIENT_DATASETS_DIR / test_user["wallet_id"] / "train_data.jsonl"
        assert fpath.exists(), "Dataset file should exist on disk"

    # ------------------------------------------------------------------
    # Step 3: Create training job
    # ------------------------------------------------------------------
    def test_step3_create_job(self, client, master, test_user):
        _set_session(client, master, test_user["email"])

        payload = {
            "model": "TinyLlama/TinyLlama-1.1B-Chat-v1.0",
            "model_type": "llm",
            "training_method": "lora",
            "dataset": TestE2ETrainingFlow._dataset_filename,
            "epochs": 1,
            "batch_size": 2,
            "learning_rate": 2e-4,
            "max_steps": 10,
            "quantization": "4bit",
            "lora_r": 8,
            "privacy_level": "standard",
        }

        resp = client.post(
            "/api/client/jobs",
            data=json.dumps(payload),
            content_type="application/json",
        )
        assert resp.status_code == 200, f"Create job failed: {resp.get_json()}"
        body = resp.get_json()
        # job_id is nested inside body['job']
        job_data = body.get("job", {})
        job_id = job_data.get("job_id") or body.get("job_id")
        assert job_id is not None, f"job_id should be returned, got body: {list(body.keys())}"
        assert job_id.startswith("CLIENT_")

        TestE2ETrainingFlow._job_id = job_id

        # Verify job is in CLIENT_JOBS
        assert job_id in master.CLIENT_JOBS
        assert master.CLIENT_JOBS[job_id]["status"] in ("PENDING", "QUEUED")

    # ------------------------------------------------------------------
    # Step 4: Worker registration via heartbeat
    # ------------------------------------------------------------------
    def test_step4_worker_heartbeat(self, client, master, test_user):
        worker_id = f"test-worker-{uuid.uuid4().hex[:8]}"
        TestE2ETrainingFlow._worker_id = worker_id

        resp = client.post(
            "/api/job/heartbeat",
            data=json.dumps({
                "worker_id": worker_id,
                "hardware": {
                    "gpu_name": "NVIDIA RTX 5070",
                    "vram_gb": 12,
                    "ram_gb": 32,
                    "cpu_count": 8,
                },
                "public_key": "test_pubkey_" + worker_id,
                "wallet_id": test_user["wallet_id"],
            }),
            content_type="application/json",
        )
        assert resp.status_code == 200, f"Heartbeat failed: {resp.get_json()}"
        body = resp.get_json()
        assert body["status"] == "ack"

        # Capture auth token
        if "auth_token" in body:
            TestE2ETrainingFlow._worker_token = body["auth_token"]

        # Verify worker is registered in DB
        worker = master.DB.get_worker(worker_id)
        assert worker is not None, "Worker should be in DB after heartbeat"

    # ------------------------------------------------------------------
    # Step 5: Execute tasks (simulate work-stealing loop)
    # ------------------------------------------------------------------
    def test_step5_execute_tasks(self, client, master):
        job_id = TestE2ETrainingFlow._job_id
        worker_id = TestE2ETrainingFlow._worker_id
        assert job_id is not None
        assert worker_id is not None

        # --- Prepare the job for task execution ---
        # Activate the job
        master.CLIENT_JOBS[job_id]["status"] = "ACTIVE"
        master.CLIENT_JOBS[job_id]["started_at"] = time.time()

        # Create an ACTIVE_MISSIONS entry
        master.ACTIVE_MISSIONS[job_id] = master._new_mission(job_id)

        # Create a TaskQueue with a small number of tasks
        from services.scheduler import TaskQueue

        total_items = 4  # Small for testing
        batch_size = 2  # 2 tasks total (4 items / batch_size 2)
        queue = TaskQueue(
            job_id=job_id,
            total_items=total_items,
            batch_size=batch_size,
            redis_client=None,
            log_fn=lambda msg, **kw: print(f"[TEST-SCHEDULER] {msg}"),
        )
        master.SCHEDULER.active_queues[job_id] = queue

        # Also update DB status
        try:
            master.DB.update_job_status(job_id, "ACTIVE", progress=0)
        except Exception:
            pass

        # --- Task execution loop ---
        completed_count = 0
        max_iterations = 10  # Safety limit

        for _ in range(max_iterations):
            resp = client.get(f"/api/job/get_task/{worker_id}?job_id={job_id}")
            assert resp.status_code == 200
            body = resp.get_json()

            task_status = body.get("task")
            if task_status == "EMPTY":
                break
            if task_status == "WAIT":
                break

            # Got a real task — complete it
            task_id = body.get("id")
            assert task_id is not None, f"Task should have an id, got: {body}"

            resp2 = client.post(
                "/api/job/task_complete",
                data=json.dumps({
                    "job_id": job_id,
                    "task_id": task_id,
                    "worker_id": worker_id,
                    "steps": 5,
                }),
                content_type="application/json",
            )
            assert resp2.status_code == 200
            completed_count += 1

        # Verify all tasks were completed
        assert completed_count == 2, f"Expected 2 tasks, completed {completed_count}"

        # Verify job was auto-completed
        stats = queue.get_stats()
        assert stats["completed"] == stats["total"]
        assert stats["remaining"] == 0

        # CLIENT_JOBS should reflect completion
        assert master.CLIENT_JOBS[job_id]["status"] == "COMPLETED"
        assert master.CLIENT_JOBS[job_id]["progress"] == 100

    # ------------------------------------------------------------------
    # Step 6: Submit final checkpoint
    # ------------------------------------------------------------------
    def test_step6_submit_checkpoint(self, client, master):
        job_id = TestE2ETrainingFlow._job_id
        worker_id = TestE2ETrainingFlow._worker_id

        # Create a fake model tar (adapter_config.json + dummy bin)
        tar_buffer = io.BytesIO()
        with tarfile.open(fileobj=tar_buffer, mode="w") as tar:
            # adapter_config.json
            config = json.dumps({
                "peft_type": "LORA",
                "r": 8,
                "lora_alpha": 16,
                "target_modules": ["q_proj", "v_proj"],
                "base_model_name_or_path": "TinyLlama/TinyLlama-1.1B-Chat-v1.0",
            }).encode("utf-8")
            info = tarfile.TarInfo(name="adapter_config.json")
            info.size = len(config)
            info.mtime = time.time()
            tar.addfile(info, io.BytesIO(config))

            # adapter_model.bin (dummy 1KB)
            dummy_weights = os.urandom(1024)
            info2 = tarfile.TarInfo(name="adapter_model.bin")
            info2.size = len(dummy_weights)
            info2.mtime = time.time()
            tar.addfile(info2, io.BytesIO(dummy_weights))

        tar_bytes = tar_buffer.getvalue()
        compressed = zlib.compress(tar_bytes, level=6)
        weights_b64 = base64.b64encode(compressed).decode("utf-8")

        resp = client.post(
            "/api/job/checkpoint",
            data=json.dumps({
                "job_id": job_id,
                "worker_id": worker_id,
                "step": "final",
                "weights": weights_b64,
                "lora_only": True,
            }),
            content_type="application/json",
        )
        assert resp.status_code == 200, f"Checkpoint failed: {resp.get_json()}"
        body = resp.get_json()
        assert body.get("status") == "ok"

        # Verify files were extracted to output dir
        output_dir = master.STORAGE_DIR / "jobs" / job_id / "output"
        assert output_dir.exists(), "Output directory should exist after final checkpoint"

        output_files = list(output_dir.rglob("*"))
        file_names = [f.name for f in output_files if f.is_file()]
        assert "adapter_config.json" in file_names, f"Expected adapter_config.json in output, got {file_names}"
        assert "adapter_model.bin" in file_names, f"Expected adapter_model.bin in output, got {file_names}"

    # ------------------------------------------------------------------
    # Step 7: Download trained weights
    # ------------------------------------------------------------------
    def test_step7_download_weights(self, client, master, test_user):
        job_id = TestE2ETrainingFlow._job_id
        _set_session(client, master, test_user["email"])

        # Ensure output_path is set in CLIENT_JOBS
        output_dir = master.STORAGE_DIR / "jobs" / job_id / "output"
        master.CLIENT_JOBS[job_id]["output_path"] = str(output_dir)

        resp = client.get(f"/api/client/jobs/{job_id}/download")
        assert resp.status_code == 200, f"Download failed: {resp.status_code} {resp.data[:200]}"

        # Should receive file data (zip with multiple files or single file)
        assert len(resp.data) > 0, "Download response should have content"

    # ------------------------------------------------------------------
    # Extra: Error cases
    # ------------------------------------------------------------------
    def test_error_download_not_authenticated(self, client, master):
        """Download without session should fail with 401."""
        job_id = TestE2ETrainingFlow._job_id
        # Clear session
        with client.session_transaction() as sess:
            sess.clear()

        resp = client.get(f"/api/client/jobs/{job_id}/download")
        assert resp.status_code == 401

    def test_error_job_not_found(self, client, master, test_user):
        """Download non-existent job should fail with 404."""
        _set_session(client, master, test_user["email"])
        resp = client.get("/api/client/jobs/NONEXISTENT_JOB_12345/download")
        assert resp.status_code == 404

    def test_error_upload_not_authenticated(self, client, master):
        """Upload without session should fail with 401."""
        with client.session_transaction() as sess:
            sess.clear()
        data = {
            "file": (io.BytesIO(b"test"), "test.jsonl"),
        }
        resp = client.post(
            "/api/client/datasets/upload",
            data=data,
            content_type="multipart/form-data",
        )
        assert resp.status_code == 401
