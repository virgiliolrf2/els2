# Els - Elysium Fine-Tuning SDK
# Universal AI model training library - supports LLM, VLM, Audio, RL, Classification

from . import llm
from . import vision
from . import data
from . import utils
from . import models
from . import rl
from . import audio
from . import classification
from . import bitnet
from . import cpu_training

__version__ = "1.1.0"
__all__ = [
    "llm",           # LLM fine-tuning (Llama, Mistral, etc.)
    "vision",        # VLM fine-tuning (LLaVA, CLIP, etc.)
    "data",          # Dataset preparation
    "utils",         # Utilities (save, export, VRAM estimation)
    "models",        # Model registry and auto-detection
    "rl",            # Reinforcement Learning (DPO, PPO, ORPO)
    "audio",         # Audio models (Whisper, TTS)
    "classification", # Text classification & NER
    "bitnet",        # BitNet 1.58-bit training
    "cpu_training",  # CPU-optimized training
]

