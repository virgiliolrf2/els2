import sqlite3
import os
import sys

DB_PATH = "elysium_local.db"

def inspect_users():
    if not os.path.exists(DB_PATH):
        print(f"Error: {DB_PATH} not found.")
        return

    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        
        # Check if gpu_hours_used column exists in users
        try:
            cur.execute("SELECT gpu_hours_used FROM users LIMIT 1")
        except sqlite3.OperationalError:
            print("⚠️ 'gpu_hours_used' column does not exist in 'users' table!")
        
        cur.execute("SELECT * FROM users")
        users = cur.fetchall()
        
        print("\n--- User Status ---")
        for u in users:
            plan = u['plan'] if 'plan' in u.keys() else 'N/A'
            bal = u['balance'] if 'balance' in u.keys() else 0.0
            usage = u['gpu_hours_used'] if 'gpu_hours_used' in u.keys() else 0.0
            print(f"Email: {u['email']}")
            print(f"  Wallet: {u['wallet_id']}")
            print(f"  Plan: {repr(plan)}")
            print(f"  Balance: ${bal:.2f}")
            print(f"  GPU Hours Used: {usage}")
            print("-" * 20)
            
        # Check plans table
        cur.execute("SELECT * FROM billing_plans")
        plans = cur.fetchall()
        print("\n--- Billing Plans ---")
        for p in plans:
            print(f"Name: {p['name']}, Included: {p['gpu_hours_included']}")
            
    except Exception as e:
        print(f"Error: {e}")
    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    inspect_users()
