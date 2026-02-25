import sqlite3
db = sqlite3.connect('elysium_local.db')
cur = db.cursor()
cur.execute("UPDATE client_jobs SET status='QUEUED' WHERE job_id LIKE 'API_TEST_%'")
db.commit()
print("Reset jobs back to QUEUED")
