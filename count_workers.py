
import sqlite3
import time

def count_workers():
    conn = sqlite3.connect('elysium_local.db')
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM workers")
    total = cur.fetchone()[0]
    print(f"Total Workers in DB: {total}")
    
    cur.execute("SELECT worker_id, last_seen FROM workers ORDER BY last_seen DESC LIMIT 5")
    recent = cur.fetchall()
    print("\nMost Recent Workers:")
    for wid, last_seen in recent:
        print(f"  - {wid[:8]}: {last_seen} ({(time.time() - last_seen)/3600:.2f} hours ago)")

if __name__ == "__main__":
    count_workers()
