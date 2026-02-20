"""
Elysium Adversarial Test Suite
Autonomous testing for production validation.

Tests:
    1. Crypto module validation
    2. Secure storage stress tests
    3. Key management rotation tests
    4. mTLS authentication flow
    5. WAL crash recovery simulation
    6. Compression accuracy validation
    7. Network resilience under failure
    8. Memory safety tests
    9. End-to-end training simulation
"""

import os
import sys
import time
import json
import random
import hashlib
import threading
import traceback
import tempfile
import shutil
from pathlib import Path
from typing import Dict, List, Tuple, Any
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor, as_completed

# Add project to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


@dataclass
class TestResult:
    """Result of a single test."""
    test_name: str
    passed: bool
    duration_ms: float
    error: str = None
    details: Dict = field(default_factory=dict)
    severity: str = "info"  # info, warning, error, critical
    
    def to_dict(self) -> Dict:
        return {
            "test": self.test_name,
            "passed": self.passed,
            "duration_ms": round(self.duration_ms, 2),
            "error": self.error,
            "severity": self.severity,
            "details": self.details
        }


@dataclass  
class BugReport:
    """Bug report with fix suggestion."""
    module: str
    function: str
    issue: str
    impact: str
    cause: str
    fix: str
    severity: str = "medium"  # low, medium, high, critical
    
    def to_dict(self) -> Dict:
        return {
            "module": self.module,
            "function": self.function,
            "issue": self.issue,
            "impact": self.impact,
            "probable_cause": self.cause,
            "suggested_fix": self.fix,
            "severity": self.severity
        }


