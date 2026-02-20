
import sqlite3
import json
import time

def check_workers():
    conn = sqlite3.connect('elysium_local.db')
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    
    timeout = 300
    now = time.time()
    cur.execute("SELECT * FROM workers WHERE last_seen > ?", (now - timeout,))
    active_workers = cur.fetchall()
    
    print(f"Active Workers (Last 5 mins): {len(active_workers)}")
    
    total_tflops = 0.0
    GPU_TFLOPS_LOOKUP = {
        "H100": 1979.0,
        "A100": 312.0,
        "A100 80GB": 312.0,
        "A100 40GB": 312.0,
        "RTX 4090": 83.0,
        "RTX 3090": 35.6,
        "RTX 3090 Ti": 40.0,
        "RTX 4080": 49.0,
        "RTX A6000": 38.7,
        "A6000": 38.7,
        "L40": 90.0,
        "T4": 8.1,
        "V100": 125.0,
    }
    
    for w in active_workers:
        try:
            specs = json.loads(w['hardware_specs'])
            gpu_name = specs.get('gpu_model', 'Unknown')
            count = specs.get('gpu_count', 1)
            
            tflops = 10.0
            for k, v in GPU_TFLOPS_LOOKUP.items():
                if k.lower() in gpu_name.lower():
                    tflops = v
                    break
            
            total_tflops += tflops * count
            print(f"  - Worker {w['worker_id'][:8]}: {gpu_name} x{count} ({tflops} TFlops per unit)")
        except Exception as e:
            print(f"  - Error processing worker {w['worker_id'][:8]}: {e}")
            
    print(f"\nTotal TFlops: {total_tflops}")
    if total_tflops > 1000:
        print(f"Network Capacity: {total_tflops/1000:.1f} POps")
    else:
        print(f"Network Capacity: {total_tflops:.1f} TFlops")

if __name__ == "__main__":
    check_workers()
