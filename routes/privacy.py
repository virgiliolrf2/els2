"""
Elysium Privacy Routes — PII scanning, data provenance, retention, compliance.

Provides:
  POST /api/v1/datasets/<filename>/pii-scan    — Trigger PII scan
  GET  /api/v1/datasets/<filename>/pii-report   — Get PII scan results
  POST /api/v1/datasets/<filename>/redact       — Redact PII from dataset
  POST /api/v1/datasets/<filename>/synthesize   — Generate synthetic version
  GET  /api/v1/datasets/<filename>/provenance   — Data provenance chain
  POST /api/v1/datasets/<filename>/retention    — Set retention policy
  GET  /api/v1/privacy/summary                  — Privacy compliance summary
  GET  /api/v1/compliance/gdpr-report           — GDPR Article 30 report
  GET  /api/v1/compliance/dsar                  — Data Subject Access Request
  GET  /api/v1/compliance/dpia/<job_id>         — Data Protection Impact Assessment
  POST /api/v1/federated/register               — Register federated learning participant
  POST /api/v1/federated/gradient               — Submit encrypted gradient
  GET  /api/v1/federated/model/<job_id>         — Download current model state
  POST /api/v1/jobs/<job_id>/deletion-proof     — Submit worker deletion proof
"""

import json
import time
import hashlib
from pathlib import Path
from flask import request, jsonify


