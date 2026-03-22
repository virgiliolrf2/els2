"""
Elysium Privacy Service
Data-protection pipeline extracted from elysium_master.py.

Handles:
- Master-side KeyManager + X25519 keypair initialization
- Pre-tokenization of datasets (workers receive only numeric token IDs)
- E2E encrypted channels with workers
- Byzantine-robust gradient aggregation
- Gradient HMAC integrity verification
"""

import hashlib
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# Optional crypto dependencies
try:
    from elysium_crypto_v2 import (
        X25519Keypair, E2EChannel, ChaCha20Cipher,
        derive_key_hkdf, hash_blake3, hash_blake3_hex,
    )
    from elysium_key_manager import KeyManager, get_key_manager, init_key_manager
    HAS_PRIVACY_MODULES = True
except ImportError:
    HAS_PRIVACY_MODULES = False

# Module-level state (populated by init_privacy_system)
MASTER_KEY_MANAGER = None
MASTER_X25519_KEYPAIR = None
WORKER_E2E_CHANNELS = {}   # worker_id -> E2EChannel
PROOF_CHAINS = {}           # job_id -> proof_chain_dict

STORAGE_DIR = Path.home() / ".elysium_storage"


def _log(msg):
    logger.info(msg)
    print(f"[PRIVACY] {msg}", flush=True)


# ------------------------------------------------------------------
# Initialization
# ------------------------------------------------------------------

_PRIVACY_INIT_LOCK = __import__('threading').Lock()

def init_privacy_system():
    """Initialize master-side privacy infrastructure (KeyManager + X25519 keypair).
    Idempotent: safe to call multiple times.
    """
    global MASTER_KEY_MANAGER, MASTER_X25519_KEYPAIR
    if not HAS_PRIVACY_MODULES:
        print("[PRIVACY] Privacy modules not available, skipping initialization")
        return
    with _PRIVACY_INIT_LOCK:
        if MASTER_KEY_MANAGER is not None:
            return  # Already initialized
        try:
            MASTER_KEY_MANAGER = init_key_manager()
            MASTER_X25519_KEYPAIR = MASTER_KEY_MANAGER.get_exchange_keypair()
            stats = MASTER_KEY_MANAGER.get_stats()
            _log(f"KeyManager initialized with {stats['active_keys']} active keys")
            _log("Master X25519 public key ready for worker key exchange")
        except Exception as e:
            _log(f"Failed to initialize privacy system: {e}")


# ------------------------------------------------------------------
# Dataset pre-tokenization
# ------------------------------------------------------------------

def tokenize_dataset_on_master(dataset_source, model_name, hf_token=None, log_fn=None):
    """
    Pre-tokenize dataset on master before sending to workers.
    Workers receive only numeric token IDs — no raw text.

    Returns path to tokenized dataset directory (.arrow), or None on failure.
    """
    log = log_fn or _log
    try:
        import torch
        from transformers import AutoTokenizer
        from datasets import load_dataset
    except ImportError:
        log("Cannot tokenize on master: transformers/datasets not available")
        return None

    try:
        log(f"Pre-tokenizing dataset for {model_name}...")

        tokenizer = AutoTokenizer.from_pretrained(model_name, token=hf_token)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        # Load dataset
        if os.path.exists(str(dataset_source)):
            ds = load_dataset('json', data_files=str(dataset_source), split='train')
        else:
            kwargs = {}
            if hf_token:
                kwargs['token'] = hf_token
            ds = load_dataset(dataset_source, split='train', **kwargs)

        # Tokenize
        text_column = 'text' if 'text' in ds.column_names else ds.column_names[0]

        def tokenize_fn(examples):
            return tokenizer(
                examples[text_column],
                truncation=True,
                max_length=2048,
                padding='max_length',
            )

        tokenized = ds.map(tokenize_fn, batched=True, remove_columns=ds.column_names)

        # Save as arrow
        output_dir = STORAGE_DIR / "tokenized"
        output_dir.mkdir(parents=True, exist_ok=True)
        raw = f"{dataset_source}:{model_name}".encode()
        if HAS_PRIVACY_MODULES:
            safe_name = hash_blake3_hex(raw)[:16]
        else:
            safe_name = hashlib.sha256(raw).hexdigest()[:16]
        output_path = output_dir / f"{safe_name}.arrow"

        tokenized.save_to_disk(str(output_path))

        log(f"Dataset tokenized: {len(tokenized)} samples -> {output_path}")
        return str(output_path)
    except Exception as e:
        log(f"Tokenization failed: {e}")
        import traceback
        traceback.print_exc()
        return None


