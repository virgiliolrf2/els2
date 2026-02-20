import os
import time
import torch
import hashlib
import json
import logging

logger = logging.getLogger(__name__)

# Try importing Elysium Crypto if available (injected by Runner)
try:
    import elysium_crypto
except ImportError:
    elysium_crypto = None

# Try importing cryptography library as fallback for Ed25519 signing
try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False

# Try importing Hivemind
try:
    import hivemind
    HIVEMIND_AVAILABLE = True
except ImportError:
    HIVEMIND_AVAILABLE = False

class ElysiumDistributed:
    def __init__(self, model, optimizer, verbose=True):
        self.model = model
        self.optimizer = optimizer
        self.verbose = verbose
        self.use_hivemind = False
        self.dht = None
        self.proof_log = []
        self._signing_key = None
        self._cached_private_key = None
        self._step_counter = 0

        # Check Environment
        self.p2p_port = os.environ.get("ELYSIUM_P2P_PORT")
        self.initial_peers = os.environ.get("ELYSIUM_INITIAL_PEERS", "").split(",")
        self.private_key_path = os.environ.get("ELYSIUM_KEY_PATH")

        # Phase 8: Configurable parameters via environment
        self.batch_size_per_step = int(os.environ.get("ELYSIUM_BATCH_SIZE_PER_STEP", "32"))
        self.averaging_timeout = float(os.environ.get("ELYSIUM_AVERAGING_TIMEOUT", "10.0"))
        self.matchmaking_time = float(os.environ.get("ELYSIUM_MATCHMAKING_TIME", "5.0"))
        self.dht_client_mode = os.environ.get("ELYSIUM_DHT_CLIENT_MODE", "true").lower() == "true"

        # Load signing key once at init
        self._load_signing_key()

        if HIVEMIND_AVAILABLE and self.p2p_port:
            self.use_hivemind = True
            if self.verbose: print(f"[ELYSIUM] 🌐 Detected Sidecar Environment (Port {self.p2p_port})")
        else:
            if self.verbose: print("[ELYSIUM] ⚠️ Sidecar not detected or Hivemind missing. Running in Local Mode.")

    def _load_signing_key(self):
        """Load Ed25519 signing key from file (cached for performance)."""
        if not self.private_key_path or not os.path.exists(self.private_key_path):
            return
        try:
            with open(self.private_key_path, 'rb') as f:
                key_data = f.read()
            if HAS_CRYPTOGRAPHY:
                self._signing_key = serialization.load_pem_private_key(key_data, password=None)
                if self.verbose:
                    print("[ELYSIUM] 🔑 Ed25519 signing key loaded")
        except Exception as e:
            logger.warning(f"Failed to load signing key: {e}")

    def ignite(self):
        """
        Transforms the local optimizer into a Distributed/Wrapped optimizer.
        """
        if not self.use_hivemind:
            return self.model, self.optimizer # Pass-through

        try:
            if self.verbose: print("[ELYSIUM] 🔗 Connecting to Swarm...")

            # Phase 8: Configurable client_mode
            self.dht = hivemind.DHT(
                initial_peers=[p for p in self.initial_peers if p],
                start=True,
                client_mode=self.dht_client_mode
            )

            # Phase 8: DHT health check — log connected peers
            try:
                visible = self.dht.get_visible_maddrs()
                peer_count = len(visible) if visible else 0
                if self.verbose:
                    print(f"[ELYSIUM] 🌐 DHT connected, {peer_count} visible peers")
            except Exception:
                if self.verbose:
                    print("[ELYSIUM] ⚠️ Could not query DHT peer count")

            # Phase 8: Configurable optimizer parameters
            distributed_optimizer = hivemind.Optimizer(
                dht=self.dht,
                run_id=os.environ.get("ELYSIUM_JOB_ID", "local_debug"),
                batch_size_per_step=self.batch_size_per_step,
                optimizer=self.optimizer,
                use_local_updates=True,
                matchmaking_time=self.matchmaking_time,
                averaging_timeout=self.averaging_timeout,
                verbose=self.verbose
            )

            # Inject Telemetry Hook
            original_step = distributed_optimizer.step

            def hooked_step(*args, **kwargs):
                start = time.time()
                result = original_step(*args, **kwargs)
                elapsed = time.time() - start
                self._step_counter += 1

                # Proof-of-Learning (PoL) Generation
                self._generate_proof_of_learning(elapsed)

                return result

            distributed_optimizer.step = hooked_step

            return self.model, distributed_optimizer

        except Exception as e:
            print(f"[ELYSIUM] ❌ Distributed Initialization Failed: {e}")
            print("[ELYSIUM] ↪️ Falling back to Local Training.")
            return self.model, self.optimizer

    def _compute_model_hash(self):
        """Compute SHA-256 hash of model parameter checksums."""
        h = hashlib.sha256()
        try:
            for name, param in self.model.named_parameters():
                if param.requires_grad:
                    # Use a fast checksum of the parameter data
                    param_bytes = param.data.cpu().float().numpy().tobytes()
                    h.update(hashlib.sha256(param_bytes).digest())
        except Exception:
            h.update(b"model_hash_unavailable")
        return h.hexdigest()

    def _compute_gradient_hash(self):
        """Compute SHA-256 hash of current gradients."""
        h = hashlib.sha256()
        try:
            for name, param in self.model.named_parameters():
                if param.grad is not None:
                    grad_bytes = param.grad.cpu().float().numpy().tobytes()
                    h.update(hashlib.sha256(grad_bytes).digest())
        except Exception:
            h.update(b"gradient_hash_unavailable")
        return h.hexdigest()

    def _generate_proof_of_learning(self, elapsed):
        """
        Generate cryptographic Proof-of-Learning using elysium_crypto (ECDSA-SECP256K1).

        Steps:
          1. Lazy-load and cache EC private key via elysium_crypto.load_key()
          2. Sample model params (first[:1024] + last[-1024:]) -> SHA256 checksum
          3. Build payload: {timestamp, duration, job_id, param_checksum}
          4. json.dumps(payload, sort_keys=True) -> SHA256 hash
          5. elysium_crypto.sign_message(key, payload_hash) -> hex signature
          6. Verbose log with truncated checksum/signature
          7. Non-fatal on failure
        """
        try:
            # 1. Lazy-load and cache the private key
            if self._cached_private_key is None and elysium_crypto is not None and self.private_key_path:
                self._cached_private_key = elysium_crypto.load_key(self.private_key_path)
                if self._cached_private_key and self.verbose:
                    print("[ELYSIUM] 🔑 ECDSA private key loaded and cached via elysium_crypto")

            # 2. Sample model parameters for checksum
            param_bytes = b""
            try:
                params = list(self.model.parameters())
                if params:
                    first_data = params[0].data.cpu().float().numpy().tobytes()
                    last_data = params[-1].data.cpu().float().numpy().tobytes()
                    param_bytes = first_data[:1024] + last_data[-1024:]
            except Exception:
                param_bytes = b"param_sample_unavailable"

            param_checksum = hashlib.sha256(param_bytes).hexdigest()

            # 3. Build payload
            job_id = os.environ.get("ELYSIUM_JOB_ID", "unknown")
            payload = {
                "timestamp": time.time(),
                "duration": elapsed,
                "job_id": job_id,
                "param_checksum": param_checksum,
            }

            # 4. Hash the payload
            payload_json = json.dumps(payload, sort_keys=True)
            payload_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()

            # 5. Sign with elysium_crypto (ECDSA-SECP256K1)
            signature = None
            if self._cached_private_key is not None and elysium_crypto is not None:
                signature = elysium_crypto.sign_message(self._cached_private_key, payload_hash)

            proof = {
                "payload": payload,
                "payload_hash": payload_hash,
                "signature": signature,
            }

            # Store locally
            self.proof_log.append(proof)

            # Submit to master (async, fire-and-forget)
            master_url = os.environ.get("ELYSIUM_MASTER_URL", "http://127.0.0.1:5000")
            try:
                import requests
                requests.post(f"{master_url}/api/job/proof", json=proof, timeout=3)
            except Exception:
                pass  # Non-critical, don't block training

            # 6. Verbose log
            if self.verbose:
                sig_short = signature[:16] + "..." if signature else "unsigned"
                logger.debug(
                    f"[ELYSIUM] PoL step={self._step_counter} "
                    f"checksum={param_checksum[:16]}... sig={sig_short}"
                )

        except Exception as e:
            logger.debug(f"PoL generation failed (non-fatal): {e}")

    def get_proof_log(self):
        """Return collected proof-of-learning entries."""
        return self.proof_log.copy()
