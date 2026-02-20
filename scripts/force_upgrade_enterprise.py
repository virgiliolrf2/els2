import sqlite3
import os
import sys

DB_PATH = "elysium_local.db"

def set_enterprise_by_partial_email(partial_email):
    if not os.path.exists(DB_PATH):
        print(f"Error: {DB_PATH} not found.")
        return

    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        
        # Get users matching email
        cur.execute("SELECT * FROM users WHERE email LIKE ?", (f"%{partial_email}%",))
        users = cur.fetchall()
        
        if not users:
            print(f"No users found matching '{partial_email}'.")
            return

        print(f"Found {len(users)} users.")
        
        for u in users:
            print(f"- {u['email']} (Plan: {u['plan']}, Balance: {u['balance']})")
            print(f"  Upgrading to 'enterprise'...")
            cur.execute("UPDATE users SET plan='enterprise' WHERE email=?", (u['email'],))
            
        conn.commit()
        print("Done! Plans updated.")
        
    except Exception as e:
        print(f"Error: {e}")
    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python force_upgrade_enterprise.py <partial_email>")
        # Default run: upgrade relevant test users found in logs if no arg
        # But for safety, let's require an arg or default to known ones
        print("Example: python force_upgrade_enterprise.py virgiliolrf266")
    else:
        set_enterprise_by_partial_email(sys.argv[1])
