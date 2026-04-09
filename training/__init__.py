"""
Training engines: DiLoCo, DisTrO, GaLore, adaptive staleness, auto-tuning,
distributed checkpoints, P2P gossip, SWARM pipeline, streaming DiLoCo,
Muon/NorMuon/TurboMuon optimizers, DeMo optimizer, HetCCL, transport layer,
SHARDCAST, Mixture-of-Recursions, elastic batch, staleness guard.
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
from training.muon_optimizer import (
    MuonOptimizer,
    TurboMuon,
    NorMuon,
    select_optimizer,
)
from training.demo_optimizer import DeMoOptimizer
from training.hetccl_backend import (
    GPUVendor,
    CommBackend,
    PeerInfo,
    HetCCLBackend,
)
from training.hetccl_transport import TCPGradientTransport, GradientPayload
from training.hetccl_quantizer import (
    CanonicalReducer,
    WorkerQuantizer,
    quantize_symmetric_int8,
    dequantize_symmetric_int8,
)
from training.transport_layer import (
    TransportBackend,
    HTTPTransport,
    QUICTransport,
    RDMATransport,
    PhotonicTransport,
    AdaptiveTransport,
)
from training.shardcast import ShardcastTree, ShardcastNode, BroadcastResult
from training.mixture_of_recursions import (
    RecursiveBlock,
    DepthRouter,
    PathRouter,
    MoRDiPaCoEngine,
)
from training.elastic_batch import ElasticBatchManager
from training.staleness_guard import StalenessLevel, WorkerSyncState, StalenessGuard
from training.chaos_scheduler import ChaosScheduler, WorkerTier, TierConfig
from training.gradient_bank import GradientBank, compress_gradient, decompress_gradient
from training.quality_pipeline import (
    QualityAwareCompressor,
    ConvergenceMonitor,
    OptimizerSelector,
    create_enhanced_engine,
)
from training.quality_aggregator import QualityAwareAggregator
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
    # Muon Optimizer Family
    "MuonOptimizer",
    "TurboMuon",
    "NorMuon",
    "select_optimizer",
    # DeMo Optimizer
    "DeMoOptimizer",
    # HetCCL
    "GPUVendor",
    "CommBackend",
    "PeerInfo",
    "HetCCLBackend",
    # Transport Layer
    "TransportBackend",
    "HTTPTransport",
    "QUICTransport",
    "RDMATransport",
    "PhotonicTransport",
    "AdaptiveTransport",
    # SHARDCAST
    "ShardcastTree",
    "ShardcastNode",
    "BroadcastResult",
    # Mixture-of-Recursions + DiPaCo
    "RecursiveBlock",
    "DepthRouter",
    "PathRouter",
    "MoRDiPaCoEngine",
    # Elastic Batch
    "ElasticBatchManager",
    # Staleness Guard
    "StalenessLevel",
    "WorkerSyncState",
    "StalenessGuard",
    # Quality Pipeline
    "QualityAwareCompressor",
    "ConvergenceMonitor",
    "OptimizerSelector",
    "create_enhanced_engine",
    # Quality Aggregator
    "QualityAwareAggregator",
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
    # Chaos-Native Training
    "ChaosScheduler",
    "WorkerTier",
    "TierConfig",
    # Gradient Bank (store-and-forward)
    "GradientBank",
    "compress_gradient",
    "decompress_gradient",
    # HetCCL Transport + INT8 Canonical Quantizer
    "TCPGradientTransport",
    "GradientPayload",
    "CanonicalReducer",
    "WorkerQuantizer",
    "quantize_symmetric_int8",
    "dequantize_symmetric_int8",
]
