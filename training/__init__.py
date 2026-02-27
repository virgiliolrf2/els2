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
from training.diloco_compression import (
    quantize_int8,
    dequantize_int8,
    serialize_compressed_gradient,
    deserialize_compressed_gradient,
    compute_compression_stats,
    quantize_ternary,
    dequantize_ternary,
    serialize_ternary_gradient,
    deserialize_ternary_gradient,
    auto_compress,
    auto_decompress,
)
from training.evolutionary_engine import (
    EvolutionaryEngine,
    EvolutionaryConfig,
    SharedNoiseTable,
    serialize_seeds,
    deserialize_seeds,
    serialize_fitness_results,
    deserialize_fitness_results,
)
from training.forward_forward_engine import (
    ForwardForwardEngine,
    ForwardForwardConfig,
    ForwardForwardLayer,
)
from training.hybrid_coordinator import (
    HybridCoordinator,
    HybridTrainingConfig,
    TrainingAlgorithm,
    WorkerCapabilities as HybridWorkerCapabilities,
)
from training.speculative_sgd import SpeculativeSGD, SpeculativeSGDConfig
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
    # DiLoCo Compression
    "quantize_int8",
    "dequantize_int8",
    "serialize_compressed_gradient",
    "deserialize_compressed_gradient",
    "compute_compression_stats",
    # Ternary Compression (BitNet)
    "quantize_ternary",
    "dequantize_ternary",
    "serialize_ternary_gradient",
    "deserialize_ternary_gradient",
    "auto_compress",
    "auto_decompress",
    # Evolutionary Strategies
    "EvolutionaryEngine",
    "EvolutionaryConfig",
    "SharedNoiseTable",
    "serialize_seeds",
    "deserialize_seeds",
    "serialize_fitness_results",
    "deserialize_fitness_results",
    # Forward-Forward
    "ForwardForwardEngine",
    "ForwardForwardConfig",
    "ForwardForwardLayer",
    # Hybrid Coordinator
    "HybridCoordinator",
    "HybridTrainingConfig",
    "TrainingAlgorithm",
    "HybridWorkerCapabilities",
    # Speculative SGD
    "SpeculativeSGD",
    "SpeculativeSGDConfig",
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
