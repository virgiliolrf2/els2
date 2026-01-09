import os
import time
import torch
import hashlib
import json

# Try importing Elysium Crypto if available (injected by Runner)
try:
    import elysium_crypto
except ImportError:
    elysium_crypto = None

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
        
        # Check Environment
        self.p2p_port = os.environ.get("ELYSIUM_P2P_PORT")
        self.initial_peers = os.environ.get("ELYSIUM_INITIAL_PEERS", "").split(",")
        self.private_key_path = os.environ.get("ELYSIUM_KEY_PATH")
        
        if HIVEMIND_AVAILABLE and self.p2p_port:
            self.use_hivemind = True
            if self.verbose: print(f"[ELYSIUM] 🌐 Detected Sidecar Environment (Port {self.p2p_port})")
        else:
            if self.verbose: print("[ELYSIUM] ⚠️ Sidecar not detected or Hivemind missing. Running in Local Mode.")

    def ignite(self):
        """
        Transforms the local optimizer into a Distributed/Wrapped optimizer.
        """
        if not self.use_hivemind:
            return self.model, self.optimizer # Pass-through
        
        try:
            # 1. Connect to the DHT Sidecar (or create a client DHT)
            # Since the Runner runs the DHT daemon, we act as a client here or use the same peers.
            # Ideally, we wrap the optimizer using hivemind.Optimizer which handles the averaging.
            
            # Note: For strict "Sidecar" where Runner holds the DHT, we might need an IPC or RPC.
            # But standard Hivemind usage creates a DHT instance per process usually.
            # To share the "Network Identity" of the Runner, we use the same Key.
            
            if self.verbose: print("[ELYSIUM] 🔗 Connecting to Swarm...")
            
            self.dht = hivemind.DHT(
                initial_peers=[p for p in self.initial_peers if p], 
                start=True,
                client_mode=True # We are a client, the Runner is the heavy node/sidecar? 
                # Actually, for data parallel averaging, we need to be part of the swarm.
            )
            
            # 2. Wrap Optimizer
            # This handles the decentralized averaging automatically
            distributed_optimizer = hivemind.Optimizer(
                dht=self.dht,
                run_id=os.environ.get("ELYSIUM_JOB_ID", "local_debug"),
                batch_size_per_step=32, # Should be configurable or inferred
                optimizer=self.optimizer,
                use_local_updates=True,
                matchmaking_time=5.0,
                averaging_timeout=10.0,
                verbose=self.verbose
            )
            
            # 3. Inject Telemetry Hook
            # We monkey-patch the step function to capture metrics
            original_step = distributed_optimizer.step
            
            def hooked_step(*args, **kwargs):
                start = time.time()
                result = original_step(*args, **kwargs)
                elapsed = time.time() - start
                
                # Proof-of-Learning (PoL) Generation
                self._generate_proof_of_learning(elapsed)
                
                return result
                
            distributed_optimizer.step = hooked_step
            
            return self.model, distributed_optimizer

        except Exception as e:
            print(f"[ELYSIUM] ❌ Distributed Initialization Failed: {e}")
            print("[ELYSIUM] ↪️ Falling back to Local Training.")
            return self.model, self.optimizer

    def _generate_proof_of_learning(self, elapsed):
        """
        Signs the current state (simplified) to prove work was done.
        """
        if not elysium_crypto or not self.private_key_path:
            return

        try:
            # In a real PoL, we would hash the gradients or model weights.
            # For efficiency/MVP, we hash the timestamp and performance metrics.
            payload = {
                "timestamp": time.time(),
                "duration": elapsed,
                "job_id": os.environ.get("ELYSIUM_JOB_ID"),
                # "gradient_hash": "..." 
            }
            
            # Sign
            # We need to load key every time? Or cache it.
            # Assuming Runner injected the key path.
            # Ideally this happens in the background to not slow down training.
            pass 
        except: pass
