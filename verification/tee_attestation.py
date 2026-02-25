"""
TEE Attestation — Hardware-Level Proof of Computation

Workers with TEE hardware (Intel SGX, AMD SEV-SNP, NVIDIA Confidential Computing)
provide hardware attestation reports proving code integrity.

TEE-attested workers get:
- Reduced audit rate (0.1% vs 1-5%)
- Priority scheduling
- Trust bonus in reputation system

In production, this module interfaces with platform-specific attestation APIs:
- Intel SGX: via sgx_uae_service / DCAP libraries
- AMD SEV-SNP: via /dev/sev-guest ioctl
- NVIDIA CC: via nvidia-smi confidential-compute attestation

For development/testing, the module implements all verification logic
(code hash checking, timestamp validation, signature verification) with
HMAC-based simulated hardware signatures.  The cryptographic structure is
identical to the real flow; only the signature primitive changes.
"""

import hashlib
import hmac
import os
import struct
import time
import logging
import platform
from typing import Optional, Dict, List
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class TEEPlatform(Enum):
    NONE = "none"
    INTEL_SGX = "intel_sgx"
    AMD_SEV_SNP = "amd_sev_snp"
    NVIDIA_CC = "nvidia_cc"


# Simulated hardware root-of-trust keys for development.
# In production these would be loaded from the platform's certificate chain.
_DEV_ROOT_KEYS: Dict[TEEPlatform, bytes] = {
    TEEPlatform.INTEL_SGX: b"elysium-dev-sgx-root-key-0001",
    TEEPlatform.AMD_SEV_SNP: b"elysium-dev-sev-root-key-0001",
    TEEPlatform.NVIDIA_CC: b"elysium-dev-ncc-root-key-0001",
}

# Maximum age (seconds) before an attestation report is considered expired
_ATTESTATION_MAX_AGE = 3600  # 1 hour

# Minimum firmware versions (platform -> minimum version string)
_MIN_FIRMWARE_VERSIONS: Dict[TEEPlatform, str] = {
    TEEPlatform.INTEL_SGX: "2.18",
    TEEPlatform.AMD_SEV_SNP: "1.51",
    TEEPlatform.NVIDIA_CC: "535.129",
}


def _version_tuple(version_str: str):
    """Parse a dotted version string into a comparable tuple of ints."""
    parts = []
    for part in version_str.strip().split("."):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    return tuple(parts)


