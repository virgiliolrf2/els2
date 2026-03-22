"""
Elysium Compliance Reporting Engine — GDPR, LGPD, HIPAA, SOC 2.
Article 30 records, DSAR, DPIA, SOC 2 evidence, multi-format export.
"""

import json, logging, threading, time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
_LOCK = threading.Lock()

def _ts_iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    except (OSError, ValueError):
        return None

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

class ComplianceReporter:
    """Generates compliance reports for GDPR, LGPD, DPIA, and SOC 2."""

    CONTROLLER = {"name": "Elysium AI Platform", "contact": "privacy@elysium.ai",
                   "dpo_contact": "dpo@elysium.ai"}

    def __init__(self, db, provenance_tracker=None, log_fn=None):
        self.db = db
        self.provenance_tracker = provenance_tracker
        self._log_fn = log_fn or self._default_log

    @staticmethod
    def _default_log(msg):
        logger.info(msg)
        print(f"[COMPLIANCE] {msg}", flush=True)

    def _log(self, msg):
        self._log_fn(msg)

    # -- DB helpers ---------------------------------------------------------

    def _rows_to_dicts(self, rows, cols):
        return [r if isinstance(r, dict) else dict(zip(cols, r)) for r in (rows or [])]

    _USER_COLS = ["email", "wallet_id", "balance", "created_at", "email_verified"]

    def _fetch_user(self, wallet_id: str) -> Optional[Dict]:
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT email,wallet_id,balance,created_at,email_verified "
                    "FROM users WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                if not row: return None
                return row if isinstance(row, dict) else dict(zip(self._USER_COLS, row))
        except Exception as e:
            self._log(f"Fetch user failed: {e}"); return None

    def _fetch_jobs(self, wallet_id: str) -> List[Dict]:
        cols = ["job_id", "wallet_id", "model", "dataset", "preset", "epochs",
                "batch_size", "learning_rate", "status", "progress", "current_loss",
                "gpu_hours_used", "output_path", "created_at", "started_at",
                "completed_at", "error_message", "training_params"]
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT " + ",".join(cols) + " FROM client_jobs "
                    "WHERE wallet_id=%s ORDER BY created_at DESC"), (wallet_id,))
                return self._rows_to_dicts(cur.fetchall(), cols)
        except Exception as e:
            self._log(f"Fetch jobs failed: {e}")
            return []

    def _fetch_audit(self, wallet_id, start_ts=None, end_ts=None) -> List[Dict]:
        cols = ["timestamp", "category", "action", "actor", "target",
                "details", "ip_address", "success"]
        clauses, params = ["(actor=%s OR target=%s)"], [wallet_id, wallet_id]
        if start_ts is not None:
            clauses.append("timestamp >= %s"); params.append(start_ts)
        if end_ts is not None:
            clauses.append("timestamp <= %s"); params.append(end_ts)
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    f"SELECT {','.join(cols)} FROM audit_log "
                    f"WHERE {' AND '.join(clauses)} ORDER BY timestamp DESC LIMIT 5000"),
                    tuple(params))
                return self._rows_to_dicts(cur.fetchall(), cols)
        except Exception as e:
            self._log(f"Audit query failed: {e}")
            return []

    def _workers_for_jobs(self, job_ids: List[str]) -> List[str]:
        if not job_ids: return []
        try:
            ph = ",".join(["%s"] * len(job_ids))
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    f"SELECT DISTINCT actor FROM audit_log "
                    f"WHERE category='worker' AND target IN ({ph})"), tuple(job_ids))
                return [r[0] if not isinstance(r, dict) else r.get("actor", "")
                        for r in (cur.fetchall() or [])]
        except Exception: return []

    def _tp(self, raw) -> Dict:
        if raw is None: return {}
        if isinstance(raw, dict): return raw
        try: return json.loads(raw)
        except (json.JSONDecodeError, TypeError): return {}

    # -- GDPR Article 30 — Record of Processing Activities ----------------

    def generate_gdpr_record(self, wallet_id: str) -> Dict[str, Any]:
        self._log(f"Generating GDPR record for {wallet_id}")
        with _LOCK:
            user = self._fetch_user(wallet_id)
            jobs = self._fetch_jobs(wallet_id)
        workers = self._workers_for_jobs([j["job_id"] for j in jobs])
        plvl: Dict[str, int] = {}
        for j in jobs:
            lv = self._tp(j.get("training_params")).get("privacy_level", "standard")
            plvl[lv] = plvl.get(lv, 0) + 1
        return {
            "report_type": "gdpr_article_30", "generated_at": _now_iso(),
            "controller": self.CONTROLLER,
            "data_subject": {"wallet_id": wallet_id,
                             "email": user["email"] if user else None,
                             "account_created": _ts_iso(user["created_at"]) if user else None},
            "purposes_of_processing": [
                "Distributed AI model training on user-provided datasets",
                "Job scheduling and worker orchestration",
                "Billing and payment processing",
                "Platform analytics and service improvement"],
            "categories_of_data_subjects": [
                "Platform users (model trainers)", "GPU node operators (workers)"],
            "categories_of_personal_data": [
                "Account identifiers (email, wallet ID)",
                "Uploaded training datasets (may contain PII)",
                "Training job metadata and logs",
                "Payment and billing records", "API access keys and usage logs"],
            "recipients": {"internal": ["Elysium platform services"],
                           "workers": workers[:50],
                           "third_parties": ["Payment processors (Stripe)"]},
            "international_transfers": {
                "description": "Training tasks may be distributed to GPU workers in multiple jurisdictions",
                "safeguards": ["E2E encryption (X25519 + ChaCha20)",
                               "Dataset pre-tokenization (workers receive numeric IDs only)",
                               "Differential privacy for high/maximum privacy levels"]},
            "retention_periods": {
                "account_data": "Until deletion or 3 years inactivity",
                "training_datasets": "Deleted after job completion unless user opts to retain",
                "job_logs": "90 days", "payment_records": "7 years (legal)",
                "audit_logs": "1 year"},
            "security_measures": [
                "mTLS between master and workers", "Ed25519/X25519 key exchange",
                "ChaCha20-Poly1305 encryption", "Argon2id password hashing",
                "JWT session management", "Byzantine-robust gradient aggregation"],
            "privacy_levels_used": plvl, "total_jobs": len(jobs)}

    # -- DSAR — Data Subject Access Request --------------------------------

    def generate_dsar(self, wallet_id: str) -> Dict[str, Any]:
        self._log(f"Generating DSAR for {wallet_id}")
        user = self._fetch_user(wallet_id)
        jobs = self._fetch_jobs(wallet_id)
        jids = [j["job_id"] for j in jobs]
        workers = self._workers_for_jobs(jids)
        audit = self._fetch_audit(wallet_id)
        prov: List[Dict] = []
        if self.provenance_tracker:
            for jid in jids:
                try:
                    rec = self.provenance_tracker.get_record(jid)
                    if rec: prov.append(rec)
                except Exception:
                    pass
        summaries = [{"job_id": j["job_id"], "model": j.get("model"),
                      "dataset": j.get("dataset"), "status": j.get("status"),
                      "created_at": _ts_iso(j.get("created_at")),
                      "completed_at": _ts_iso(j.get("completed_at")),
                      "gpu_hours": j.get("gpu_hours_used", 0)} for j in jobs]
        return {
            "report_type": "dsar_response", "generated_at": _now_iso(),
            "data_subject": {
                "wallet_id": wallet_id,
                "email": user["email"] if user else None,
                "account_created": _ts_iso(user["created_at"]) if user else None,
                "email_verified": bool(user.get("email_verified")) if user else None,
                "balance": user.get("balance") if user else None},
            "personal_data_held": {"profile": user or {}, "jobs": summaries,
                                   "audit_log_entries": len(audit)},
            "processing_history": prov,
            "third_party_transfers": {
                "description": "Worker nodes that processed your data",
                "worker_ids": workers,
                "safeguards": "E2E encryption; workers receive tokenised data only at high/maximum privacy"},
            "right_to_erasure": {
                "erasable": ["Account profile (email, wallet ID)", "Uploaded training datasets",
                             "Training job logs", "API keys", "Notification preferences"],
                "non_erasable": ["Payment/transaction records (7-year legal retention)",
                                 "Anonymised audit entries required for security"],
                "instructions": "Settings > Privacy > Delete My Data"},
            "right_to_portability": {"formats": ["JSON", "CSV"],
                                     "endpoint": "/api/v1/privacy/export"}}

    # -- LGPD — Brazilian General Data Protection Law ----------------------

    def generate_lgpd_report(self, wallet_id: str) -> Dict[str, Any]:
        self._log(f"Generating LGPD report for {wallet_id}")
        user = self._fetch_user(wallet_id)
        jobs = self._fetch_jobs(wallet_id)
        return {
            "report_type": "lgpd_compliance", "generated_at": _now_iso(),
            "controlador": {"nome": self.CONTROLLER["name"],
                            "contato": self.CONTROLLER["contact"],
                            "encarregado": self.CONTROLLER["dpo_contact"]},
            "titular_dos_dados": {"wallet_id": wallet_id,
                                  "email": user["email"] if user else None},
            "base_legal": [
                {"finalidade": "Treinamento distribuido de modelos de IA",
                 "base": "Execucao de contrato (Art. 7, V)"},
                {"finalidade": "Cobranca e processamento de pagamentos",
                 "base": "Obrigacao legal (Art. 7, II)"},
                {"finalidade": "Melhoria da plataforma e analytics",
                 "base": "Interesse legitimo (Art. 7, IX)"}],
            "operador": {
                "descricao": "Workers da rede distribuida (nos GPU)",
                "medidas_de_seguranca": [
                    "Criptografia ponta-a-ponta (X25519 + ChaCha20)",
                    "Pre-tokenizacao de dados no master",
                    "Privacidade diferencial para niveis alto/maximo",
                    "Agregacao bizantina robusta de gradientes"]},
            "transferencia_internacional": {
                "ocorre": True,
                "descricao": "Tarefas de treinamento podem ser distribuidas a workers em multiplas jurisdicoes",
                "salvaguardas": ["Criptografia E2E entre master e workers",
                                 "Workers recebem apenas IDs numericos tokenizados",
                                 "Certificacao mTLS obrigatoria para todos os nos"]},
            "anpd_compliance": {
                "registro_de_tratamento": True,
                "relatorio_de_impacto": "Disponivel via generate_dpia()",
                "canal_do_titular": "privacy@elysium.ai",
                "tempo_de_resposta": "15 dias uteis"},
            "direitos_do_titular": {
                "acesso": "GET /api/v1/privacy/dsar",
                "correcao": "PUT /api/v1/privacy/profile",
                "exclusao": "DELETE /api/v1/privacy/data",
                "portabilidade": "GET /api/v1/privacy/export",
                "revogacao_consentimento": "POST /api/v1/privacy/revoke-consent"},
            "total_jobs": len(jobs)}

    # -- DPIA — Data Protection Impact Assessment --------------------------

    def generate_dpia(self, job_id: str) -> Dict[str, Any]:
        self._log(f"Generating DPIA for job {job_id}")
        job = None
        try:
            cols = ["job_id", "wallet_id", "model", "dataset", "preset", "epochs",
                    "batch_size", "learning_rate", "status", "training_params",
                    "created_at", "completed_at"]
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT " + ",".join(cols) + " FROM client_jobs WHERE job_id=%s"),
                    (job_id,))
                row = cur.fetchone()
                if row:
                    job = row if isinstance(row, dict) else dict(zip(cols, row))
        except Exception as e:
            self._log(f"Fetch job failed: {e}")
        if job is None:
            return {"report_type": "dpia", "error": f"Job {job_id} not found"}
        tp = self._tp(job.get("training_params"))
        plvl = tp.get("privacy_level", "standard")
        dp_on = plvl in ("high", "maximum")
        risks, safeguards = [], ["mTLS worker authentication",
                                  "Encrypted transport (ChaCha20-Poly1305)"]
        if plvl == "standard":
            risks.append("Standard privacy - no differential privacy applied")
        if dp_on:
            safeguards.append(f"Differential privacy (epsilon={tp.get('dp_epsilon', 8.0)})")
        if plvl == "maximum":
            safeguards += ["Secure gradient aggregation (trimmed mean)",
                           "Pre-tokenization on master (workers see numeric IDs only)"]
        if plvl == "maximum": rating = "low"
        elif plvl == "high": rating = "medium"
        else: rating = "high" if "pii" in str(job.get("dataset", "")).lower() else "medium"
        return {
            "report_type": "dpia", "generated_at": _now_iso(), "job_id": job_id,
            "processing_description": {
                "model": job.get("model"), "dataset": job.get("dataset"),
                "training_method": job.get("preset", "sft"),
                "epochs": job.get("epochs"), "batch_size": job.get("batch_size"),
                "created_at": _ts_iso(job.get("created_at"))},
            "necessity_and_proportionality": {
                "purpose": "Fine-tune language model on user-supplied dataset",
                "data_minimisation": "Only selected dataset distributed to workers",
                "storage_limitation": "Intermediate data deleted after job completion"},
            "risks_to_data_subjects": {
                "risk_factors": risks or ["No elevated risk factors identified"],
                "privacy_level": plvl, "dp_enabled": dp_on,
                "dp_epsilon": tp.get("dp_epsilon") if dp_on else None},
            "safeguards": safeguards, "risk_rating": rating,
            "recommendation": ("No additional measures required" if rating == "low"
                               else "Consider enabling higher privacy level for sensitive data")}

    # -- SOC 2 Evidence Collection ------------------------------------------

    def generate_soc2_evidence(self, wallet_id: str, start_date: float,
                               end_date: float) -> Dict[str, Any]:
        self._log(f"Generating SOC 2 evidence for {wallet_id}")
        audit = self._fetch_audit(wallet_id, start_ts=start_date, end_ts=end_date)
        jobs = self._fetch_jobs(wallet_id)
        pjobs = [j for j in jobs
                 if j.get("created_at") and start_date <= j["created_at"] <= end_date]
        auth_ev = [e for e in audit if e.get("category") == "auth"]
        enc = [{"job_id": j["job_id"], "transport_encryption": "mTLS + ChaCha20",
                "privacy_level": self._tp(j.get("training_params")).get("privacy_level", "standard"),
                "dp_enabled": self._tp(j.get("training_params")).get("privacy_level", "standard")
                in ("high", "maximum")} for j in pjobs]
        transitions = [{"job_id": j["job_id"], "status": j.get("status"),
                        "created_at": _ts_iso(j.get("created_at")),
                        "started_at": _ts_iso(j.get("started_at")),
                        "completed_at": _ts_iso(j.get("completed_at"))} for j in pjobs]
        del_proofs = [e for e in audit if "delet" in (e.get("action") or "").lower()
                      or "purg" in (e.get("action") or "").lower()]
        uptime = 99.9
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT COUNT(*) FROM audit_log WHERE category='system' "
                    "AND action='downtime' AND timestamp >= %s AND timestamp <= %s"),
                    (start_date, end_date))
                row = cur.fetchone()
                dt_n = (row[0] if not isinstance(row, dict) else row.get("count", 0)) if row else 0
                total_s = max(end_date - start_date, 1)
                uptime = round(max(0, (1 - dt_n * 300 / total_s)) * 100, 3)
        except Exception:
            pass
        return {
            "report_type": "soc2_evidence", "generated_at": _now_iso(),
            "period": {"start": _ts_iso(start_date), "end": _ts_iso(end_date)},
            "wallet_id": wallet_id,
            "access_control": {"auth_events_count": len(auth_ev),
                               "sample_events": auth_ev[:20]},
            "encryption_status": enc,
            "deletion_proofs": {"count": len(del_proofs), "records": del_proofs[:50]},
            "system_availability": {"uptime_pct": uptime,
                                    "measurement_method": "Audit-log downtime event analysis"},
            "change_management": {"job_transitions": transitions,
                                  "total_jobs_in_period": len(pjobs)},
            "total_audit_entries": len(audit)}

    # -- Export -------------------------------------------------------------

    def export_report(self, report_dict: Dict[str, Any], fmt: str = "json") -> str:
        if fmt == "json":
            return json.dumps(report_dict, indent=2, ensure_ascii=False, default=str)
        if fmt == "text":
            return self._render_text(report_dict)
        if fmt == "html":
            return self._render_html(report_dict)
        raise ValueError(f"Unsupported export format: {fmt}")

    def _render_text(self, d: Dict, indent: int = 0) -> str:
        lines, pfx = [], "  " * indent
        for k, v in d.items():
            lbl = k.replace("_", " ").title()
            if isinstance(v, dict):
                lines.append(f"{pfx}{lbl}:")
                lines.append(self._render_text(v, indent + 1))
            elif isinstance(v, list):
                lines.append(f"{pfx}{lbl}:")
                for it in v:
                    if isinstance(it, dict):
                        lines.append(self._render_text(it, indent + 1))
                    else:
                        lines.append(f"{pfx}  - {it}")
            else:
                lines.append(f"{pfx}{lbl}: {v}")
        return "\n".join(lines)

    def _render_html(self, report: Dict) -> str:
        title = report.get("report_type", "Compliance Report").replace("_", " ").title()
        gen = report.get("generated_at", "")
        rows = self._html_rows(report)
        return (
            "<!DOCTYPE html>\n<html lang='en'>\n<head><meta charset='utf-8'/>\n"
            f"<title>{title}</title>\n<style>"
            "body{{font-family:system-ui,sans-serif;margin:2rem;color:#222}}"
            "h1{{color:#0d9488}}table{{border-collapse:collapse;width:100%;margin-top:1rem}}"
            "th,td{{border:1px solid #ccc;padding:8px 12px;text-align:left}}"
            "th{{background:#f0fdfa}}.meta{{color:#666;font-size:.9rem}}"
            f"</style></head>\n<body>\n<h1>{title}</h1>\n"
            f"<p class='meta'>Generated: {gen}</p>\n"
            f"<table><tr><th>Field</th><th>Value</th></tr>\n{rows}</table>\n"
            "</body></html>")

    def _html_rows(self, d: Dict, pfx: str = "") -> str:
        out = []
        for k, v in d.items():
            lbl = f"{pfx}{k.replace('_', ' ').title()}"
            if isinstance(v, dict):
                out.append(self._html_rows(v, pfx=f"{lbl} &rsaquo; "))
            elif isinstance(v, list):
                items = "<br/>".join(
                    json.dumps(x, ensure_ascii=False, default=str) if isinstance(x, dict) else str(x)
                    for x in v)
                out.append(f"<tr><td>{lbl}</td><td>{items}</td></tr>")
            else:
                out.append(f"<tr><td>{lbl}</td><td>{v}</td></tr>")
        return "\n".join(out)

    # -- Compliance summary (dashboard widget) -----------------------------

    def get_compliance_summary(self, wallet_id: str) -> Dict[str, Any]:
        self._log(f"Computing compliance summary for {wallet_id}")
        jobs = self._fetch_jobs(wallet_id)
        audit = self._fetch_audit(wallet_id)
        with_pii, without_pii, plvl = 0, 0, {}
        for j in jobs:
            tp = self._tp(j.get("training_params"))
            lv = tp.get("privacy_level", "standard")
            plvl[lv] = plvl.get(lv, 0) + 1
            if tp.get("pii_scan_done"): with_pii += 1
            else: without_pii += 1
        retention = sum(1 for j in jobs
                        if self._tp(j.get("training_params")).get("retention_policy"))
        del_entries = [e for e in audit if "delet" in (e.get("action") or "").lower()]
        del_verified = sum(1 for e in del_entries if e.get("success") == 1)
        del_pending = sum(1 for e in del_entries if e.get("success") != 1)
        dsar_ts = [e.get("timestamp", 0) for e in audit
                   if "dsar" in (e.get("action") or "").lower()]
        last_dsar: Optional[float] = max(dsar_ts) if dsar_ts else None
        # Score 0-100
        n = len(jobs) or 1
        score = 0.0
        if jobs:
            score += 25 * (with_pii / n)                                        # PII scan
        score += 25 * ((plvl.get("high", 0) + plvl.get("maximum", 0)) / n)      # privacy lvl
        score += 20 * min(1.0, retention / n)                                    # retention
        if del_verified > 0: score += 15                                         # deletion
        if last_dsar is not None: score += 15                                    # DSAR
        score = round(min(100.0, score), 1)
        return {
            "wallet_id": wallet_id, "generated_at": _now_iso(),
            "datasets_with_pii_scan": with_pii,
            "datasets_without_pii_scan": without_pii,
            "active_retention_policies": retention,
            "deletion_proofs_verified": del_verified,
            "deletion_proofs_pending": del_pending,
            "privacy_levels_used": plvl,
            "last_dsar_request": last_dsar,
            "compliance_score": score}
