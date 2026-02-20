"""
Elysium Metrics and Monitoring
Provides Prometheus metrics for observability.
"""

from prometheus_client import Counter, Histogram, Gauge, Info, Summary, generate_latest, REGISTRY
from prometheus_client import CollectorRegistry, push_to_gateway
import time
from functools import wraps
import os


# ==================== JOB METRICS ====================

# Job submission and completion
jobs_submitted_total = Counter(
    'elysium_jobs_submitted_total',
    'Total number of jobs submitted to the platform',
    ['model_type', 'compute_type']
)

jobs_completed_total = Counter(
    'elysium_jobs_completed_total',
    'Total number of jobs completed',
    ['status', 'model_type']  # status: SUCCESS, FAILED, TIMEOUT
)

jobs_active = Gauge(
    'elysium_jobs_active',
    'Number of currently active jobs'
)

job_duration_seconds = Histogram(
    'elysium_job_duration_seconds',
    'Duration of job execution in seconds',
    ['model_type', 'status'],
    buckets=[60, 300, 600, 1800, 3600, 7200, 14400]  # 1min to 4hrs
)

job_queue_size = Gauge(
    'elysium_job_queue_size',
    'Number of tasks in job queue',
    ['job_id']
)


# ==================== WORKER METRICS ====================

active_workers = Gauge(
    'elysium_active_workers',
    'Number of currently active workers'
)

workers_by_region = Gauge(
    'elysium_workers_by_region',
    'Number of workers per region',
    ['region']
)

worker_heartbeat_age_seconds = Gauge(
    'elysium_worker_heartbeat_age_seconds',
    'Time since last heartbeat from worker',
    ['worker_id']
)

worker_cpu_percent = Gauge(
    'elysium_worker_cpu_percent',
    'CPU utilization percentage',
    ['worker_id']
)

worker_memory_bytes = Gauge(
    'elysium_worker_memory_bytes',
    'Memory usage in bytes',
    ['worker_id']
)

worker_gpu_utilization_percent = Gauge(
    'elysium_worker_gpu_utilization_percent',
    'GPU utilization percentage',
    ['worker_id', 'gpu_id', 'gpu_name']
)

worker_gpu_memory_bytes = Gauge(
    'elysium_worker_gpu_memory_bytes',
    'GPU memory usage in bytes',
    ['worker_id', 'gpu_id', 'gpu_name']
)

worker_tasks_completed_total = Counter(
    'elysium_worker_tasks_completed_total',
    'Total tasks completed by worker',
    ['worker_id']
)


# ==================== NETWORK/P2P METRICS ====================

p2p_messages_total = Counter(
    'elysium_p2p_messages_total',
    'Total P2P messages sent/received',
    ['direction', 'message_type']  # direction: sent/received
)

p2p_peers_connected = Gauge(
    'elysium_p2p_peers_connected',
    'Number of connected P2P peers'
)

p2p_bandwidth_bytes_total = Counter(
    'elysium_p2p_bandwidth_bytes_total',
    'Total P2P bandwidth usage in bytes',
    ['direction']
)


# ==================== API METRICS ====================

api_requests_total = Counter(
    'elysium_api_requests_total',
    'Total API requests',
    ['method', 'endpoint', 'status_code']
)

api_request_duration_seconds = Histogram(
    'elysium_api_request_duration_seconds',
    'API request duration in seconds',
    ['method', 'endpoint'],
    buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 2.0, 5.0]
)

api_active_requests = Gauge(
    'elysium_api_active_requests',
    'Number of active API requests'
)


# ==================== DATABASE METRICS ====================

db_query_duration_seconds = Histogram(
    'elysium_db_query_duration_seconds',
    'Database query duration in seconds',
    ['operation'],
    buckets=[0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1.0]
)

db_connections_active = Gauge(
    'elysium_db_connections_active',
    'Number of active database connections'
)

db_pool_size = Gauge(
    'elysium_db_pool_size',
    'Database connection pool size'
)


# ==================== CACHE METRICS ====================

cache_hits_total = Counter(
    'elysium_cache_hits_total',
    'Total cache hits',
    ['cache_name']
)

cache_misses_total = Counter(
    'elysium_cache_misses_total',
    'Total cache misses',
    ['cache_name']
)

cache_size_bytes = Gauge(
    'elysium_cache_size_bytes',
    'Cache size in bytes',
    ['cache_name']
)


# ==================== TRAINING METRICS ====================

training_steps_completed_total = Counter(
    'elysium_training_steps_completed_total',
    'Total training steps completed',
    ['job_id', 'worker_id']
)

training_loss = Gauge(
    'elysium_training_loss',
    'Current training loss',
    ['job_id', 'worker_id']
)

training_throughput_samples_per_second = Gauge(
    'elysium_training_throughput_samples_per_second',
    'Training throughput in samples per second',
    ['job_id', 'worker_id']
)


# ==================== FINANCIAL METRICS ====================

revenue_total_usd = Counter(
    'elysium_revenue_total_usd',
    'Total revenue in USD'
)

