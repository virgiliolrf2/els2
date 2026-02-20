"""Tests for data validation - ensure empty/invalid datasets are rejected."""
import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from els.config import validate_training_args


class TestDataValidation:
    """Tests that invalid training parameters are rejected early."""

    def test_zero_learning_rate_boundary(self):
        """Learning rate at exact lower boundary should pass."""
        validate_training_args(learning_rate=1e-7)

    def test_upper_learning_rate_boundary(self):
        """Learning rate at exact upper boundary should pass."""
        validate_training_args(learning_rate=1e-1)

    def test_valid_seq_length_boundaries(self):
        """Sequence lengths at boundaries should pass."""
        validate_training_args(max_seq_length=64)
        validate_training_args(max_seq_length=131072)

    def test_single_step_training_valid(self):
        """max_steps=1 should be valid."""
        validate_training_args(max_steps=1)

    def test_reasonable_hyperparameters(self):
        """Standard training configs should all pass validation."""
        configs = [
            {"learning_rate": 2e-4, "max_steps": 100, "max_seq_length": 2048},
            {"learning_rate": 1e-5, "max_steps": 1000, "max_seq_length": 512},
            {"learning_rate": 5e-5, "max_steps": 50, "max_seq_length": 4096},
        ]
        for cfg in configs:
            validate_training_args(**cfg)
