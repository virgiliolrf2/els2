"""Tests for elysium_bank.py - simulation mode and env var validation."""
import sys
import os
import pytest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from elysium_bank import ElysiumBank


class TestBankSimulationMode:
    def test_simulation_mode_works_without_env_vars(self):
        db = MagicMock()
        bank = ElysiumBank(db, real_money=False)
        assert bank.real_money is False

    def test_simulation_transfer_returns_hash(self):
        db = MagicMock()
        bank = ElysiumBank(db, real_money=False)
        tx_hash = bank._execute_transfer("0xDestination", 10.0)
        assert tx_hash is not None
        assert tx_hash.startswith("0xsimulatedhash_")

    def test_elys_price_default(self):
        db = MagicMock()
        bank = ElysiumBank(db, real_money=False)
        assert bank.get_elys_price() == 0.10


class TestBankRealMoneyValidation:
    def test_real_money_fails_without_wallet(self, monkeypatch):
        monkeypatch.delenv("ADMIN_WALLET_ADDRESS", raising=False)
        monkeypatch.delenv("ADMIN_PRIVATE_KEY", raising=False)
        db = MagicMock()
        with pytest.raises(ValueError, match="ADMIN_WALLET_ADDRESS"):
            ElysiumBank(db, real_money=True)

    def test_real_money_fails_with_only_wallet(self, monkeypatch):
        monkeypatch.setenv("ADMIN_WALLET_ADDRESS", "0xReal")
        monkeypatch.delenv("ADMIN_PRIVATE_KEY", raising=False)
        db = MagicMock()
        with pytest.raises(ValueError, match="ADMIN_PRIVATE_KEY"):
            ElysiumBank(db, real_money=True)

    def test_real_money_succeeds_with_both_env_vars(self, monkeypatch):
        monkeypatch.setenv("ADMIN_WALLET_ADDRESS", "0xRealWallet")
        monkeypatch.setenv("ADMIN_PRIVATE_KEY", "0xRealKey")
        db = MagicMock()
        bank = ElysiumBank(db, real_money=True)
        assert bank.admin_wallet == "0xRealWallet"
        assert bank.admin_key == "0xRealKey"


class TestBankPendingWithdrawals:
    def test_no_pending_returns_zero(self):
        db = MagicMock()
        db.get_pending_withdrawals.return_value = []
        bank = ElysiumBank(db, real_money=False)
        result = bank.process_pending_withdrawals()
        assert result == 0

    def test_processes_single_withdrawal(self):
        db = MagicMock()
        db.get_pending_withdrawals.return_value = [
            {"id": 1, "wallet_id": "w1", "address": "0xAddr", "amount": 15.0}
        ]
        bank = ElysiumBank(db, real_money=False)
        result = bank.process_pending_withdrawals()
        assert result == 1
        db.update_withdrawal_status.assert_called_once()
