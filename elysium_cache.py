"""
Elysium Caching System
Provides Redis-backed caching with fallback to memory.
"""

import redis
import pickle
import time
import hashlib
import json
from functools import wraps
from typing import Any, Callable, Optional


class ElysiumCache:
    """
    Intelligent caching system with Redis backend and memory fallback.
    """
    
    def __init__(self, redis_client=None, default_ttl=300):
        """
        Initialize cache.
        
        Args:
            redis_client: Redis client instance (optional)
            default_ttl: Default TTL in seconds
        """
        self.redis = redis_client
        self.default_ttl = default_ttl
        self.memory_cache = {}  # Fallback cache
        self.memory_expiry = {}  # Track expiry times
    
    def _make_key(self, namespace, key):
        """Create namespaced cache key"""
        if isinstance(key, (dict, list, tuple)):
            key_str = json.dumps(key, sort_keys=True)
        else:
            key_str = str(key)
        
        # Hash long keys
        if len(key_str) > 200:
            key_str = hashlib.md5(key_str.encode()).hexdigest()
        
        return f"{namespace}:{key_str}"
    
    def get(self, namespace, key):
        """
        Get value from cache.
        
        Args:
            namespace: Cache namespace (e.g., 'job_status', 'worker_info')
            key: Cache key
        
        Returns:
            Cached value or None if not found
        """
        cache_key = self._make_key(namespace, key)
        
        # Try Redis first
        if self.redis:
            try:
                data = self.redis.get(cache_key)
                if data:
                    return pickle.loads(data)
            except Exception:
                pass
        
        # Fallback to memory
        if cache_key in self.memory_cache:
            # Check expiry
            if cache_key in self.memory_expiry:
                if time.time() > self.memory_expiry[cache_key]:
                    # Expired
                    del self.memory_cache[cache_key]
                    del self.memory_expiry[cache_key]
                    return None
            
            return self.memory_cache[cache_key]
        
        return None
    
    def set(self, namespace, key, value, ttl=None):
        """
        Set value in cache.
        
        Args:
            namespace: Cache namespace
            key: Cache key
            value: Value to cache
            ttl: Time to live in seconds (None = use default)
        """
        if ttl is None:
            ttl = self.default_ttl
        
        cache_key = self._make_key(namespace, key)
        
        # Try Redis first
        if self.redis:
            try:
                serialized = pickle.dumps(value)
                self.redis.setex(cache_key, ttl, serialized)
                return True
            except Exception:
                pass
        
        # Fallback to memory
        self.memory_cache[cache_key] = value
        self.memory_expiry[cache_key] = time.time() + ttl
        return True
    
    def delete(self, namespace, key):
        """Delete value from cache"""
        cache_key = self._make_key(namespace, key)
        
        if self.redis:
            try:
                self.redis.delete(cache_key)
            except Exception:
                pass
        
        if cache_key in self.memory_cache:
            del self.memory_cache[cache_key]
            if cache_key in self.memory_expiry:
                del self.memory_expiry[cache_key]
    
    def clear_namespace(self, namespace):
        """Clear all keys in a namespace"""
        if self.redis:
            try:
                pattern = f"{namespace}:*"
                keys = self.redis.keys(pattern)
                if keys:
                    self.redis.delete(*keys)
            except Exception:
                pass
        
        # Clear from memory
        keys_to_delete = [
            k for k in self.memory_cache.keys() 
            if k.startswith(f"{namespace}:")
        ]
        for key in keys_to_delete:
            del self.memory_cache[key]
            if key in self.memory_expiry:
                del self.memory_expiry[key]
    
    def exists(self, namespace, key):
        """Check if key exists in cache"""
        cache_key = self._make_key(namespace, key)
        
        if self.redis:
            try:
                if self.redis.exists(cache_key):
                    return True
            except Exception:
                pass
        
        return cache_key in self.memory_cache
    
    def increment(self, namespace, key, amount=1):
        """
        Increment a numeric value in cache.
        Useful for counters.
        """
        cache_key = self._make_key(namespace, key)
        
        if self.redis:
            try:
                return self.redis.incr(cache_key, amount)
            except Exception:
                pass
        
        # Memory fallback
        current = self.memory_cache.get(cache_key, 0)
        new_value = current + amount
        self.memory_cache[cache_key] = new_value
        return new_value
    
    def cleanup_memory(self, max_age_seconds=3600):
        """Remove expired entries from memory cache"""
        now = time.time()
        
        expired_keys = [
            key for key, expiry in self.memory_expiry.items()
            if expiry < now
        ]
        
        for key in expired_keys:
            if key in self.memory_cache:
                del self.memory_cache[key]
            del self.memory_expiry[key]
        
        return len(expired_keys)


# ==================== DECORATORS ====================