worker_earnings_usd = Counter(
    'elysium_worker_earnings_usd',
    'Worker earnings in USD',
    ['worker_id']
)

pending_withdrawals_usd = Gauge(
    'elysium_pending_withdrawals_usd',
    'Total pending withdrawals in USD'
)


# ==================== SYSTEM INFO ====================

elysium_info = Info(
    'elysium_platform',
    'Elysium platform information'
)

# Set platform info
elysium_info.info({
    'version': '1.0.0',
    'environment': os.environ.get('ELYSIUM_ENV', 'development')
})


# ==================== DECORATORS ====================

def track_job_duration(model_type='unknown'):
    """
    Decorator to track job execution duration.
    
    Usage:
        @track_job_duration(model_type='llama')
        def execute_job():
            ...
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            start_time = time.time()
            jobs_active.inc()
            
            try:
                result = f(*args, **kwargs)
                status = 'SUCCESS'
                return result
            except Exception as e:
                status = 'FAILED'
                raise
            finally:
                duration = time.time() - start_time
                job_duration_seconds.labels(
                    model_type=model_type,
                    status=status
                ).observe(duration)
                jobs_completed_total.labels(
                    status=status,
                    model_type=model_type
                ).inc()
                jobs_active.dec()
        
        return wrapper
    return decorator


def track_api_request(endpoint):
    """
    Decorator to track API request metrics.
    
    Usage:
        @app.route('/api/jobs')
        @track_api_request('/api/jobs')
        def list_jobs():
            ...
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            from flask import request
            
            method = request.method
            start_time = time.time()
            api_active_requests.inc()
            
            try:
                result = f(*args, **kwargs)
                
                # Extract status code
                if isinstance(result, tuple):
                    status_code = result[1] if len(result) > 1 else 200
                else:
                    status_code = 200
                
                return result
            except Exception as e:
                status_code = 500
                raise
            finally:
                duration = time.time() - start_time
                
                api_request_duration_seconds.labels(
                    method=method,
                    endpoint=endpoint
                ).observe(duration)
                
                api_requests_total.labels(
                    method=method,
                    endpoint=endpoint,
                    status_code=status_code
                ).inc()
                
                api_active_requests.dec()
        
        return wrapper
    return decorator


def track_db_query(operation):
    """
    Decorator to track database query performance.
    
    Usage:
        @track_db_query('get_user')
        def get_user_by_email(email):
            ...
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            start_time = time.time()
            
            try:
                return f(*args, **kwargs)
            finally:
                duration = time.time() - start_time
                db_query_duration_seconds.labels(
                    operation=operation
                ).observe(duration)
        
        return wrapper
    return decorator


# ==================== HELPER FUNCTIONS ====================

def update_worker_metrics(worker_id, cpu_percent, memory_bytes, gpu_info=None):
    """
    Update worker hardware metrics.
    
    Args:
        worker_id: Worker identifier
        cpu_percent: CPU utilization percentage
        memory_bytes: Memory usage in bytes
        gpu_info: List of GPU info dicts with keys: gpu_id, name, utilization, memory
    """
    worker_cpu_percent.labels(worker_id=worker_id).set(cpu_percent)
    worker_memory_bytes.labels(worker_id=worker_id).set(memory_bytes)
    
    if gpu_info:
        for gpu in gpu_info:
            worker_gpu_utilization_percent.labels(
                worker_id=worker_id,
                gpu_id=gpu['gpu_id'],
                gpu_name=gpu['name']
            ).set(gpu['utilization'])
            
            worker_gpu_memory_bytes.labels(
                worker_id=worker_id,
                gpu_id=gpu['gpu_id'],
                gpu_name=gpu['name']
            ).set(gpu['memory'])


def record_training_metrics(job_id, worker_id, step, loss, throughput):
    """
    Record training progress metrics.
    
    Args:
        job_id: Job identifier
        worker_id: Worker identifier
        step: Training step number
        loss: Current loss value
        throughput: Samples per second
    """
    training_steps_completed_total.labels(
        job_id=job_id,
        worker_id=worker_id
    ).inc()
    
    training_loss.labels(
        job_id=job_id,
        worker_id=worker_id
    ).set(loss)
    
    training_throughput_samples_per_second.labels(
        job_id=job_id,
        worker_id=worker_id
    ).set(throughput)


def get_metrics():
    """
    Generate Prometheus metrics output.
    
    Returns:
        Metrics in Prometheus text format
    """
    return generate_latest(REGISTRY)


def reset_metrics():
    """Reset all metrics (useful for testing)"""
    # This will clear all metrics
    # Note: In production, metrics should persist
    pass


# ==================== FLASK INTEGRATION ====================

def init_metrics_endpoint(app):
    """
    Add /metrics endpoint to Flask app.
    
    Usage:
        from elysium_metrics import init_metrics_endpoint
        init_metrics_endpoint(app)
    """
    @app.route('/metrics')
    def metrics():
        return get_metrics(), 200, {'Content-Type': 'text/plain; charset=utf-8'}
    
    return app
