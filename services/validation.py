"""
Elysium Request Validation Layer (F2)
Lightweight request validation without external dependencies.
"""

import re
from functools import wraps
from flask import request, jsonify


class ValidationError(Exception):
    def __init__(self, field, message):
        self.field = field
        self.message = message
        super().__init__(f"{field}: {message}")


class Schema:
    """Declarative request validation schema."""

    def __init__(self, fields):
        """
        Args:
            fields: dict of {field_name: FieldSpec}
        """
        self.fields = fields

    def validate(self, data):
        """Validate data against schema. Returns (cleaned_data, errors)."""
        if data is None:
            return None, {"_body": "Request body is required"}

        cleaned = {}
        errors = {}

        for name, spec in self.fields.items():
            value = data.get(name)

            # Required check
            if value is None:
                if spec.get('required', False):
                    errors[name] = f"Field '{name}' is required"
                elif 'default' in spec:
                    cleaned[name] = spec['default']
                continue

            # Type check
            expected_type = spec.get('type')
            if expected_type:
                if expected_type == 'string' and not isinstance(value, str):
                    errors[name] = f"Expected string, got {type(value).__name__}"
                    continue
                elif expected_type == 'int' and not isinstance(value, int):
                    try:
                        value = int(value)
                    except (ValueError, TypeError):
                        errors[name] = f"Expected integer"
                        continue
                elif expected_type == 'float' and not isinstance(value, (int, float)):
                    try:
                        value = float(value)
                    except (ValueError, TypeError):
                        errors[name] = f"Expected number"
                        continue
                elif expected_type == 'bool' and not isinstance(value, bool):
                    errors[name] = f"Expected boolean"
                    continue
                elif expected_type == 'list' and not isinstance(value, list):
                    errors[name] = f"Expected list"
                    continue
                elif expected_type == 'dict' and not isinstance(value, dict):
                    errors[name] = f"Expected object"
                    continue

            # Min/max for numbers
            if isinstance(value, (int, float)):
                if 'min' in spec and value < spec['min']:
                    errors[name] = f"Minimum value is {spec['min']}"
                    continue
                if 'max' in spec and value > spec['max']:
                    errors[name] = f"Maximum value is {spec['max']}"
                    continue

            # Min/max length for strings
            if isinstance(value, str):
                if 'min_length' in spec and len(value) < spec['min_length']:
                    errors[name] = f"Minimum length is {spec['min_length']}"
                    continue
                if 'max_length' in spec and len(value) > spec['max_length']:
                    errors[name] = f"Maximum length is {spec['max_length']}"
                    continue

            # Pattern for strings
            if isinstance(value, str) and 'pattern' in spec:
                if not re.match(spec['pattern'], value):
                    errors[name] = spec.get('pattern_error', f"Invalid format")
                    continue

            # Enum check
            if 'enum' in spec and value not in spec['enum']:
                errors[name] = f"Must be one of: {spec['enum']}"
                continue

            cleaned[name] = value

        return cleaned, errors


def validate_json(schema_dict):
    """
    Decorator to validate JSON request body against a schema.

    Usage:
        @app.route('/api/example', methods=['POST'])
        @validate_json({
            'name': {'type': 'string', 'required': True, 'min_length': 1},
            'count': {'type': 'int', 'min': 0, 'default': 10},
        })
        def example_endpoint(validated_data):
            ...
    """
    schema = Schema(schema_dict)

    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            data = request.get_json(silent=True)
            cleaned, errors = schema.validate(data)
            if errors:
                return jsonify({'errors': errors}), 400
            kwargs['validated_data'] = cleaned
            return f(*args, **kwargs)
        return wrapper
    return decorator


# Common field specs for reuse
EMAIL_FIELD = {
    'type': 'string',
    'required': True,
    'pattern': r'^[^@\s]+@[^@\s]+\.[^@\s]+$',
    'pattern_error': 'Invalid email format',
    'max_length': 320,
}

WALLET_ID_FIELD = {
    'type': 'string',
    'required': True,
    'min_length': 3,
    'max_length': 512,
}

JOB_ID_FIELD = {
    'type': 'string',
    'required': True,
    'min_length': 1,
    'max_length': 128,
}

WORKER_ID_FIELD = {
    'type': 'string',
    'required': True,
    'min_length': 1,
    'max_length': 128,
}
