"""Tests for els/config.py - validate defaults and input validation."""
import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from els.config import (
    DEFAULT_LORA_CONFIG,
    TARGET_MODULES,
    DEFAULT_TRAINING_ARGS,
    QUANTIZATION_4BIT,
    LEARNING_RATE_DEFAULTS,
    validate_training_args,
)


class TestDefaultConfigs:
    def test_lora_config_has_required_keys(self):
        required = {"r", "lora_alpha", "lora_dropout", "bias", "task_type"}
        assert required.issubset(DEFAULT_LORA_CONFIG.keys())

    def test_lora_rank_positive(self):
        assert DEFAULT_LORA_CONFIG["r"] > 0

    def test_target_modules_has_default(self):
        assert "default" in TARGET_MODULES
        assert len(TARGET_MODULES["default"]) > 0

    def test_training_args_has_required_keys(self):
        required = {
            "per_device_train_batch_size", "gradient_accumulation_steps",
            "warmup_steps", "max_steps", "learning_rate", "logging_steps",
        }
        assert required.issubset(DEFAULT_TRAINING_ARGS.keys())

    def test_warmup_steps_is_10(self):
        assert DEFAULT_TRAINING_ARGS["warmup_steps"] == 10

    def test_scheduler_is_cosine(self):
        assert DEFAULT_TRAINING_ARGS["lr_scheduler_type"] == "cosine"

    def test_quantization_4bit_config(self):
        assert QUANTIZATION_4BIT["load_in_4bit"] is True
        assert QUANTIZATION_4BIT["bnb_4bit_quant_type"] == "nf4"

    def test_learning_rate_defaults_all_positive(self):
        for module, lr in LEARNING_RATE_DEFAULTS.items():
            assert lr > 0, f"{module} has non-positive LR: {lr}"


class TestValidateTrainingArgs:
    def test_valid_args_pass(self):
        validate_training_args(learning_rate=2e-4, max_steps=100, max_seq_length=2048)

    def test_learning_rate_too_high(self):
        with pytest.raises(ValueError, match="learning_rate"):
            validate_training_args(learning_rate=1.0)

    def test_learning_rate_too_low(self):
        with pytest.raises(ValueError, match="learning_rate"):
            validate_training_args(learning_rate=1e-9)

    def test_learning_rate_negative(self):
        with pytest.raises(ValueError, match="learning_rate"):
            validate_training_args(learning_rate=-1)

    def test_max_steps_zero(self):
        with pytest.raises(ValueError, match="max_steps"):
            validate_training_args(max_steps=0)

    def test_max_steps_negative(self):
        with pytest.raises(ValueError, match="max_steps"):
            validate_training_args(max_steps=-10)

    def test_max_seq_length_too_small(self):
        with pytest.raises(ValueError, match="max_seq_length"):
            validate_training_args(max_seq_length=32)

    def test_max_seq_length_too_large(self):
        with pytest.raises(ValueError, match="max_seq_length"):
            validate_training_args(max_seq_length=200000)

    def test_none_values_are_skipped(self):
        validate_training_args(learning_rate=None, max_steps=None, max_seq_length=None)