# ------------------------------------------------------------------
# E2E encrypted channels
# ------------------------------------------------------------------

def setup_worker_e2e_channel(worker_id, worker_public_key_hex, log_fn=None):
    """
    Establish E2E encrypted channel with a worker during registration.
    Returns master's public key hex for the worker to complete the handshake.
    """
    log = log_fn or _log
    if not HAS_PRIVACY_MODULES or not MASTER_X25519_KEYPAIR:
        return None

    try:
        worker_pub_bytes = bytes.fromhex(worker_public_key_hex)
        channel = E2EChannel.establish(
            our_keypair=MASTER_X25519_KEYPAIR,
            their_public=worker_pub_bytes,
            channel_id=f"master-worker-{worker_id}",
            is_initiator=True,
        )
        WORKER_E2E_CHANNELS[worker_id] = channel
        master_pub_hex = MASTER_X25519_KEYPAIR.get_public_bytes().hex()
        log(f"E2E channel established with worker {worker_id[:8]}")
        return master_pub_hex
    except Exception as e:
        log(f"E2E channel setup failed for {worker_id[:8]}: {e}")
        return None


def encrypt_for_worker(worker_id, data_bytes):
    """Encrypt data for a specific worker using their E2E channel."""
    channel = WORKER_E2E_CHANNELS.get(worker_id)
    if not channel:
        return data_bytes  # Fallback: unencrypted
    try:
        return channel.encrypt(data_bytes)
    except Exception as e:
        logger.warning("Encryption failed for %s: %s", worker_id[:8], e)
        return data_bytes


def decrypt_from_worker(worker_id, encrypted_bytes):
    """Decrypt data received from a specific worker."""
    channel = WORKER_E2E_CHANNELS.get(worker_id)
    if not channel:
        return encrypted_bytes  # Fallback: assume unencrypted
    try:
        return channel.decrypt(encrypted_bytes)
    except Exception as e:
        logger.warning("Decryption failed for %s: %s", worker_id[:8], e)
        return encrypted_bytes


# ------------------------------------------------------------------
# Gradient aggregation & integrity
# ------------------------------------------------------------------

def secure_aggregate_gradients(gradients_list, trim_ratio=0.1):
    """
    Byzantine-robust trimmed mean aggregation.
    Discards outlier gradients before averaging.
    """
    import numpy as np

    if len(gradients_list) < 3:
        return np.mean(np.stack(gradients_list), axis=0)

    n = len(gradients_list)
    trim_count = max(1, int(n * trim_ratio))

    norms = [np.linalg.norm(g) for g in gradients_list]
    sorted_indices = np.argsort(norms)

    trimmed_indices = sorted_indices[trim_count:n - trim_count]
    if len(trimmed_indices) == 0:
        trimmed_indices = sorted_indices  # Fallback

    trimmed_grads = [gradients_list[i] for i in trimmed_indices]
    return np.mean(np.stack(trimmed_grads), axis=0)


def compute_gradient_hmac(gradient_bytes, job_id):
    """Compute HMAC for gradient integrity verification."""
    if not HAS_PRIVACY_MODULES or not MASTER_KEY_MANAGER:
        return None
    try:
        _, key = MASTER_KEY_MANAGER.get_key("gradient", job_id)
        import hmac as hmac_mod
        return hmac_mod.new(key, gradient_bytes, 'sha256').hexdigest()
    except Exception:
        return None


