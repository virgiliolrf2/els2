"""
Elysium Centralized Logging System
Provides structured logging with JSON formatting and multiple handlers.
"""

import logging
import sys
import json
import os
from datetime import datetime
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path


class JSONFormatter(logging.Formatter):
    """
    Custom formatter that outputs logs as JSON for easy parsing and analysis.
    """
    
    def format(self, record):
        log_obj = {
            'timestamp': datetime.utcfromtimestamp(record.created).isoformat() + 'Z',
            'level': record.levelname,
            'logger': record.name,
            'module': record.module,
            'function': record.funcName,
            'line': record.lineno,
            'message': record.getMessage(),
        }
        
        # Add custom fields if present
        if hasattr(record, 'worker_id'):
            log_obj['worker_id'] = record.worker_id
        
        if hasattr(record, 'job_id'):
            log_obj['job_id'] = record.job_id
        
        if hasattr(record, 'user_id'):
            log_obj['user_id'] = record.user_id
        
        if hasattr(record, 'duration_ms'):
            log_obj['duration_ms'] = record.duration_ms
        
        # Add exception info if present
        if record.exc_info:
            log_obj['exception'] = self.formatException(record.exc_info)
        
        # Add extra fields
        if hasattr(record, 'extra_data'):
            log_obj['extra'] = record.extra_data
        
        return json.dumps(log_obj)


class ColoredConsoleFormatter(logging.Formatter):
    """
    Formatter with color coding for console output (Windows compatible).
    """
    
    # ANSI color codes
    COLORS = {
        'DEBUG': '\033[36m',      # Cyan
        'INFO': '\033[32m',       # Green
        'WARNING': '\033[33m',    # Yellow
        'ERROR': '\033[31m',      # Red
        'CRITICAL': '\033[35m',   # Magenta
    }
    RESET = '\033[0m'
    
    # Emoji indicators
    EMOJI = {
        'DEBUG': '🔍',
        'INFO': '✅',
        'WARNING': '⚠️',
        'ERROR': '❌',
        'CRITICAL': '🔥',
    }
    
    def __init__(self, use_colors=True, use_emoji=True):
        super().__init__()
        self.use_colors = use_colors and sys.platform != 'win32'  # Colors work better on Unix
        self.use_emoji = use_emoji
    
    def format(self, record):
        levelname = record.levelname
        
        # Add color
        if self.use_colors:
            levelname_colored = f"{self.COLORS.get(levelname, '')}{levelname}{self.RESET}"
        else:
            levelname_colored = levelname
        
        # Add emoji
        if self.use_emoji:
            emoji = self.EMOJI.get(levelname, '•')
            prefix = f"{emoji} "
        else:
            prefix = ""
        
        # Format message
        timestamp = datetime.fromtimestamp(record.created).strftime('%Y-%m-%d %H:%M:%S')
        
        # Build log line
        parts = [
            f"{prefix}{timestamp}",
            f"[{levelname_colored}]",
            f"{record.name}:",
            record.getMessage()
        ]
        
        # Add context if available
        context_parts = []
        if hasattr(record, 'worker_id'):
            context_parts.append(f"worker={record.worker_id}")
        if hasattr(record, 'job_id'):
            context_parts.append(f"job={record.job_id}")
        
        if context_parts:
            parts.append(f"({', '.join(context_parts)})")
        
        return ' '.join(parts)


def setup_logger(
    name,
    log_file=None,
    level=logging.INFO,
    log_dir='logs',
    max_bytes=10*1024*1024,  # 10MB
    backup_count=5,
    json_format=False,
    console_output=True
):
    """
    Setup and configure a logger with multiple handlers.
    
    Args:
        name: Logger name
        log_file: Log file name (optional)
        level: Logging level
        log_dir: Directory for log files
        max_bytes: Max size of log file before rotation
        backup_count: Number of backup files to keep
        json_format: Use JSON formatting for file handler
        console_output: Enable console output
    
    Returns:
        Configured logger instance
    """
    # Create logger
    logger = logging.getLogger(name)
    logger.setLevel(level)
    
    # Avoid duplicate handlers
    if logger.handlers:
        return logger
    
    # Create log directory
    if log_file:
        log_path = Path(log_dir)
        log_path.mkdir(parents=True, exist_ok=True)
        
        # File handler with rotation
        file_handler = RotatingFileHandler(
            log_path / log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding='utf-8'
        )
        file_handler.setLevel(level)
        
        # Choose formatter
        if json_format:
            file_handler.setFormatter(JSONFormatter())
        else:
            file_handler.setFormatter(logging.Formatter(
                '%(asctime)s [%(levelname)s] %(name)s: %(message)s'
            ))
        
        logger.addHandler(file_handler)
    
    # Console handler
    if console_output:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)
        console_handler.setFormatter(ColoredConsoleFormatter())
        logger.addHandler(console_handler)
    
    # Fix Windows encoding
    if sys.platform == 'win32':
        for handler in logger.handlers:
            if isinstance(handler, logging.StreamHandler):
                handler.stream.reconfigure(encoding='utf-8')
    
    return logger


