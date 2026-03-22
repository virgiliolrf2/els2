"""
Elysium Audit Log Service (C8)
Records all significant actions for compliance and debugging.
Stored in DB with structured JSON metadata.
"""

import time
import json
import logging
import threading

logger = logging.getLogger(__name__)

# In-memory buffer for batch inserts
_audit_buffer = []
_audit_lock = threading.Lock()
_BUFFER_SIZE = 50


class AuditLogger:
    """Structured audit logging with DB persistence."""

    # Event categories
    AUTH = "auth"
    JOB = "job"
    WORKER = "worker"
    PAYMENT = "payment"
    ADMIN = "admin"
    SYSTEM = "system"
    DATA = "data"
    PRIVACY = "privacy"
    COMPLIANCE = "compliance"

    def __init__(self, db):
        self.db = db
        self._ensure_table()
        # Start background flush thread
        self._running = True
        threading.Thread(target=self._flush_loop, daemon=True).start()

    def _ensure_table(self):
        """Create audit_log table if it doesn't exist."""
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query("""
                    CREATE TABLE IF NOT EXISTS audit_log (
                        id SERIAL PRIMARY KEY,
                        timestamp REAL,
                        category TEXT,
                        action TEXT,
                        actor TEXT,
                        target TEXT,
                        details TEXT,
                        ip_address TEXT,
                        success INTEGER DEFAULT 1
                    )
                """))
        except Exception as e:
            logger.error(f"Failed to create audit_log table: {e}")

    def log(self, category, action, actor="system", target=None, details=None,
            ip_address=None, success=True):
        """
        Record an audit event.

        Args:
            category: Event category (auth, job, worker, payment, admin, system)
            action: What happened (e.g., "login", "job_created", "withdrawal")
            actor: Who did it (email, worker_id, or "system")
            target: What was affected (job_id, wallet_id, etc.)
            details: Dict of additional context
            ip_address: Source IP
            success: Whether the action succeeded
        """
        entry = {
            'timestamp': time.time(),
            'category': category,
            'action': action,
            'actor': actor,
            'target': target,
            'details': json.dumps(details) if details else None,
            'ip_address': ip_address,
            'success': 1 if success else 0,
        }

        with _audit_lock:
            _audit_buffer.append(entry)
            if len(_audit_buffer) >= _BUFFER_SIZE:
                self._flush()

    def _flush(self):
        """Write buffered entries to DB."""
        global _audit_buffer
        if not _audit_buffer:
            return
        entries = _audit_buffer.copy()
        _audit_buffer = []

        try:
            with self.db.get_cursor(commit=True) as cur:
                for e in entries:
                    cur.execute(self.db._fix_query(
                        "INSERT INTO audit_log (timestamp, category, action, actor, target, details, ip_address, success) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                    ), (e['timestamp'], e['category'], e['action'], e['actor'],
                        e['target'], e['details'], e['ip_address'], e['success']))
        except Exception as ex:
            logger.error(f"Audit log flush failed: {ex}")

    def _flush_loop(self):
        """Periodically flush the buffer."""
        while self._running:
            time.sleep(10)
            with _audit_lock:
                self._flush()

    def query(self, category=None, actor=None, target=None, limit=100, offset=0):
        """Query audit log entries."""
        conditions = []
        params = []

        if category:
            conditions.append("category=%s")
            params.append(category)
        if actor:
            conditions.append("actor=%s")
            params.append(actor)
        if target:
            conditions.append("target=%s")
            params.append(target)

        where = " AND ".join(conditions) if conditions else "1=1"
        query = f"SELECT * FROM audit_log WHERE {where} ORDER BY timestamp DESC LIMIT %s OFFSET %s"
        params.extend([limit, offset])

        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(query), tuple(params))
                return cur.fetchall() or []
        except Exception as e:
            logger.error(f"Audit log query failed: {e}")
            return []

    def shutdown(self):
        """Flush remaining entries and stop."""
        self._running = False
        with _audit_lock:
            self._flush()
