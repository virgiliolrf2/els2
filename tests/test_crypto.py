"""Tests for elysium_crypto.py - encryption, signatures, and key management."""
import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from elysium_crypto import (
    generate_key,
    save_key,
    load_key,
    get_public_key_pem,
    sign_message,
    verify_signature,
    ElysiumCrypto,
)


class TestECDSAKeyManagement:
    def test_generate_key(self):
        key = generate_key()
        assert key is not None

    def test_save_and_load_key(self, tmp_path):
        key = generate_key()
        path = str(tmp_path / "test_key.pem")
        save_key(key, path)
        loaded = load_key(path)
        assert loaded is not None

    def test_load_nonexistent_key(self):
        result = load_key("/nonexistent/path.pem")
        assert result is None

    def test_public_key_pem(self):
        key = generate_key()
        pem = get_public_key_pem(key)
        assert pem.startswith("-----BEGIN PUBLIC KEY-----")

    def test_sign_and_verify(self):
        key = generate_key()
        pub_pem = get_public_key_pem(key)
        message = "test message"
        signature = sign_message(key, message)
        assert verify_signature(pub_pem, message, signature) is True

    def test_verify_wrong_message(self):
        key = generate_key()
        pub_pem = get_public_key_pem(key)
        signature = sign_message(key, "original")
        assert verify_signature(pub_pem, "tampered", signature) is False


class TestElysiumCrypto:
    def test_encrypt_decrypt_roundtrip(self):
        crypto = ElysiumCrypto()
        data = b"Hello, Elysium!"
        encrypted = crypto.encrypt(data)
        assert encrypted != data
        decrypted = crypto.decrypt(encrypted)
        assert decrypted == data

    def test_encrypt_decrypt_empty(self):
        crypto = ElysiumCrypto()
        data = b""
        encrypted = crypto.encrypt(data)
        decrypted = crypto.decrypt(encrypted)
        assert decrypted == data

    def test_encrypt_decrypt_large_data(self):
        crypto = ElysiumCrypto()
        data = os.urandom(10000)
        encrypted = crypto.encrypt(data)
        decrypted = crypto.decrypt(encrypted)
        assert decrypted == data

    def test_generate_key_returns_32_bytes(self):
        key = ElysiumCrypto.generate_key()
        assert len(key) == 32

    def test_key_b64_roundtrip(self):
        crypto = ElysiumCrypto()
        b64 = crypto.get_key_b64()
        crypto2 = ElysiumCrypto.from_b64_key(b64)
        data = b"test data"
        encrypted = crypto.encrypt(data)
        decrypted = crypto2.decrypt(encrypted)
        assert decrypted == data

    def test_xor_fallback_removed(self):
        """Verify that ElysiumCrypto always uses Fernet (no XOR fallback)."""
        crypto = ElysiumCrypto()
        assert crypto.fernet is not None

    def test_different_keys_cannot_decrypt(self):
        crypto1 = ElysiumCrypto()
        crypto2 = ElysiumCrypto()
        data = b"secret"
        encrypted = crypto1.encrypt(data)
        with pytest.raises(Exception):
            crypto2.decrypt(encrypted)
