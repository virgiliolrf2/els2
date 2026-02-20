"""
Elysium Resilience - Network Resilience Patterns
Provides fault-tolerant communication between nodes.

Features:
- Exponential backoff retry
- Circuit breaker pattern
- Request timeout handling
- Connection pooling
"""

import time
import random
import threading
import requests
from enum import Enum
from typing import Dict, Optional, Callable, Any, Tuple
from dataclasses import dataclass, field
from functools import wraps
from collections import defaultdict


class CircuitState(Enum):
    CLOSED = "CLOSED"      # Normal operation
    OPEN = "OPEN"          # Failing, reject all requests
    HALF_OPEN = "HALF_OPEN"  # Testing if service recovered


@dataclass
class CircuitBreakerConfig:
    """Configuration for circuit breaker."""
    failure_threshold: int = 5          # Failures before opening
    success_threshold: int = 2          # Successes to close from half-open
    reset_timeout: float = 60.0         # Seconds before trying half-open
    half_open_max_calls: int = 3        # Max calls in half-open state


class CircuitBreaker:
    """
    Circuit breaker pattern for fault isolation.
    
    States:
        CLOSED: Normal operation, track failures
        OPEN: Service down, reject immediately
        HALF_OPEN: Testing recovery, limited traffic
    
    Usage:
        breaker = CircuitBreaker("coordinator-br")
        
        result = breaker.call(lambda: requests.get(url))
    """
    
    def __init__(self, name: str, config: CircuitBreakerConfig = None):
        self.name = name
        self.config = config or CircuitBreakerConfig()
        
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.success_count = 0
        self.last_failure_time = 0
        self.half_open_calls = 0
        
        self._lock = threading.Lock()
        
        self.stats = {
            "calls": 0,
            "successes": 0,
            "failures": 0,
            "rejections": 0,
            "state_changes": 0
        }
    
    def call(self, func: Callable[[], Any], fallback: Callable[[], Any] = None) -> Any:
        """
        Execute function through circuit breaker.
        
        Args:
            func: Function to execute
            fallback: Optional fallback if circuit is open
            
        Raises:
            CircuitOpenError: If circuit is open and no fallback
        """
        with self._lock:
            self.stats["calls"] += 1
            
            # Check if we should allow the call
            if not self._should_allow_call():
                self.stats["rejections"] += 1
                if fallback:
                    return fallback()
                raise CircuitOpenError(f"Circuit {self.name} is OPEN")
        
        # Execute the call
        try:
            result = func()
            self._record_success()
            return result
            
        except Exception as e:
            self._record_failure()
            raise e
    
    def _should_allow_call(self) -> bool:
        """Check if call should be allowed based on circuit state."""
        if self.state == CircuitState.CLOSED:
            return True
        
        if self.state == CircuitState.OPEN:
            # Check if timeout has elapsed
            if time.time() - self.last_failure_time >= self.config.reset_timeout:
                self._transition_to(CircuitState.HALF_OPEN)
                return True
            return False
        
        if self.state == CircuitState.HALF_OPEN:
            # Allow limited calls
            if self.half_open_calls < self.config.half_open_max_calls:
                self.half_open_calls += 1
                return True
            return False
        
        return False
    
    def _record_success(self):
        """Record successful call."""
        with self._lock:
            self.stats["successes"] += 1
            
            if self.state == CircuitState.HALF_OPEN:
                self.success_count += 1
                if self.success_count >= self.config.success_threshold:
                    self._transition_to(CircuitState.CLOSED)
            else:
                self.failure_count = 0  # Reset on success
    
    def _record_failure(self):
        """Record failed call."""
        with self._lock:
            self.stats["failures"] += 1
            self.failure_count += 1
            self.last_failure_time = time.time()
            
            if self.state == CircuitState.HALF_OPEN:
                self._transition_to(CircuitState.OPEN)
                
            elif self.state == CircuitState.CLOSED:
                if self.failure_count >= self.config.failure_threshold:
                    self._transition_to(CircuitState.OPEN)
    
    def _transition_to(self, new_state: CircuitState):
        """Transition to new state."""
        old_state = self.state
        self.state = new_state
        self.stats["state_changes"] += 1
        
        if new_state == CircuitState.CLOSED:
            self.failure_count = 0
            self.success_count = 0
        elif new_state == CircuitState.HALF_OPEN:
            self.half_open_calls = 0
            self.success_count = 0
        
        print(f"[CIRCUIT] {self.name}: {old_state.value} → {new_state.value}")
    
    def get_stats(self) -> Dict:
        return {
            "name": self.name,
            "state": self.state.value,
            "failure_count": self.failure_count,
            **self.stats
        }


class CircuitOpenError(Exception):
    """Raised when circuit breaker is open."""
    pass


@dataclass
class RetryConfig:
    """Configuration for retry behavior."""
    max_retries: int = 5
    base_delay: float = 1.0
    max_delay: float = 30.0
    exponential_base: float = 2.0
    jitter: float = 0.5  # Random jitter factor
    retryable_exceptions: Tuple = (
        requests.exceptions.Timeout,
        requests.exceptions.ConnectionError,
        requests.exceptions.HTTPError
    )


