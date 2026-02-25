import sqlite3
import json
import os

def query_all_dbs_and_list(emails):
    dbs = ['elysium_local.db', 'elysium_ledger_v4.db']
    results = {"users_found": {}, "all_users": {}}
    for db in dbs:
        try:
            if not os.path.exists(db):
                results[db] = "File not found"
                continue
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            
            # List all users
            cur.execute('SELECT email FROM users')
            results["all_users"][db] = [u[0] for u in cur.fetchall()]
            
            # Search specific emails
            for email in emails:
                cur.execute('SELECT * FROM users WHERE email=?', (email,))
                row = cur.fetchone()
                if row:
                    results["users_found"].setdefault(db, {})[email] = dict(row)
                
            conn.close()
        except Exception as e:
            results[db] = {"error": str(e)}
    return results

if __name__ == "__main__":
    emails_to_check = [
        "virgiliolrf17@gmail.com",
        "virgiliolrf2@gmail.com",
        "virgiliolourenc17@gmail.com"
    ]
    results = query_all_dbs_and_list(emails_to_check)
    print(json.dumps(results, indent=2))
    print(json.dumps(results, indent=2))
