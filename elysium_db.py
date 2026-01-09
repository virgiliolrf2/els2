import os
import time
from contextlib import contextmanager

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
            
            default_url = os.environ.get("DATABASE_URL", "postgresql://elysium:elysium@db:5432/elysium")
            if "db" in default_url:
                import socket
                try:
                    socket.gethostbyname("db")
                except:
                    print("[DB] ⚠️ Host 'db' not found. Falling back to 'localhost'.")
                    default_url = default_url.replace("@db:", "@localhost:")
            
            self.pool = psycopg2.pool.SimpleConnectionPool(1, 20, dsn=default_url)
            print("[DB] 🚀 PostgreSQL Connected.")
            
        except Exception as e:
            print(f"[DB] ⚠️ PostgreSQL failed ({e}). Switching to SQLite.")
            self.type = "SQLITE"
            import sqlite3
            self.db_path = "elysium_local.db"
            
            # Simple dict factory for SQLite
            def dict_factory(cursor, row):
                d = {}
                for idx, col in enumerate(cursor.description):
                    d[col[0]] = row[idx]
                return d
                
            self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self.conn.row_factory = dict_factory
            print(f"[DB] 📂 SQLite Connected ({self.db_path}).")

    @contextmanager
    def get_cursor(self, commit=False):
        if self.type == "POSTGRES":
            conn = self.pool.getconn()
            try:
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
            # SQLite
            cursor = self.conn.cursor()
            try:
                yield cursor
                if commit: self.conn.commit()
            except Exception as e:
                self.conn.rollback()
                print(f"[DB] Query Error (SQLite): {e}")
                raise e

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
                        created_at REAL
                    )
                """
                cur.execute(self._fix_query(q2))
                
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
                
            print(f"[DB] ✅ Schema initialized ({self.type}).")
        except Exception as e:
            print(f"[DB] ❌ Init DB Error: {e}")

    # --- User Operations ---
    def register_user(self, email, password_hash, wallet_id, created_at):
        try:
            with self.get_cursor(commit=True) as cur:
                cur.execute(self._fix_query("SELECT email FROM users WHERE email=%s"), (email,))
                if cur.fetchone(): return None
                cur.execute(self._fix_query("INSERT INTO users (email, password_hash, wallet_id, created_at) VALUES (%s, %s, %s, %s)"), 
                           (email, password_hash, wallet_id, created_at))
            return wallet_id
        except Exception as e:
            print(f"[DB] Register Error: {e}")
            return None

    def get_user_by_email(self, email):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM users WHERE email=%s"), (email,))
            return cur.fetchone()

    def get_user_balance(self, wallet_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT balance FROM users WHERE wallet_id=%s"), (wallet_id,))
            res = cur.fetchone()
            return res['balance'] if res else None

    def update_user_balance(self, email, amount):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE users SET balance = balance + %s WHERE email=%s"), (amount, email))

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
                            cur.execute(self._fix_query("UPDATE users SET balance=balance+%s WHERE wallet_id=%s"), (amount, res['owner_wallet_id']))
        except Exception as e:
            print(f"[DB] Update Worker Error: {e}")

    def get_active_workers(self, timeout=300):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM workers WHERE last_seen > %s"), (time.time() - timeout,))
            return cur.fetchall()

    def get_all_workers(self):
        with self.get_cursor() as cur:
            cur.execute("SELECT * FROM workers ORDER BY last_seen DESC")
            return cur.fetchall()

    def get_worker_balance_sum(self, owner_wallet_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT SUM(balance) as total FROM workers WHERE owner_wallet_id=%s"), (owner_wallet_id,))
            res = cur.fetchone()
            if self.type == "SQLITE" and res and 'total' in res and res['total'] is None: return 0.0 # SQLite SUM returns None for empty
            return res['total'] if res and res['total'] else 0.0

    def reset_worker_balance(self, owner_wallet_id):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"), (owner_wallet_id,))

    def create_withdrawal(self, wallet_id, address, amount, status='PENDING'):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp) VALUES (%s, %s, %s, %s, %s)"),
                       (wallet_id, address, amount, status, time.time()))

    def get_user_withdrawals(self, wallet_id):
        with self.get_cursor() as cur:
            cur.execute(self._fix_query("SELECT * FROM withdrawals WHERE wallet_id=%s ORDER BY timestamp DESC"), (wallet_id,))
            return cur.fetchall()
            
    def get_pending_withdrawals(self):
        with self.get_cursor() as cur:
            cur.execute("SELECT * FROM withdrawals WHERE status='PENDING'")
            return cur.fetchall()
            
    def update_withdrawal_status(self, id, status, tx_hash=None):
        with self.get_cursor(commit=True) as cur:
            cur.execute(self._fix_query("UPDATE withdrawals SET status=%s, tx_hash=%s WHERE id=%s"), (status, tx_hash, id))
