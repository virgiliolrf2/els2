import sqlite3
import os
import sys

DB_PATH = "elysium_local.db"

def add_credits(amount_str, email_filter=None):
    if not os.path.exists(DB_PATH):
        print(f"Error: {DB_PATH} not found.")
        return

    try:
        amount = float(amount_str)
    except ValueError:
        print("Error: Amount must be a number.")
        return

    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        
        # Get users
        if email_filter:
            cur.execute("SELECT * FROM users WHERE email LIKE ?", (f"%{email_filter}%",))
        else:
            cur.execute("SELECT * FROM users")
            
        users = cur.fetchall()
        
        if not users:
            print("No users found.")
            return

        target_user = None
        if len(users) == 1:
            target_user = users[0]
        else:
            print(f"Found {len(users)} users:")
            for i, u in enumerate(users):
                print(f"{i+1}. {u['email']} (Current Balance: ${u['balance']:.2f})")
            
            if email_filter:
                 print("Multiple users match filter. Please be more specific.")
                 return
                 
            # If no filter, just pick the last one (most recent usually) or ask? 
            # For simplicity in this script, we'll pick the last one if no filter.
            target_user = users[-1]
            print(f"Selecting last user: {target_user['email']}")

        if target_user:
            new_balance = (target_user['balance'] or 0) + amount
            print(f"\nAdding ${amount:.2f} to {target_user['email']}...")
            print(f"Old Balance: ${target_user['balance']:.2f}")
            print(f"New Balance: ${new_balance:.2f}")
            
            cur.execute("UPDATE users SET balance=? WHERE email=?", (new_balance, target_user['email']))
            conn.commit()
            print("Done!")
        
    except Exception as e:
        print(f"Error: {e}")
    finally:
        if conn:
            conn.close()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python add_test_credits.py <amount> [email_filter]")
        print("Example: python add_test_credits.py 50")
    else:
        amount = sys.argv[1]
        email = sys.argv[2] if len(sys.argv) > 2 else None
        add_credits(amount, email)