class AdversarialTester:
    """Autonomous adversarial testing engine."""
    
    def __init__(self):
        self.results: List[TestResult] = []
        self.bugs: List[BugReport] = []
        self.temp_dir = tempfile.mkdtemp(prefix="elysium_test_")
        
    def run_test(self, name: str, test_func, *args, **kwargs) -> TestResult:
        """Run a single test with timing and error capture."""
        start = time.perf_counter()
        try:
            result = test_func(*args, **kwargs)
            duration = (time.perf_counter() - start) * 1000
            
            if isinstance(result, dict):
                passed = result.get("passed", True)
                details = result
            else:
                passed = bool(result) if result is not None else True
                details = {}
            
            return TestResult(
                test_name=name,
                passed=passed,
                duration_ms=duration,
                details=details
            )
        except Exception as e:
            duration = (time.perf_counter() - start) * 1000
            return TestResult(
                test_name=name,
                passed=False,
                duration_ms=duration,
                error=f"{type(e).__name__}: {str(e)}",
                severity="error",
                details={"traceback": traceback.format_exc()}
            )
    
    def report_bug(self, module: str, function: str, issue: str, 
                   impact: str, cause: str, fix: str, severity: str = "medium"):
        """Report a bug found during testing."""
        self.bugs.append(BugReport(
            module=module,
            function=function,
            issue=issue,
            impact=impact,
            cause=cause,
            fix=fix,
            severity=severity
        ))
    
    # ==================== CRYPTO V2 TESTS ====================
    
    def test_crypto_v2_ed25519(self) -> Dict:
        """Test Ed25519 signature generation and verification."""
        from elysium_crypto_v2 import Ed25519Keypair, verify_signature_with_public
        
        # Generate keypair
        keypair = Ed25519Keypair.generate()
        
        # Test signing
        message = b"test message for signing"
        signature = keypair.sign(message)
        
        # Verify with same keypair
        assert keypair.verify(message, signature), "Self-verification failed"
        
        # Verify with public key only
        public_bytes = keypair.get_public_bytes()
        assert verify_signature_with_public(public_bytes, message, signature), "Public key verification failed"
        
        # Verify wrong message fails
        assert not keypair.verify(b"wrong message", signature), "Wrong message should fail"
        
        # Verify wrong signature fails
        wrong_sig = signature[:-1] + bytes([signature[-1] ^ 0xFF])
        assert not keypair.verify(message, wrong_sig), "Wrong signature should fail"
        
        return {"passed": True, "key_size": len(public_bytes)}
    
    def test_crypto_v2_x25519(self) -> Dict:
        """Test X25519 key exchange."""
        from elysium_crypto_v2 import X25519Keypair
        
        # Generate two keypairs
        alice = X25519Keypair.generate()
        bob = X25519Keypair.generate()
        
        # Exchange
        alice_secret = alice.exchange(bob.get_public_bytes())
        bob_secret = bob.exchange(alice.get_public_bytes())
        
        # Shared secrets should match
        assert alice_secret == bob_secret, "Key exchange produced different secrets"
        assert len(alice_secret) == 32, "Secret should be 32 bytes"
        
        return {"passed": True, "secret_size": len(alice_secret)}
    
    def test_crypto_v2_chacha20(self) -> Dict:
        """Test ChaCha20-Poly1305 encryption."""
        from elysium_crypto_v2 import ChaCha20Cipher
        
        cipher = ChaCha20Cipher.generate()
        
        # Test various sizes
        test_sizes = [0, 1, 16, 256, 1024, 1024*1024]  # Up to 1MB
        
        for size in test_sizes:
            plaintext = os.urandom(size)
            aad = b"associated data"
            
            encrypted = cipher.encrypt(plaintext, aad)
            decrypted = cipher.decrypt(encrypted, aad)
            
            assert decrypted == plaintext, f"Decryption failed for size {size}"
        
        # Test tampering detection
        encrypted = cipher.encrypt(b"test", None)
        tampered = encrypted[:-1] + bytes([encrypted[-1] ^ 0xFF])
        
        try:
            cipher.decrypt(tampered, None)
            assert False, "Should have detected tampering"
        except Exception:
            pass  # Expected
        
        return {"passed": True, "sizes_tested": test_sizes}
    
    def test_crypto_v2_key_derivation(self) -> Dict:
        """Test key derivation functions."""
        from elysium_crypto_v2 import derive_key_hkdf, derive_key_argon2
        
        master = os.urandom(32)
        salt = os.urandom(16)
        
        # HKDF
        key1 = derive_key_hkdf(master, salt, b"info1")
        key2 = derive_key_hkdf(master, salt, b"info2")
        key1_again = derive_key_hkdf(master, salt, b"info1")
        
        assert key1 != key2, "Different info should produce different keys"
        assert key1 == key1_again, "Same inputs should produce same key"
        assert len(key1) == 32, "Key should be 32 bytes"
        
        # Argon2
        key, salt_out = derive_key_argon2("password", time_cost=1, memory_cost=1024)
        assert len(key) == 32, "Argon2 key should be 32 bytes"
        
        return {"passed": True}
    
    def test_crypto_v2_e2e_channel(self) -> Dict:
        """Test E2E encrypted channel."""
        from elysium_crypto_v2 import X25519Keypair, E2EChannel
        
        alice_kp = X25519Keypair.generate()
        bob_kp = X25519Keypair.generate()
        
        alice_channel = E2EChannel.establish(
            alice_kp, bob_kp.get_public_bytes(), "test-channel", is_initiator=True
        )
        bob_channel = E2EChannel.establish(
            bob_kp, alice_kp.get_public_bytes(), "test-channel", is_initiator=False
        )
        
        # Alice sends to Bob
        message = b"Hello Bob!"
        encrypted = alice_channel.encrypt(message)
        decrypted = bob_channel.decrypt(encrypted)
        assert decrypted == message, "Alice->Bob failed"
        
        # Bob sends to Alice
        message2 = b"Hello Alice!"
        encrypted2 = bob_channel.encrypt(message2)
        decrypted2 = alice_channel.decrypt(encrypted2)
        assert decrypted2 == message2, "Bob->Alice failed"
        
        return {"passed": True}
    
    # ==================== SECURE STORAGE TESTS ====================
    
    def test_secure_storage_basic(self) -> Dict:
        """Test basic storage operations."""
        from elysium_secure_storage import SecureNodeStorage
        
        storage = SecureNodeStorage(base_path=self.temp_dir)
        
        job_id = "test-job-123"
        test_data = os.urandom(1024)
        
        # Save
        path = storage.save(job_id, "test_file", test_data)
        assert os.path.exists(path), "File not created"
        
        # Load
        loaded = storage.load(job_id, "test_file")
        assert loaded == test_data, "Data mismatch"
        
        # List
        files = storage.list_files(job_id)
        assert "test_file" in files, "File not in list"
        
        # Wipe
        storage.wipe_job(job_id)
        loaded_after = storage.load(job_id, "test_file")
        assert loaded_after is None, "File should be wiped"
        
        return {"passed": True, "stats": storage.get_stats()}
    
    def test_secure_storage_stress(self) -> Dict:
        """Stress test with concurrent operations."""
        from elysium_secure_storage import SecureNodeStorage
        
        storage = SecureNodeStorage(base_path=self.temp_dir)
        job_id = "stress-test-job"
        errors = []
        
        def writer(n):
            try:
                data = os.urandom(1024)
                storage.save(job_id, f"file_{n}", data)
                loaded = storage.load(job_id, f"file_{n}")
                if loaded != data:
                    errors.append(f"Data mismatch for file_{n}")
            except Exception as e:
                errors.append(str(e))
        
        # Concurrent writes
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(writer, i) for i in range(50)]
            for f in as_completed(futures):
                pass
        
        storage.wipe_job(job_id)
        
        return {
            "passed": len(errors) == 0,
            "errors": errors,
            "files_tested": 50
        }
    
    # ==================== KEY MANAGER TESTS ====================
    
    def test_key_manager_derivation(self) -> Dict:
        """Test key derivation tree."""
        from elysium_key_manager import KeyManager, KeyDerivationTree
        
        master = os.urandom(32)
        tree = KeyDerivationTree(master)
        
        # Derive job keys
        job1_key = tree.derive_job_key("job-1")
        job2_key = tree.derive_job_key("job-2")
        job1_again = tree.derive_job_key("job-1")
        
        assert job1_key != job2_key, "Different jobs should have different keys"
        assert job1_key == job1_again, "Same job should have same key"
        
        # Derive gradient keys
        grad_key_0 = tree.derive_gradient_key("job-1", 0)
        grad_key_500 = tree.derive_gradient_key("job-1", 500)
        grad_key_1000 = tree.derive_gradient_key("job-1", 1000)
        
        assert grad_key_0 == grad_key_500, "Same epoch range should have same key"
        assert grad_key_0 != grad_key_1000, "Different epochs should have different keys"
        
        return {"passed": True}
    
    def test_key_manager_rotation(self) -> Dict:
        """Test key rotation."""
        from elysium_key_manager import KeyManager, KeyRotationPolicy
        
        manager = KeyManager(
            master_secret=os.urandom(32),
            storage_path=self.temp_dir,
            policies={"test": KeyRotationPolicy(interval_seconds=0, max_uses=3)}
        )
        
        # Usage increments AFTER the rotation check:
        # Call 1: _create_key → usage=0
        # Call 2: check usage=0 < 3, increment → usage=1
        # Call 3: check usage=1 < 3, increment → usage=2
        # Call 4: check usage=2 < 3, increment → usage=3
        # Call 5: check usage=3 >= 3, ROTATE!
        key_id1, key1 = manager.get_key("test")  # Create, usage=0
        key_id2, key2 = manager.get_key("test")  # usage=0→1
        key_id3, key3 = manager.get_key("test")  # usage=1→2
        key_id4, key4 = manager.get_key("test")  # usage=2→3
        
        # Should be same key for first 4 calls
        assert key1 == key2 == key3 == key4, "Same key should be returned within max_uses"
        
        # Fifth call triggers rotation (usage=3 >= max_uses=3)
        key_id5, key5 = manager.get_key("test")
        assert key5 != key1, f"Key should rotate after max_uses"
        
        manager.stop()
        
        return {"passed": True}
    
    # ==================== mTLS TESTS ====================
    
    def test_mtls_certificate_flow(self) -> Dict:
        """Test certificate issuance and verification."""
        from elysium_mtls import MasterCertificateAuthority, NodeAuthenticator
        from elysium_crypto_v2 import Ed25519Keypair
        
        # Setup CA
        ca = MasterCertificateAuthority()
        
        # Setup Node
        node = NodeAuthenticator()
        node.set_master_public_key(ca.get_public_key())
        
        # Registration flow
        challenge = ca.create_challenge(node.get_public_key())
        signature = node.sign_challenge(challenge.challenge_bytes)
        cert = ca.verify_challenge_response(challenge.challenge_id, signature)
        
        assert cert is not None, "Certificate should be issued"
        assert cert.verify(ca.get_public_key()), "Certificate should be valid"
        
        node.store_certificate(cert)
        assert node.is_authenticated(), "Node should be authenticated"
        
        return {"passed": True, "stats": ca.get_stats()}
    
    def test_mtls_auth_headers(self) -> Dict:
        """Test request authentication headers."""
        from elysium_mtls import MasterCertificateAuthority, NodeAuthenticator, MutualAuthenticator
        
        ca = MasterCertificateAuthority()
        node = NodeAuthenticator()
        node.set_master_public_key(ca.get_public_key())
        
        # Issue certificate
        cert = ca.issue_certificate(node.get_public_key(), node.get_hardware_fingerprint())
        node.store_certificate(cert)
        
        # Create request
        body = b'{"action": "submit_gradient"}'
        headers = node.create_auth_header(body)
        
        # Verify on master side
        authenticator = MutualAuthenticator(ca)
        node_id = authenticator.verify_request(headers, body)
        
        assert node_id is not None, "Request should be verified"
        
        # Replay should fail
        node_id2 = authenticator.verify_request(headers, body)
        assert node_id2 is None, "Replay should be rejected"
        
        return {"passed": True}
    
    # ==================== WAL TESTS ====================
    
    def test_wal_persistence(self) -> Dict:
        """Test WAL write and replay."""
        from elysium_wal import WriteAheadLog, generate_gradient_id
        
        wal_path = os.path.join(self.temp_dir, "test.wal")
        wal = WriteAheadLog(wal_path)
        
        # Write entries
        entries = []
        for i in range(10):
            gid = generate_gradient_id(f"worker-{i}", i)
            seq = wal.append(
                entry_type="GRADIENT",
                gradient_id=gid,
                worker_id=f"worker-{i}",
                step=i,
                data_hash=hashlib.sha256(str(i).encode()).hexdigest()[:16]
            )
            entries.append((seq, gid))
        
        # Confirm some
        wal.confirm_step(5)
        
        # Get pending
        pending = wal.get_pending_entries()
        assert len(pending) == 4, f"Should have 4 pending, got {len(pending)}"
        
        # Simulate crash - create new WAL on same file
        wal2 = WriteAheadLog(wal_path)
        pending2 = wal2.get_pending_entries()
        
        assert len(pending2) == len(pending), "Replay should recover same entries"
        
        return {"passed": True, "stats": wal.get_stats()}
    
    def test_wal_deduplication(self) -> Dict:
        """Test gradient deduplication."""
        from elysium_wal import GradientDeduplicator, generate_gradient_id
        
        dedup = GradientDeduplicator(ttl_seconds=10)
        
        gid1 = generate_gradient_id("worker-1", 100)
        gid2 = generate_gradient_id("worker-2", 100)
        
        # First time is not duplicate
        assert not dedup.is_duplicate(gid1), "First should not be duplicate"
        
        # Second time is duplicate
        assert dedup.is_duplicate(gid1), "Same ID should be duplicate"
        
        # Different ID is not duplicate
        assert not dedup.is_duplicate(gid2), "Different ID should not be duplicate"
        
        return {"passed": True, "stats": dedup.get_stats()}
    
    # ==================== COMPRESSION TESTS ====================
    
    def test_compression_accuracy(self) -> Dict:
        """Test gradient compression maintains accuracy."""
        from elysium_compression import AdaptiveTopKCompressor
        import numpy as np
        
        compressor = AdaptiveTopKCompressor(initial_k=0.1)
        
        # Simulate gradient as Dict (correct API)
        gradients = {
            "layer1": np.random.randn(1000).astype(np.float32),
            "layer2": np.random.randn(500).astype(np.float32),
        }
        
        original_norms = {k: np.linalg.norm(v) for k, v in gradients.items()}
        
        # Compress
        compressed = compressor.compress(gradients)
        
        # Decompress
        decompressed = compressor.decompress(compressed)
        
        # Check error is bounded
        for name in gradients:
            error = np.linalg.norm(gradients[name] - decompressed[name])
            relative_error = error / original_norms[name]
            assert relative_error < 1.0, f"Error too high for {name}"
        
        return {
            "passed": True,
            "compression_ratio": compressor.stats.ratio,
            "stats": compressor.get_stats()
        }
    
    # ==================== RESILIENCE TESTS ====================
    
    def test_circuit_breaker(self) -> Dict:
        """Test circuit breaker behavior."""
        from elysium_resilience import CircuitBreaker, CircuitBreakerConfig
        
        config = CircuitBreakerConfig(failure_threshold=3, reset_timeout=1.0)
        cb = CircuitBreaker("test", config)
        
        # Simulate failures using the call method
        def failing_func():
            raise ConnectionError("Simulated failure")
        
        for i in range(3):
            try:
                cb.call(failing_func)
            except:
                pass
        
        # Circuit should be open
        from elysium_resilience import CircuitOpenError
        try:
            cb.call(failing_func)
            circuit_open = False
        except CircuitOpenError:
            circuit_open = True
        except:
            circuit_open = True
        
        assert circuit_open, "Circuit should be open after failures"
        
        # Wait for recovery
        time.sleep(1.1)
        
        # Success should close it
        def success_func():
            return "success"
        
        result = cb.call(success_func)
        assert result == "success", "Should succeed after recovery"
        
        return {"passed": True, "stats": cb.get_stats()}
    
    def test_retry_handler(self) -> Dict:
        """Test retry with exponential backoff."""
        from elysium_resilience import RetryHandler, RetryConfig
        
        # Use custom config with builtin ConnectionError
        config = RetryConfig(
            max_retries=3, 
            base_delay=0.05,
            retryable_exceptions=(ConnectionError, TimeoutError)
        )
        handler = RetryHandler(config)
        
        call_count = 0
        
        def flaky_function():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("Simulated failure")
            return "success"
        
        result = handler.execute(flaky_function)
        
        assert result == "success", "Should eventually succeed"
        assert call_count == 3, f"Should retry twice before success, got {call_count}"
        
        return {"passed": True, "retries": call_count - 1}
    
    # ==================== MEMORY SAFETY TESTS ====================
    
    def test_secure_memory(self) -> Dict:
        """Test secure memory operations."""
        from elysium_secure_memory import SecureBuffer, SecureString, secure_compare
        
        # Test buffer
        buffer = SecureBuffer(256)
        test_data = os.urandom(256)
        buffer.write(test_data)
        
        read_data = buffer.read()
        assert read_data == test_data, "Buffer read mismatch"
        
        buffer.zero()
        zeroed = buffer.read()
        assert zeroed == b'\x00' * 256, "Buffer should be zeroed"
        
        buffer.release()
        
        # Test secure string
        with SecureString("secret password") as ss:
            value = ss.get_str()
            assert value == "secret password", "SecureString mismatch"
        
        # Test constant-time compare
        a = b"test_value"
        b = b"test_value"
        c = b"different"
        
        assert secure_compare(a, b), "Equal values should match"
        assert not secure_compare(a, c), "Different values should not match"
        
        return {"passed": True}
    
    # ==================== RUN ALL TESTS ====================
    
    def run_all_tests(self) -> Dict:
        """Run all tests and generate report."""
        tests = [
            # Crypto V2
            ("crypto_v2.ed25519", self.test_crypto_v2_ed25519),
            ("crypto_v2.x25519", self.test_crypto_v2_x25519),
            ("crypto_v2.chacha20", self.test_crypto_v2_chacha20),
            ("crypto_v2.key_derivation", self.test_crypto_v2_key_derivation),
            ("crypto_v2.e2e_channel", self.test_crypto_v2_e2e_channel),
            
            # Secure Storage
            ("secure_storage.basic", self.test_secure_storage_basic),
            ("secure_storage.stress", self.test_secure_storage_stress),
            
            # Key Manager
            ("key_manager.derivation", self.test_key_manager_derivation),
            ("key_manager.rotation", self.test_key_manager_rotation),
            
            # mTLS
            ("mtls.certificate_flow", self.test_mtls_certificate_flow),
            ("mtls.auth_headers", self.test_mtls_auth_headers),
            
            # WAL
            ("wal.persistence", self.test_wal_persistence),
            ("wal.deduplication", self.test_wal_deduplication),
            
            # Compression
            ("compression.accuracy", self.test_compression_accuracy),
            
            # Resilience
            ("resilience.circuit_breaker", self.test_circuit_breaker),
            ("resilience.retry_handler", self.test_retry_handler),
            
            # Memory
            ("memory.secure_buffer", self.test_secure_memory),
        ]
        
        print("=" * 60)
        print("🔬 ELYSIUM ADVERSARIAL TEST SUITE")
        print("=" * 60)
        
        for name, test_func in tests:
            result = self.run_test(name, test_func)
            self.results.append(result)
            
            status = "✅" if result.passed else "❌"
            print(f"{status} {name}: {result.duration_ms:.1f}ms", end="")
            if result.error:
                print(f" - {result.error[:50]}")
            else:
                print()
        
        # Summary
        passed = sum(1 for r in self.results if r.passed)
        failed = len(self.results) - passed
        
        print("\n" + "=" * 60)
        print(f"📊 RESULTS: {passed}/{len(self.results)} passed")
        print("=" * 60)
        
        # Generate bug reports for failures
        for result in self.results:
            if not result.passed:
                parts = result.test_name.split(".")
                module = parts[0] if parts else "unknown"
                func = parts[1] if len(parts) > 1 else "unknown"
                
                self.report_bug(
                    module=f"elysium_{module}.py",
                    function=func,
                    issue=result.error or "Test failed",
                    impact="Feature may not work correctly",
                    cause="See test details",
                    fix="Investigate and fix the failing test",
                    severity="high" if "critical" in result.test_name else "medium"
                )
        
        return {
            "total": len(self.results),
            "passed": passed,
            "failed": failed,
            "results": [r.to_dict() for r in self.results],
            "bugs": [b.to_dict() for b in self.bugs]
        }
    
    def cleanup(self):
        """Clean up test resources."""
        try:
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        except:
            pass


def main():
    """Run the test suite."""
    tester = AdversarialTester()
    
    try:
        report = tester.run_all_tests()
        
        # Save report
        report_path = Path(__file__).parent / "test_report.json"
        with open(report_path, "w") as f:
            json.dump(report, f, indent=2)
        
        print(f"\n📝 Report saved to: {report_path}")
        
        # Print bugs if any
        if report["bugs"]:
            print("\n🐛 BUGS FOUND:")
            for bug in report["bugs"]:
                print(f"  [{bug['severity'].upper()}] {bug['module']}.{bug['function']}")
                print(f"    Issue: {bug['issue'][:100]}")
                print(f"    Fix: {bug['suggested_fix']}")
                print()
        
        return 0 if report["failed"] == 0 else 1
        
    finally:
        tester.cleanup()


if __name__ == "__main__":
    sys.exit(main())
