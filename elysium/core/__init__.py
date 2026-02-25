"""Core infrastructure: app factory, config, state store."""

from elysium.core.config import config
from elysium.core.state_store import StateStore

__all__ = ["config", "StateStore"]