class RetryHandler:
    """
    Retry with exponential backoff and jitter.
    
    Usage:
        handler = RetryHandler()
        result = handler.execute(lambda: requests.get(url))
    """
    
    def __init__(self, config: RetryConfig = None):
        self.config = config or RetryConfig()
        
        self.stats = {
            "attempts": 0,
            "retries": 0,
            "successes": 0,
            "failures": 0
        }
    
    def execute(self, func: Callable[[], Any], 
                on_retry: Callable[[int, Exception], None] = None) -> Any:
        """
        Execute function with retry.
        
        Args:
            func: Function to execute
            on_retry: Optional callback on each retry attempt
            
        Raises:
            Last exception if all retries exhausted
        """
        last_exception = None
        
        for attempt in range(self.config.max_retries + 1):
            self.stats["attempts"] += 1
            
            try:
                result = func()
                self.stats["successes"] += 1
                return result
                
            except self.config.retryable_exceptions as e:
                last_exception = e
                
                if attempt < self.config.max_retries:
                    self.stats["retries"] += 1
                    delay = self._calculate_delay(attempt)
                    
                    if on_retry:
                        on_retry(attempt + 1, e)
                    
                    time.sleep(delay)
                    
            except Exception as e:
                # Non-retryable exception
                self.stats["failures"] += 1
                raise e
        
        self.stats["failures"] += 1
        raise last_exception
    
    def _calculate_delay(self, attempt: int) -> float:
        """Calculate delay with exponential backoff and jitter."""
        base_delay = self.config.base_delay * (self.config.exponential_base ** attempt)
        delay = min(base_delay, self.config.max_delay)
        
        # Add jitter
        jitter = delay * self.config.jitter * random.uniform(-1, 1)
        delay = max(0, delay + jitter)
        
        return delay
    
    def get_stats(self) -> Dict:
        return self.stats


class ResilientClient:
    """
    Resilient HTTP client with circuit breaker and retry.
    
    Usage:
        client = ResilientClient()
        
        response = client.post(
            "http://coordinator:5001/api/gradient",
            json={"gradient": encoded}
        )
    """
    
    def __init__(self, circuit_config: CircuitBreakerConfig = None,
                 retry_config: RetryConfig = None,
                 timeout: float = 10.0):
        self.circuit_config = circuit_config or CircuitBreakerConfig()
        self.retry_config = retry_config or RetryConfig()
        self.timeout = timeout
        
        # Per-host circuit breakers
        self.circuit_breakers: Dict[str, CircuitBreaker] = {}
        self._lock = threading.Lock()
        
        # Session with connection pooling
        self.session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=10,
            pool_maxsize=20,
            max_retries=0  # We handle retries ourselves
        )
        self.session.mount('http://', adapter)
        self.session.mount('https://', adapter)
    
    def _get_circuit(self, url: str) -> CircuitBreaker:
        """Get or create circuit breaker for host."""
        from urllib.parse import urlparse
        host = urlparse(url).netloc
        
        with self._lock:
            if host not in self.circuit_breakers:
                self.circuit_breakers[host] = CircuitBreaker(
                    host, self.circuit_config
                )
            return self.circuit_breakers[host]
    
    def get(self, url: str, **kwargs) -> requests.Response:
        """Resilient GET request."""
        return self._request('GET', url, **kwargs)
    
    def post(self, url: str, **kwargs) -> requests.Response:
        """Resilient POST request."""
        return self._request('POST', url, **kwargs)
    
    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        """Execute request with circuit breaker and retry."""
        circuit = self._get_circuit(url)
        retry = RetryHandler(self.retry_config)
        
        kwargs.setdefault('timeout', self.timeout)
        
        def make_request():
            return circuit.call(
                lambda: self.session.request(method, url, **kwargs)
            )
        
        def on_retry(attempt, exception):
            print(f"[RETRY] {method} {url} attempt {attempt}: {exception}")
        
        response = retry.execute(make_request, on_retry)
        response.raise_for_status()
        return response
    
    def send_with_fallback(self, primary_url: str, fallback_url: str,
                          method: str = 'POST', **kwargs) -> requests.Response:
        """Try primary, fall back to secondary on circuit open."""
        try:
            return self._request(method, primary_url, **kwargs)
        except CircuitOpenError:
            print(f"[FALLBACK] Primary {primary_url} circuit open, trying fallback")
            return self._request(method, fallback_url, **kwargs)
    
    def get_all_stats(self) -> Dict:
        """Get stats for all circuit breakers."""
        return {
            host: cb.get_stats()
            for host, cb in self.circuit_breakers.items()
        }


# Decorators for easy use
def with_retry(config: RetryConfig = None):
    """Decorator for retry with backoff."""
    def decorator(func):
        handler = RetryHandler(config)
        
        @wraps(func)
        def wrapper(*args, **kwargs):
            return handler.execute(lambda: func(*args, **kwargs))
        
        return wrapper
    return decorator


def with_circuit_breaker(name: str, config: CircuitBreakerConfig = None):
    """Decorator for circuit breaker protection."""
    breaker = CircuitBreaker(name, config)
    
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            return breaker.call(lambda: func(*args, **kwargs))
        
        return wrapper
    return decorator


# Global client instance
_CLIENT: Optional[ResilientClient] = None


def get_resilient_client() -> ResilientClient:
    """Get or create global resilient client."""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = ResilientClient()
    return _CLIENT


__all__ = [
    'CircuitBreaker',
    'CircuitBreakerConfig',
    'CircuitOpenError',
    'CircuitState',
    'RetryHandler',
    'RetryConfig',
    'ResilientClient',
    'with_retry',
    'with_circuit_breaker',
    'get_resilient_client'
]