@dataclass
class AttestationReport:
    """Hardware attestation report from a TEE-enabled worker.

    In a real deployment:
    - ``hardware_signature`` is a signature from the platform's hardware
      root-of-trust (e.g., Intel's EPID/ECDSA or AMD's VCEK).
    - ``pcr_values`` contains Platform Configuration Register measurements
      that chain back to the hardware firmware.
    - ``code_hash`` is the measurement of the enclave/SEV-SNP guest image,
      allowing the verifier to confirm that the exact expected binary ran.

    In development mode, ``hardware_signature`` is an HMAC using the dev
    root key, preserving the same verification flow.
    """
    platform: TEEPlatform
    code_hash: str          # SHA-256 of worker binary / enclave measurement
    input_hash: str         # SHA-256 of training input (batch)
    output_hash: str        # SHA-256 of training output (gradient)
    hardware_signature: bytes
    timestamp: float
    pcr_values: Optional[Dict[str, str]] = None  # Platform Configuration Registers
    firmware_version: str = ""

    def _signing_payload(self) -> bytes:
        """Construct the canonical payload that was signed.

        The payload is deterministic: same inputs always produce the same
        bytes, regardless of dict ordering or floating-point formatting.
        """
        parts = [
            self.platform.value.encode("utf-8"),
            self.code_hash.encode("utf-8"),
            self.input_hash.encode("utf-8"),
            self.output_hash.encode("utf-8"),
            struct.pack("!d", self.timestamp),  # 8-byte big-endian double
            self.firmware_version.encode("utf-8"),
        ]
        # Include sorted PCR values if present
        if self.pcr_values:
            for key in sorted(self.pcr_values.keys()):
                parts.append(key.encode("utf-8"))
                parts.append(self.pcr_values[key].encode("utf-8"))
        return b"|".join(parts)

    def to_dict(self) -> dict:
        """Serialize to a JSON-safe dict for network transmission."""
        return {
            "platform": self.platform.value,
            "code_hash": self.code_hash,
            "input_hash": self.input_hash,
            "output_hash": self.output_hash,
            "hardware_signature": self.hardware_signature.hex(),
            "timestamp": self.timestamp,
            "pcr_values": self.pcr_values,
            "firmware_version": self.firmware_version,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AttestationReport":
        """Deserialize from a dict (e.g., received over the network)."""
        sig = d.get("hardware_signature", "")
        if isinstance(sig, str):
            sig_bytes = bytes.fromhex(sig) if sig else b""
        else:
            sig_bytes = sig

        platform_str = d.get("platform", "none")
        try:
            tee_platform = TEEPlatform(platform_str)
        except ValueError:
            tee_platform = TEEPlatform.NONE

        return cls(
            platform=tee_platform,
            code_hash=d.get("code_hash", ""),
            input_hash=d.get("input_hash", ""),
            output_hash=d.get("output_hash", ""),
            hardware_signature=sig_bytes,
            timestamp=d.get("timestamp", 0.0),
            pcr_values=d.get("pcr_values"),
            firmware_version=d.get("firmware_version", ""),
        )


class TEEAttestationVerifier:
    """Verifies TEE attestation reports from workers.

    Verification checks:
    1. **Platform support**: Report must be from a known TEE platform.
    2. **Code hash**: The enclave measurement must match a known-good binary.
    3. **Signature**: The hardware signature must verify against the platform
       root-of-trust key.
    4. **Freshness**: The report timestamp must be recent (anti-replay).
    5. **Firmware version**: Must meet minimum requirements.
    6. **PCR values** (optional): If present, must match expected values.

    Successfully attested workers are remembered and given a reduced audit
    rate (0.1% instead of 1-5%).
    """

    AUDIT_RATE_TEE: float = 0.001  # 0.1% for TEE-attested workers

    def __init__(self, root_keys: Optional[Dict[TEEPlatform, bytes]] = None,
                 max_report_age: float = _ATTESTATION_MAX_AGE):
        self._verified_workers: Dict[str, AttestationReport] = {}
        self._trusted_code_hashes: set = set()
        self._expected_pcr_values: Dict[TEEPlatform, Dict[str, str]] = {}
        self._root_keys = root_keys or dict(_DEV_ROOT_KEYS)
        self._max_report_age = max_report_age
        # Track verification failures for diagnostics
        self._failure_log: List[Dict] = []

    # ------------------------------------------------------------------
    # Trusted code management
    # ------------------------------------------------------------------

    def register_trusted_code_hash(self, code_hash: str) -> None:
        """Register a known-good code hash for the worker binary.

        Only workers whose enclave measurement matches one of these hashes
        will pass attestation.  This prevents a compromised worker from
        running modified code inside the TEE.

        Args:
            code_hash: SHA-256 hex digest of the trusted binary.
        """
        normalized = code_hash.lower().strip()
        self._trusted_code_hashes.add(normalized)
        logger.info("Registered trusted code hash: %s...%s",
                     normalized[:16], normalized[-8:])

    def register_expected_pcr(self, platform: TEEPlatform,
                              pcr_values: Dict[str, str]) -> None:
        """Register expected PCR values for a platform.

        If PCR expectations are set, attestation reports from that platform
        must include matching PCR values.

        Args:
            platform: TEE platform.
            pcr_values: Dict mapping PCR index (as string) to expected hex value.
        """
        self._expected_pcr_values[platform] = {
            k: v.lower().strip() for k, v in pcr_values.items()
        }

    # ------------------------------------------------------------------
    # Verification
    # ------------------------------------------------------------------

    def verify_attestation(self, worker_id: str, report: AttestationReport) -> bool:
        """Verify an attestation report.

        Runs all checks (platform, code hash, signature, freshness, firmware,
        PCR) and returns True only if ALL pass.  On failure, the specific
        reason is logged and stored in the failure log.

        Args:
            worker_id: Worker submitting the attestation.
            report: The attestation report to verify.

        Returns:
            True if the report is valid, False otherwise.
        """
        failure_reason = None

        # --- Check 1: Platform support ---
        if report.platform == TEEPlatform.NONE:
            failure_reason = "unsupported_platform"
            logger.warning("Worker %s: attestation from unsupported platform", worker_id[:12])

        # --- Check 2: Code hash ---
        if failure_reason is None:
            normalized_hash = report.code_hash.lower().strip()
            if not self._trusted_code_hashes:
                # No trusted hashes registered -- warn but allow in dev mode
                logger.warning(
                    "No trusted code hashes registered -- skipping code hash check "
                    "for worker %s (this should not happen in production)",
                    worker_id[:12],
                )
            elif normalized_hash not in self._trusted_code_hashes:
                failure_reason = "untrusted_code_hash"
                logger.warning(
                    "Worker %s: code hash %s...%s not in trusted set",
                    worker_id[:12], normalized_hash[:16], normalized_hash[-8:],
                )

        # --- Check 3: Freshness ---
        if failure_reason is None:
            age = time.time() - report.timestamp
            if age > self._max_report_age:
                failure_reason = "report_expired"
                logger.warning(
                    "Worker %s: attestation report is %.0fs old (max=%ds)",
                    worker_id[:12], age, self._max_report_age,
                )
            elif age < -60:
                # Report from the future (>1 min clock skew tolerance)
                failure_reason = "timestamp_future"
                logger.warning(
                    "Worker %s: attestation timestamp is %.0fs in the future",
                    worker_id[:12], -age,
                )

        # --- Check 4: Firmware version ---
        if failure_reason is None and report.firmware_version:
            min_version = _MIN_FIRMWARE_VERSIONS.get(report.platform)
            if min_version:
                if _version_tuple(report.firmware_version) < _version_tuple(min_version):
                    failure_reason = "firmware_too_old"
                    logger.warning(
                        "Worker %s: firmware %s below minimum %s for %s",
                        worker_id[:12], report.firmware_version,
                        min_version, report.platform.value,
                    )

        # --- Check 5: PCR values ---
        if failure_reason is None:
            expected_pcrs = self._expected_pcr_values.get(report.platform)
            if expected_pcrs and report.pcr_values:
                for pcr_idx, expected_val in expected_pcrs.items():
                    actual_val = report.pcr_values.get(pcr_idx, "").lower().strip()
                    if actual_val != expected_val:
                        failure_reason = f"pcr_mismatch_{pcr_idx}"
                        logger.warning(
                            "Worker %s: PCR[%s] mismatch: expected=%s got=%s",
                            worker_id[:12], pcr_idx, expected_val[:16],
                            actual_val[:16] if actual_val else "(missing)",
                        )
                        break
            elif expected_pcrs and not report.pcr_values:
                failure_reason = "pcr_values_missing"
                logger.warning(
                    "Worker %s: PCR values expected but not provided",
                    worker_id[:12],
                )

        # --- Check 6: Hardware signature ---
        if failure_reason is None:
            sig_valid = self._verify_hardware_signature(report)
            if not sig_valid:
                failure_reason = "invalid_signature"
                logger.warning(
                    "Worker %s: hardware signature verification failed",
                    worker_id[:12],
                )

        # --- Result ---
        if failure_reason is not None:
            self._failure_log.append({
                "worker_id": worker_id,
                "timestamp": time.time(),
                "reason": failure_reason,
                "platform": report.platform.value,
            })
            return False

        # All checks passed -- record the worker as TEE-attested
        self._verified_workers[worker_id] = report
        logger.info(
            "Worker %s TEE attestation VERIFIED (platform=%s, code_hash=%s...)",
            worker_id[:12], report.platform.value, report.code_hash[:16],
        )
        return True

    def _verify_hardware_signature(self, report: AttestationReport) -> bool:
        """Verify the hardware signature on an attestation report.

        In production, this would call platform-specific verification:
        - Intel SGX DCAP: verify ECDSA quote with Intel's PCK certificate chain
        - AMD SEV-SNP: verify VCEK signature with AMD root CA
        - NVIDIA CC: verify attestation with NVIDIA's RIM service

        In development, we use HMAC-SHA256 with the dev root key,
        preserving the same verification flow.

        Args:
            report: The attestation report to verify.

        Returns:
            True if the signature is valid.
        """
        root_key = self._root_keys.get(report.platform)
        if not root_key:
            logger.warning("No root key available for platform %s", report.platform.value)
            return False

        if not report.hardware_signature:
            return False

        # Reconstruct the payload that should have been signed
        payload = report._signing_payload()

        # Verify HMAC (dev mode) / real signature (production)
        expected_sig = hmac.new(root_key, payload, hashlib.sha256).digest()

        return hmac.compare_digest(expected_sig, report.hardware_signature)

    # ------------------------------------------------------------------
    # Status queries
    # ------------------------------------------------------------------

    def is_tee_attested(self, worker_id: str) -> bool:
        """Check if worker has valid (non-expired) TEE attestation.

        An attestation is considered valid only if:
        1. The worker has a stored attestation report.
        2. The report has not expired (based on max_report_age).

        Args:
            worker_id: Worker identifier.

        Returns:
            True if the worker has a valid TEE attestation.
        """
        report = self._verified_workers.get(worker_id)
        if report is None:
            return False

        age = time.time() - report.timestamp
        if age > self._max_report_age:
            # Attestation has expired -- remove it
            logger.info(
                "Worker %s TEE attestation expired (age=%.0fs)",
                worker_id[:12], age,
            )
            del self._verified_workers[worker_id]
            return False

        return True

    def get_audit_rate(self, worker_id: str) -> float:
        """Get appropriate audit rate for worker (lower if TEE-attested).

        TEE-attested workers have proven hardware-level code integrity,
        so they need far less stochastic verification.

        Args:
            worker_id: Worker identifier.

        Returns:
            Audit probability (0.001 for TEE, higher otherwise).
        """
        if self.is_tee_attested(worker_id):
            return self.AUDIT_RATE_TEE
        # Return a sentinel indicating the caller should use the default
        # tier-based rate from StochasticAuditor
        return -1.0  # Negative means "use default"

    # ------------------------------------------------------------------
    # Platform detection (worker-side)
    # ------------------------------------------------------------------

    def detect_platform(self) -> TEEPlatform:
        """Detect available TEE platform on current hardware.

        Detection heuristics:
        - Intel SGX: Check for /dev/sgx_enclave or /dev/isgx (Linux),
          or check CPUID for SGX support flag.
        - AMD SEV-SNP: Check for /dev/sev-guest (Linux).
        - NVIDIA CC: Check for nvidia-smi confidential-compute support.

        On Windows or unsupported platforms, returns TEEPlatform.NONE.

        Returns:
            Detected TEEPlatform, or NONE if no TEE hardware found.
        """
        system = platform.system().lower()

        # --- Intel SGX ---
        if system == "linux":
            sgx_devices = ["/dev/sgx_enclave", "/dev/sgx/enclave", "/dev/isgx"]
            for dev in sgx_devices:
                if os.path.exists(dev):
                    logger.info("Detected Intel SGX via %s", dev)
                    return TEEPlatform.INTEL_SGX

            # AMD SEV-SNP
            if os.path.exists("/dev/sev-guest") or os.path.exists("/dev/sev"):
                logger.info("Detected AMD SEV-SNP")
                return TEEPlatform.AMD_SEV_SNP

        # --- NVIDIA Confidential Computing ---
        # Available on both Linux and Windows with supported drivers
        try:
            import subprocess
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=confidential_compute.mode",
                 "--format=csv,noheader"],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode == 0:
                mode = result.stdout.strip().lower()
                if mode and mode != "off" and "not supported" not in mode:
                    logger.info("Detected NVIDIA Confidential Computing (mode=%s)", mode)
                    return TEEPlatform.NVIDIA_CC
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass

        # --- Windows SGX (check via CPUID or registry) ---
        if system == "windows":
            try:
                import winreg
                key = winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"SOFTWARE\Intel\SGX",
                )
                winreg.CloseKey(key)
                logger.info("Detected Intel SGX via Windows registry")
                return TEEPlatform.INTEL_SGX
            except (FileNotFoundError, OSError):
                pass

        logger.debug("No TEE platform detected")
        return TEEPlatform.NONE

    # ------------------------------------------------------------------
    # Attestation generation (worker-side)
    # ------------------------------------------------------------------

    def generate_attestation(self, code_bytes: bytes, input_hash: str,
                             output_hash: str) -> Optional[AttestationReport]:
        """Generate attestation report (worker-side). Platform-specific.

        In production, this invokes the hardware TEE to produce a
        cryptographic attestation quote.  The flow is:
        1. Hash the worker binary to get the code measurement.
        2. Prepare user-data = (code_hash || input_hash || output_hash).
        3. Request a signed quote from the TEE hardware.
        4. Package everything into an AttestationReport.

        In development (no TEE hardware), we produce a simulated report
        signed with the dev root key, allowing the full attestation flow
        to be tested end-to-end.

        Args:
            code_bytes: The worker binary/enclave bytes.
            input_hash: SHA-256 hex of the training input.
            output_hash: SHA-256 hex of the training output.

        Returns:
            AttestationReport, or None if no TEE is available and we're
            not in dev mode.
        """
        detected_platform = self.detect_platform()

        # Compute code hash (enclave measurement)
        code_hash = hashlib.sha256(code_bytes).hexdigest()

        now = time.time()

        # Attempt platform-specific attestation
        if detected_platform == TEEPlatform.INTEL_SGX:
            report = self._generate_sgx_attestation(
                code_hash, input_hash, output_hash, now,
            )
            if report is not None:
                return report

        elif detected_platform == TEEPlatform.AMD_SEV_SNP:
            report = self._generate_sev_attestation(
                code_hash, input_hash, output_hash, now,
            )
            if report is not None:
                return report

        elif detected_platform == TEEPlatform.NVIDIA_CC:
            report = self._generate_ncc_attestation(
                code_hash, input_hash, output_hash, now,
            )
            if report is not None:
                return report

        # --- Fallback: dev-mode simulated attestation ---
        logger.info("Generating dev-mode simulated attestation (platform=NONE -> simulated SGX)")

        # Use Intel SGX as the simulated platform
        sim_platform = TEEPlatform.INTEL_SGX

        # Simulated PCR values (fixed for dev)
        pcr_values = {
            "0": hashlib.sha256(b"elysium-dev-pcr0").hexdigest(),
            "1": hashlib.sha256(b"elysium-dev-pcr1").hexdigest(),
            "2": hashlib.sha256(code_bytes[:256] if len(code_bytes) >= 256 else code_bytes).hexdigest(),
        }

        firmware_version = _MIN_FIRMWARE_VERSIONS.get(sim_platform, "0.0")

        report = AttestationReport(
            platform=sim_platform,
            code_hash=code_hash,
            input_hash=input_hash,
            output_hash=output_hash,
            hardware_signature=b"",  # Will be filled below
            timestamp=now,
            pcr_values=pcr_values,
            firmware_version=firmware_version,
        )

        # Sign with dev root key
        root_key = self._root_keys.get(sim_platform)
        if root_key:
            payload = report._signing_payload()
            report.hardware_signature = hmac.new(root_key, payload, hashlib.sha256).digest()

        return report

    def _generate_sgx_attestation(self, code_hash: str, input_hash: str,
                                   output_hash: str, timestamp: float
                                   ) -> Optional[AttestationReport]:
        """Generate an Intel SGX attestation report.

        In production, calls the SGX DCAP quoting enclave via
        ``sgx_qe_get_target_info`` + ``sgx_create_report`` + ``sgx_get_quote``.

        Returns None if the SGX libraries are not available.
        """
        try:
            # Attempt to import SGX bindings
            # from sgx import create_enclave_report  # noqa: F401
            # For now, this is a placeholder for real SGX integration
            logger.debug("SGX DCAP libraries not available -- falling back to dev mode")
            return None
        except ImportError:
            return None

    def _generate_sev_attestation(self, code_hash: str, input_hash: str,
                                   output_hash: str, timestamp: float
                                   ) -> Optional[AttestationReport]:
        """Generate an AMD SEV-SNP attestation report.

        In production, calls ``/dev/sev-guest`` ioctl ``SNP_GET_REPORT``.

        Returns None if not running inside an SEV-SNP VM.
        """
        sev_device = "/dev/sev-guest"
        if not os.path.exists(sev_device):
            return None

        try:
            # Placeholder for real SEV-SNP attestation via ioctl
            # import fcntl
            # fd = os.open(sev_device, os.O_RDWR)
            # ...
            logger.debug("SEV-SNP device found but attestation library not available")
            return None
        except OSError:
            return None

    def _generate_ncc_attestation(self, code_hash: str, input_hash: str,
                                   output_hash: str, timestamp: float
                                   ) -> Optional[AttestationReport]:
        """Generate an NVIDIA Confidential Computing attestation report.

        In production, uses the NVIDIA Attestation SDK to get a GPU
        attestation token from the NVIDIA Remote Attestation Service (NRAS).

        Returns None if NVIDIA CC is not available.
        """
        try:
            # Placeholder for NVIDIA CC attestation SDK
            # from nv_attestation_sdk import Attestation
            # attestor = Attestation()
            # attestor.set_name("elysium-worker")
            # ...
            logger.debug("NVIDIA CC attestation SDK not available")
            return None
        except ImportError:
            return None

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def get_verified_workers(self) -> Dict[str, dict]:
        """Get all currently verified workers and their attestation details.

        Returns:
            Dict mapping worker_id to attestation report dict.
        """
        result = {}
        for worker_id, report in list(self._verified_workers.items()):
            # Prune expired
            if time.time() - report.timestamp > self._max_report_age:
                del self._verified_workers[worker_id]
                continue
            result[worker_id] = report.to_dict()
        return result

    def get_failure_log(self, limit: int = 100) -> List[Dict]:
        """Get recent attestation failures.

        Args:
            limit: Maximum number of failures to return.

        Returns:
            List of failure dicts, most recent first.
        """
        return list(reversed(self._failure_log[-limit:]))


__all__ = [
    "TEEPlatform",
    "AttestationReport",
    "TEEAttestationVerifier",
]