def cached(namespace, ttl=300, key_func=None):
    """
    Decorator to cache function results.
    
    Args:
        namespace: Cache namespace
        ttl: Time to live in seconds
        key_func: Function to generate cache key from arguments
    
    Usage:
        @cached('worker_stats', ttl=600)
        def get_worker_stats(worker_id):
            # Expensive operation
            return stats
        
        # With custom key function
        @cached('job_status', key_func=lambda job_id, details: f"{job_id}:{details}")
        def get_job_status(job_id, include_details=False):
            return status
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Get cache instance from kwargs or use global
            cache = kwargs.pop('_cache', None)
            if cache is None:
                # Try to get from module/global scope
                import sys
                cache = getattr(sys.modules[func.__module__], '_cache', None)
            
            if cache is None:
                # No cache available, execute function
                return func(*args, **kwargs)
            
            # Generate cache key
            if key_func:
                cache_key = key_func(*args, **kwargs)
            else:
                # Default: use args and kwargs
                cache_key = f"{func.__name__}:{args}:{kwargs}"
            
            # Try to get from cache
            cached_value = cache.get(namespace, cache_key)
            if cached_value is not None:
                # Track cache hit
                try:
                    from elysium_metrics import cache_hits_total
                    cache_hits_total.labels(cache_name=namespace).inc()
                except ImportError:
                    pass
                
                return cached_value
            
            # Cache miss - execute function
            try:
                from elysium_metrics import cache_misses_total
                cache_misses_total.labels(cache_name=namespace).inc()
            except ImportError:
                pass
            
            result = func(*args, **kwargs)
            
            # Store in cache
            cache.set(namespace, cache_key, result, ttl)
            
            return result
        
        return wrapper
    return decorator


def cache_invalidate(namespace, key_func=None):
    """
    Decorator to invalidate cache after function execution.
    
    Usage:
        @cache_invalidate('worker_stats', key_func=lambda worker_id: worker_id)
        def update_worker(worker_id, data):
            # Update worker
            db.update(worker_id, data)
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            result = func(*args, **kwargs)
            
            # Get cache instance
            cache = kwargs.get('_cache')
            if cache is None:
                import sys
                cache = getattr(sys.modules[func.__module__], '_cache', None)
            
            if cache:
                if key_func:
                    cache_key = key_func(*args, **kwargs)
                    cache.delete(namespace, cache_key)
                else:
                    # Clear entire namespace
                    cache.clear_namespace(namespace)
            
            return result
        
        return wrapper
    return decorator


# ==================== SPECIALIZED CACHES ====================

class JobStatusCache:
    """
    Specialized cache for job status updates.
    Optimized for high-frequency polling.
    """
    
    def __init__(self, cache: ElysiumCache):
        self.cache = cache
        self.namespace = 'job_status'
    
    def get_status(self, job_id):
        """Get job status from cache"""
        return self.cache.get(self.namespace, job_id)
    
    def update_status(self, job_id, status_data, ttl=60):
        """Update job status in cache"""
        self.cache.set(self.namespace, job_id, status_data, ttl)
    
    def invalidate(self, job_id):
        """Invalidate cached status"""
        self.cache.delete(self.namespace, job_id)


class WorkerInfoCache:
    """
    Cache for worker information.
    Reduces database queries for worker lookups.
    """
    
    def __init__(self, cache: ElysiumCache):
        self.cache = cache
        self.namespace = 'worker_info'
    
    def get_worker(self, worker_id):
        """Get worker info from cache"""
        return self.cache.get(self.namespace, worker_id)
    
    def update_worker(self, worker_id, worker_data, ttl=300):
        """Update worker info in cache"""
        self.cache.set(self.namespace, worker_id, worker_data, ttl)
    
    def get_active_workers(self):
        """
        Get list of active workers.
        Note: This requires maintaining a separate set in Redis.
        """
        active_key = 'active_workers_set'
        
        if self.cache.redis:
            try:
                worker_ids = self.cache.redis.smembers(f"{self.namespace}:{active_key}")
                return [wid.decode() if isinstance(wid, bytes) else wid for wid in worker_ids]
            except Exception:
                pass
        
        return []
    
    def add_active_worker(self, worker_id):
        """Add worker to active set"""
        active_key = 'active_workers_set'
        
        if self.cache.redis:
            try:
                self.cache.redis.sadd(f"{self.namespace}:{active_key}", worker_id)
            except Exception:
                pass
    
    def remove_active_worker(self, worker_id):
        """Remove worker from active set"""
        active_key = 'active_workers_set'
        
        if self.cache.redis:
            try:
                self.cache.redis.srem(f"{self.namespace}:{active_key}", worker_id)
            except Exception:
                pass


# ==================== CACHE WARMING ====================

def warm_cache(cache: ElysiumCache, data_source_func: Callable, namespace: str, keys: list, ttl=300):
    """
    Warm cache with preloaded data.
    
    Args:
        cache: Cache instance
        data_source_func: Function that takes a key and returns data
        namespace: Cache namespace
        keys: List of keys to preload
        ttl: TTL for cached items
    """
    for key in keys:
        try:
            data = data_source_func(key)
            if data is not None:
                cache.set(namespace, key, data, ttl)
        except Exception:
            continue


# Global cache instance (to be initialized by application)
_cache = None


def init_cache(redis_client=None, default_ttl=300):
    """
    Initialize global cache instance.
    
    Usage:
        from elysium_cache import init_cache
        cache = init_cache(redis_client=REDIS_CLIENT)
    """
    global _cache
    _cache = ElysiumCache(redis_client, default_ttl)
    return _cache


def get_cache():
    """Get global cache instance"""
    return _cache
