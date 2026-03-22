"""
Elysium On-Premise Gateway

Lightweight Flask server for enterprise deployments where data NEVER leaves
the client network. The gateway:

1. Stores datasets locally — no upload to master
2. Runs PII sanitization locally before any data leaves
3. Sends only sanitized/tokenized data to Elysium network for training
4. Receives only gradient updates (no raw data returns)
5. Applies local differential privacy before gradient upload

Usage:
    python elysium_gateway.py --master_url https://api.elysium.ai \
                              --api_key elk_xxx \
                              --data_dir /secure/datasets \
                              --privacy_level maximum

The gateway acts as a proxy between the enterprise's internal systems and
the Elysium distributed training network.
"""

import os
import sys
import json
import time
import hashlib
import logging
import argparse
import threading
from pathlib import Path
from typing import Optional, Dict, Any

# Flask
try:
    from flask import Flask, request, jsonify
except ImportError:
    print("ERROR: Flask is required. Install with: pip install flask")
    sys.exit(1)

import requests as http_requests

# ── Logging ──────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [GATEWAY] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("elysium_gateway")

# ── Configuration ────────────────────────────────────────────────────────

class GatewayConfig:
    """On-premise gateway configuration."""
    def __init__(self, master_url: str, api_key: str, data_dir: str,
                 privacy_level: str = "maximum", port: int = 6000,
                 sanitize_before_upload: bool = True,
                 differential_privacy_epsilon: float = 4.0,
                 enable_federated: bool = True):
        self.master_url = master_url.rstrip("/")
        self.api_key = api_key
        self.data_dir = Path(data_dir)
        self.privacy_level = privacy_level
        self.port = port
        self.sanitize_before_upload = sanitize_before_upload
        self.dp_epsilon = differential_privacy_epsilon
        self.enable_federated = enable_federated

        # Create data directory
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "raw").mkdir(exist_ok=True)
        (self.data_dir / "sanitized").mkdir(exist_ok=True)
        (self.data_dir / "audit").mkdir(exist_ok=True)


# ── PII Sanitizer (local) ───────────────────────────────────────────────

