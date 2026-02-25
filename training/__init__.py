"""
Training engines: DiLoCo, DisTrO, GaLore, adaptive staleness, auto-tuning,
distributed checkpoints, P2P gossip, SWARM pipeline, streaming DiLoCo.
"""

from training.diloco_engine import DiLoCoEngine
from training.adaptive_staleness import (
    AdaptiveStalenessController,
    UCB1Bandit,
    WorkerProfile,
    ArmStats,
)
from training.auto_tuner import (
    PopulationBasedTrainer,
    HyperparamConfig,
)
from training.p2p_gossip_bridge import (
    P2PGossipBridge,
    GossipGradientExchanger,
    SuperPeerElector,
    PeerLatencyTracker,
    create_gossip_bridge,
)
from training.streaming_diloco import StreamingDiLoCo
from training.activation_compressor import ActivationCompressor, AdaptiveMicrobatchSizer
from training.swarm_pipeline_engine import (
    SwarmTopologyManager,
    SwarmRouter,
    PipelineStage,
    ZeroBubbleScheduler,
    StaleActivationBuffer,
    PipelineTopology,
    WorkerInfo,
    StageAssignment,
)

__all__ = [
    "DiLoCoEngine",
    "AdaptiveStalenessController",
    "UCB1Bandit",
    "WorkerProfile",
    "ArmStats",
    "PopulationBasedTrainer",
    "HyperparamConfig",
    "P2PGossipBridge",
    "GossipGradientExchanger",
    "SuperPeerElector",
    "PeerLatencyTracker",
    "create_gossip_bridge",
    # SWARM Pipeline
    "StreamingDiLoCo",
    "ActivationCompressor",
    "AdaptiveMicrobatchSizer",
    "SwarmTopologyManager",
    "SwarmRouter",
    "PipelineStage",
    "ZeroBubbleScheduler",
    "StaleActivationBuffer",
    "PipelineTopology",
    "WorkerInfo",
    "StageAssignment",
]