def verify_gradient_hmac(gradient_bytes, expected_hmac, job_id):
    """Verify gradient HMAC for integrity.
    Fail-closed: if HMAC was provided but we can't compute ours, reject.
    If privacy modules unavailable (no HMAC expected), skip gracefully.
    """
    computed = compute_gradient_hmac(gradient_bytes, job_id)
    if expected_hmac is None:
        return True  # No HMAC submitted — legacy mode, skip
    if computed is None:
        return False  # HMAC expected but we can't verify — reject (fail-closed)
    import hmac as hmac_mod
    return hmac_mod.compare_digest(computed, expected_hmac)


# ------------------------------------------------------------------
# PII Sanitization Pipeline
# ------------------------------------------------------------------

_pii_detector = None
_pii_lock = __import__('threading').Lock()


def get_pii_detector():
    """Get or create singleton PIIDetector instance."""
    global _pii_detector
    if _pii_detector is not None:
        return _pii_detector
    with _pii_lock:
        if _pii_detector is not None:
            return _pii_detector
        try:
            from services.pii_detector import PIIDetector
            _pii_detector = PIIDetector()
            _log("PIIDetector initialized")
        except ImportError:
            _log("PIIDetector not available")
            _pii_detector = None
    return _pii_detector


def sanitize_dataset(file_path, output_path=None, privacy_level='standard',
                     salt=None, log_fn=None):
    """
    Full sanitization pipeline for a dataset before sending to workers.

    For 'standard': no sanitization (passthrough)
    For 'high': auto-detect and redact PII
    For 'maximum': detect PII + hash with salt (reversible by data owner)

    Returns (output_path, scan_report_dict) or (None, None) on failure.
    """
    log = log_fn or _log

    if privacy_level == 'standard':
        return file_path, None

    detector = get_pii_detector()
    if detector is None:
        log("PIIDetector unavailable, skipping sanitization")
        return file_path, None

    try:
        from services.pii_detector import PIIDetector

        # Scan first
        report = detector.scan_dataset(file_path)
        log(f"PII scan: {report.rows_with_pii}/{report.total_rows} rows with PII, "
            f"risk={report.risk_level}")

        if report.rows_with_pii == 0:
            return file_path, report.to_dict()

        # Apply sanitization
        if output_path is None:
            from pathlib import Path
            p = Path(file_path)
            output_path = str(p.parent / f"{p.stem}_sanitized{p.suffix}")

        if privacy_level == 'maximum' and salt:
            detector.hash_dataset(file_path, output_path, salt=salt)
            log(f"Dataset hashed (maximum privacy) -> {output_path}")
        else:
            detector.redact_dataset(file_path, output_path)
            log(f"Dataset redacted (high privacy) -> {output_path}")

        return output_path, report.to_dict()
    except Exception as e:
        log(f"Sanitization failed: {e}")
        import traceback
        traceback.print_exc()
        return file_path, None


def get_privacy_requirements(privacy_level):
    """
    Return trust requirements for a given privacy level.
    Used by scheduler to filter workers.
    """
    if privacy_level == 'maximum':
        return {
            'min_trust_score': 0.9,
            'require_tee': True,
            'min_jobs_completed': 50,
            'require_encryption': True,
            'require_dp': True,
            'dp_epsilon': 4.0,
        }
    elif privacy_level == 'high':
        return {
            'min_trust_score': 0.7,
            'require_tee': False,
            'min_jobs_completed': 10,
            'require_encryption': True,
            'require_dp': True,
            'dp_epsilon': 8.0,
        }
    else:
        return {
            'min_trust_score': 0.0,
            'require_tee': False,
            'min_jobs_completed': 0,
            'require_encryption': False,
            'require_dp': False,
            'dp_epsilon': None,
        }
