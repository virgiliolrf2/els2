"""
Elysium Structured Logging (E1)
JSON-formatted logging with context fields for distributed tracing.
"""

import json
import time
import logging
import os
import threading

_request_context = threading.local()


def set_request_context(**kwargs):
    """Set context fields for the current request (e.g., request_id, worker_id)."""
    for k, v in kwargs.items():
        setattr(_request_context, k, v)


def clear_request_context():
    """Clear all context fields after request completes."""
    _request_context.__dict__.clear()


class StructuredFormatter(logging.Formatter):
    """JSON-structured log formatter."""

    def format(self, record):
        log_entry = {
            'timestamp': time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(record.created)),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
        }

        # Add request context if available
        for key in ('request_id', 'worker_id', 'job_id', 'user_id'):
            val = getattr(_request_context, key, None)
            if val:
                log_entry[key] = val

        # Add extra fields from record
        if hasattr(record, 'extra_fields'):
            log_entry.update(record.extra_fields)

        # Add exception info
        if record.exc_info and record.exc_info[0]:
            log_entry['exception'] = self.formatException(record.exc_info)

        return json.dumps(log_entry, default=str)


class TextFormatter(logging.Formatter):
    """Human-readable log formatter for development."""

    def format(self, record):
        ts = time.strftime('%H:%M:%S', time.localtime(record.created))
        ctx_parts = []
        for key in ('request_id', 'worker_id', 'job_id'):
            val = getattr(_request_context, key, None)
            if val:
                ctx_parts.append(f"{key}={val[:12]}")
        ctx = f" [{' '.join(ctx_parts)}]" if ctx_parts else ""
        msg = record.getMessage()
        return f"{ts} [{record.levelname}] {record.name}{ctx}: {msg}"


def configure_logging(format_type="json", level="INFO"):
    """
    Configure application-wide logging.

    Args:
        format_type: "json" for structured, "text" for human-readable
        level: Log level string (DEBUG, INFO, WARNING, ERROR)
    """
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Remove existing handlers
    for handler in root.handlers[:]:
        root.removeHandler(handler)

    handler = logging.StreamHandler()

    if format_type == "json":
        handler.setFormatter(StructuredFormatter())
    else:
        handler.setFormatter(TextFormatter())

    root.addHandler(handler)

    # Reduce noise from libraries
    for lib_logger in ('urllib3', 'werkzeug', 'stripe'):
        logging.getLogger(lib_logger).setLevel(logging.WARNING)