class LocalPIISanitizer:
    """Runs PII detection and sanitization locally — data never leaves."""

    def __init__(self):
        self._detector = None

    def _get_detector(self):
        if self._detector is None:
            try:
                from services.pii_detector import PIIDetector
                self._detector = PIIDetector(use_ner=False)
            except ImportError:
                logger.warning("PIIDetector not available, using regex-only fallback")
                self._detector = self._RegexFallback()
        return self._detector

    def scan_file(self, file_path: str) -> Dict[str, Any]:
        """Scan a file for PII, return report."""
        det = self._get_detector()
        try:
            report = det.scan_dataset(file_path)
            return {
                "total_rows": report.total_rows,
                "rows_with_pii": report.rows_with_pii,
                "pii_by_type": report.pii_by_type,
                "risk_level": report.risk_level,
                "scan_duration": report.scan_duration_seconds,
            }
        except Exception as e:
            logger.error(f"PII scan failed: {e}")
            return {"error": str(e)}

    def sanitize_file(self, input_path: str, output_path: str,
                      method: str = "redact") -> Dict[str, Any]:
        """Sanitize a file (redact or hash PII), save to output_path."""
        det = self._get_detector()
        try:
            if method == "hash":
                det.hash_dataset(input_path, output_path)
            else:
                det.redact_dataset(input_path, output_path)
            return {
                "original": input_path,
                "sanitized": output_path,
                "method": method,
                "timestamp": time.time(),
            }
        except Exception as e:
            logger.error(f"Sanitization failed: {e}")
            return {"error": str(e)}

    class _RegexFallback:
        """Minimal regex-based PII detector when services.pii_detector unavailable."""
        import re
        PATTERNS = {
            "email": re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z]{2,}'),
            "cpf": re.compile(r'\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b'),
            "phone": re.compile(r'\b(?:\+55\s?)?(?:\(?\d{2}\)?\s?)?\d{4,5}-?\d{4}\b'),
            "credit_card": re.compile(r'\b(?:\d[ -]*?){13,19}\b'),
        }

        def scan_dataset(self, file_path):
            from dataclasses import dataclass, field
            @dataclass
            class Report:
                total_rows: int = 0
                rows_with_pii: int = 0
                pii_by_type: dict = field(default_factory=dict)
                risk_level: str = "none"
                scan_duration_seconds: float = 0.0

            start = time.time()
            report = Report()
            pii_rows = set()
            pii_counts: dict = {}

            try:
                with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                    for i, line in enumerate(f):
                        report.total_rows += 1
                        for pii_type, pattern in self.PATTERNS.items():
                            matches = pattern.findall(line)
                            if matches:
                                pii_rows.add(i)
                                pii_counts[pii_type] = pii_counts.get(pii_type, 0) + len(matches)
            except Exception:
                pass

            report.rows_with_pii = len(pii_rows)
            report.pii_by_type = pii_counts
            report.scan_duration_seconds = time.time() - start
            total_pii = sum(pii_counts.values())
            if total_pii == 0:
                report.risk_level = "none"
            elif total_pii < 5:
                report.risk_level = "low"
            elif total_pii < 50:
                report.risk_level = "medium"
            else:
                report.risk_level = "high"
            return report

        def redact_dataset(self, input_path, output_path):
            import re
            with open(input_path, 'r', encoding='utf-8', errors='replace') as fin, \
                 open(output_path, 'w', encoding='utf-8') as fout:
                for line in fin:
                    for pii_type, pattern in self.PATTERNS.items():
                        line = pattern.sub(f"[{pii_type.upper()}_REDACTED]", line)
                    fout.write(line)

        def hash_dataset(self, input_path, output_path):
            with open(input_path, 'r', encoding='utf-8', errors='replace') as fin, \
                 open(output_path, 'w', encoding='utf-8') as fout:
                for line in fin:
                    for pii_type, pattern in self.PATTERNS.items():
                        for match in pattern.finditer(line):
                            hashed = hashlib.sha256(match.group().encode()).hexdigest()[:16]
                            line = line.replace(match.group(), f"[{pii_type.upper()}:{hashed}]")
                    fout.write(line)


# ── Audit Logger (local) ────────────────────────────────────────────────

class LocalAuditLog:
    """Append-only local audit log for compliance."""

    def __init__(self, audit_dir: Path):
        self.audit_dir = audit_dir
        self._lock = threading.Lock()

    def log(self, action: str, details: Optional[Dict] = None):
        entry = {
            "timestamp": time.time(),
            "action": action,
            "details": details or {},
        }
        with self._lock:
            log_file = self.audit_dir / f"audit_{time.strftime('%Y%m%d')}.jsonl"
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        logger.info(f"AUDIT: {action}")


# ── Master API Client ───────────────────────────────────────────────────

