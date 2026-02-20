import os
from typing import Optional, Union
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric.utils import Prehashed
from cryptography.exceptions import InvalidSignature


def generate_key() -> EllipticCurvePrivateKey:
    """Generates a new ECDSA Private Key (SECP256K1)."""
    return ec.generate_private_key(ec.SECP256K1())

def save_key(private_key: EllipticCurvePrivateKey, path: str) -> None:
    """Saves private key to a PEM file, encrypted if ELYSIUM_KEY_PASSPHRASE is set."""
    passphrase = os.environ.get("ELYSIUM_KEY_PASSPHRASE")
    if passphrase:
        encryption = serialization.BestAvailableEncryption(passphrase.encode('utf-8'))
    else:
        import logging
        logging.getLogger("elysium.crypto").warning(
            "ELYSIUM_KEY_PASSPHRASE not set - saving private key WITHOUT encryption. "
            "Set ELYSIUM_KEY_PASSPHRASE env var to encrypt keys at rest."
        )
        encryption = serialization.NoEncryption()

    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=encryption
    )
    with open(path, 'wb') as f:
        f.write(pem)

def load_key(path: str) -> Optional[EllipticCurvePrivateKey]:
    """Loads private key from a PEM file, decrypting if ELYSIUM_KEY_PASSPHRASE is set."""
    if not os.path.exists(path):
        return None
    passphrase = os.environ.get("ELYSIUM_KEY_PASSPHRASE")
    password = passphrase.encode('utf-8') if passphrase else None
    with open(path, 'rb') as f:
        return serialization.load_pem_private_key(f.read(), password=password)

def get_public_key_pem(private_key: EllipticCurvePrivateKey) -> str:
    """Returns the Public Key in PEM format."""
    public_key = private_key.public_key()
    return public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode('utf-8')

def sign_message(private_key: EllipticCurvePrivateKey, message: Union[str, bytes]) -> str:
    """Signs a string message. Returns hex signature."""
    if isinstance(message, str):
        message = message.encode('utf-8')
    signature = private_key.sign(
        message,
        ec.ECDSA(hashes.SHA256())
    )
    return signature.hex()

def verify_signature(public_key_pem: Union[str, bytes], message: Union[str, bytes], signature_hex: str) -> bool:
    """Verifies a signature. Returns True if valid."""
    try:
        if isinstance(public_key_pem, str):
            public_key_pem = public_key_pem.encode('utf-8')
        
        public_key = serialization.load_pem_public_key(public_key_pem)
        
        if isinstance(message, str):
            message = message.encode('utf-8')
            
        signature = bytes.fromhex(signature_hex)
        
        public_key.verify(
            signature,
            message,
            ec.ECDSA(hashes.SHA256())
        )
        return True
    except (InvalidSignature, ValueError, Exception) as e:
        # print(f"Verification Failed: {e}")
        return False


# ======================= AES-256 ENCRYPTION =======================
# For encrypting checkpoints, gradients, and model weights in transit

import base64
import hashlib

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


class ElysiumCrypto:
    """
    AES-256 encryption for distributed training data.
    Uses Fernet (AES-256-CBC with HMAC). Fernet is mandatory.
    """

    def __init__(self, key: Optional[bytes] = None):
        if key:
            self.key = key
        else:
            self.key = os.urandom(32)

        # Fernet requires 32-byte base64 encoded key
        fernet_key = base64.urlsafe_b64encode(self.key[:32].ljust(32, b'\0'))
        self.fernet = Fernet(fernet_key)

    @staticmethod
    def generate_key() -> bytes:
        """Generate a new random 32-byte key."""
        return os.urandom(32)

    def encrypt(self, data: bytes) -> bytes:
        """Encrypt data using AES-256 (Fernet)."""
        return self.fernet.encrypt(data)

    def decrypt(self, encrypted_data: bytes) -> bytes:
        """Decrypt data using AES-256 (Fernet)."""
        return self.fernet.decrypt(encrypted_data)
    
    def get_key_b64(self) -> str:
        """Get key as base64 string."""
        return base64.b64encode(self.key).decode('utf-8')
    
    @classmethod
    def from_b64_key(cls, b64_key: str) -> 'ElysiumCrypto':
        """Create from base64 key."""
        key = base64.b64decode(b64_key.encode('utf-8'))
        return cls(key)


# Global job crypto instance
_job_crypto: Optional[ElysiumCrypto] = None


def init_job_crypto(key: Optional[bytes] = None) -> ElysiumCrypto:
    """Initialize encryption for current job."""
    global _job_crypto
    _job_crypto = ElysiumCrypto(key)
    return _job_crypto


def get_job_crypto() -> Optional[ElysiumCrypto]:
    """Get current job's crypto instance."""
    return _job_crypto


def encrypt_payload(data: bytes) -> bytes:
    """Encrypt data (or return as-is if crypto not initialized)."""
    if _job_crypto:
        return _job_crypto.encrypt(data)
    return data


def decrypt_payload(data: bytes) -> bytes:
    """Decrypt data (or return as-is if crypto not initialized)."""
    if _job_crypto:
        return _job_crypto.decrypt(data)
    return data