def get_elysium_logger(component='elysium'):
    """
    Get or create Elysium logger for specific component.
    
    Args:
        component: Component name (master, node, runner, etc.)
    
    Returns:
        Logger instance
    """
    logger_name = f"elysium.{component}"
    
    # Check if logger already exists
    if logger_name in logging.Logger.manager.loggerDict:
        return logging.getLogger(logger_name)
    
    # Create new logger
    log_file = f"{component}.log"
    return setup_logger(
        logger_name,
        log_file=log_file,
        level=logging.INFO,
        json_format=True,
        console_output=True
    )


class LogContext:
    """
    Context manager for adding contextual information to logs.
    
    Usage:
        with LogContext(logger, worker_id='worker_123', job_id='job_456'):
            logger.info('Processing task')
            # Log will include worker_id and job_id
    """
    
    def __init__(self, logger, **context):
        self.logger = logger
        self.context = context
        self.old_factory = None
    
    def __enter__(self):
        # Save old factory
        self.old_factory = logging.getLogRecordFactory()
        
        # Create new factory with context
        context = self.context
        
        def record_factory(*args, **kwargs):
            record = self.old_factory(*args, **kwargs)
            for key, value in context.items():
                setattr(record, key, value)
            return record
        
        logging.setLogRecordFactory(record_factory)
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        # Restore old factory
        logging.setLogRecordFactory(self.old_factory)


class PerformanceLogger:
    """
    Utility to log performance metrics.
    
    Usage:
        perf = PerformanceLogger(logger, 'database_query')
        with perf:
            # Execute operation
            db.query(...)
        # Automatically logs duration
    """
    
    def __init__(self, logger, operation_name):
        self.logger = logger
        self.operation_name = operation_name
        self.start_time = None
    
    def __enter__(self):
        import time
        self.start_time = time.time()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        import time
        duration_ms = (time.time() - self.start_time) * 1000
        
        extra = {'duration_ms': duration_ms, 'operation': self.operation_name}
        
        if exc_type:
            self.logger.error(
                f"{self.operation_name} failed after {duration_ms:.2f}ms",
                extra=extra
            )
        else:
            self.logger.info(
                f"{self.operation_name} completed in {duration_ms:.2f}ms",
                extra=extra
            )


def log_exception(logger, exc, context=None):
    """
    Helper to log exceptions with context.
    
    Args:
        logger: Logger instance
        exc: Exception object
        context: Additional context dictionary
    """
    extra = {'extra_data': context or {}}
    logger.error(
        f"Exception occurred: {type(exc).__name__}: {str(exc)}",
        exc_info=True,
        extra=extra
    )


# Convenience function for common logging patterns
def log_job_event(logger, event, job_id, **kwargs):
    """Log job-related events with consistent format"""
    logger.info(
        f"Job event: {event}",
        extra={'job_id': job_id, 'event': event, **kwargs}
    )


def log_worker_event(logger, event, worker_id, **kwargs):
    """Log worker-related events with consistent format"""
    logger.info(
        f"Worker event: {event}",
        extra={'worker_id': worker_id, 'event': event, **kwargs}
    )


# Initialize default loggers
master_logger = None
node_logger = None
runner_logger = None


def init_logging_system():
    """Initialize all Elysium loggers"""
    global master_logger, node_logger, runner_logger
    
    master_logger = get_elysium_logger('master')
    node_logger = get_elysium_logger('node')
    runner_logger = get_elysium_logger('runner')
    
    master_logger.info("Elysium logging system initialized")


# Auto-initialize on import
if __name__ != '__main__':
    init_logging_system()