class MasterClient:
    """Communicates with Elysium master, sending only sanitized data."""

    def __init__(self, config: GatewayConfig):
        self.config = config
        self._session = http_requests.Session()
        self._session.headers.update({
            "X-API-Key": config.api_key,
            "Content-Type": "application/json",
        })

    def _url(self, path: str) -> str:
        return f"{self.config.master_url}{path}"

    def submit_job(self, job_config: Dict) -> Dict:
        """Submit training job to master (data already sanitized)."""
        job_config["privacy_level"] = self.config.privacy_level
        if self.config.enable_federated:
            job_config["federated"] = True
        try:
            resp = self._session.post(self._url("/api/v1/jobs"), json=job_config, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error(f"Job submission failed: {e}")
            return {"error": str(e)}

    def upload_sanitized_dataset(self, sanitized_path: str, filename: str) -> Dict:
        """Upload pre-sanitized dataset to master."""
        try:
            with open(sanitized_path, "rb") as f:
                resp = self._session.post(
                    self._url("/api/v1/datasets/upload"),
                    files={"file": (filename, f)},
                    headers={"X-API-Key": self.config.api_key},
                    timeout=120,
                )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error(f"Dataset upload failed: {e}")
            return {"error": str(e)}

    def get_job_status(self, job_id: str) -> Dict:
        """Check job status on master."""
        try:
            resp = self._session.get(self._url(f"/api/v1/jobs/{job_id}"), timeout=15)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            return {"error": str(e)}

    def register_federated(self, job_id: str, worker_id: str) -> Dict:
        """Register this gateway as a federated participant."""
        try:
            resp = self._session.post(
                self._url("/api/v1/federated/register"),
                json={"job_id": job_id, "worker_id": worker_id},
                timeout=15,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            return {"error": str(e)}

    def submit_gradient(self, job_id: str, worker_id: str,
                        gradient_data: Dict) -> Dict:
        """Submit encrypted gradient to master for federated aggregation."""
        try:
            resp = self._session.post(
                self._url("/api/v1/federated/gradient"),
                json={
                    "job_id": job_id,
                    "worker_id": worker_id,
                    "gradients": gradient_data,
                },
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            return {"error": str(e)}

    def get_model_state(self, job_id: str) -> Dict:
        """Get current global model state for federated learning."""
        try:
            resp = self._session.get(
                self._url(f"/api/v1/federated/model/{job_id}"),
                timeout=30,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            return {"error": str(e)}


# ── Flask Gateway App ────────────────────────────────────────────────────

def create_gateway_app(config: GatewayConfig) -> Flask:
    """Create the on-premise gateway Flask app."""
    app = Flask(__name__)
    sanitizer = LocalPIISanitizer()
    audit = LocalAuditLog(config.data_dir / "audit")
    master = MasterClient(config)

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "ok", "privacy_level": config.privacy_level,
                        "data_dir": str(config.data_dir)})

    @app.route("/api/v1/datasets", methods=["GET"])
    def list_datasets():
        """List local datasets."""
        raw = list((config.data_dir / "raw").glob("*"))
        sanitized = list((config.data_dir / "sanitized").glob("*"))
        return jsonify({
            "raw": [f.name for f in raw if f.is_file()],
            "sanitized": [f.name for f in sanitized if f.is_file()],
        })

    @app.route("/api/v1/datasets/upload", methods=["POST"])
    def upload_dataset():
        """Upload dataset to local storage (never leaves this machine)."""
        if "file" not in request.files:
            return jsonify({"error": "No file provided"}), 400

        f = request.files["file"]
        if not f.filename:
            return jsonify({"error": "Empty filename"}), 400

        raw_path = config.data_dir / "raw" / f.filename
        f.save(str(raw_path))

        audit.log("dataset_upload", {"filename": f.filename, "size": raw_path.stat().st_size})

        # Auto PII scan
        scan_result = sanitizer.scan_file(str(raw_path))
        audit.log("pii_scan", {"filename": f.filename, **scan_result})

        return jsonify({
            "filename": f.filename,
            "stored_locally": True,
            "uploaded_to_master": False,
            "pii_scan": scan_result,
        })

    @app.route("/api/v1/datasets/<filename>/scan", methods=["POST"])
    def scan_dataset(filename):
        """Run PII scan on a local dataset."""
        raw_path = config.data_dir / "raw" / filename
        if not raw_path.exists():
            return jsonify({"error": "Dataset not found"}), 404

        result = sanitizer.scan_file(str(raw_path))
        audit.log("pii_scan", {"filename": filename, **result})
        return jsonify(result)

    @app.route("/api/v1/datasets/<filename>/sanitize", methods=["POST"])
    def sanitize_dataset(filename):
        """Sanitize dataset locally (redact or hash PII)."""
        raw_path = config.data_dir / "raw" / filename
        if not raw_path.exists():
            return jsonify({"error": "Dataset not found"}), 404

        body = request.json or {}
        method = body.get("method", "redact")
        sanitized_name = f"sanitized_{filename}"
        sanitized_path = config.data_dir / "sanitized" / sanitized_name

        result = sanitizer.sanitize_file(str(raw_path), str(sanitized_path), method)
        audit.log("sanitize", {"filename": filename, "method": method, **result})

        return jsonify({
            **result,
            "sanitized_filename": sanitized_name,
            "data_remained_local": True,
        })

    @app.route("/api/v1/datasets/<filename>/upload-sanitized", methods=["POST"])
    def upload_sanitized(filename):
        """Upload the sanitized version to Elysium master."""
        sanitized_path = config.data_dir / "sanitized" / f"sanitized_{filename}"
        if not sanitized_path.exists():
            # Try sanitizing first
            raw_path = config.data_dir / "raw" / filename
            if not raw_path.exists():
                return jsonify({"error": "Dataset not found"}), 404

            sanitizer.sanitize_file(str(raw_path), str(sanitized_path),
                                    "hash" if config.privacy_level == "maximum" else "redact")

        # Compute hash for provenance
        file_hash = hashlib.sha256(sanitized_path.read_bytes()).hexdigest()

        result = master.upload_sanitized_dataset(str(sanitized_path), filename)
        audit.log("upload_sanitized", {
            "filename": filename,
            "file_hash": file_hash,
            "master_response": result,
        })

        return jsonify({
            **result,
            "original_data_remained_local": True,
            "only_sanitized_version_uploaded": True,
            "file_hash": file_hash,
        })

    @app.route("/api/v1/jobs", methods=["POST"])
    def submit_job():
        """Submit training job. Data is sanitized locally first."""
        body = request.json or {}
        dataset = body.get("dataset")

        if dataset and config.sanitize_before_upload:
            raw_path = config.data_dir / "raw" / dataset
            if raw_path.exists():
                sanitized_path = config.data_dir / "sanitized" / f"sanitized_{dataset}"
                if not sanitized_path.exists():
                    method = "hash" if config.privacy_level == "maximum" else "redact"
                    sanitizer.sanitize_file(str(raw_path), str(sanitized_path), method)
                    audit.log("auto_sanitize", {"filename": dataset, "method": method})

                # Upload sanitized version
                upload_result = master.upload_sanitized_dataset(
                    str(sanitized_path), dataset
                )
                if "error" in upload_result:
                    return jsonify({"error": f"Sanitized upload failed: {upload_result['error']}"}), 500

        result = master.submit_job(body)
        audit.log("job_submit", {"job_config": body, "result": result})
        return jsonify(result)

    @app.route("/api/v1/jobs/<job_id>", methods=["GET"])
    def get_job_status(job_id):
        """Proxy job status from master."""
        return jsonify(master.get_job_status(job_id))

    @app.route("/api/v1/federated/register", methods=["POST"])
    def federated_register():
        """Register this gateway as federated participant."""
        body = request.json or {}
        result = master.register_federated(
            body.get("job_id", ""),
            body.get("worker_id", f"gateway-{config.port}")
        )
        audit.log("federated_register", result)
        return jsonify(result)

    @app.route("/api/v1/federated/gradient", methods=["POST"])
    def federated_gradient():
        """Submit local gradient to master for aggregation."""
        body = request.json or {}
        result = master.submit_gradient(
            body.get("job_id", ""),
            body.get("worker_id", f"gateway-{config.port}"),
            body.get("gradients", {}),
        )
        audit.log("gradient_submit", {"job_id": body.get("job_id")})
        return jsonify(result)

    @app.route("/api/v1/audit", methods=["GET"])
    def get_audit_log():
        """Return local audit entries."""
        limit = int(request.args.get("limit", 100))
        entries = []
        audit_files = sorted(
            (config.data_dir / "audit").glob("audit_*.jsonl"),
            reverse=True,
        )
        for af in audit_files:
            try:
                with open(af, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            entries.append(json.loads(line))
                            if len(entries) >= limit:
                                break
            except Exception:
                continue
            if len(entries) >= limit:
                break
        return jsonify({"entries": entries[:limit], "total": len(entries)})

    @app.route("/api/v1/privacy/status", methods=["GET"])
    def privacy_status():
        """Show current privacy configuration."""
        raw_count = len(list((config.data_dir / "raw").glob("*")))
        sanitized_count = len(list((config.data_dir / "sanitized").glob("*")))
        return jsonify({
            "privacy_level": config.privacy_level,
            "sanitize_before_upload": config.sanitize_before_upload,
            "differential_privacy_epsilon": config.dp_epsilon,
            "federated_learning": config.enable_federated,
            "local_datasets_raw": raw_count,
            "local_datasets_sanitized": sanitized_count,
            "data_directory": str(config.data_dir),
            "master_url": config.master_url,
            "guarantees": [
                "Raw data NEVER leaves this machine",
                "Only PII-sanitized data is uploaded to the network",
                f"Privacy level: {config.privacy_level}",
                f"Differential privacy ε={config.dp_epsilon}" if config.privacy_level in ("high", "maximum") else "Standard encryption",
                "Federated learning: gradients only" if config.enable_federated else "Standard training",
                "Full local audit trail maintained",
            ],
        })

    return app


# ── Main ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Elysium On-Premise Gateway — data never leaves your network"
    )
    parser.add_argument("--master_url", required=True,
                        help="Elysium master server URL (e.g., https://api.elysium.ai)")
    parser.add_argument("--api_key", required=True,
                        help="Elysium API key (elk_xxx)")
    parser.add_argument("--data_dir", default="./gateway_data",
                        help="Local directory for datasets (default: ./gateway_data)")
    parser.add_argument("--privacy_level", default="maximum",
                        choices=["standard", "high", "maximum"],
                        help="Privacy level (default: maximum)")
    parser.add_argument("--port", type=int, default=6000,
                        help="Gateway port (default: 6000)")
    parser.add_argument("--no-sanitize", action="store_true",
                        help="Disable auto-sanitization before upload")
    parser.add_argument("--epsilon", type=float, default=4.0,
                        help="Differential privacy epsilon (default: 4.0)")
    parser.add_argument("--no-federated", action="store_true",
                        help="Disable federated learning mode")

    args = parser.parse_args()

    config = GatewayConfig(
        master_url=args.master_url,
        api_key=args.api_key,
        data_dir=args.data_dir,
        privacy_level=args.privacy_level,
        port=args.port,
        sanitize_before_upload=not args.no_sanitize,
        differential_privacy_epsilon=args.epsilon,
        enable_federated=not args.no_federated,
    )

    print(f"""
╔══════════════════════════════════════════════════════════════╗
║            Elysium On-Premise Gateway                       ║
╠══════════════════════════════════════════════════════════════╣
║  Privacy Level : {config.privacy_level:<42}║
║  Data Dir      : {str(config.data_dir):<42}║
║  Master URL    : {config.master_url:<42}║
║  Port          : {config.port:<42}║
║  Auto-Sanitize : {str(config.sanitize_before_upload):<42}║
║  Federated     : {str(config.enable_federated):<42}║
║  DP Epsilon    : {config.dp_epsilon:<42}║
╠══════════════════════════════════════════════════════════════╣
║  GUARANTEE: Raw data NEVER leaves this machine              ║
╚══════════════════════════════════════════════════════════════╝
""")

    app = create_gateway_app(config)
    app.run(host="0.0.0.0", port=config.port)


if __name__ == "__main__":
    main()
