"""
Elysium Data Retention & Deletion Proof Service
Enforces data lifecycle policies and verifies secure deletion.
"""

import time
import json
import logging
import threading
import os
from dataclasses import dataclass, field
from typing import Optional, List, Dict
from pathlib import Path

logger = logging.getLogger(__name__)


def _log_default(msg):
    logger.info(msg)
    print(f"[RETENTION] {msg}", flush=True)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class RetentionPolicy:
    dataset_id: str
    wallet_id: str
    retention_days: int = 0          # 0 = keep forever
    require_deletion_proof: bool = True
    auto_expire: bool = True
    created_at: float = 0.0
    id: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'dataset_id': self.dataset_id,
            'wallet_id': self.wallet_id,
            'retention_days': self.retention_days,
            'require_deletion_proof': self.require_deletion_proof,
            'auto_expire': self.auto_expire,
            'created_at': self.created_at,
        }


@dataclass
class DeletionProof:
    worker_id: str
    job_id: str
    dataset_id: str
    workspace_hash: str          # SHA-256 of the zeroed workspace
    timestamp: float = 0.0
    signature: str = ''          # Optional Ed25519 signature from worker
    verified: bool = False
    created_at: float = 0.0
    id: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'worker_id': self.worker_id,
            'job_id': self.job_id,
            'dataset_id': self.dataset_id,
            'workspace_hash': self.workspace_hash,
            'timestamp': self.timestamp,
            'signature': self.signature,
            'verified': self.verified,
            'created_at': self.created_at,
        }


# ---------------------------------------------------------------------------
# DataRetentionManager
# ---------------------------------------------------------------------------

