import os
import time
import threading
from contextlib import contextmanager
from typing import Optional, List, Dict, Any
import json

# Fallback mechanism
MAX_RETRIES = 3

class ElysiumDB:
    def __init__(self):
        self.type = "POSTGRES"
        self.pool = None
        self.conn = None # For SQLite
        
        # Try Postgres first
        try:
            import psycopg2
            from psycopg2 import pool
            from psycopg2.extras import RealDictCursor

            default_url = os.environ.get("DATABASE_URL")
            if not default_url:
                print("[DB] ⚠️ DATABASE_URL not set. Set it to connect to PostgreSQL.")
                raise ValueError("DATABASE_URL environment variable is required for PostgreSQL")
            if "db" in default_url:
                import socket
                try:
                    socket.gethostbyname("db")
                except Exception:
                    print("[DB] ⚠️ Host 'db' not found. Falling back to 'localhost'.")
                    default_url = default_url.replace("@db:", "@localhost:")

            # Phase 9: Configurable pool sizing via environment variables
            pool_min = int(os.environ.get("ELYSIUM_DB_POOL_MIN", "5"))
            pool_max = int(os.environ.get("ELYSIUM_DB_POOL_MAX", "50"))

            # Use ThreadedConnectionPool for thread safety
            self.pool = psycopg2.pool.ThreadedConnectionPool(pool_min, pool_max, dsn=default_url)
            print(f"[DB] 🚀 PostgreSQL Connected (ThreadedPool: {pool_min}-{pool_max}).")
            
        except Exception as e:
            self.type = "SQLITE"
            import sqlite3
            self.db_path = os.path.abspath("elysium_local.db")

            print("\n" + "=" * 70)
            print("[DB] !! WARNING: RUNNING ON SQLITE !!")
            print(f"[DB] PostgreSQL failed: {e}")
            print("[DB] SQLite supports ~50 concurrent workers MAX.")
            print("[DB] For production, set DATABASE_URL to a PostgreSQL instance.")
            print("[DB] Example: DATABASE_URL=postgresql://user:pass@localhost:5432/elysium")
            print("=" * 70 + "\n")

            def dict_factory(cursor, row):
                d = {}
                for idx, col in enumerate(cursor.description):
                    d[col[0]] = row[idx]
                return d

            self._sqlite_lock = threading.RLock()
            self._dict_factory = dict_factory
            self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self.conn.row_factory = dict_factory

            # WAL mode: allows concurrent readers + 1 writer (vs default journal
            # which locks the entire DB on any write). Critical for multi-worker.
            self.conn.execute("PRAGMA journal_mode=WAL")
            # Wait up to 5 seconds for a write lock instead of instant "database is locked"
            self.conn.execute("PRAGMA busy_timeout=5000")
            # NORMAL sync is safe with WAL and 2x faster than FULL
            self.conn.execute("PRAGMA synchronous=NORMAL")
            # Increase cache to 64MB for better read performance
            self.conn.execute("PRAGMA cache_size=-65536")

            print(f"[DB] SQLite Connected ({self.db_path}) [WAL mode, busy_timeout=5s].")

    @contextmanager
    def get_cursor(self, commit=False):
        if self.type == "POSTGRES":
            conn = self.pool.getconn()
            try:
                # Health check: verify connection is alive
                try:
                    with conn.cursor() as test_cur:
                        test_cur.execute("SELECT 1")
                except Exception:
                    # Connection is dead, close and get a new one
                    try:
                        self.pool.putconn(conn, close=True)
                    except Exception:
                        pass
                    conn = self.pool.getconn()

                from psycopg2.extras import RealDictCursor
                yield conn.cursor(cursor_factory=RealDictCursor)
                if commit: conn.commit()
            except Exception as e:
                conn.rollback()
                print(f"[DB] Query Error: {e}")
                raise e
            finally:
                self.pool.putconn(conn)
        else:
            # SQLite - use lock for thread safety
            self._sqlite_lock.acquire()
            cursor = self.conn.cursor()
            try:
                yield cursor
                if commit: self.conn.commit()
            except Exception as e:
                self.conn.rollback()
                print(f"[DB] Query Error (SQLite): {e}")
                raise e
            finally:
                self._sqlite_lock.release()

    def _fix_query(self, query):
        if self.type == "SQLITE":
            # Replace %s with ?
            query = query.replace("%s", "?")
            # Replace SERIAL with INTEGER PRIMARY KEY AUTOINCREMENT
            query = query.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
            # Replace REAL (Postgres) with REAL (SQLite is fine, but typically we want to be safe)
            return query
        return query

    def init_db(self):
        try:
            with self.get_cursor(commit=True) as cur:
                # Workers
                q1 = """
                    CREATE TABLE IF NOT EXISTS workers (
                        worker_id TEXT PRIMARY KEY,
                        last_seen REAL,
                        balance REAL DEFAULT 0.0,
                        total_steps INTEGER DEFAULT 0,
                        public_key TEXT,
                        hardware_specs TEXT,
                        region TEXT,
                        owner_wallet_id TEXT
                    )
                """
                cur.execute(self._fix_query(q1))
                
                # Users
                q2 = """
                    CREATE TABLE IF NOT EXISTS users (
                        email TEXT PRIMARY KEY,
                        password_hash TEXT,
                        wallet_id TEXT UNIQUE,
                        balance REAL DEFAULT 0.0,
                        created_at REAL,
                        email_verified INTEGER DEFAULT 0,
                        verification_token TEXT
                    )
                """
                cur.execute(self._fix_query(q2))

                # Node Users (separate from enterprise users)
                q2b = """
                    CREATE TABLE IF NOT EXISTS node_users (
                        email TEXT PRIMARY KEY,
                        password_hash TEXT,
                        wallet_id TEXT UNIQUE,
                        balance REAL DEFAULT 0.0,
                        created_at REAL,
                        email_verified INTEGER DEFAULT 0,
                        verification_token TEXT
                    )
                """
                cur.execute(self._fix_query(q2b))

                # Withdrawals
                q3 = """
                    CREATE TABLE IF NOT EXISTS withdrawals (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        address TEXT,
                        amount REAL,
                        status TEXT,
                        timestamp REAL,
                        tx_hash TEXT
                    )
                """
                cur.execute(self._fix_query(q3))
                
                # Transactions
                q4 = """
                    CREATE TABLE IF NOT EXISTS transactions (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        amount REAL,
                        timestamp REAL,
                        description TEXT
                    )
                """
                cur.execute(self._fix_query(q4))
                
                # Billing Plans
                q5 = """
                    CREATE TABLE IF NOT EXISTS billing_plans (
                        id SERIAL PRIMARY KEY,
                        name TEXT UNIQUE,
                        price_monthly REAL,
                        gpu_hours_included INTEGER,
                        price_per_extra_hour REAL,
                        max_model_size TEXT,
                        features TEXT,
                        active INTEGER DEFAULT 1
                    )
                """
                cur.execute(self._fix_query(q5))
                
                # User Subscriptions
                q6 = """
                    CREATE TABLE IF NOT EXISTS user_subscriptions (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        plan_id INTEGER,
                        stripe_customer_id TEXT,
                        stripe_subscription_id TEXT,
                        status TEXT DEFAULT 'active',
                        gpu_hours_used REAL DEFAULT 0,
                        current_period_start REAL,
                        current_period_end REAL,
                        created_at REAL
                    )
                """
                cur.execute(self._fix_query(q6))
                
                # Client Jobs (persistent)
                q7 = """
                    CREATE TABLE IF NOT EXISTS client_jobs (
                        job_id TEXT PRIMARY KEY,
                        wallet_id TEXT,
                        model TEXT,
                        dataset TEXT,
                        preset TEXT,
                        epochs INTEGER,
                        batch_size INTEGER,
                        learning_rate REAL,
                        status TEXT DEFAULT 'PENDING',
                        progress INTEGER DEFAULT 0,
                        current_loss REAL,
                        gpu_hours_used REAL DEFAULT 0,
                        output_path TEXT,
                        created_at REAL,
                        started_at REAL,
                        completed_at REAL,
                        error_message TEXT,
                        training_params TEXT
                    )
                """
                cur.execute(self._fix_query(q7))
                
                # Job Logs
                q8 = """
                    CREATE TABLE IF NOT EXISTS job_logs (
                        id SERIAL PRIMARY KEY,
                        job_id TEXT,
                        timestamp REAL,
                        message TEXT
                    )
                """
                cur.execute(self._fix_query(q8))
                
                # API Keys
                q_api_keys = """
                    CREATE TABLE IF NOT EXISTS api_keys (
                        id SERIAL PRIMARY KEY,
                        key_hash TEXT UNIQUE,
                        key_prefix TEXT,
                        user_email TEXT,
                        wallet_id TEXT,
                        name TEXT,
                        permissions TEXT DEFAULT 'read,write',
                        created_at REAL,
                        expires_at REAL,
                        last_used REAL,
                        is_active INTEGER DEFAULT 1
                    )
                """
                cur.execute(self._fix_query(q_api_keys))

                # Notifications
                q_notifications = """
                    CREATE TABLE IF NOT EXISTS notifications (
                        id SERIAL PRIMARY KEY,
                        user_email TEXT,
                        wallet_id TEXT,
                        type TEXT,
                        title TEXT,
                        message TEXT,
                        read INTEGER DEFAULT 0,
                        created_at REAL,
                        metadata TEXT
                    )
                """
                cur.execute(self._fix_query(q_notifications))

                # Webhooks
                q_webhooks = """
                    CREATE TABLE IF NOT EXISTS webhooks (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        url TEXT,
                        events TEXT,
                        secret TEXT,
                        is_active INTEGER DEFAULT 1,
                        created_at REAL
                    )
                """
                cur.execute(self._fix_query(q_webhooks))

                # Cloud Accounts
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS cloud_accounts (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        provider TEXT,
                        label TEXT,
                        encrypted_credentials TEXT,
                        meta TEXT,
                        status TEXT DEFAULT 'active',
                        is_active INTEGER DEFAULT 1,
                        created_at REAL
                    )
                """))

                # ─── Phase 2: Competitive Features ───────────────────

                # Experiments
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS experiments (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        job_id TEXT,
                        name TEXT,
                        description TEXT,
                        tags TEXT,
                        status TEXT DEFAULT 'running',
                        config TEXT,
                        metrics TEXT,
                        created_at REAL,
                        updated_at REAL
                    )
                """))

                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS experiment_metrics (
                        id SERIAL PRIMARY KEY,
                        experiment_id INTEGER,
                        step INTEGER,
                        metrics TEXT,
                        created_at REAL
                    )
                """))

                # Hyperparameter Tuning
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS tuning_jobs (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        name TEXT,
                        base_model TEXT,
                        dataset TEXT,
                        search_space TEXT,
                        strategy TEXT DEFAULT 'bayesian',
                        max_trials INTEGER DEFAULT 20,
                        status TEXT DEFAULT 'running',
                        best_trial TEXT,
                        created_at REAL,
                        completed_at REAL
                    )
                """))

                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS tuning_trials (
                        id SERIAL PRIMARY KEY,
                        tuning_job_id INTEGER,
                        trial_number INTEGER,
                        params TEXT,
                        metrics TEXT,
                        status TEXT DEFAULT 'running',
                        duration REAL,
                        created_at REAL
                    )
                """))

                # Model Registry
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS model_registry (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        name TEXT,
                        version INTEGER DEFAULT 1,
                        description TEXT,
                        job_id TEXT,
                        model_path TEXT,
                        metrics TEXT,
                        tags TEXT,
                        stage TEXT DEFAULT 'draft',
                        config TEXT,
                        created_at REAL,
                        updated_at REAL
                    )
                """))

                # Model Monitoring
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS model_monitors (
                        id SERIAL PRIMARY KEY,
                        model_id INTEGER,
                        wallet_id TEXT,
                        baseline TEXT,
                        status TEXT DEFAULT 'active',
                        alert_threshold REAL DEFAULT 0.1,
                        check_interval INTEGER DEFAULT 3600,
                        last_check REAL,
                        created_at REAL
                    )
                """))

                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS monitor_alerts (
                        id SERIAL PRIMARY KEY,
                        monitor_id INTEGER,
                        alert_type TEXT,
                        severity TEXT DEFAULT 'warning',
                        message TEXT,
                        details TEXT,
                        acknowledged INTEGER DEFAULT 0,
                        created_at REAL
                    )
                """))

                # A/B Testing
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS ab_tests (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        name TEXT,
                        model_a_id INTEGER,
                        model_b_id INTEGER,
                        traffic_split REAL DEFAULT 0.5,
                        status TEXT DEFAULT 'running',
                        metrics TEXT,
                        winner TEXT,
                        created_at REAL,
                        completed_at REAL
                    )
                """))

                # ML Pipelines
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS pipelines (
                        id SERIAL PRIMARY KEY,
                        wallet_id TEXT,
                        name TEXT,
                        description TEXT,
                        template TEXT,
                        steps TEXT,
                        schedule TEXT,
                        status TEXT DEFAULT 'draft',
                        last_run REAL,
                        created_at REAL
                    )
                """))

                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS pipeline_runs (
                        id SERIAL PRIMARY KEY,
                        pipeline_id INTEGER,
                        status TEXT DEFAULT 'running',
                        step_results TEXT,
                        started_at REAL,
                        completed_at REAL
                    )
                """))

                # Fairness / Bias Reports
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS fairness_reports (
                        id SERIAL PRIMARY KEY,
                        model_id INTEGER,
                        wallet_id TEXT,
                        report_data TEXT,
                        feature_importance TEXT,
                        created_at REAL
                    )
                """))

                # Referrals
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS referrals (
                        id SERIAL PRIMARY KEY,
                        referrer_wallet_id TEXT,
                        referred_wallet_id TEXT,
                        referral_code TEXT UNIQUE,
                        status TEXT DEFAULT 'active',
                        bonus_credited INTEGER DEFAULT 0,
                        created_at REAL,
                        expires_at REAL
                    )
                """))

                # Referral Rewards
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS referral_rewards (
                        id SERIAL PRIMARY KEY,
                        referral_id INTEGER,
                        referrer_wallet_id TEXT,
                        referred_wallet_id TEXT,
                        source_transaction_id INTEGER,
                        amount REAL,
                        created_at REAL
                    )
                """))

                # ─── Phase: Data Privacy & Compliance ──────────────

                # Data Provenance (tamper-evident audit chain)
                cur.execute(self._fix_query("""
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

                # Retention Policies
                cur.execute(self._fix_query("""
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

                # Deletion Proofs (worker-submitted evidence of data destruction)
                cur.execute(self._fix_query("""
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

                # PII Scan Results (per-dataset)
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS pii_scan_results (
                        id SERIAL PRIMARY KEY,
                        dataset_id TEXT,
                        wallet_id TEXT,
                        total_rows INTEGER,
                        rows_with_pii INTEGER,
                        risk_level TEXT,
                        pii_by_type TEXT,
                        scan_duration REAL,
                        created_at REAL
                    )
                """))

                # --- Elysium Protocol v2 Tables ---

                # Evolutionary merge recipe history
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS merge_recipes (
                        id SERIAL PRIMARY KEY,
                        job_id TEXT,
                        path_id TEXT DEFAULT 'default',
                        generation INTEGER,
                        method TEXT,
                        weights TEXT,
                        density REAL,
                        drop_rate REAL,
                        slerp_t REAL,
                        fitness REAL,
                        recipe_hash TEXT,
                        created_at REAL
                    )
                """))

                # Training attestations (Proof-of-Learning)
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS training_attestations (
                        id SERIAL PRIMARY KEY,
                        worker_id TEXT,
                        job_id TEXT,
                        step INTEGER,
                        loss REAL,
                        grad_norm REAL,
                        param_hash TEXT,
                        prev_param_hash TEXT,
                        batch_index INTEGER,
                        prng_seed TEXT,
                        attestation_hash TEXT,
                        verified INTEGER DEFAULT 0,
                        created_at REAL
                    )
                """))

                # Worker trust scores (Byzantine reputation)
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS worker_trust (
                        id SERIAL PRIMARY KEY,
                        worker_id TEXT UNIQUE,
                        trust_score REAL DEFAULT 1.0,
                        total_attestations INTEGER DEFAULT 0,
                        valid_attestations INTEGER DEFAULT 0,
                        flags_count INTEGER DEFAULT 0,
                        spot_check_rate REAL DEFAULT 0.05,
                        banned INTEGER DEFAULT 0,
                        last_updated REAL
                    )
                """))

                # Swarm cell topology snapshots
                cur.execute(self._fix_query("""
                    CREATE TABLE IF NOT EXISTS swarm_cells (
                        id SERIAL PRIMARY KEY,
                        cell_id TEXT,
                        coordinator_id TEXT,
                        worker_count INTEGER,
                        avg_latency_ms REAL,
                        compute_score REAL,
                        path_id TEXT,
                        branch_id TEXT,
                        state TEXT,
                        created_at REAL
                    )
                """))

                # Seed default billing plans
                self._seed_billing_plans(cur)

                # Run migrations for new columns on existing tables
                self._run_migrations(cur)

                # D4: Create performance indexes
                self._create_indexes(cur)
                
            print(f"[DB] ✅ Schema initialized ({self.type}).")
        except Exception as e:
            print(f"[DB] ❌ Init DB Error: {e}")

    def _seed_billing_plans(self, cur):
        """Seed or update billing plans to match current pricing."""
        try:
            plans = [
                # (name, price_monthly, gpu_hours_included, price_per_extra_hour, max_model_size, features)
                ('free', 0, 5, 0.60, '7B', '["5 GPU hours/month", "LoRA fine-tuning", "Models up to 7B", "Community support", "$0.60/hr overage"]'),
                ('pro', 29, 50, 0.45, '70B', '["50 GPU hours/month", "All training methods", "Priority GPU access", "All models up to 70B+", "$0.45/hr overage"]'),
                ('enterprise', 199, 250, 0.35, '70B+', '["250 GPU hours/month", "Dedicated GPU clusters", "Custom model training", "Priority queue & SLA", "$0.35/hr overage", "Team management"]')
            ]
            for name, price, hours, extra, size, features in plans:
                # Check if plan exists
                cur.execute(self._fix_query("SELECT id FROM billing_plans WHERE name=%s"), (name,))
                existing = cur.fetchone()
                if existing:
                    # Update existing plan to current pricing
                    cur.execute(self._fix_query(
                        "UPDATE billing_plans SET price_monthly=%s, gpu_hours_included=%s, price_per_extra_hour=%s, max_model_size=%s, features=%s WHERE name=%s"
                    ), (price, hours, extra, size, features, name))
                else:
                    # Insert new plan
                    cur.execute(self._fix_query(
                        "INSERT INTO billing_plans (name, price_monthly, gpu_hours_included, price_per_extra_hour, max_model_size, features) VALUES (%s, %s, %s, %s, %s, %s)"
                    ), (name, price, hours, extra, size, features))
                    print(f"[DB] ➕ Added billing plan: {name}")
        except Exception as e:
            print(f"[DB] Seed Plans Error: {e}")

    def _create_indexes(self, cur):
        """D4: Create performance indexes for frequent queries."""
        indexes = [
            "CREATE INDEX IF NOT EXISTS idx_workers_last_seen ON workers (last_seen)",
            "CREATE INDEX IF NOT EXISTS idx_workers_owner_wallet ON workers (owner_wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_client_jobs_wallet ON client_jobs (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_client_jobs_status ON client_jobs (status)",
            "CREATE INDEX IF NOT EXISTS idx_job_logs_job_id ON job_logs (job_id)",
            "CREATE INDEX IF NOT EXISTS idx_transactions_wallet ON transactions (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_withdrawals_wallet ON withdrawals (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_withdrawals_status ON withdrawals (status)",
            "CREATE INDEX IF NOT EXISTS idx_notifications_wallet ON notifications (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_api_keys_hash ON api_keys (key_hash)",
            "CREATE INDEX IF NOT EXISTS idx_api_keys_wallet ON api_keys (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_node_users_wallet ON node_users (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_cloud_accounts_wallet ON cloud_accounts (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_cloud_accounts_wallet_active ON cloud_accounts (wallet_id, is_active)",
            # Privacy indexes
            "CREATE INDEX IF NOT EXISTS idx_data_provenance_dataset ON data_provenance (dataset_id)",
            "CREATE INDEX IF NOT EXISTS idx_data_provenance_job ON data_provenance (job_id)",
            "CREATE INDEX IF NOT EXISTS idx_data_provenance_wallet ON data_provenance (wallet_id)",
            "CREATE INDEX IF NOT EXISTS idx_data_provenance_worker ON data_provenance (worker_id)",
            "CREATE INDEX IF NOT EXISTS idx_retention_policies_dataset ON retention_policies (dataset_id)",
            "CREATE INDEX IF NOT EXISTS idx_deletion_proofs_job ON deletion_proofs (job_id)",
            "CREATE INDEX IF NOT EXISTS idx_deletion_proofs_worker ON deletion_proofs (worker_id)",
            "CREATE INDEX IF NOT EXISTS idx_pii_scan_results_dataset ON pii_scan_results (dataset_id)",
            "CREATE INDEX IF NOT EXISTS idx_workers_trust_score ON workers (trust_score)",
            "CREATE INDEX IF NOT EXISTS idx_client_jobs_privacy ON client_jobs (privacy_level)",
        ]
        for idx_sql in indexes:
            try:
                cur.execute(idx_sql)
            except Exception:
                pass  # Index may already exist or table missing

    def _run_migrations(self, cur):
        """Run schema migrations to add missing columns to existing tables."""
        migrations = [
            # (table, column, definition)
            ("users", "email_verified", "INTEGER DEFAULT 0"),
            ("users", "verification_token", "TEXT"),
            ("users", "plan", "TEXT DEFAULT 'free'"),
            ("users", "spending_limit", "REAL DEFAULT NULL"),
            ("users", "is_admin", "INTEGER DEFAULT 0"),
            ("api_keys", "key_value", "TEXT"),
            ("node_users", "email_verified", "INTEGER DEFAULT 0"),
            ("node_users", "verification_token", "TEXT"),
            # Phase: Data Privacy & Trust
            ("client_jobs", "privacy_level", "TEXT DEFAULT 'standard'"),
            ("workers", "trust_score", "REAL DEFAULT 0.5"),
            ("workers", "tee_platform", "TEXT DEFAULT 'none'"),
            ("workers", "tee_attested", "INTEGER DEFAULT 0"),
            ("workers", "privacy_tier", "TEXT DEFAULT 'standard'"),
            ("workers", "total_jobs_completed", "INTEGER DEFAULT 0"),
            ("workers", "failed_jobs", "INTEGER DEFAULT 0"),
            ("workers", "last_audit_passed", "REAL"),
        ]
        
        for table, column, definition in migrations:
            try:
                cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                print(f"[DB] ➕ Added column {table}.{column}")
            except Exception as e:
                # Column already exists - this is expected
                pass

    def register_user(self, email: str, password_hash: str, wallet_id: str, created_at: float, verification_token: Optional[str] = None) -> Optional[str]:
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM users WHERE email=%s"), (email,))
                if cur.fetchone(): return None
                cur.execute(self._fix_query("INSERT INTO users (email, password_hash, wallet_id, created_at, email_verified, verification_token) VALUES (%s, %s, %s, %s, 0, %s)"), 
                           (email, password_hash, wallet_id, created_at, verification_token))
            return wallet_id
        except Exception as e:
            print(f"[DB] Register Error: {e}")
            return None

    def verify_user_email(self, token):
        """Verify user email by token. Returns email if successful, None otherwise."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM users WHERE verification_token=%s"), (token,))
                user = cur.fetchone()
                if user:
                    cur.execute(self._fix_query("UPDATE users SET email_verified=1, verification_token=NULL WHERE verification_token=%s"), (token,))
                    return user['email']
            return None
        except Exception as e:
            print(f"[DB] Verify Email Error: {e}")
            return None

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM users WHERE email=%s"), (email,))
            return cur.fetchone()

    def get_user_balance(self, wallet_id: str) -> Optional[float]:
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT balance FROM users WHERE wallet_id=%s"), (wallet_id,))
            res = cur.fetchone()
            return res['balance'] if res else None

    def update_user_balance(self, email: str, amount: float) -> None:
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE users SET balance = balance + %s WHERE email=%s"), (amount, email))

    def update_user_balance_by_wallet(self, wallet_id: str, amount: float) -> None:
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE users SET balance = balance + %s WHERE wallet_id=%s"), (amount, wallet_id))

    def create_or_update_user(self, email, wallet_id, password_hash=None):
        """
        Create a new user or update existing one.
        Used by auto-register for simplified signup flow.
        """
        try:
            with self.get_cursor(commit=True) as cur:
                # Check if exists
                cur.execute(self._fix_query("SELECT email FROM users WHERE email=%s"), (email,))
                existing = cur.fetchone()
                
                if existing:
                    # Update wallet if needed
                    cur.execute(self._fix_query("UPDATE users SET wallet_id=%s WHERE email=%s"), (wallet_id, email))
                else:
                    # Create new user with 5 FREE GPU HOURS ($3.75 credit)
                    FREE_SIGNUP_CREDIT = 3.75  # 5 GPU hours at $0.75/hour
                    cur.execute(self._fix_query(
                        "INSERT INTO users (email, password_hash, wallet_id, balance, plan, created_at) VALUES (%s, %s, %s, %s, %s, %s)"
                    ), (email, password_hash or '', wallet_id, FREE_SIGNUP_CREDIT, 'free', time.time()))
                    print(f"[DB] 🎁 New user {email} created with ${FREE_SIGNUP_CREDIT} free credit")
                
                return True
        except Exception as e:
            print(f"[DB] Create/Update User Error: {e}")
            return False

    def update_user_plan(self, wallet_id, plan):
        """Update user's subscription plan."""
        try:
            with self.get_cursor(commit=True) as cur:
                # Try to add plan column if it doesn't exist
                try:
                    cur.execute(self._fix_query("ALTER TABLE users ADD COLUMN plan TEXT DEFAULT 'free'"))
                except Exception:
                    pass  # Column already exists
                
                cur.execute(self._fix_query("UPDATE users SET plan=%s WHERE wallet_id=%s"), (plan, wallet_id))
                return True
        except Exception as e:
            print(f"[DB] Update Plan Error: {e}")
            return False

    def get_user_by_wallet(self, wallet_id):
        """Get user by wallet_id."""
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM users WHERE wallet_id=%s"), (wallet_id,))
            return cur.fetchone()

    def set_payout_address(self, wallet_id, address):
        """Save user's payout address (ERC-20 / USDT)."""
        try:
            with self.get_cursor(commit=True) as cur:
                try:
                    cur.execute(self._fix_query("ALTER TABLE users ADD COLUMN payout_address TEXT DEFAULT NULL"))
                except Exception:
                    pass
                cur.execute(self._fix_query("UPDATE users SET payout_address=%s WHERE wallet_id=%s"), (address, wallet_id))
                return True
        except Exception as e:
            print(f"[DB] Set Payout Address Error: {e}")
            return False

    def get_payout_address(self, wallet_id):
        """Get user's payout address."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query("SELECT payout_address FROM users WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row.get('payout_address') if row else None
        except Exception:
            return None

    def update_spending_limit(self, wallet_id, limit):
        """Update user's spending limit per job. None = no limit."""
        try:
            with self.get_cursor(commit=True) as cur:
                # Try to add spending_limit column if it doesn't exist
                try:
                    cur.execute(self._fix_query("ALTER TABLE users ADD COLUMN spending_limit REAL DEFAULT NULL"))
                except Exception:
                    pass  # Column already exists
                
                cur.execute(self._fix_query("UPDATE users SET spending_limit=%s WHERE wallet_id=%s"), (limit, wallet_id))
                return True
        except Exception as e:
            print(f"[DB] Update Spending Limit Error: {e}")
            return False

    # --- Node User Operations (separate from enterprise users) ---

    def register_node_user(self, email: str, password_hash: str, wallet_id: str, created_at: float, verification_token: Optional[str] = None) -> Optional[str]:
        """Register a new node user (GPU provider). Returns wallet_id or None if email taken."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM node_users WHERE email=%s"), (email,))
                if cur.fetchone():
                    return None
                cur.execute(self._fix_query(
                    "INSERT INTO node_users (email, password_hash, wallet_id, created_at, email_verified, verification_token) VALUES (%s, %s, %s, %s, 0, %s)"
                ), (email, password_hash, wallet_id, created_at, verification_token))
            return wallet_id
        except Exception as e:
            print(f"[DB] Node Register Error: {e}")
            return None

    def get_node_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Get node user by email."""
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM node_users WHERE email=%s"), (email,))
            return cur.fetchone()

    def create_or_update_node_user(self, email, wallet_id, password_hash=None):
        """Create or update a node user. Used by auto-register for simplified signup."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM node_users WHERE email=%s"), (email,))
                existing = cur.fetchone()
                if existing:
                    cur.execute(self._fix_query("UPDATE node_users SET wallet_id=%s WHERE email=%s"), (wallet_id, email))
                else:
                    cur.execute(self._fix_query(
                        "INSERT INTO node_users (email, password_hash, wallet_id, balance, created_at) VALUES (%s, %s, %s, %s, %s)"
                    ), (email, password_hash or '', wallet_id, 0.0, time.time()))
                    print(f"[DB] New node user {email} created")
                return True
        except Exception as e:
            print(f"[DB] Create/Update Node User Error: {e}")
            return False

    def verify_node_user_email(self, token):
        """Verify node user email by token. Returns email if successful, None otherwise."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM node_users WHERE verification_token=%s"), (token,))
                user = cur.fetchone()
                if user:
                    cur.execute(self._fix_query("UPDATE node_users SET email_verified=1, verification_token=NULL WHERE verification_token=%s"), (token,))
                    return user['email']
            return None
        except Exception as e:
            print(f"[DB] Node Verify Email Error: {e}")
            return None

    def verify_node_user_by_code(self, email, code):
        """Verify node user email by 6-digit code. Returns True if successful."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM node_users WHERE email=%s AND verification_token=%s"), (email, code))
                user = cur.fetchone()
                if user:
                    cur.execute(self._fix_query("UPDATE node_users SET email_verified=1, verification_token=NULL WHERE email=%s"), (email,))
                    return True
            return False
        except Exception as e:
            print(f"[DB] Node Verify Code Error: {e}")
            return False

    # --- Worker Operations ---
    def update_worker_credit(self, wid, steps_inc, amount, public_key=None, hardware_specs=None, region=None, owner_wallet_id=None):
        try:
            with self.get_cursor(commit=True) as cur:
                if public_key:
                    # UPSERT
                    params = [wid, time.time(), public_key, hardware_specs, region, owner_wallet_id] if owner_wallet_id else [wid, time.time(), public_key, hardware_specs, region]
                    
                    if self.type == "POSTGRES":
                        if owner_wallet_id:
                            query = """
                                INSERT INTO workers (worker_id, last_seen, balance, total_steps, public_key, hardware_specs, region, owner_wallet_id)
                                VALUES (%s, %s, 0, 0, %s, %s, %s, %s)
                                ON CONFLICT (worker_id) 
                                DO UPDATE SET last_seen=EXCLUDED.last_seen, public_key=EXCLUDED.public_key, hardware_specs=EXCLUDED.hardware_specs, region=EXCLUDED.region, owner_wallet_id=EXCLUDED.owner_wallet_id
                            """
                        else:
                            query = """
                                INSERT INTO workers (worker_id, last_seen, balance, total_steps, public_key, hardware_specs, region)
                                VALUES (%s, %s, 0, 0, %s, %s, %s)
                                ON CONFLICT (worker_id) 
                                DO UPDATE SET last_seen=EXCLUDED.last_seen, public_key=EXCLUDED.public_key, hardware_specs=EXCLUDED.hardware_specs, region=EXCLUDED.region
                            """
                        cur.execute(query, params)
                    else:
                        # SQLite UPSERT (syntax: INSERT OR REPLACE... or ON CONFLICT - support depends on version, standardizing on DELETE+INSERT or ON CONFLICT if newer)
                        # Safest cross-version SQLite: INSERT OR REPLACE
                        # But we want to PRESERVE balance/total_steps if exists.
                        # SQLite 3.24+ supports ON CONFLICT. Python's bundled sqlite3 usually is new enough.
                        if owner_wallet_id:
                             query = """
                                INSERT INTO workers (worker_id, last_seen, balance, total_steps, public_key, hardware_specs, region, owner_wallet_id)
                                VALUES (?, ?, 0, 0, ?, ?, ?, ?)
                                ON CONFLICT(worker_id) DO UPDATE SET
                                last_seen=excluded.last_seen,
                                public_key=excluded.public_key,
                                hardware_specs=excluded.hardware_specs,
                                region=excluded.region,
                                owner_wallet_id=excluded.owner_wallet_id
                            """
                        else:
                            query = """
                                INSERT INTO workers (worker_id, last_seen, balance, total_steps, public_key, hardware_specs, region)
                                VALUES (?, ?, 0, 0, ?, ?, ?)
                                ON CONFLICT(worker_id) DO UPDATE SET
                                last_seen=excluded.last_seen,
                                public_key=excluded.public_key,
                                hardware_specs=excluded.hardware_specs,
                                region=excluded.region
                            """
                        cur.execute(query, params)

                # Always update credit/activity if amount/steps are provided, 
                # OR if no public_key was provided (simple heartbeat)
                if amount > 0 or steps_inc > 0 or not public_key:
                    cur.execute(self._fix_query("UPDATE workers SET last_seen=%s, balance=balance+%s, total_steps=total_steps+%s WHERE worker_id=%s"),
                                (time.time(), amount, steps_inc, wid))
                    
                    if amount > 0:
                        cur.execute(self._fix_query("SELECT owner_wallet_id FROM workers WHERE worker_id=%s"), (wid,))
                        res = cur.fetchone()
                        if res and res['owner_wallet_id']:
                            owner_wallet = res['owner_wallet_id']
                            # Record transaction for audit trail (earnings stay in workers.balance only)
                            cur.execute(self._fix_query(
                                "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
                            ), (owner_wallet, amount, time.time(), f"Worker earnings (worker: {wid[:12]})"))
        except Exception as e:
            print(f"[DB] Update Worker Error: {e}")

    def update_worker_heartbeat(self, worker_id, hardware_specs=None, region=None):
        """Update worker last_seen timestamp (and optionally hardware/region)."""
        try:
            with self.get_cursor(commit=True) as cur:
                if hardware_specs:
                    cur.execute(self._fix_query(
                        "UPDATE workers SET last_seen=%s, hardware_specs=%s, region=COALESCE(%s, region) WHERE worker_id=%s"
                    ), (time.time(), hardware_specs, region, worker_id))
                else:
                    cur.execute(self._fix_query(
                        "UPDATE workers SET last_seen=%s WHERE worker_id=%s"
                    ), (time.time(), worker_id))
        except Exception as e:
            print(f"[DB] update_worker_heartbeat error: {e}")

    def get_active_workers(self, timeout: int = 300) -> List[Dict[str, Any]]:
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM workers WHERE last_seen > %s"), (time.time() - timeout,))
            return cur.fetchall()

    def get_worker(self, worker_id: str) -> Optional[Dict[str, Any]]:
        """Get a single worker by ID."""
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM workers WHERE worker_id=%s"), (worker_id,))
            return cur.fetchone()

    def get_all_workers(self):
        with self.get_cursor() as cur:
            cur.execute("SELECT * FROM workers ORDER BY last_seen DESC")
            return cur.fetchall()

    def get_active_workers_by_region(self, timeout=300):
        """Get active workers grouped by region."""
        workers = self.get_active_workers(timeout)
        by_region = {}
        for w in workers:
            r = w.get('region', 'GLOBAL') or 'GLOBAL'
            by_region.setdefault(r, []).append(w)
        return by_region

    def get_worker_balance_sum(self, owner_wallet_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT SUM(balance) as total FROM workers WHERE owner_wallet_id=%s"), (owner_wallet_id,))
            res = cur.fetchone()
            if self.type == "SQLITE" and res and 'total' in res and res['total'] is None: return 0.0 # SQLite SUM returns None for empty
            return res['total'] if res and res['total'] else 0.0

    def reset_worker_balance(self, owner_wallet_id):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"), (owner_wallet_id,))

    def create_withdrawal(self, wallet_id: str, address: str, amount: float, status: str = 'PENDING') -> None:
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) VALUES (%s, %s, %s, %s, %s)"),
                       (wallet_id, address, amount, status, time.time()))

    def get_user_withdrawals(self, wallet_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM withdrawals WHERE wallet_id=%s ORDER BY timestamp DESC"), (wallet_id,))
            return cur.fetchall()
            
    def get_pending_withdrawals(self) -> List[Dict[str, Any]]:
        with self.get_cursor() as cur:
            cur.execute("SELECT * FROM withdrawals WHERE status='PENDING'")
            return cur.fetchall()
            
    def update_withdrawal_status(self, id: int, status: str, tx_hash: Optional[str] = None) -> None:
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE withdrawals SET status=%s, tx_hash=%s WHERE id=%s"), (status, tx_hash, id))

    # --- Billing Plans ---
    def get_all_plans(self):
        with self.get_cursor() as cur:
            cur.execute("SELECT * FROM billing_plans WHERE active=1 ORDER BY price_monthly ASC")
            return cur.fetchall()
    
    def get_plan_by_id(self, plan_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM billing_plans WHERE id=%s"), (plan_id,))
            return cur.fetchone()
    
    def get_plan_by_name(self, name):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM billing_plans WHERE name=%s"), (name,))
            return cur.fetchone()

    # --- User Subscriptions ---
    def get_user_subscription(self, wallet_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("""
                SELECT s.*, p.name as plan_name, p.gpu_hours_included, p.price_per_extra_hour 
                FROM user_subscriptions s 
                JOIN billing_plans p ON s.plan_id = p.id 
                WHERE s.wallet_id=%s AND s.status='active'
            """), (wallet_id,))
            return cur.fetchone()
    
    def create_subscription(self, wallet_id, plan_id, stripe_customer_id=None, stripe_subscription_id=None):
        with self.get_cursor(commit=True) as cur:
            now = time.time()
            # Period end = 30 days from now
            period_end = now + (30 * 24 * 60 * 60)
            cur.execute(self._fix_query("""
                INSERT INTO user_subscriptions 
                (wallet_id, plan_id, stripe_customer_id, stripe_subscription_id, status, current_period_start, current_period_end, created_at)
                VALUES (%s, %s, %s, %s, 'active', %s, %s, %s)
            """), (wallet_id, plan_id, stripe_customer_id, stripe_subscription_id, now, period_end, now))
    
    def update_subscription_usage(self, wallet_id, gpu_hours_delta):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE user_subscriptions SET gpu_hours_used = gpu_hours_used + %s WHERE wallet_id=%s AND status='active'"), 
                       (gpu_hours_delta, wallet_id))
    
    def cancel_subscription(self, wallet_id):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE user_subscriptions SET status='canceled' WHERE wallet_id=%s"), (wallet_id,))

    def reset_subscription_period(self, wallet_id):
        """Reset GPU hours used and advance billing period (called on invoice.payment_succeeded)."""
        import time as _time
        now = _time.time()
        period_end = now + (30 * 24 * 60 * 60)
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query(
                "UPDATE user_subscriptions SET gpu_hours_used = 0, current_period_start = %s, current_period_end = %s WHERE wallet_id=%s AND status='active'"
            ), (now, period_end, wallet_id))

    def get_user_plan(self, wallet_id):
        """Get the billing plan details for a user's active subscription."""
        sub = self.get_user_subscription(wallet_id)
        if sub:
            plan_id = sub.get('plan_id')
            if plan_id:
                return self.get_plan_by_id(plan_id)
        return None

    def get_user_transactions(self, wallet_id, limit=50):
        """Get recent transactions for a user."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM transactions WHERE wallet_id=%s ORDER BY timestamp DESC LIMIT %s"
                ), (wallet_id, limit))
                rows = cur.fetchall()
                result = []
                for row in rows:
                    d = dict(row)
                    d['created_at'] = d.get('timestamp')
                    d['status'] = d.get('status', 'completed')
                    d['type'] = d.get('type', d.get('description', 'transaction'))
                    result.append(d)
                return result
        except Exception:
            return []

    def set_spending_limit(self, email, limit):
        """Set a user's spending limit by email."""
        try:
            with self.get_cursor(commit=True) as cur:
                try:
                    cur.execute(self._fix_query("ALTER TABLE users ADD COLUMN spending_limit REAL DEFAULT NULL"))
                except Exception:
                    pass
                cur.execute(self._fix_query("UPDATE users SET spending_limit=%s WHERE email=%s"), (limit, email))
                return True
        except Exception as e:
            print(f"[DB] Set Spending Limit Error: {e}")
            return False

    def get_subscription_by_stripe_id(self, stripe_subscription_id):
        """Get subscription by Stripe subscription ID."""
        with self.get_cursor() as cur:
            cur.execute(self._fix_query(
                "SELECT * FROM user_subscriptions WHERE stripe_subscription_id=%s"
            ), (stripe_subscription_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def reset_gpu_hours(self, wallet_id):
        """Reset GPU hours used to 0 for new billing period."""
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query(
                "UPDATE user_subscriptions SET gpu_hours_used=0 WHERE wallet_id=%s AND status='active'"
            ), (wallet_id,))

    # --- Inference Mesh Columns & Tables ---

    def _ensure_inference_columns(self, cur):
        """Ensure inference mesh columns exist on workers table."""
        for col, col_type, default in [
            ('worker_mode', 'TEXT', "'training'"),
            ('inference_port', 'INTEGER', 'NULL'),
            ('inference_models', 'TEXT', 'NULL'),
            ('inference_capacity', 'REAL', '0.0'),
        ]:
            try:
                cur.execute(self._fix_query(
                    f"ALTER TABLE workers ADD COLUMN {col} {col_type} DEFAULT {default}"
                ))
            except Exception:
                pass

    def _ensure_inference_tables(self, cur):
        """Create inference mesh tables if they don't exist."""
        cur.execute(self._fix_query("""
            CREATE TABLE IF NOT EXISTS inference_deployments (
                model_id TEXT PRIMARY KEY,
                model_path TEXT,
                model_size_params REAL DEFAULT 0,
                quantization TEXT DEFAULT 'none',
                worker_ids TEXT DEFAULT '[]',
                status TEXT DEFAULT 'pending',
                created_at REAL,
                owner_wallet_id TEXT,
                config TEXT DEFAULT '{}'
            )
        """))
        cur.execute(self._fix_query("""
            CREATE TABLE IF NOT EXISTS inference_usage (
                id %s,
                wallet_id TEXT,
                model_id TEXT,
                prompt_tokens INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                cost REAL DEFAULT 0.0,
                worker_id TEXT,
                latency_ms REAL DEFAULT 0.0,
                cached INTEGER DEFAULT 0,
                timestamp REAL
            )
        """ % ("SERIAL PRIMARY KEY" if self.type == "POSTGRES" else "INTEGER PRIMARY KEY AUTOINCREMENT")))

    def init_inference_mesh(self):
        """Initialize inference mesh schema (safe to call multiple times)."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_inference_columns(cur)
                self._ensure_inference_tables(cur)
        except Exception as e:
            print(f"[DB] Inference mesh schema init error: {e}")

    # --- Inference Mesh DB Methods ---

    def get_inference_workers(self, timeout=300):
        """Get workers configured for inference, seen within timeout."""
        try:
            with self.get_cursor() as cur:
                self._ensure_inference_columns(cur)
                cur.execute(self._fix_query(
                    "SELECT * FROM workers WHERE worker_mode IN ('inference','both') AND last_seen > %s"
                ), (time.time() - timeout,))
                return cur.fetchall()
        except Exception as e:
            print(f"[DB] get_inference_workers error: {e}")
            return []

    def get_inference_workers_for_model(self, model_id, timeout=300):
        """Get active inference workers that have a specific model loaded."""
        try:
            with self.get_cursor() as cur:
                self._ensure_inference_columns(cur)
                cur.execute(self._fix_query(
                    "SELECT * FROM workers WHERE worker_mode IN ('inference','both') AND last_seen > %s AND inference_models LIKE %s"
                ), (time.time() - timeout, f'%"{model_id}"%'))
                return cur.fetchall()
        except Exception as e:
            print(f"[DB] get_inference_workers_for_model error: {e}")
            return []

    def update_worker_inference_info(self, worker_id, worker_mode, inference_port=None, inference_models=None, inference_capacity=0.0):
        """Update worker's inference capability fields."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_inference_columns(cur)
                cur.execute(self._fix_query(
                    "UPDATE workers SET worker_mode=%s, inference_port=%s, inference_models=%s, inference_capacity=%s WHERE worker_id=%s"
                ), (worker_mode, inference_port,
                    json.dumps(inference_models) if inference_models else None,
                    inference_capacity, worker_id))
        except Exception as e:
            print(f"[DB] update_worker_inference_info error: {e}")

    def record_inference_usage(self, wallet_id, model_id, prompt_tokens, completion_tokens, cost, worker_id=None, latency_ms=0.0, cached=False):
        """Record a single inference request for billing audit."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_inference_tables(cur)
                cur.execute(self._fix_query("""
                    INSERT INTO inference_usage (wallet_id, model_id, prompt_tokens, completion_tokens, total_tokens, cost, worker_id, latency_ms, cached, timestamp)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """), (wallet_id, model_id, prompt_tokens, completion_tokens,
                       prompt_tokens + completion_tokens, cost, worker_id,
                       latency_ms, 1 if cached else 0, time.time()))
        except Exception as e:
            print(f"[DB] record_inference_usage error: {e}")

    def deploy_model_to_mesh(self, model_id, model_path, owner_wallet_id, worker_ids=None, model_size_params=0, quantization='none', config=None):
        """Create or update an inference deployment record."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_inference_tables(cur)
                cur.execute(self._fix_query("""
                    INSERT INTO inference_deployments (model_id, model_path, model_size_params, quantization, worker_ids, status, created_at, owner_wallet_id, config)
                    VALUES (%s, %s, %s, %s, %s, 'deploying', %s, %s, %s)
                """), (model_id, model_path, model_size_params, quantization,
                       json.dumps(worker_ids or []), time.time(), owner_wallet_id,
                       json.dumps(config or {})))
                return True
        except Exception as e:
            # May already exist — try update
            try:
                with self.get_cursor(commit=True) as cur:
                    cur.execute(self._fix_query(
                        "UPDATE inference_deployments SET model_path=%s, worker_ids=%s, status='deploying', config=%s WHERE model_id=%s"
                    ), (model_path, json.dumps(worker_ids or []), json.dumps(config or {}), model_id))
                    return True
            except Exception as e2:
                print(f"[DB] deploy_model_to_mesh error: {e2}")
                return False

    def get_inference_deployment(self, model_id):
        """Get a single deployment by model_id."""
        try:
            with self.get_cursor() as cur:
                self._ensure_inference_tables(cur)
                cur.execute(self._fix_query(
                    "SELECT * FROM inference_deployments WHERE model_id=%s"
                ), (model_id,))
                return cur.fetchone()
        except Exception as e:
            print(f"[DB] get_inference_deployment error: {e}")
            return None

    def get_all_inference_deployments(self):
        """Get all inference deployments."""
        try:
            with self.get_cursor() as cur:
                self._ensure_inference_tables(cur)
                cur.execute("SELECT * FROM inference_deployments ORDER BY created_at DESC")
                return cur.fetchall()
        except Exception as e:
            print(f"[DB] get_all_inference_deployments error: {e}")
            return []

    def update_inference_deployment_status(self, model_id, status, worker_ids=None):
        """Update deployment status and optionally worker list."""
        try:
            with self.get_cursor(commit=True) as cur:
                if worker_ids is not None:
                    cur.execute(self._fix_query(
                        "UPDATE inference_deployments SET status=%s, worker_ids=%s WHERE model_id=%s"
                    ), (status, json.dumps(worker_ids), model_id))
                else:
                    cur.execute(self._fix_query(
                        "UPDATE inference_deployments SET status=%s WHERE model_id=%s"
                    ), (status, model_id))
        except Exception as e:
            print(f"[DB] update_inference_deployment_status error: {e}")

    def delete_inference_deployment(self, model_id):
        """Remove an inference deployment."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "DELETE FROM inference_deployments WHERE model_id=%s"
                ), (model_id,))
        except Exception as e:
            print(f"[DB] delete_inference_deployment error: {e}")

    def get_inference_usage_stats(self, wallet_id=None, since=None):
        """Get aggregated inference usage stats."""
        try:
            with self.get_cursor() as cur:
                self._ensure_inference_tables(cur)
                conditions = []
                params = []
                if wallet_id:
                    conditions.append("wallet_id=%s")
                    params.append(wallet_id)
                if since:
                    conditions.append("timestamp>%s")
                    params.append(since)
                where = " WHERE " + " AND ".join(conditions) if conditions else ""
                cur.execute(self._fix_query(f"""
                    SELECT COUNT(*) as requests, COALESCE(SUM(total_tokens),0) as total_tokens,
                           COALESCE(SUM(cost),0) as total_cost, COALESCE(AVG(latency_ms),0) as avg_latency
                    FROM inference_usage{where}
                """), tuple(params))
                return cur.fetchone()
        except Exception as e:
            print(f"[DB] get_inference_usage_stats error: {e}")
            return {'requests': 0, 'total_tokens': 0, 'total_cost': 0, 'avg_latency': 0}

    # --- WebGPU Browser Workers ---

    def _ensure_webgpu_tables(self, cur):
        """Create WebGPU browser worker tables if they don't exist."""
        cur.execute(self._fix_query("""
            CREATE TABLE IF NOT EXISTS web_workers (
                worker_id TEXT PRIMARY KEY,
                wallet_id TEXT,
                user_agent TEXT,
                gpu_vendor TEXT,
                gpu_renderer TEXT,
                gpu_tier TEXT DEFAULT 'cpu',
                max_buffer_mb INTEGER DEFAULT 256,
                capabilities TEXT DEFAULT '{}',
                total_earnings REAL DEFAULT 0.0,
                tasks_completed INTEGER DEFAULT 0,
                tasks_failed INTEGER DEFAULT 0,
                total_tokens_processed INTEGER DEFAULT 0,
                total_flops REAL DEFAULT 0.0,
                connected_at REAL,
                last_heartbeat REAL,
                session_active INTEGER DEFAULT 1
            )
        """))
        cur.execute(self._fix_query("""
            CREATE TABLE IF NOT EXISTS web_worker_tasks (
                id %s,
                worker_id TEXT,
                task_type TEXT,
                model_id TEXT,
                status TEXT DEFAULT 'pending',
                payload TEXT,
                result TEXT,
                tokens_processed INTEGER DEFAULT 0,
                latency_ms REAL DEFAULT 0.0,
                earned REAL DEFAULT 0.0,
                created_at REAL,
                completed_at REAL
            )
        """ % ("SERIAL PRIMARY KEY" if self.type == "POSTGRES" else "INTEGER PRIMARY KEY AUTOINCREMENT")))

    def init_swarm_allocator(self):
        """Initialize SwarmAllocator schema (safe to call multiple times)."""
        try:
            with self.get_cursor(commit=True) as cur:
                auto_pk = "SERIAL PRIMARY KEY" if self.type == "POSTGRES" else "INTEGER PRIMARY KEY AUTOINCREMENT"

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS worker_allocations (
                        worker_id TEXT PRIMARY KEY,
                        current_role TEXT DEFAULT 'standby',
                        assigned_role TEXT DEFAULT 'standby',
                        transition_state TEXT DEFAULT 'stable',
                        fitness_scores TEXT,
                        last_assignment_ts REAL DEFAULT 0,
                        drain_deadline REAL DEFAULT 0,
                        idle_since REAL
                    )
                """)

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS allocation_history (
                        id %s,
                        worker_id TEXT,
                        old_role TEXT,
                        new_role TEXT,
                        reason TEXT,
                        timestamp REAL
                    )
                """ % auto_pk)

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS demand_snapshots (
                        id %s,
                        timestamp REAL,
                        training_demand REAL DEFAULT 0,
                        inference_demand REAL DEFAULT 0,
                        aggregation_demand REAL DEFAULT 0,
                        validation_demand REAL DEFAULT 0,
                        preprocessing_demand REAL DEFAULT 0,
                        total_workers INTEGER DEFAULT 0,
                        utilization REAL DEFAULT 0
                    )
                """ % auto_pk)

            print("[DB] SwarmAllocator schema initialized (3 tables)")
        except Exception as e:
            print(f"[DB] SwarmAllocator schema init error: {e}")

    def init_webgpu_schema(self):
        """Initialize WebGPU browser worker schema (safe to call multiple times)."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_webgpu_tables(cur)
        except Exception as e:
            print(f"[DB] WebGPU schema init error: {e}")

    def register_web_worker(self, worker_id, wallet_id=None, user_agent=None, gpu_vendor=None,
                            gpu_renderer=None, gpu_tier='cpu', max_buffer_mb=256, capabilities=None):
        """Register or re-register a browser-based WebGPU worker."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_webgpu_tables(cur)
                now = time.time()
                # Upsert: try insert, on conflict update
                cur.execute(self._fix_query(
                    "SELECT worker_id FROM web_workers WHERE worker_id=%s"
                ), (worker_id,))
                if cur.fetchone():
                    cur.execute(self._fix_query("""
                        UPDATE web_workers SET wallet_id=%s, user_agent=%s, gpu_vendor=%s,
                        gpu_renderer=%s, gpu_tier=%s, max_buffer_mb=%s, capabilities=%s,
                        last_heartbeat=%s, session_active=1 WHERE worker_id=%s
                    """), (wallet_id, user_agent, gpu_vendor, gpu_renderer, gpu_tier,
                           max_buffer_mb, json.dumps(capabilities or {}), now, worker_id))
                else:
                    cur.execute(self._fix_query("""
                        INSERT INTO web_workers (worker_id, wallet_id, user_agent, gpu_vendor,
                        gpu_renderer, gpu_tier, max_buffer_mb, capabilities, connected_at, last_heartbeat, session_active)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
                    """), (worker_id, wallet_id, user_agent, gpu_vendor, gpu_renderer,
                           gpu_tier, max_buffer_mb, json.dumps(capabilities or {}), now, now))
                return True
        except Exception as e:
            print(f"[DB] register_web_worker error: {e}")
            return False

    def web_worker_heartbeat(self, worker_id):
        """Update web worker's last heartbeat timestamp."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE web_workers SET last_heartbeat=%s WHERE worker_id=%s"
                ), (time.time(), worker_id))
        except Exception:
            pass

    def web_worker_disconnect(self, worker_id):
        """Mark a web worker session as inactive."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE web_workers SET session_active=0 WHERE worker_id=%s"
                ), (worker_id,))
        except Exception:
            pass

    def get_active_web_workers(self, timeout=30):
        """Get all active web workers with recent heartbeat."""
        try:
            with self.get_cursor() as cur:
                self._ensure_webgpu_tables(cur)
                cur.execute(self._fix_query(
                    "SELECT * FROM web_workers WHERE session_active=1 AND last_heartbeat > %s"
                ), (time.time() - timeout,))
                return cur.fetchall()
        except Exception as e:
            print(f"[DB] get_active_web_workers error: {e}")
            return []

    def get_web_worker(self, worker_id):
        """Get a single web worker by ID."""
        try:
            with self.get_cursor() as cur:
                self._ensure_webgpu_tables(cur)
                cur.execute(self._fix_query(
                    "SELECT * FROM web_workers WHERE worker_id=%s"
                ), (worker_id,))
                return cur.fetchone()
        except Exception:
            return None

    def create_web_worker_task(self, worker_id, task_type, model_id=None, payload=None):
        """Create a task for a browser worker. Returns task_id."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_webgpu_tables(cur)
                now = time.time()
                cur.execute(self._fix_query("""
                    INSERT INTO web_worker_tasks (worker_id, task_type, model_id, status, payload, created_at)
                    VALUES (%s, %s, %s, 'assigned', %s, %s)
                """), (worker_id, task_type, model_id, json.dumps(payload or {}), now))
                # Get the inserted ID
                if self.type == "POSTGRES":
                    cur.execute("SELECT lastval()")
                else:
                    cur.execute("SELECT last_insert_rowid()")
                row = cur.fetchone()
                return row[0] if row else row.get('lastval', None) if isinstance(row, dict) else None
        except Exception as e:
            print(f"[DB] create_web_worker_task error: {e}")
            return None

    def complete_web_worker_task(self, task_id, worker_id, result=None, tokens_processed=0, latency_ms=0.0, earned=0.0):
        """Mark a web worker task as completed and credit earnings."""
        try:
            with self.get_cursor(commit=True) as cur:
                now = time.time()
                cur.execute(self._fix_query("""
                    UPDATE web_worker_tasks SET status='completed', result=%s, tokens_processed=%s,
                    latency_ms=%s, earned=%s, completed_at=%s WHERE id=%s AND worker_id=%s
                """), (json.dumps(result) if result else None, tokens_processed, latency_ms, earned, now, task_id, worker_id))
                # Update worker stats
                cur.execute(self._fix_query("""
                    UPDATE web_workers SET tasks_completed = tasks_completed + 1,
                    total_earnings = total_earnings + %s,
                    total_tokens_processed = total_tokens_processed + %s
                    WHERE worker_id=%s
                """), (earned, tokens_processed, worker_id))
        except Exception as e:
            print(f"[DB] complete_web_worker_task error: {e}")

    def get_web_worker_earnings(self, worker_id):
        """Get earnings summary for a web worker."""
        try:
            with self.get_cursor() as cur:
                self._ensure_webgpu_tables(cur)
                cur.execute(self._fix_query(
                    "SELECT total_earnings, tasks_completed, total_tokens_processed FROM web_workers WHERE worker_id=%s"
                ), (worker_id,))
                return cur.fetchone()
        except Exception:
            return None

    def get_web_worker_stats(self):
        """Get aggregate stats across all web workers."""
        try:
            with self.get_cursor() as cur:
                self._ensure_webgpu_tables(cur)
                cur.execute(self._fix_query("""
                    SELECT COUNT(*) as total_workers,
                           SUM(CASE WHEN session_active=1 AND last_heartbeat > %s THEN 1 ELSE 0 END) as active_workers,
                           COALESCE(SUM(total_earnings), 0) as total_paid,
                           COALESCE(SUM(tasks_completed), 0) as total_tasks,
                           COALESCE(SUM(total_tokens_processed), 0) as total_tokens
                    FROM web_workers
                """), (time.time() - 30,))
                return cur.fetchone()
        except Exception as e:
            print(f"[DB] get_web_worker_stats error: {e}")
            return None

    def get_inference_usage_daily(self, wallet_id, days=30):
        """Aggregate inference_usage by day for chart data."""
        try:
            since = time.time() - days * 86400
            with self.get_cursor() as cur:
                self._ensure_inference_tables(cur)
                if self.type == "POSTGRES":
                    date_expr = "to_char(to_timestamp(timestamp), 'YYYY-MM-DD')"
                else:
                    date_expr = "date(timestamp, 'unixepoch')"
                cur.execute(self._fix_query(f"""
                    SELECT {date_expr} as day,
                           COUNT(*) as requests,
                           COALESCE(SUM(prompt_tokens),0) as prompt_tokens,
                           COALESCE(SUM(completion_tokens),0) as completion_tokens,
                           COALESCE(SUM(cost),0) as cost,
                           COALESCE(AVG(latency_ms),0) as avg_latency,
                           COALESCE(SUM(cached),0) as cache_hits
                    FROM inference_usage
                    WHERE wallet_id=%s AND timestamp>%s
                    GROUP BY {date_expr}
                    ORDER BY day
                """), (wallet_id, since))
                rows = cur.fetchall()
                return [dict(r) if hasattr(r, 'keys') else {
                    "day": r[0], "requests": r[1], "prompt_tokens": r[2],
                    "completion_tokens": r[3], "cost": r[4],
                    "avg_latency": r[5], "cache_hits": r[6],
                } for r in rows]
        except Exception as e:
            print(f"[DB] get_inference_usage_daily error: {e}")
            return []

    def get_inference_usage_by_model(self, wallet_id, since=None):
        """Get per-model usage breakdown."""
        try:
            since = since or (time.time() - 30 * 86400)
            with self.get_cursor() as cur:
                self._ensure_inference_tables(cur)
                cur.execute(self._fix_query("""
                    SELECT model_id,
                           COUNT(*) as requests,
                           COALESCE(SUM(total_tokens),0) as tokens,
                           COALESCE(SUM(cost),0) as cost,
                           COALESCE(AVG(latency_ms),0) as avg_latency
                    FROM inference_usage
                    WHERE wallet_id=%s AND timestamp>%s
                    GROUP BY model_id
                    ORDER BY cost DESC
                """), (wallet_id, since))
                rows = cur.fetchall()
                return [dict(r) if hasattr(r, 'keys') else {
                    "model_id": r[0], "requests": r[1], "tokens": r[2],
                    "cost": r[3], "avg_latency": r[4],
                } for r in rows]
        except Exception as e:
            print(f"[DB] get_inference_usage_by_model error: {e}")
            return []

    def get_inference_cache_hit_rate(self, wallet_id, since=None):
        """Get cache hit rate for a wallet."""
        try:
            since = since or (time.time() - 30 * 86400)
            with self.get_cursor() as cur:
                self._ensure_inference_tables(cur)
                cur.execute(self._fix_query("""
                    SELECT COUNT(*) as total, COALESCE(SUM(cached),0) as hits
                    FROM inference_usage
                    WHERE wallet_id=%s AND timestamp>%s
                """), (wallet_id, since))
                row = cur.fetchone()
                if row:
                    total = row[0] if isinstance(row, (list, tuple)) else row.get("total", 0)
                    hits = row[1] if isinstance(row, (list, tuple)) else row.get("hits", 0)
                    return hits / total if total > 0 else 0.0
                return 0.0
        except Exception as e:
            print(f"[DB] get_inference_cache_hit_rate error: {e}")
            return 0.0

    # --- Stripe Payment Method Storage ---

    def _ensure_payment_columns(self, cur):
        """Ensure stripe columns exist on users table."""
        for col, default in [
            ('stripe_customer_id', 'NULL'),
            ('payment_method_id', 'NULL'),
            ('card_brand', 'NULL'),
            ('card_last4', 'NULL'),
            ('card_exp_month', '0'),
            ('card_exp_year', '0'),
        ]:
            try:
                cur.execute(self._fix_query(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT {default}"))
            except Exception:
                pass

    def get_stripe_customer_id(self, wallet_id):
        """Get the Stripe customer_id for a user."""
        try:
            with self.get_cursor() as cur:
                self._ensure_payment_columns(cur)
                cur.execute(self._fix_query(
                    "SELECT stripe_customer_id FROM users WHERE wallet_id=%s"
                ), (wallet_id,))
                row = cur.fetchone()
                if row:
                    return row.get('stripe_customer_id') or row.get(0)
        except Exception:
            pass
        return None

    def set_stripe_customer_id(self, wallet_id, customer_id):
        """Set the Stripe customer_id for a user."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_payment_columns(cur)
                cur.execute(self._fix_query(
                    "UPDATE users SET stripe_customer_id=%s WHERE wallet_id=%s"
                ), (customer_id, wallet_id))
        except Exception as e:
            print(f"[DB] Set Stripe Customer Error: {e}")

    def save_payment_method(self, wallet_id, pm_data):
        """Save card payment method details for a user."""
        try:
            with self.get_cursor(commit=True) as cur:
                self._ensure_payment_columns(cur)
                cur.execute(self._fix_query("""
                    UPDATE users SET
                        payment_method_id=%s,
                        card_brand=%s,
                        card_last4=%s,
                        card_exp_month=%s,
                        card_exp_year=%s
                    WHERE wallet_id=%s
                """), (
                    pm_data['payment_method_id'],
                    pm_data['brand'],
                    pm_data['last4'],
                    str(pm_data['exp_month']),
                    str(pm_data['exp_year']),
                    wallet_id,
                ))
        except Exception as e:
            print(f"[DB] Save Payment Method Error: {e}")

    def get_payment_method(self, wallet_id):
        """Get the saved payment method for a user."""
        try:
            with self.get_cursor() as cur:
                self._ensure_payment_columns(cur)
                cur.execute(self._fix_query(
                    "SELECT payment_method_id, card_brand, card_last4, card_exp_month, card_exp_year FROM users WHERE wallet_id=%s"
                ), (wallet_id,))
                row = cur.fetchone()
                if row and row.get('payment_method_id'):
                    return {
                        'payment_method_id': row['payment_method_id'],
                        'brand': row.get('card_brand', ''),
                        'last4': row.get('card_last4', ''),
                        'exp_month': int(row.get('card_exp_month', 0) or 0),
                        'exp_year': int(row.get('card_exp_year', 0) or 0),
                    }
        except Exception:
            pass
        return None

    def delete_payment_method(self, wallet_id):
        """Remove saved payment method."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("""
                    UPDATE users SET payment_method_id=NULL, card_brand=NULL,
                    card_last4=NULL, card_exp_month=NULL, card_exp_year=NULL
                    WHERE wallet_id=%s
                """), (wallet_id,))
        except Exception as e:
            print(f"[DB] Delete Payment Method Error: {e}")

    def add_user_balance(self, wallet_id, amount):
        """Add credits to user balance."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE users SET balance = balance + %s WHERE wallet_id=%s"
                ), (amount, wallet_id))
        except Exception as e:
            print(f"[DB] Add Balance Error: {e}")

    def record_transaction(self, wallet_id, amount, description, status='completed'):
        """Record a transaction in the transactions table."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
                ), (wallet_id, amount, time.time(), description))
        except Exception as e:
            print(f"[DB] Record Transaction Error: {e}")

    def create_notification(self, user_id, title, message, type="info"):
        """Create a notification for a user."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO notifications (user_id, title, message, type, created_at, is_read) VALUES (%s, %s, %s, %s, %s, 0)"
                ), (user_id, title, message, type, time.time()))
        except Exception:
            pass  # Notifications table may not exist yet

    # --- Client Jobs ---
    def create_client_job(self, job_id: str, wallet_id: str, model: str, dataset: str, preset: str, epochs: int, batch_size: int, learning_rate: float, training_params: Optional[Dict] = None) -> None:
        with self.get_cursor(commit=True) as cur:
            # Store training_params as JSON string if provided
            params_json = json.dumps(training_params) if training_params else None
            
            cur.execute(self._fix_query("""
                INSERT INTO client_jobs 
                (job_id, wallet_id, model, dataset, preset, epochs, batch_size, learning_rate, training_params, status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', %s)
            """), (job_id, wallet_id, model, dataset, preset, epochs, batch_size, learning_rate, params_json, time.time()))
    
    def get_client_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM client_jobs WHERE job_id=%s"), (job_id,))
            job = cur.fetchone()
            if job and job.get('training_params') and isinstance(job['training_params'], str):
                try:
                    job['training_params'] = json.loads(job['training_params'])
                except Exception:
                    pass
            return job
    
    def delete_client_job(self, job_id: str) -> None:
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("DELETE FROM client_jobs WHERE job_id=%s"), (job_id,))

    def get_user_jobs(self, wallet_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM client_jobs WHERE wallet_id=%s ORDER BY created_at DESC LIMIT %s"), (wallet_id, limit))
            return cur.fetchall()

    def get_active_client_jobs(self):
        """Get all non-terminal client jobs for restoration on startup."""
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM client_jobs WHERE status IN ('PENDING', 'QUEUED', 'ACTIVE', 'RUNNING') ORDER BY created_at ASC"))
            jobs = cur.fetchall()
            for job in jobs:
                if job.get('training_params') and isinstance(job['training_params'], str):
                    try:
                        job['training_params'] = json.loads(job['training_params'])
                    except Exception:
                        pass
            return jobs
    
    def update_job_status(self, job_id: str, status: str, progress: Optional[int] = None, current_loss: Optional[float] = None, error_message: Optional[str] = None) -> None:
        with self.get_cursor(commit=True) as cur:
            updates = ["status=%s"]
            params = [status]
            
            if progress is not None:
                updates.append("progress=%s")
                params.append(progress)
            if current_loss is not None:
                updates.append("current_loss=%s")
                params.append(current_loss)
            if error_message is not None:
                updates.append("error_message=%s")
                params.append(error_message)
            if status == 'ACTIVE':
                updates.append("started_at=%s")
                params.append(time.time())
            if status == 'COMPLETED' or status == 'FAILED':
                updates.append("completed_at=%s")
                params.append(time.time())
            
            params.append(job_id)
            query = f"UPDATE client_jobs SET {', '.join(updates)} WHERE job_id=%s"
            cur.execute(self._fix_query(query), tuple(params))
    
    def update_job_output(self, job_id, output_path, gpu_hours_used):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE client_jobs SET output_path=%s, gpu_hours_used=%s WHERE job_id=%s"), 
                       (output_path, gpu_hours_used, job_id))

    # --- Job Logs ---
    def add_job_log(self, job_id, message):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("INSERT INTO job_logs (job_id, timestamp, message) VALUES (%s, %s, %s)"),
                       (job_id, time.time(), message))
    
    def get_job_logs(self, job_id, limit=100):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM job_logs WHERE job_id=%s ORDER BY timestamp DESC LIMIT %s"), (job_id, limit))
            return cur.fetchall()

    # --- User Management ---
    def delete_all_users(self):
        """Delete all users from the database. Use with caution!"""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute("DELETE FROM users")
                cur.execute("DELETE FROM user_subscriptions")
                print("[DB] 🗑️ All users deleted.")
                return True
        except Exception as e:
            print(f"[DB] Delete Users Error: {e}")
            return False

    def verify_user_by_code(self, email, code):
        """Verify user email by 6-digit code. Returns True if successful."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM users WHERE email=%s AND verification_token=%s"), (email, code))
                user = cur.fetchone()
                if user:
                    cur.execute(self._fix_query("UPDATE users SET email_verified=1, verification_token=NULL WHERE email=%s"), (email,))
                    return True
            return False
        except Exception as e:
            print(f"[DB] Verify Code Error: {e}")
            return False

    # ==================== API KEYS ====================

    def create_api_key(self, key_hash: str, key_prefix: str, user_email: str, wallet_id: str, name: str, permissions: str = 'read,write', expires_at: Optional[float] = None, key_value: Optional[str] = None) -> bool:
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO api_keys (key_hash, key_prefix, user_email, wallet_id, name, permissions, created_at, expires_at, key_value) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                ), (key_hash, key_prefix, user_email, wallet_id, name, permissions, time.time(), expires_at, key_value))
            return True
        except Exception as e:
            print(f"[DB] Create API Key Error: {e}")
            return False

    def get_api_key_by_hash(self, key_hash: str) -> Optional[Dict[str, Any]]:
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM api_keys WHERE key_hash=%s AND is_active=1"
                ), (key_hash,))
                key = cur.fetchone()
            if key:
                # Update last_used in a separate cursor context
                with self.get_cursor(commit=True) as cur2:
                    cur2.execute(self._fix_query(
                        "UPDATE api_keys SET last_used=%s WHERE key_hash=%s"
                    ), (time.time(), key_hash))
            return key
        except Exception as e:
            print(f"[DB] Get API Key Error: {e}")
            return None

    def get_user_api_keys(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT id, key_prefix, key_value, name, permissions, created_at, expires_at, last_used, is_active FROM api_keys WHERE wallet_id=%s ORDER BY created_at DESC"
                ), (wallet_id,))
                return cur.fetchall() or []
        except Exception as e:
            print(f"[DB] Get User API Keys Error: {e}")
            return []

    def delete_api_key(self, key_id: int, wallet_id: str) -> bool:
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE api_keys SET is_active=0 WHERE id=%s AND wallet_id=%s"
                ), (key_id, wallet_id))
            return True
        except Exception as e:
            print(f"[DB] Delete API Key Error: {e}")
            return False

    # ==================== NOTIFICATIONS ====================

    def add_notification(self, user_email, wallet_id, ntype, title, message, metadata=None):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO notifications (user_email, wallet_id, type, title, message, created_at, metadata) VALUES (%s, %s, %s, %s, %s, %s, %s)"
                ), (user_email, wallet_id, ntype, title, message, time.time(), json.dumps(metadata) if metadata else None))
            return True
        except Exception as e:
            print(f"[DB] Add Notification Error: {e}")
            return False

    def get_notifications(self, wallet_id, unread_only=False, limit=50):
        try:
            with self.get_cursor() as cur:
                if unread_only:
                    cur.execute(self._fix_query(
                        "SELECT * FROM notifications WHERE wallet_id=%s AND read=0 ORDER BY created_at DESC LIMIT %s"
                    ), (wallet_id, limit))
                else:
                    cur.execute(self._fix_query(
                        "SELECT * FROM notifications WHERE wallet_id=%s ORDER BY created_at DESC LIMIT %s"
                    ), (wallet_id, limit))
                return cur.fetchall() or []
        except Exception as e:
            print(f"[DB] Get Notifications Error: {e}")
            return []

    def mark_notification_read(self, notification_id, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE notifications SET read=1 WHERE id=%s AND wallet_id=%s"
                ), (notification_id, wallet_id))
            return True
        except Exception as e:
            return False

    def mark_all_notifications_read(self, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE notifications SET read=1 WHERE wallet_id=%s AND read=0"
                ), (wallet_id,))
            return True
        except Exception:
            return False

    def count_unread_notifications(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT COUNT(*) as cnt FROM notifications WHERE wallet_id=%s AND read=0"
                ), (wallet_id,))
                res = cur.fetchone()
                return res['cnt'] if res else 0
        except Exception:
            return 0

    # ==================== WEBHOOKS ====================

    def create_webhook(self, wallet_id, url, events, secret):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO webhooks (wallet_id, url, events, secret, created_at) VALUES (%s, %s, %s, %s, %s)"
                ), (wallet_id, url, events, secret, time.time()))
            return True
        except Exception as e:
            print(f"[DB] Create Webhook Error: {e}")
            return False

    def get_webhooks(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM webhooks WHERE wallet_id=%s AND is_active=1"
                ), (wallet_id,))
                return cur.fetchall() or []
        except Exception:
            return []

    def delete_webhook(self, webhook_id, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE webhooks SET is_active=0 WHERE id=%s AND wallet_id=%s"
                ), (webhook_id, wallet_id))
            return True
        except Exception:
            return False

    # ─── Cloud Accounts ──────────────────────────────────────────

    def create_cloud_account(self, wallet_id, provider, label, encrypted_credentials, meta='{}'):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO cloud_accounts (wallet_id, provider, label, encrypted_credentials, meta, created_at) VALUES (%s, %s, %s, %s, %s, %s)"
                ), (wallet_id, provider, label, encrypted_credentials, meta, time.time()))
                if self.type == "POSTGRES":
                    cur.execute("SELECT lastval()")
                    return cur.fetchone()['lastval']
                else:
                    return cur.lastrowid
        except Exception as e:
            print(f"[DB] Create Cloud Account Error: {e}")
            return None

    def get_cloud_accounts(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT id, wallet_id, provider, label, meta, status, created_at FROM cloud_accounts WHERE wallet_id=%s AND is_active=1"
                ), (wallet_id,))
                return cur.fetchall() or []
        except Exception:
            return []

    def get_cloud_account(self, account_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM cloud_accounts WHERE id=%s AND wallet_id=%s AND is_active=1"
                ), (account_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_cloud_account_status(self, account_id, wallet_id, status):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE cloud_accounts SET status=%s WHERE id=%s AND wallet_id=%s AND is_active=1"
                ), (status, account_id, wallet_id))
            return True
        except Exception:
            return False

    def update_cloud_account_credentials(self, account_id, wallet_id, encrypted_credentials):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE cloud_accounts SET encrypted_credentials=%s WHERE id=%s AND wallet_id=%s AND is_active=1"
                ), (encrypted_credentials, account_id, wallet_id))
            return True
        except Exception:
            return False

    def delete_cloud_account(self, account_id, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE cloud_accounts SET is_active=0 WHERE id=%s AND wallet_id=%s"
                ), (account_id, wallet_id))
            return True
        except Exception:
            return False

    # ─── Experiments ─────────────────────────────────────────────

    def create_experiment(self, wallet_id, name, description='', tags='[]', config='{}', job_id=None):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO experiments (wallet_id, job_id, name, description, tags, config, status, created_at, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,'running',%s,%s)"
                ), (wallet_id, job_id, name, description, tags, config, now, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM experiments WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception as e:
            print(f"[DB] create_experiment error: {e}")
            return None

    def get_experiments(self, wallet_id, limit=50):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM experiments WHERE wallet_id=%s ORDER BY created_at DESC LIMIT %s"
                ), (wallet_id, limit))
                return cur.fetchall()
        except Exception:
            return []

    def get_experiment(self, experiment_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM experiments WHERE id=%s AND wallet_id=%s"
                ), (experiment_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_experiment(self, experiment_id, wallet_id, **kwargs):
        try:
            sets = []
            vals = []
            for k, v in kwargs.items():
                if k in ('name', 'description', 'tags', 'status', 'metrics', 'config'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            sets.append("updated_at=%s")
            vals.append(time.time())
            vals.extend([experiment_id, wallet_id])
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE experiments SET {','.join(sets)} WHERE id=%s AND wallet_id=%s"
                ), vals)
            return True
        except Exception:
            return False

    def log_experiment_metrics(self, experiment_id, step, metrics_json):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO experiment_metrics (experiment_id, step, metrics, created_at) VALUES (%s,%s,%s,%s)"
                ), (experiment_id, step, metrics_json, time.time()))
            return True
        except Exception:
            return False

    def get_experiment_metrics(self, experiment_id, limit=1000):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM experiment_metrics WHERE experiment_id=%s ORDER BY step ASC LIMIT %s"
                ), (experiment_id, limit))
                return cur.fetchall()
        except Exception:
            return []

    # ─── Hyperparameter Tuning ───────────────────────────────────

    def create_tuning_job(self, wallet_id, name, base_model, dataset, search_space, strategy='bayesian', max_trials=20):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO tuning_jobs (wallet_id, name, base_model, dataset, search_space, strategy, max_trials, status, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,'running',%s)"
                ), (wallet_id, name, base_model, dataset, search_space, strategy, max_trials, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM tuning_jobs WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception as e:
            print(f"[DB] create_tuning_job error: {e}")
            return None

    def get_tuning_jobs(self, wallet_id, limit=50):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM tuning_jobs WHERE wallet_id=%s ORDER BY created_at DESC LIMIT %s"
                ), (wallet_id, limit))
                return cur.fetchall()
        except Exception:
            return []

    def get_tuning_job(self, job_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM tuning_jobs WHERE id=%s AND wallet_id=%s"
                ), (job_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_tuning_job(self, job_id, wallet_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('status', 'best_trial', 'completed_at'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            vals.extend([job_id, wallet_id])
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE tuning_jobs SET {','.join(sets)} WHERE id=%s AND wallet_id=%s"
                ), vals)
            return True
        except Exception:
            return False

    def create_tuning_trial(self, tuning_job_id, trial_number, params):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO tuning_trials (tuning_job_id, trial_number, params, status, created_at) "
                    "VALUES (%s,%s,%s,'running',%s)"
                ), (tuning_job_id, trial_number, params, time.time()))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM tuning_trials WHERE tuning_job_id=%s"), (tuning_job_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception:
            return None

    def update_tuning_trial(self, trial_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('metrics', 'status', 'duration'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            vals.append(trial_id)
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE tuning_trials SET {','.join(sets)} WHERE id=%s"
                ), vals)
            return True
        except Exception:
            return False

    def get_tuning_trials(self, tuning_job_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM tuning_trials WHERE tuning_job_id=%s ORDER BY trial_number ASC"
                ), (tuning_job_id,))
                return cur.fetchall()
        except Exception:
            return []

    # ─── Model Registry ──────────────────────────────────────────

    def register_model(self, wallet_id, name, version=1, description='', job_id=None, model_path=None, metrics='{}', tags='[]', config='{}'):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO model_registry (wallet_id, name, version, description, job_id, model_path, metrics, tags, stage, config, created_at, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'draft',%s,%s,%s)"
                ), (wallet_id, name, version, description, job_id, model_path, metrics, tags, config, now, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM model_registry WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception as e:
            print(f"[DB] register_model error: {e}")
            return None

    def get_registry_models(self, wallet_id=None, limit=50):
        try:
            with self.get_cursor() as cur:
                if wallet_id:
                    cur.execute(self._fix_query(
                        "SELECT * FROM model_registry WHERE wallet_id=%s ORDER BY created_at DESC LIMIT %s"
                    ), (wallet_id, limit))
                else:
                    cur.execute(self._fix_query(
                        "SELECT * FROM model_registry ORDER BY created_at DESC LIMIT %s"
                    ), (limit,))
                return cur.fetchall()
        except Exception:
            return []

    def get_registry_model(self, model_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM model_registry WHERE id=%s AND wallet_id=%s"
                ), (model_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_registry_model(self, model_id, wallet_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('name', 'description', 'tags', 'stage', 'metrics', 'config', 'model_path'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            sets.append("updated_at=%s")
            vals.append(time.time())
            vals.extend([model_id, wallet_id])
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE model_registry SET {','.join(sets)} WHERE id=%s AND wallet_id=%s"
                ), vals)
            return True
        except Exception:
            return False

    def delete_registry_model(self, model_id, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "DELETE FROM model_registry WHERE id=%s AND wallet_id=%s"
                ), (model_id, wallet_id))
            return True
        except Exception:
            return False

    def get_next_model_version(self, wallet_id, name):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT MAX(version) as v FROM model_registry WHERE wallet_id=%s AND name=%s"
                ), (wallet_id, name))
                row = cur.fetchone()
                return (row['v'] or 0) + 1 if row else 1
        except Exception:
            return 1

    # ─── Model Monitoring ────────────────────────────────────────

    def create_monitor(self, model_id, wallet_id, baseline='{}', alert_threshold=0.1, check_interval=3600):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO model_monitors (model_id, wallet_id, baseline, alert_threshold, check_interval, status, last_check, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,'active',%s,%s)"
                ), (model_id, wallet_id, baseline, alert_threshold, check_interval, now, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM model_monitors WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception:
            return None

    def get_monitors(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT mm.*, mr.name as model_name FROM model_monitors mm "
                    "LEFT JOIN model_registry mr ON mm.model_id = mr.id "
                    "WHERE mm.wallet_id=%s ORDER BY mm.created_at DESC"
                ), (wallet_id,))
                return cur.fetchall()
        except Exception:
            return []

    def get_monitor(self, monitor_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM model_monitors WHERE id=%s AND wallet_id=%s"
                ), (monitor_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_monitor(self, monitor_id, wallet_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('status', 'baseline', 'alert_threshold', 'check_interval', 'last_check'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            vals.extend([monitor_id, wallet_id])
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE model_monitors SET {','.join(sets)} WHERE id=%s AND wallet_id=%s"
                ), vals)
            return True
        except Exception:
            return False

    def create_monitor_alert(self, monitor_id, alert_type, severity, message, details='{}'):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO monitor_alerts (monitor_id, alert_type, severity, message, details, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s)"
                ), (monitor_id, alert_type, severity, message, details, time.time()))
            return True
        except Exception:
            return False

    def get_monitor_alerts(self, wallet_id, limit=100):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT ma.* FROM monitor_alerts ma "
                    "JOIN model_monitors mm ON ma.monitor_id = mm.id "
                    "WHERE mm.wallet_id=%s ORDER BY ma.created_at DESC LIMIT %s"
                ), (wallet_id, limit))
                return cur.fetchall()
        except Exception:
            return []

    def acknowledge_alert(self, alert_id, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "UPDATE monitor_alerts SET acknowledged=1 WHERE id=%s AND monitor_id IN "
                    "(SELECT id FROM model_monitors WHERE wallet_id=%s)"
                ), (alert_id, wallet_id))
            return True
        except Exception:
            return False

    # ─── A/B Testing ─────────────────────────────────────────────

    def create_ab_test(self, wallet_id, name, model_a_id, model_b_id, traffic_split=0.5):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO ab_tests (wallet_id, name, model_a_id, model_b_id, traffic_split, status, metrics, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,'running','{}', %s)"
                ), (wallet_id, name, model_a_id, model_b_id, traffic_split, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM ab_tests WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception:
            return None

    def get_ab_tests(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM ab_tests WHERE wallet_id=%s ORDER BY created_at DESC"
                ), (wallet_id,))
                return cur.fetchall()
        except Exception:
            return []

    def get_ab_test(self, test_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM ab_tests WHERE id=%s AND wallet_id=%s"
                ), (test_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_ab_test(self, test_id, wallet_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('status', 'metrics', 'traffic_split', 'winner', 'completed_at'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            vals.extend([test_id, wallet_id])
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE ab_tests SET {','.join(sets)} WHERE id=%s AND wallet_id=%s"
                ), vals)
            return True
        except Exception:
            return False

    # ─── Pipelines ───────────────────────────────────────────────

    def create_pipeline(self, wallet_id, name, description='', template='custom', steps='[]', schedule=None):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO pipelines (wallet_id, name, description, template, steps, schedule, status, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,'draft',%s)"
                ), (wallet_id, name, description, template, steps, schedule, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM pipelines WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception:
            return None

    def get_pipelines(self, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM pipelines WHERE wallet_id=%s ORDER BY created_at DESC"
                ), (wallet_id,))
                return cur.fetchall()
        except Exception:
            return []

    def get_pipeline(self, pipeline_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM pipelines WHERE id=%s AND wallet_id=%s"
                ), (pipeline_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    def update_pipeline(self, pipeline_id, wallet_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('name', 'description', 'steps', 'schedule', 'status', 'last_run'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            vals.extend([pipeline_id, wallet_id])
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE pipelines SET {','.join(sets)} WHERE id=%s AND wallet_id=%s"
                ), vals)
            return True
        except Exception:
            return False

    def delete_pipeline(self, pipeline_id, wallet_id):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "DELETE FROM pipelines WHERE id=%s AND wallet_id=%s"
                ), (pipeline_id, wallet_id))
            return True
        except Exception:
            return False

    def create_pipeline_run(self, pipeline_id):
        try:
            now = time.time()
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO pipeline_runs (pipeline_id, status, step_results, started_at) VALUES (%s,'running','{}', %s)"
                ), (pipeline_id, now))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM pipeline_runs WHERE pipeline_id=%s"), (pipeline_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception:
            return None

    def get_pipeline_runs(self, pipeline_id, limit=20):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM pipeline_runs WHERE pipeline_id=%s ORDER BY started_at DESC LIMIT %s"
                ), (pipeline_id, limit))
                return cur.fetchall()
        except Exception:
            return []

    def update_pipeline_run(self, run_id, **kwargs):
        try:
            sets, vals = [], []
            for k, v in kwargs.items():
                if k in ('status', 'step_results', 'completed_at'):
                    sets.append(f"{k}=%s")
                    vals.append(v)
            if not sets:
                return False
            vals.append(run_id)
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE pipeline_runs SET {','.join(sets)} WHERE id=%s"
                ), vals)
            return True
        except Exception:
            return False

    # ─── Fairness Reports ────────────────────────────────────────

    def create_fairness_report(self, model_id, wallet_id, report_data='{}', feature_importance='{}'):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    "INSERT INTO fairness_reports (model_id, wallet_id, report_data, feature_importance, created_at) "
                    "VALUES (%s,%s,%s,%s,%s)"
                ), (model_id, wallet_id, report_data, feature_importance, time.time()))
                cur.execute(self._fix_query("SELECT MAX(id) as id FROM fairness_reports WHERE wallet_id=%s"), (wallet_id,))
                row = cur.fetchone()
                return row['id'] if row else None
        except Exception:
            return None

    def get_fairness_reports(self, wallet_id, model_id=None):
        try:
            with self.get_cursor() as cur:
                if model_id:
                    cur.execute(self._fix_query(
                        "SELECT * FROM fairness_reports WHERE wallet_id=%s AND model_id=%s ORDER BY created_at DESC"
                    ), (wallet_id, model_id))
                else:
                    cur.execute(self._fix_query(
                        "SELECT * FROM fairness_reports WHERE wallet_id=%s ORDER BY created_at DESC"
                    ), (wallet_id,))
                return cur.fetchall()
        except Exception:
            return []

    def get_fairness_report(self, report_id, wallet_id):
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM fairness_reports WHERE id=%s AND wallet_id=%s"
                ), (report_id, wallet_id))
                return cur.fetchone()
        except Exception:
            return None

    # ─── Worker Earnings ─────────────────────────────────────────

    def get_worker_earnings_history(self, worker_id, limit=50):
        """Get earnings history for a worker."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query("""
                    SELECT amount, timestamp, description
                    FROM transactions
                    WHERE wallet_id = (
                        SELECT owner_wallet_id FROM workers WHERE worker_id = %s
                    )
                    ORDER BY timestamp DESC
                    LIMIT %s
                """), (worker_id, limit))
                rows = cur.fetchall()
                return [dict(r) for r in rows] if rows else []
        except Exception as e:
            print(f"[DB] Error fetching earnings history: {e}")
            return []

    def get_worker_total_earned(self, worker_id):
        """Get total lifetime earnings for a worker."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query("""
                    SELECT COALESCE(SUM(amount), 0) as total_earned
                    FROM transactions
                    WHERE wallet_id = (
                        SELECT owner_wallet_id FROM workers WHERE worker_id = %s
                    )
                    AND amount > 0
                """), (worker_id,))
                row = cur.fetchone()
                return float(row['total_earned']) if row else 0.0
        except Exception as e:
            print(f"[DB] Error fetching total earned: {e}")
            return 0.0

    def get_worker_pending_withdrawal(self, worker_id):
        """Get pending withdrawal amount for a worker."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query("""
                    SELECT COALESCE(SUM(amount), 0) as pending
                    FROM withdrawals
                    WHERE wallet_id = (
                        SELECT owner_wallet_id FROM workers WHERE worker_id = %s
                    )
                    AND status = 'pending'
                """), (worker_id,))
                row = cur.fetchone()
                return float(row['pending']) if row else 0.0
        except Exception as e:
            print(f"[DB] Error fetching pending withdrawal: {e}")
            return 0.0

    def get_worker_job_count(self, worker_id):
        """Get total number of jobs completed by a worker."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query("""
                    SELECT total_steps FROM workers WHERE worker_id = %s
                """), (worker_id,))
                row = cur.fetchone()
                return int(row['total_steps']) if row else 0
        except Exception as e:
            print(f"[DB] Error fetching job count: {e}")
            return 0

    # ── Referral System ──────────────────────────────────────────────

    def create_referral_code(self, wallet_id):
        """Generate a unique referral code for a user."""
        import secrets
        code = f"ELY-{secrets.token_hex(4).upper()}"
        try:
            with self.get_cursor(commit=True) as cur:
                # Check if user already has a code
                cur.execute(self._fix_query(
                    "SELECT referral_code FROM referrals WHERE referrer_wallet_id = %s AND status = 'active' LIMIT 1"
                ), (wallet_id,))
                existing = cur.fetchone()
                if existing:
                    return existing['referral_code']

                expires = time.time() + (365 * 24 * 3600)  # 1 year from now
                cur.execute(self._fix_query("""
                    INSERT INTO referrals (referrer_wallet_id, referral_code, created_at, expires_at)
                    VALUES (%s, %s, %s, %s)
                """), (wallet_id, code, time.time(), expires))
                return code
        except Exception as e:
            print(f"[DB] Error creating referral code: {e}")
            return None

    def apply_referral_code(self, referred_wallet_id, referral_code):
        """Apply a referral code during signup. Returns referrer wallet_id or None."""
        try:
            with self.get_cursor(commit=True) as cur:
                # Find the referral
                cur.execute(self._fix_query("""
                    SELECT id, referrer_wallet_id, expires_at FROM referrals
                    WHERE referral_code = %s AND status = 'active'
                """), (referral_code,))
                ref = cur.fetchone()
                if not ref:
                    return None

                if ref['expires_at'] and time.time() > ref['expires_at']:
                    return None

                # Can't refer yourself
                if ref['referrer_wallet_id'] == referred_wallet_id:
                    return None

                # Record the referral
                cur.execute(self._fix_query("""
                    UPDATE referrals SET referred_wallet_id = %s, status = 'active'
                    WHERE id = %s
                """), (referred_wallet_id, ref['id']))

                # Credit signup bonus ($0.50) to referrer
                if not ref.get('bonus_credited'):
                    cur.execute(self._fix_query("""
                        INSERT INTO transactions (wallet_id, amount, timestamp, description)
                        VALUES (%s, 0.50, %s, %s)
                    """), (ref['referrer_wallet_id'], time.time(),
                           f"Referral signup bonus ({referral_code})"))
                    cur.execute(self._fix_query("""
                        UPDATE referrals SET bonus_credited = 1 WHERE id = %s
                    """), (ref['id'],))
                    # Update balance
                    cur.execute(self._fix_query("""
                        UPDATE users SET balance = balance + 0.50 WHERE wallet_id = %s
                    """), (ref['referrer_wallet_id'],))

                return ref['referrer_wallet_id']
        except Exception as e:
            print(f"[DB] Error applying referral: {e}")
            return None

    def process_referral_earnings(self, referred_wallet_id, earnings_amount, transaction_id=None):
        """Credit referrer with 5% of referred user's earnings."""
        try:
            with self.get_cursor(commit=True) as cur:
                # Find active referral for this user
                cur.execute(self._fix_query("""
                    SELECT id, referrer_wallet_id, created_at, expires_at
                    FROM referrals
                    WHERE referred_wallet_id = %s AND status = 'active'
                """), (referred_wallet_id,))
                ref = cur.fetchone()
                if not ref:
                    return

                # Check 12-month window
                twelve_months = 365 * 24 * 3600
                if time.time() - ref['created_at'] > twelve_months:
                    cur.execute(self._fix_query(
                        "UPDATE referrals SET status = 'expired' WHERE id = %s"
                    ), (ref['id'],))
                    return

                # Calculate 5% referral reward
                reward = round(earnings_amount * 0.05, 6)
                if reward < 0.000001:
                    return

                # Record referral reward
                cur.execute(self._fix_query("""
                    INSERT INTO referral_rewards
                    (referral_id, referrer_wallet_id, referred_wallet_id, source_transaction_id, amount, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """), (ref['id'], ref['referrer_wallet_id'], referred_wallet_id,
                       transaction_id, reward, time.time()))

                # Credit to referrer balance
                cur.execute(self._fix_query("""
                    INSERT INTO transactions (wallet_id, amount, timestamp, description)
                    VALUES (%s, %s, %s, %s)
                """), (ref['referrer_wallet_id'], reward, time.time(),
                       f"Referral earnings (5% of ${earnings_amount:.4f})"))

                cur.execute(self._fix_query("""
                    UPDATE users SET balance = balance + %s WHERE wallet_id = %s
                """), (reward, ref['referrer_wallet_id']))
        except Exception as e:
            print(f"[DB] Error processing referral earnings: {e}")

    def get_referral_stats(self, wallet_id):
        """Get referral statistics for a user."""
        try:
            with self.get_cursor() as cur:
                # Get referral code
                cur.execute(self._fix_query("""
                    SELECT referral_code FROM referrals
                    WHERE referrer_wallet_id = %s AND status = 'active' LIMIT 1
                """), (wallet_id,))
                code_row = cur.fetchone()

                # Count referrals
                cur.execute(self._fix_query("""
                    SELECT COUNT(*) as count FROM referrals
                    WHERE referrer_wallet_id = %s AND referred_wallet_id IS NOT NULL
                """), (wallet_id,))
                count_row = cur.fetchone()

                # Total rewards earned
                cur.execute(self._fix_query("""
                    SELECT COALESCE(SUM(amount), 0) as total FROM referral_rewards
                    WHERE referrer_wallet_id = %s
                """), (wallet_id,))
                rewards_row = cur.fetchone()

                return {
                    "referral_code": code_row['referral_code'] if code_row else None,
                    "total_referrals": count_row['count'] if count_row else 0,
                    "total_rewards": float(rewards_row['total']) if rewards_row else 0.0,
                }
        except Exception as e:
            print(f"[DB] Error getting referral stats: {e}")
            return {"referral_code": None, "total_referrals": 0, "total_rewards": 0.0}

    # ─── Data Privacy & Trust Methods ──────────────────────────────

    def update_worker_trust(self, worker_id, trust_score, tee_platform=None,
                            tee_attested=False, privacy_tier='standard'):
        """Update worker trust/TEE status."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("""
                    UPDATE workers SET trust_score=%s, tee_platform=%s, tee_attested=%s,
                    privacy_tier=%s WHERE worker_id=%s
                """), (trust_score, tee_platform or 'none', 1 if tee_attested else 0,
                       privacy_tier, worker_id))
        except Exception as e:
            print(f"[DB] Update worker trust error: {e}")

    def increment_worker_job_count(self, worker_id, success=True):
        """Increment completed/failed job count for trust calculation."""
        try:
            col = "total_jobs_completed" if success else "failed_jobs"
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query(
                    f"UPDATE workers SET {col} = {col} + 1 WHERE worker_id=%s"
                ), (worker_id,))
        except Exception:
            pass

    def get_trusted_workers(self, min_trust=0.5, require_tee=False, min_jobs=0):
        """Get workers meeting trust requirements."""
        try:
            with self.get_cursor() as cur:
                q = "SELECT * FROM workers WHERE trust_score >= %s AND total_jobs_completed >= %s"
                params = [min_trust, min_jobs]
                if require_tee:
                    q += " AND tee_attested = 1"
                q += " AND last_seen > %s ORDER BY trust_score DESC"
                params.append(time.time() - 120)
                cur.execute(self._fix_query(q), tuple(params))
                return cur.fetchall() or []
        except Exception as e:
            print(f"[DB] Get trusted workers error: {e}")
            return []

    def save_pii_scan_result(self, dataset_id, wallet_id, total_rows, rows_with_pii,
                              risk_level, pii_by_type, scan_duration):
        """Store PII scan result for a dataset."""
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("""
                    INSERT INTO pii_scan_results
                    (dataset_id, wallet_id, total_rows, rows_with_pii, risk_level, pii_by_type, scan_duration, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """), (dataset_id, wallet_id, total_rows, rows_with_pii, risk_level,
                       json.dumps(pii_by_type), scan_duration, time.time()))
        except Exception as e:
            print(f"[DB] Save PII scan error: {e}")

    def get_pii_scan_result(self, dataset_id):
        """Get latest PII scan result for a dataset."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT * FROM pii_scan_results WHERE dataset_id=%s ORDER BY created_at DESC LIMIT 1"
                ), (dataset_id,))
                return cur.fetchone()
        except Exception:
            return None

    def get_worker_privacy_info(self, worker_id):
        """Get worker's trust and TEE info."""
        try:
            with self.get_cursor() as cur:
                cur.execute(self._fix_query(
                    "SELECT trust_score, tee_platform, tee_attested, privacy_tier, "
                    "total_jobs_completed, failed_jobs FROM workers WHERE worker_id=%s"
                ), (worker_id,))
                return cur.fetchone()
        except Exception:
            return None

    def get_worker_privacy_info_batch(self, worker_ids):
        """Batch-fetch privacy info for multiple workers in one query.

        Returns dict of worker_id -> privacy_info_dict.
        Avoids N+1 query problem in inference worker selection.
        """
        if not worker_ids:
            return {}
        try:
            with self.get_cursor() as cur:
                placeholders = ",".join(["%s"] * len(worker_ids))
                cur.execute(self._fix_query(
                    f"SELECT worker_id, trust_score, tee_platform, tee_attested, privacy_tier, "
                    f"total_jobs_completed, failed_jobs FROM workers WHERE worker_id IN ({placeholders})"
                ), tuple(worker_ids))
                rows = cur.fetchall()
                result = {}
                for row in rows:
                    if isinstance(row, dict):
                        result[row.get('worker_id', '')] = row
                    elif isinstance(row, (tuple, list)):
                        wid = row[0] if row else ''
                        result[wid] = {
                            'worker_id': wid,
                            'trust_score': row[1] if len(row) > 1 else 0,
                            'tee_platform': row[2] if len(row) > 2 else None,
                            'tee_attested': row[3] if len(row) > 3 else 0,
                            'privacy_tier': row[4] if len(row) > 4 else 'standard',
                        }
                return result
        except Exception:
            return {}
