"""
Elysium Distributed Tracing (E2)
Optional OpenTelemetry integration for request tracing.
Falls back to lightweight request-id propagation if OTEL not installed.
"""

import uuid
import time
import logging
from functools import wraps

logger = logging.getLogger(__name__)

_otel_available = False
_tracer = None

try:
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.resources import Resource
    _otel_available = True
except ImportError:
    pass


def init_tracing(service_name="elysium-master", endpoint=None):
    """
    Initialize OpenTelemetry tracing if available.

    Args:
        service_name: Service name for traces
        endpoint: OTLP exporter endpoint (e.g., "http://localhost:4317")
    """
    global _tracer

    if not _otel_available:
        logger.info("OpenTelemetry not installed. Using lightweight request-id tracing.")
        return False

    try:
        resource = Resource.create({"service.name": service_name})
        provider = TracerProvider(resource=resource)

        if endpoint:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
            exporter = OTLPSpanExporter(endpoint=endpoint)
            provider.add_span_processor(BatchSpanProcessor(exporter))

        trace.set_tracer_provider(provider)
        _tracer = trace.get_tracer(service_name)
        logger.info(f"OpenTelemetry tracing initialized (endpoint={endpoint})")
        return True
    except Exception as e:
        logger.warning(f"Failed to initialize OTEL tracing: {e}")
        return False


def get_tracer():
    """Get the configured tracer (or None)."""
    return _tracer


def trace_request(f):
    """Decorator to add tracing to a Flask endpoint."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        from flask import request, g

        # Generate or propagate request ID
        request_id = request.headers.get('X-Request-ID', str(uuid.uuid4())[:8])
        g.request_id = request_id

        # Set logging context
        from services.logging_config import set_request_context, clear_request_context
        set_request_context(request_id=request_id)

        start = time.time()

        if _tracer:
            with _tracer.start_as_current_span(
                f.__name__,
                attributes={
                    "http.method": request.method,
                    "http.url": request.path,
                    "http.request_id": request_id,
                }
            ) as span:
                try:
                    result = f(*args, **kwargs)
                    if hasattr(result, 'status_code'):
                        span.set_attribute("http.status_code", result.status_code)
                    return result
                except Exception as e:
                    span.set_attribute("error", True)
                    span.set_attribute("error.message", str(e))
                    raise
                finally:
                    span.set_attribute("http.duration_ms", round((time.time() - start) * 1000, 1))
                    clear_request_context()
        else:
            try:
                return f(*args, **kwargs)
            finally:
                clear_request_context()

    return wrapper


class RequestIDMiddleware:
    """WSGI middleware to inject X-Request-ID into responses."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        request_id = environ.get('HTTP_X_REQUEST_ID', str(uuid.uuid4())[:8])
        environ['HTTP_X_REQUEST_ID'] = request_id

        def custom_start_response(status, headers, exc_info=None):
            headers.append(('X-Request-ID', request_id))
            return start_response(status, headers, exc_info)

        return self.app(environ, custom_start_response)