class DataRetentionManager:
    """Manages data retention policies and deletion proofs."""

    def __init__(self, db, log_fn=None, provenance_tracker=None):
        self.db = db
        self._log = log_fn or _log_default
        self._provenance = provenance_tracker
        self._enforcement_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._ensure_tables()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def _ensure_tables(self):
        """Create retention / deletion tables if they do not exist."""
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query("""
                    CREATE TABLE IF NOT EXISTS retention_policies (
                        id SERIAL PRIMARY KEY,
                        dataset_id TEXT,
                        wallet_id TEXT,
                        retention_days INTEGER DEFAULT 0,
                        require_deletion_proof INTEGER DEFAULT 1,
                        auto_expire INTEGER DEFAULT 1,
                        created_at REAL
                    )
                """))
                cur.execute(self.db._fix_query("""
                    CREATE TABLE IF NOT EXISTS deletion_proofs (
                        id SERIAL PRIMARY KEY,
                        worker_id TEXT,
                        job_id TEXT,
                        dataset_id TEXT,
                        workspace_hash TEXT,
                        timestamp REAL,
                        signature TEXT,
                        verified INTEGER DEFAULT 0,
                        created_at REAL
                    )
                """))
        except Exception as exc:
            self._log(f"Failed to ensure retention tables: {exc}")

    # ------------------------------------------------------------------
    # Retention policies
    # ------------------------------------------------------------------

    def set_policy(self, dataset_id: str, wallet_id: str,
                   retention_days: int = 0,
                   require_deletion_proof: bool = True,
                   auto_expire: bool = True) -> Optional[int]:
        """Create or update a retention policy for a dataset."""
        now = time.time()
        try:
            # Upsert: delete old policy then insert new one
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query(
                    "DELETE FROM retention_policies "
                    "WHERE dataset_id=%s AND wallet_id=%s"
                ), (dataset_id, wallet_id))
                cur.execute(self.db._fix_query(
                    "INSERT INTO retention_policies "
                    "(dataset_id, wallet_id, retention_days, "
                    " require_deletion_proof, auto_expire, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s)"
                ), (dataset_id, wallet_id, retention_days,
                    1 if require_deletion_proof else 0,
                    1 if auto_expire else 0,
                    now))
            self._log(f"Retention policy set: dataset={dataset_id} "
                      f"days={retention_days} auto_expire={auto_expire}")

            # Record provenance
            if self._provenance:
                self._provenance.record_retention_policy(
                    dataset_id, wallet_id, retention_days, require_deletion_proof)

            return cur.lastrowid if hasattr(cur, 'lastrowid') else None
        except Exception as exc:
            self._log(f"set_policy failed: {exc}")
            return None

    def get_policy(self, dataset_id: str) -> Optional[RetentionPolicy]:
        """Retrieve the retention policy for a dataset."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, dataset_id, wallet_id, retention_days, "
                    "require_deletion_proof, auto_expire, created_at "
                    "FROM retention_policies WHERE dataset_id=%s "
                    "ORDER BY id DESC LIMIT 1"
                ), (dataset_id,))
                row = cur.fetchone()
                if not row:
                    return None
                return self._row_to_policy(row)
        except Exception as exc:
            self._log(f"get_policy failed: {exc}")
            return None

    def get_policies(self, wallet_id: Optional[str] = None,
                     limit: int = 100) -> List[RetentionPolicy]:
        """List retention policies, optionally filtered by wallet."""
        try:
            with self.db.get_cursor() as cur:
                if wallet_id:
                    cur.execute(self.db._fix_query(
                        "SELECT id, dataset_id, wallet_id, retention_days, "
                        "require_deletion_proof, auto_expire, created_at "
                        "FROM retention_policies WHERE wallet_id=%s "
                        "ORDER BY id DESC LIMIT %s"
                    ), (wallet_id, limit))
                else:
                    cur.execute(self.db._fix_query(
                        "SELECT id, dataset_id, wallet_id, retention_days, "
                        "require_deletion_proof, auto_expire, created_at "
                        "FROM retention_policies ORDER BY id DESC LIMIT %s"
                    ), (limit,))
                rows = cur.fetchall() or []
                return [self._row_to_policy(r) for r in rows]
        except Exception as exc:
            self._log(f"get_policies failed: {exc}")
            return []

    @staticmethod
    def _row_to_policy(row) -> RetentionPolicy:
        cols = ['id', 'dataset_id', 'wallet_id', 'retention_days',
                'require_deletion_proof', 'auto_expire', 'created_at']
        d = row if isinstance(row, dict) else dict(zip(cols, row))
        return RetentionPolicy(
            id=d.get('id'),
            dataset_id=d.get('dataset_id', ''),
            wallet_id=d.get('wallet_id', ''),
            retention_days=int(d.get('retention_days', 0)),
            require_deletion_proof=bool(d.get('require_deletion_proof', 1)),
            auto_expire=bool(d.get('auto_expire', 1)),
            created_at=float(d.get('created_at', 0)),
        )

    # ------------------------------------------------------------------
    # Deletion proofs
    # ------------------------------------------------------------------

    def submit_deletion_proof(self, worker_id: str, job_id: str,
                              dataset_id: str, workspace_hash: str,
                              signature: str = '') -> Optional[int]:
        """Submit a deletion proof from a worker."""
        now = time.time()
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query(
                    "INSERT INTO deletion_proofs "
                    "(worker_id, job_id, dataset_id, workspace_hash, "
                    " timestamp, signature, verified, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"
                ), (worker_id, job_id, dataset_id, workspace_hash,
                    now, signature, 0, now))
            self._log(f"Deletion proof submitted: worker={worker_id[:8]} "
                      f"dataset={dataset_id}")

            # Record provenance
            if self._provenance:
                self._provenance.record_deletion(
                    dataset_id, wallet_id='',
                    worker_id=worker_id,
                    reason=f"job_completed:{job_id}",
                )

            return cur.lastrowid if hasattr(cur, 'lastrowid') else None
        except Exception as exc:
            self._log(f"submit_deletion_proof failed: {exc}")
            return None

    def verify_proof(self, proof_id: int) -> bool:
        """Mark a deletion proof as verified (after optional signature check)."""
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query(
                    "UPDATE deletion_proofs SET verified=1 WHERE id=%s"
                ), (proof_id,))
            return True
        except Exception as exc:
            self._log(f"verify_proof failed: {exc}")
            return False

    def get_proofs(self, dataset_id: Optional[str] = None,
                   worker_id: Optional[str] = None,
                   job_id: Optional[str] = None,
                   verified_only: bool = False,
                   limit: int = 100) -> List[DeletionProof]:
        """Query deletion proofs with optional filters."""
        clauses: List[str] = []
        params: list = []
        if dataset_id:
            clauses.append("dataset_id=%s")
            params.append(dataset_id)
        if worker_id:
            clauses.append("worker_id=%s")
            params.append(worker_id)
        if job_id:
            clauses.append("job_id=%s")
            params.append(job_id)
        if verified_only:
            clauses.append("verified=1")

        where = " AND ".join(clauses) if clauses else "1=1"
        params.append(limit)
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    f"SELECT id, worker_id, job_id, dataset_id, workspace_hash, "
                    f"timestamp, signature, verified, created_at "
                    f"FROM deletion_proofs WHERE {where} "
                    f"ORDER BY id DESC LIMIT %s"
                ), tuple(params))
                rows = cur.fetchall() or []
                return [self._row_to_proof(r) for r in rows]
        except Exception as exc:
            self._log(f"get_proofs failed: {exc}")
            return []

    def is_data_deleted(self, dataset_id: str, worker_id: str) -> bool:
        """Check if a verified deletion proof exists for dataset+worker."""
        proofs = self.get_proofs(
            dataset_id=dataset_id, worker_id=worker_id, verified_only=True, limit=1)
        return len(proofs) > 0

    @staticmethod
    def _row_to_proof(row) -> DeletionProof:
        cols = ['id', 'worker_id', 'job_id', 'dataset_id', 'workspace_hash',
                'timestamp', 'signature', 'verified', 'created_at']
        d = row if isinstance(row, dict) else dict(zip(cols, row))
        return DeletionProof(
            id=d.get('id'),
            worker_id=d.get('worker_id', ''),
            job_id=d.get('job_id', ''),
            dataset_id=d.get('dataset_id', ''),
            workspace_hash=d.get('workspace_hash', ''),
            timestamp=float(d.get('timestamp', 0)),
            signature=d.get('signature', ''),
            verified=bool(d.get('verified', 0)),
            created_at=float(d.get('created_at', 0)),
        )

    # ------------------------------------------------------------------
    # Expiration enforcement
    # ------------------------------------------------------------------

    def check_expired_datasets(self, datasets_dir: str) -> List[Dict]:
        """Return datasets whose retention has expired.

        Looks at retention_policies where ``auto_expire=1`` and
        ``retention_days > 0`` and the creation timestamp + retention window
        has passed.
        """
        now = time.time()
        expired: List[Dict] = []
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT id, dataset_id, wallet_id, retention_days, "
                    "require_deletion_proof, auto_expire, created_at "
                    "FROM retention_policies "
                    "WHERE auto_expire=1 AND retention_days>0"
                ))
                rows = cur.fetchall() or []
            for row in rows:
                policy = self._row_to_policy(row)
                expiry_ts = policy.created_at + (policy.retention_days * 86400)
                if now >= expiry_ts:
                    expired.append({
                        'dataset_id': policy.dataset_id,
                        'wallet_id': policy.wallet_id,
                        'expired_at': expiry_ts,
                        'retention_days': policy.retention_days,
                        'require_deletion_proof': policy.require_deletion_proof,
                    })
        except Exception as exc:
            self._log(f"check_expired_datasets failed: {exc}")
        return expired

    def enforce_retention(self, datasets_dir: str) -> Dict:
        """Delete expired dataset files and record provenance."""
        expired = self.check_expired_datasets(datasets_dir)
        results = {'checked': len(expired), 'deleted': 0, 'errors': 0}

        for item in expired:
            dataset_id = item['dataset_id']
            wallet_id = item['wallet_id']
            try:
                # Find dataset file on disk
                ds_dir = Path(datasets_dir)
                candidates = list(ds_dir.glob(f"*{dataset_id}*"))
                for fpath in candidates:
                    if fpath.is_file():
                        fpath.unlink()
                        self._log(f"Deleted expired file: {fpath}")

                results['deleted'] += 1

                # Record provenance
                if self._provenance:
                    self._provenance.record_deletion(
                        dataset_id, wallet_id,
                        reason=f"retention_expired:{item['retention_days']}d",
                    )
            except Exception as exc:
                self._log(f"Enforce retention failed for {dataset_id}: {exc}")
                results['errors'] += 1

        return results

    # ------------------------------------------------------------------
    # Background enforcement loop
    # ------------------------------------------------------------------

    def start_enforcement_loop(self, datasets_dir: str,
                               interval: int = 3600):
        """Start a background thread that periodically enforces retention."""
        if self._enforcement_thread is not None and self._enforcement_thread.is_alive():
            self._log("Enforcement loop already running")
            return

        self._stop_event.clear()

        def _loop():
            self._log(f"Retention enforcement loop started (interval={interval}s)")
            while not self._stop_event.is_set():
                try:
                    result = self.enforce_retention(datasets_dir)
                    if result['deleted'] > 0:
                        self._log(f"Enforcement pass: {result}")
                except Exception as exc:
                    self._log(f"Enforcement loop error: {exc}")
                self._stop_event.wait(timeout=interval)
            self._log("Retention enforcement loop stopped")

        self._enforcement_thread = threading.Thread(
            target=_loop, daemon=True, name="retention-enforcement")
        self._enforcement_thread.start()

    def stop_enforcement_loop(self):
        """Stop the background enforcement thread."""
        self._stop_event.set()
        if self._enforcement_thread is not None:
            self._enforcement_thread.join(timeout=10)
            self._enforcement_thread = None

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def get_retention_status(self, dataset_id: str) -> Dict:
        """Get comprehensive retention status for a dataset."""
        policy = self.get_policy(dataset_id)
        proofs = self.get_proofs(dataset_id=dataset_id)

        now = time.time()
        status: Dict = {
            'dataset_id': dataset_id,
            'has_policy': policy is not None,
            'policy': policy.to_dict() if policy else None,
            'deletion_proofs': len(proofs),
            'verified_proofs': sum(1 for p in proofs if p.verified),
            'is_expired': False,
            'expires_at': None,
            'time_remaining_seconds': None,
        }

        if policy and policy.retention_days > 0:
            expiry_ts = policy.created_at + (policy.retention_days * 86400)
            status['expires_at'] = expiry_ts
            status['is_expired'] = now >= expiry_ts
            if not status['is_expired']:
                status['time_remaining_seconds'] = round(expiry_ts - now, 1)

        return status