def init_privacy_routes(app, db, datasets_dir, log_fn=None,
                        provenance_tracker=None, retention_manager=None,
                        federated_coordinator=None, compliance_reporter=None):
    """Register privacy and compliance routes."""

    log = log_fn or (lambda msg, **kw: print(f"[PRIVACY-API] {msg}", flush=True))

    from services.auth_helpers import resolve_user

    def _user_dir(wallet_id):
        d = Path(datasets_dir) / wallet_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ── PII Scanning ──────────────────────────────────────────────────

    @app.route('/api/v1/datasets/<filename>/pii-scan', methods=['POST'])
    def api_pii_scan(filename):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        wallet_id = user.get('wallet_id')
        file_path = _user_dir(wallet_id) / filename

        if not file_path.exists():
            return jsonify({"error": "Dataset not found"}), 404

        try:
            from services.pii_detector import PIIDetector
            detector = PIIDetector()
            report = detector.scan_dataset(str(file_path))

            # Store result in DB
            db.save_pii_scan_result(
                dataset_id=filename,
                wallet_id=wallet_id,
                total_rows=report.total_rows,
                rows_with_pii=report.rows_with_pii,
                risk_level=report.risk_level,
                pii_by_type=report.pii_by_type,
                scan_duration=report.scan_duration_seconds,
            )

            # Record provenance
            if provenance_tracker:
                provenance_tracker.record_pii_scan(
                    dataset_id=filename, wallet_id=wallet_id,
                    scan_result=report.to_dict()
                )

            log(f"PII scan completed for {filename}: risk={report.risk_level}")
            return jsonify(report.to_dict())
        except ImportError:
            return jsonify({"error": "PII detector not available"}), 503
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route('/api/v1/datasets/<filename>/pii-report', methods=['GET'])
    def api_pii_report(filename):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        result = db.get_pii_scan_result(filename)
        if not result:
            return jsonify({"error": "No PII scan found. Run POST /pii-scan first."}), 404

        data = dict(result)
        if isinstance(data.get('pii_by_type'), str):
            try:
                data['pii_by_type'] = json.loads(data['pii_by_type'])
            except (json.JSONDecodeError, TypeError):
                pass
        return jsonify(data)

    @app.route('/api/v1/datasets/<filename>/redact', methods=['POST'])
    def api_redact_dataset(filename):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        wallet_id = user.get('wallet_id')
        file_path = _user_dir(wallet_id) / filename

        if not file_path.exists():
            return jsonify({"error": "Dataset not found"}), 404

        body = request.get_json(silent=True) or {}
        method = body.get('method', 'redact')  # 'redact' or 'hash'
        salt = body.get('salt', wallet_id)
        pii_types = body.get('types')  # optional filter

        try:
            from services.pii_detector import PIIDetector
            detector = PIIDetector()

            output_name = f"{file_path.stem}_redacted{file_path.suffix}"
            output_path = _user_dir(wallet_id) / output_name

            if method == 'hash':
                detector.hash_dataset(str(file_path), str(output_path), salt=salt,
                                      types=pii_types)
            else:
                detector.redact_dataset(str(file_path), str(output_path), types=pii_types)

            # Record provenance
            if provenance_tracker:
                provenance_tracker.record_redaction(
                    dataset_id=filename, wallet_id=wallet_id,
                    redaction_stats={'method': method, 'output': output_name}
                )

            log(f"Dataset {filename} redacted -> {output_name}")
            return jsonify({
                "original": filename,
                "redacted": output_name,
                "method": method,
            })
        except ImportError:
            return jsonify({"error": "PII detector not available"}), 503
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Synthetic Data ────────────────────────────────────────────────

    @app.route('/api/v1/datasets/<filename>/synthesize', methods=['POST'])
    def api_synthesize_dataset(filename):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        wallet_id = user.get('wallet_id')
        file_path = _user_dir(wallet_id) / filename

        if not file_path.exists():
            return jsonify({"error": "Dataset not found"}), 404

        body = request.get_json(silent=True) or {}
        method = body.get('method', 'statistical')
        num_rows = body.get('num_rows')
        epsilon = body.get('epsilon', 1.0)

        try:
            from services.synthetic_data import SyntheticDataGenerator
            gen = SyntheticDataGenerator()

            output_name = f"{file_path.stem}_synthetic{file_path.suffix}"
            output_path = _user_dir(wallet_id) / output_name

            report = gen.synthesize_file(
                str(file_path), str(output_path),
                method=method, num_rows=num_rows, epsilon=epsilon,
            )

            if provenance_tracker:
                provenance_tracker.record_event(
                    event_type='synthesize',
                    dataset_id=filename, wallet_id=wallet_id,
                    details={'method': method, 'output': output_name,
                             'output_rows': report.output_rows}
                )

            log(f"Synthetic dataset generated: {output_name} ({report.output_rows} rows)")
            return jsonify(report.to_dict())
        except ImportError:
            return jsonify({"error": "Synthetic data generator not available"}), 503
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    # ── Data Provenance ───────────────────────────────────────────────

    @app.route('/api/v1/datasets/<filename>/provenance', methods=['GET'])
    def api_dataset_provenance(filename):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not provenance_tracker:
            return jsonify({"error": "Provenance tracking not enabled"}), 503

        events = provenance_tracker.get_provenance(filename)
        return jsonify({"dataset_id": filename, "events": events})

    # ── Retention Policy ──────────────────────────────────────────────

    @app.route('/api/v1/datasets/<filename>/retention', methods=['POST', 'GET'])
    def api_dataset_retention(filename):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not retention_manager:
            return jsonify({"error": "Retention manager not enabled"}), 503

        wallet_id = user.get('wallet_id')

        if request.method == 'GET':
            status = retention_manager.get_retention_status(filename)
            return jsonify(status)

        body = request.get_json(silent=True) or {}
        retention_manager.set_policy(
            dataset_id=filename,
            wallet_id=wallet_id,
            retention_days=body.get('retention_days', 0),
            require_proof=body.get('require_deletion_proof', True),
            auto_expire=body.get('auto_expire', True),
        )

        if provenance_tracker:
            provenance_tracker.record_retention_policy(
                dataset_id=filename, wallet_id=wallet_id,
                policy=body,
            )

        return jsonify({"status": "ok", "dataset_id": filename, "policy": body})

    # ── Deletion Proof ────────────────────────────────────────────────

    @app.route('/api/v1/jobs/<job_id>/deletion-proof', methods=['POST'])
    def api_deletion_proof(job_id):
        """Worker submits proof that training data was securely deleted."""
        worker_id = request.headers.get('X-Worker-ID')
        if not worker_id:
            return jsonify({"error": "Worker authentication required"}), 401

        body = request.get_json(silent=True) or {}
        workspace_hash = body.get('workspace_hash')
        timestamp = body.get('timestamp', time.time())
        signature = body.get('signature', '')
        dataset_id = body.get('dataset_id', '')

        if not workspace_hash:
            return jsonify({"error": "'workspace_hash' is required"}), 400

        if retention_manager:
            retention_manager.submit_deletion_proof(
                worker_id=worker_id, job_id=job_id,
                dataset_id=dataset_id, workspace_hash=workspace_hash,
                timestamp=timestamp, signature=signature,
            )

        if provenance_tracker:
            provenance_tracker.record_deletion(
                dataset_id=dataset_id, wallet_id='',
                job_id=job_id, worker_id=worker_id,
                deletion_proof=workspace_hash,
            )

        log(f"Deletion proof received from worker {worker_id[:8]} for job {job_id[:8]}")
        return jsonify({"status": "accepted"})

    # ── Privacy Summary ───────────────────────────────────────────────

    @app.route('/api/v1/privacy/summary', methods=['GET'])
    def api_privacy_summary():
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        wallet_id = user.get('wallet_id')

        if compliance_reporter:
            summary = compliance_reporter.get_compliance_summary(wallet_id)
            return jsonify(summary)

        # Fallback: basic summary from DB
        return jsonify({
            "datasets_with_pii_scan": 0,
            "active_retention_policies": 0,
            "deletion_proofs_verified": 0,
            "compliance_score": 0,
        })

    # ── Compliance Reports ────────────────────────────────────────────

    @app.route('/api/v1/compliance/gdpr-report', methods=['GET'])
    def api_gdpr_report():
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not compliance_reporter:
            return jsonify({"error": "Compliance reporter not enabled"}), 503

        report = compliance_reporter.generate_gdpr_record(user.get('wallet_id'))
        return jsonify(report)

    @app.route('/api/v1/compliance/dsar', methods=['GET'])
    def api_dsar():
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not compliance_reporter:
            return jsonify({"error": "Compliance reporter not enabled"}), 503

        report = compliance_reporter.generate_dsar(user.get('wallet_id'))
        return jsonify(report)

    @app.route('/api/v1/compliance/dpia/<job_id>', methods=['GET'])
    def api_dpia(job_id):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not compliance_reporter:
            return jsonify({"error": "Compliance reporter not enabled"}), 503

        report = compliance_reporter.generate_dpia(job_id)
        return jsonify(report)

    # ── Federated Learning ────────────────────────────────────────────

    @app.route('/api/v1/federated/register', methods=['POST'])
    def api_federated_register():
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not federated_coordinator:
            return jsonify({"error": "Federated learning not enabled"}), 503

        body = request.get_json(silent=True) or {}
        job_id = body.get('job_id')
        if not job_id:
            return jsonify({"error": "'job_id' is required"}), 400

        client_id = user.get('wallet_id')
        federated_coordinator.register_participant(job_id, client_id)

        config = federated_coordinator.get_client_config(job_id, client_id)
        log(f"Federated participant {client_id[:8]} registered for job {job_id[:8]}")
        return jsonify(config)

    @app.route('/api/v1/federated/gradient', methods=['POST'])
    def api_federated_gradient():
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not federated_coordinator:
            return jsonify({"error": "Federated learning not enabled"}), 503

        body = request.get_json(silent=True) or {}
        job_id = body.get('job_id')
        round_id = body.get('round_id')
        gradient_b64 = body.get('gradient')

        if not all([job_id, gradient_b64]):
            return jsonify({"error": "'job_id' and 'gradient' are required"}), 400

        import base64
        gradient_bytes = base64.b64decode(gradient_b64)
        client_id = user.get('wallet_id')

        result = federated_coordinator.submit_gradient(
            job_id, client_id, gradient_bytes, round_id
        )

        return jsonify(result)

    @app.route('/api/v1/federated/model/<job_id>', methods=['GET'])
    def api_federated_model(job_id):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not federated_coordinator:
            return jsonify({"error": "Federated learning not enabled"}), 503

        model_bytes = federated_coordinator.get_current_model(job_id)
        if model_bytes is None:
            return jsonify({"error": "No model available yet"}), 404

        import base64
        return jsonify({
            "job_id": job_id,
            "model_state": base64.b64encode(model_bytes).decode(),
            "round": federated_coordinator._jobs.get(job_id, {}).current_round
                     if hasattr(federated_coordinator._jobs.get(job_id, {}), 'current_round') else 0,
        })

    @app.route('/api/v1/federated/status/<job_id>', methods=['GET'])
    def api_federated_status(job_id):
        user = resolve_user(db)
        if not user:
            return jsonify({"error": "Authentication required"}), 401

        if not federated_coordinator:
            return jsonify({"error": "Federated learning not enabled"}), 503

        state = federated_coordinator.get_job_state(job_id)
        if not state:
            return jsonify({"error": "Federated job not found"}), 404

        return jsonify(state)

    log("Privacy, compliance, and federated learning routes registered")
