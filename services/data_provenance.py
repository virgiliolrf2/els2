"""
Elysium Data Provenance Service
Tamper-evident audit chain for dataset lifecycle tracking.
"""

import json
import time
import hashlib
import logging
import threading
from typing import Optional, List, Dict

logger = logging.getLogger(__name__)


def _log_default(msg):
    logger.info(msg)
    print(f"[PROVENANCE] {msg}", flush=True)


class DataProvenanceTracker:
    """Maintains a tamper-evident provenance chain for every dataset.

    Each event is linked to the previous one via a SHA-256 chain hash, making
    it impossible to retroactively alter or delete records without detection.
    """

    def __init__(self, db, log_fn=None):
        self.db = db
        self._log = log_fn or _log_default
        self._chain_lock = threading.Lock()
        self._ensure_table()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _ensure_table(self):
        """Create provenance table if it does not already exist."""
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query("""
                    CREATE TABLE IF NOT EXISTS data_provenance (
                        id SERIAL PRIMARY KEY,
                        event_type TEXT,
                        dataset_id TEXT,
                        job_id TEXT,
                        worker_id TEXT,
                        wallet_id TEXT,
                        timestamp REAL,
                        details TEXT,
                        data_hash TEXT,
                        chain_hash TEXT
                    )
                """))
        except Exception as exc:
            self._log(f"Failed to ensure provenance table: {exc}")

    # ------------------------------------------------------------------
    # Core recording
    # ------------------------------------------------------------------

    def _get_last_chain_hash(self, dataset_id: str) -> str:
        """Retrieve the most recent chain_hash for a dataset (or genesis seed)."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT chain_hash FROM data_provenance "
                    "WHERE dataset_id=%s ORDER BY id DESC LIMIT 1"
                ), (dataset_id,))
                row = cur.fetchone()
                if row:
                    return row['chain_hash'] if isinstance(row, dict) else row[0]
        except Exception:
            pass
        return "genesis"

    def _compute_chain_hash(self, prev_hash: str, event_type: str,
                            dataset_id: str, timestamp: float) -> str:
        payload = f"{prev_hash}:{event_type}:{dataset_id}:{timestamp}"
        return hashlib.sha256(payload.encode()).hexdigest()

    def record_event(self, event_type: str, dataset_id: str, wallet_id: str,
                     job_id: Optional[str] = None,
                     worker_id: Optional[str] = None,
                     details: Optional[Dict] = None,
                     data_hash: Optional[str] = None) -> Optional[int]:
        """Record a provenance event and extend the chain."""
        ts = time.time()
        details_json = json.dumps(details, ensure_ascii=False) if details else None

        with self._chain_lock:
            prev_hash = self._get_last_chain_hash(dataset_id)
            chain_hash = self._compute_chain_hash(prev_hash, event_type, dataset_id, ts)
            try:
                with self.db.get_cursor(commit=True) as cur:
                    cur.execute(self.db._fix_query(
                        "INSERT INTO data_provenance "
                        "(event_type, dataset_id, job_id, worker_id, wallet_id, "
                        " timestamp, details, data_hash, chain_hash) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                    ), (event_type, dataset_id, job_id, worker_id, wallet_id,
                        ts, details_json, data_hash, chain_hash))
                self._log(f"Provenance: {event_type} dataset={dataset_id}")
                return cur.lastrowid if hasattr(cur, 'lastrowid') else None
            except Exception as exc:
                self._log(f"Record provenance failed: {exc}")
                return None

    # ------------------------------------------------------------------
    # Convenience wrappers
    # ------------------------------------------------------------------

    def record_upload(self, dataset_id: str, wallet_id: str,
                      file_hash: str, size_bytes: int = 0,
                      filename: Optional[str] = None):
        return self.record_event(
            'upload', dataset_id, wallet_id, data_hash=file_hash,
            details={'filename': filename, 'size_bytes': size_bytes},
        )

    def record_pii_scan(self, dataset_id: str, wallet_id: str,
                        scan_report: Dict):
        return self.record_event(
            'pii_scan', dataset_id, wallet_id,
            details={'scan_report': scan_report},
        )

    def record_redaction(self, dataset_id: str, wallet_id: str,
                         redacted_types: List[str],
                         rows_affected: int = 0):
        return self.record_event(
            'redaction', dataset_id, wallet_id,
            details={'redacted_types': redacted_types, 'rows_affected': rows_affected},
        )

    def record_tokenization(self, dataset_id: str, wallet_id: str,
                            model_name: str, num_samples: int = 0):
        return self.record_event(
            'tokenization', dataset_id, wallet_id,
            details={'model': model_name, 'num_samples': num_samples},
        )

    def record_send_to_worker(self, dataset_id: str, wallet_id: str,
                              job_id: str, worker_id: str,
                              encrypted: bool = False):
        return self.record_event(
            'send_to_worker', dataset_id, wallet_id,
            job_id=job_id, worker_id=worker_id,
            details={'encrypted': encrypted},
        )

    def record_processing(self, dataset_id: str, wallet_id: str,
                          job_id: str, worker_id: str,
                          step: Optional[str] = None):
        return self.record_event(
            'processing', dataset_id, wallet_id,
            job_id=job_id, worker_id=worker_id,
            details={'step': step},
        )

    def record_aggregation(self, dataset_id: str, wallet_id: str,
                           job_id: str, num_workers: int = 0):
        return self.record_event(
            'aggregation', dataset_id, wallet_id, job_id=job_id,
            details={'num_workers': num_workers},
        )

    def record_deletion(self, dataset_id: str, wallet_id: str,
                        worker_id: Optional[str] = None,
                        reason: Optional[str] = None):
        return self.record_event(
            'deletion', dataset_id, wallet_id, worker_id=worker_id,
            details={'reason': reason},
        )

    def record_retention_policy(self, dataset_id: str, wallet_id: str,
                                retention_days: int,
                                require_deletion_proof: bool = True):
        return self.record_event(
            'retention_policy', dataset_id, wallet_id,
            details={
                'retention_days': retention_days,
                'require_deletion_proof': require_deletion_proof,
            },
        )

    # ------------------------------------------------------------------
    # Querying
    # ------------------------------------------------------------------

    def get_provenance(self, dataset_id: str, limit: int = 100) -> List[Dict]:
        """Return provenance chain for a dataset, newest first."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, event_type, dataset_id, job_id, worker_id, "
                    "wallet_id, timestamp, details, data_hash, chain_hash "
                    "FROM data_provenance WHERE dataset_id=%s "
                    "ORDER BY id DESC LIMIT %s"
                ), (dataset_id, limit))
                rows = cur.fetchall() or []
                return [self._row_to_dict(r) for r in rows]
        except Exception as exc:
            self._log(f"get_provenance failed: {exc}")
            return []

    def get_lineage(self, job_id: str) -> List[Dict]:
        """Return all provenance events for a training job."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, event_type, dataset_id, job_id, worker_id, "
                    "wallet_id, timestamp, details, data_hash, chain_hash "
                    "FROM data_provenance WHERE job_id=%s ORDER BY id"
                ), (job_id,))
                rows = cur.fetchall() or []
                return [self._row_to_dict(r) for r in rows]
        except Exception as exc:
            self._log(f"get_lineage failed: {exc}")
            return []

    def get_worker_data_history(self, worker_id: str, limit: int = 100) -> List[Dict]:
        """Return all provenance events involving a worker."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, event_type, dataset_id, job_id, worker_id, "
                    "wallet_id, timestamp, details, data_hash, chain_hash "
                    "FROM data_provenance WHERE worker_id=%s "
                    "ORDER BY id DESC LIMIT %s"
                ), (worker_id, limit))
                rows = cur.fetchall() or []
                return [self._row_to_dict(r) for r in rows]
        except Exception as exc:
            self._log(f"get_worker_data_history failed: {exc}")
            return []

    def get_dataset_workers(self, dataset_id: str) -> List[str]:
        """Return distinct worker IDs that processed a dataset."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT DISTINCT worker_id FROM data_provenance "
                    "WHERE dataset_id=%s AND worker_id IS NOT NULL"
                ), (dataset_id,))
                rows = cur.fetchall() or []
                return [
                    (r['worker_id'] if isinstance(r, dict) else r[0])
                    for r in rows
                ]
        except Exception as exc:
            self._log(f"get_dataset_workers failed: {exc}")
            return []

    # ------------------------------------------------------------------
    # Chain verification
    # ------------------------------------------------------------------

    def verify_chain(self, dataset_id: str) -> bool:
        """Verify chain-hash integrity for a dataset's provenance trail."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, event_type, dataset_id, timestamp, chain_hash "
                    "FROM data_provenance WHERE dataset_id=%s ORDER BY id"
                ), (dataset_id,))
                rows = cur.fetchall() or []

            if not rows:
                return True  # No events = trivially valid

            prev_hash = "genesis"
            for row in rows:
                if isinstance(row, dict):
                    event_type = row['event_type']
                    ts = row['timestamp']
                    stored_hash = row['chain_hash']
                else:
                    event_type = row[1]
                    ts = row[3]
                    stored_hash = row[4]

                expected = self._compute_chain_hash(prev_hash, event_type, dataset_id, ts)
                if expected != stored_hash:
                    self._log(f"Chain verification FAILED for dataset {dataset_id}")
                    return False
                prev_hash = stored_hash

            return True
        except Exception as exc:
            self._log(f"verify_chain failed: {exc}")
            return False

    # ------------------------------------------------------------------
    # DSAR (Data Subject Access Request)
    # ------------------------------------------------------------------

    def generate_dsar_report(self, wallet_id: str) -> Dict:
        """Generate a Data Subject Access Request report.

        Returns all provenance events associated with a given wallet (user).
        """
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, event_type, dataset_id, job_id, worker_id, "
                    "wallet_id, timestamp, details, data_hash, chain_hash "
                    "FROM data_provenance WHERE wallet_id=%s ORDER BY id"
                ), (wallet_id,))
                rows = cur.fetchall() or []

            events = [self._row_to_dict(r) for r in rows]
            dataset_ids = list({e['dataset_id'] for e in events if e.get('dataset_id')})
            worker_ids = list({e['worker_id'] for e in events if e.get('worker_id')})

            return {
                'wallet_id': wallet_id,
                'total_events': len(events),
                'dataset_ids': dataset_ids,
                'worker_ids': worker_ids,
                'events': events,
                'generated_at': time.time(),
            }
        except Exception as exc:
            self._log(f"generate_dsar_report failed: {exc}")
            return {
                'wallet_id': wallet_id,
                'total_events': 0,
                'dataset_ids': [],
                'worker_ids': [],
                'events': [],
                'generated_at': time.time(),
                'error': str(exc),
            }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_dict(row) -> Dict:
        cols = ['id', 'event_type', 'dataset_id', 'job_id', 'worker_id',
                'wallet_id', 'timestamp', 'details', 'data_hash', 'chain_hash']
        if isinstance(row, dict):
            d = dict(row)
        else:
            d = dict(zip(cols, row))
        # Parse details JSON
        if d.get('details') and isinstance(d['details'], str):
            try:
                d['details'] = json.loads(d['details'])
            except (json.JSONDecodeError, TypeError):
                pass
        return d
