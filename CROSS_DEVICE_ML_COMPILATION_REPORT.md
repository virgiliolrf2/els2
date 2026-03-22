# Cross-Device ML Compilation for Distributed Training Platforms
## Feasibility & Architecture Report — March 2026

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Apache TVM (2025-2026 State)](#2-apache-tvm)
3. [MLIR Ecosystem (torch-mlir + IREE)](#3-mlir-ecosystem)
4. [ONNX Runtime Cross-Platform](#4-onnx-runtime)
5. [Apple MLX Framework](#5-apple-mlx)
6. [Qualcomm AI Engine Direct (QNN)](#6-qualcomm-qnn)
7. [ExecuTorch (Meta)](#7-executorch)
8. [Heterogeneous Distributed Training](#8-heterogeneous-training)
9. [Geo-Aware Task Routing](#9-geo-aware-routing)
10. [Recommended Architecture for Elysium](#10-recommended-architecture)
11. [Sources](#11-sources)

---

## 1. Executive Summary

Building a system that takes a PyTorch training script, compiles it on-the-fly for heterogeneous workers (NVIDIA GPU + Apple M3 + Snapdragon + AMD), and supports both training and inference is **feasible but requires a layered approach**. No single compiler or runtime covers all targets with training support today. The practical architecture is:

| Layer | Tool | Coverage |
|-------|------|----------|
| **Primary (NVIDIA)** | Native PyTorch + CUDA | RTX 3090/4090 — full training + inference |
| **Secondary (AMD)** | PyTorch + ROCm/HIP | RX 7900 XTX, MI250/300 — full training + inference |
| **Tertiary (Apple)** | MLX | M1-M5 — training + inference (separate codepath) |
| **Inference-only expansion** | ONNX Runtime + EPs | DirectML, CoreML, QNN, OpenVINO, Vulkan |
| **Edge/NPU inference** | ExecuTorch | Mobile, Snapdragon NPU, ARM |
| **Compiler layer** | TVM/MLC-LLM | Cross-backend code generation for inference |
| **Communication** | DiLoCo/OpenDiLoCo | Low-bandwidth gradient sync across WAN |

**Key finding**: Training across truly heterogeneous hardware (NVIDIA + AMD + Apple in the same job) is now demonstrated in research (HetCCL, 2026) but remains experimental. The practical near-term approach is **homogeneous training islands with heterogeneous inference**.

---

## 2. Apache TVM

### 2.1 Current State (2025-2026)

TVM is the most mature cross-device ML compiler. The TVM Unity architecture (post-0.15) unifies two IR levels:

- **Relax** (graph-level): High-level dataflow IR replacing Relay
- **TensorIR** (tensor-level): Low-level loop-nest IR for kernel optimization
- **IRModule**: Central abstraction holding both Relax and TensorIR functions

The compilation pipeline:
```
PyTorch Model
  → torch.export / FX graph
    → Relax IR (graph-level)
      → LegalizeOps (lower to call_tir)
        → TensorIR PrimFuncs (kernel-level)
          → Target-specific codegen (CUDA/Metal/Vulkan/SPIR-V/LLVM)
```

### 2.2 Backend Support Matrix

| Backend | Status | Notes |
|---------|--------|-------|
| CUDA | Mature | Full LLVM-based codegen |
| ROCm | Mature | Via HIP/LLVM pipeline |
| Metal | Active (Oct 2025) | Apple GPU device support added |
| Vulkan | Active | SPIR-V codegen, cross-platform |
| WebGPU | Active (Feb 2025) | WGSL/SPIR-V codegen, browser deployment |
| OpenCL | Stable | Android/ARM Mali GPUs |
| ARM CPU | Stable | Via LLVM backend |
| x86 CPU | Stable | Via LLVM backend |
| Apple ANE | **Not supported** | No compiler target — ANE uses proprietary APIs |
| Qualcomm Hexagon | Partial | Via Hexagon DSP SDK, limited |

### 2.3 Performance vs Native CUDA

Direct TVM-vs-CUDA benchmarks are scarce in public literature. However, MLC-LLM (built on TVM Unity) provides reference points:

- **ROCm via TVM**: AMD GPUs reach ~80% of NVIDIA RTX 4090 speed for single-batch LLM inference
- **Vulkan via TVM**: Competitive with native on supported operations, but kernel fusion is less aggressive than CUDA-specific paths
- **WebGPU via TVM**: Approaches native GPU performance for inference workloads in browser
- **Metal via TVM**: Functional but Apple's own MLX framework is faster on M-series due to unified memory optimizations

MLC-LLM claims to be "possibly the fastest inferencing engine" when compiled for CUDA, suggesting TVM's auto-tuning can match hand-optimized kernels for inference.

### 2.4 Training Support (Backpropagation)

**This is TVM's critical weakness for Elysium's use case.**

- TVM's Relay IR had an RFC for automatic differentiation (reverse-mode AD) but it was never fully completed
- Relax IR includes `call_tir_with_grad` intrinsic for binding gradient functions, but it's experimental
- TVM has "started to do some simple training" (per the project maintainers) but it will "take some time before it can be truly implemented"
- **No production-ready training pipeline exists in TVM as of March 2026**

**Verdict**: TVM is excellent for **inference compilation** across devices but cannot replace PyTorch for training. Use TVM/MLC-LLM for the inference mesh; keep PyTorch native for training.

### 2.5 Python API for Dynamic Compilation

TVM provides a Python-first API through `tvm.relax`:
```python
import tvm
from tvm import relax

# Load PyTorch model via FX
mod = relax.frontend.from_fx(torch_fx_module, input_info)

# Apply optimization passes
mod = relax.transform.LegalizeOps()(mod)
mod = tvm.tir.transform.DefaultGPUSchedule()(mod)

# Compile for target
target = tvm.target.Target("cuda")  # or "metal", "vulkan", "webgpu"
exe = relax.build(mod, target)
```

Compilation can be triggered on-the-fly when a worker registers, with the compiled artifact cached per (model_hash, target_hardware) tuple.

---

## 3. MLIR Ecosystem (torch-mlir + IREE)

### 3.1 torch-mlir

Bridges PyTorch to the MLIR ecosystem:

```
PyTorch (torch.export / FX / TorchScript)
  → Torch dialect (MLIR)
    → Linalg-on-Tensors dialect
      → Target-specific lowering (IREE, custom backends)
```

- Maintained under the LLVM project umbrella
- Integrates with `torch.compile` via Dynamo backend
- Supports most PyTorch operators, with ongoing coverage expansion
- `iree-turbine` provides tight integration between torch-mlir and IREE

### 3.2 IREE (Intermediate Representation Execution Environment)

IREE is a retargetable ML compiler and runtime. Supported backends:

| Backend | Target | Codegen |
|---------|--------|---------|
| `llvm-cpu` | x86, ARM, RISC-V | LLVM native |
| `cuda` | NVIDIA GPUs | LLVM GPU |
| `rocm` | AMD GPUs | LLVM GPU |
| `vulkan-spirv` | Cross-platform GPUs | SPIR-V |
| `metal-spirv` | Apple GPUs | SPIR-V → Metal |
| `vmvx` | Portable CPU fallback | Virtual machine |

IREE scales from datacenter to microcontrollers (50KB runtime footprint).

**Key strengths**:
- Truly portable binary format (`.vmfb` flatbuffers)
- Streaming execution model (pipeline parallelism)
- AMD submitted IREE-based SDXL to MLPerf (April 2025)
- Active development on RISC-V microkernel support

**NPU targeting**: IREE does not directly target Apple ANE or Qualcomm Hexagon NPU. These require vendor-specific SDKs (CoreML, QNN). However, IREE's Vulkan path can target Qualcomm Adreno GPUs.

### 3.3 MLIR Training Support

Like TVM, MLIR/IREE is primarily inference-focused. However:
- MLIR's gradient dialect exists in research
- StableHLO (the MLIR dialect backing JAX/XLA) does support training
- For PyTorch training, the native autograd + torch.compile path is more mature

**Verdict**: IREE is strong for **portable inference deployment** across diverse hardware. The `vulkan-spirv` backend is the best option for maximum device coverage. Not suitable for training workloads.

---

## 4. ONNX Runtime Cross-Platform

### 4.1 Execution Providers (2025-2026)

ONNX Runtime has the **broadest execution provider ecosystem**:

| EP | Target Hardware | Training | Status |
|----|----------------|----------|--------|
| CUDA | NVIDIA GPUs | Yes (ORTModule) | Mature |
| TensorRT | NVIDIA GPUs | No | Mature |
| ROCm | AMD GPUs | Partial | Active |
| DirectML | Windows GPUs (any vendor) | No | Mature |
| CoreML | Apple (CPU/GPU/ANE) | No | Mature |
| QNN | Qualcomm Snapdragon NPU | No | Active (v2.42.0) |
| OpenVINO | Intel CPU/GPU/NPU | No | Mature (2025.3) |
| ACL | ARM CPUs | No | Stable |
| XNNPACK | ARM/x86 CPUs | No | Stable |
| WebGPU | Browser | No | Active |
| NNAPI | Android | No | Deprecated → QNN |

### 4.2 Training Support (ORTModule)

ONNX Runtime Training is **production-ready for CUDA**:

- `ORTModule` wraps a PyTorch `nn.Module` with a single line change
- Automatically exports ONNX graph, runs optimized forward + backward
- **Up to 37% training throughput increase** over native PyTorch
- **Up to 86% speedup** when combined with DeepSpeed
- Supports DeepSpeed FP16, ZeRO Stage 1 and 2
- Requires `torch.nn.parallel.DistributedDataParallel` (not DataParallel)

**Critical limitation**: ORTModule training is CUDA-only. The other EPs (DirectML, CoreML, QNN, OpenVINO) are inference-only.

### 4.3 Mobile Deployment

`onnxruntime-mobile` provides:
- Reduced binary size (selective op registration)
- Pre-optimized models (ONNX → ORT format)
- iOS (CoreML EP) and Android (NNAPI/QNN EP) native packages

**Verdict**: ONNX Runtime is the best **inference portability layer** with the widest hardware coverage. For Elysium, export trained models to ONNX for inference on non-CUDA workers. Training remains CUDA-bound.

---

## 5. Apple MLX Framework

### 5.1 Architecture

MLX is Apple's array framework, purpose-built for Apple Silicon:

- **Unified memory**: No CPU-GPU data transfer overhead — arrays live in shared memory
- **Lazy evaluation**: Computation graph built and optimized before execution
- **Metal backend**: Uses Metal Performance Shaders and (on M5) Neural Accelerator TensorOps
- **NumPy-like API**: Familiar to Python ML developers

### 5.2 Training Capabilities

MLX **supports training natively**:
- Full autograd (reverse-mode automatic differentiation)
- `mlx.nn` module with standard layers (Linear, Conv, Attention, etc.)
- Optimizers (SGD, Adam, AdamW, etc.)
- Mixed precision (FP16/BF16 on supported chips)

### 5.3 Distributed Training (Multi-Node)

As of August 2025, MLX supports distributed training without requiring MPI:
- `mlx.distributed` module with built-in collective operations
- Ring all-reduce over network
- Model parallelism for splitting across multiple Macs
- Community frameworks: `mlx-distributed-training`, `mlx-train`

Research demonstrates:
- Mac Studio clusters running billion-parameter models
- Expert parallelism for MoE models across Apple Silicon nodes

### 5.4 Performance Characteristics

| Chip | Memory BW | GPU TOPS (FP16) | Notes |
|------|-----------|-----------------|-------|
| M1 Max | 400 GB/s | ~10.4 | 32-core GPU |
| M2 Ultra | 800 GB/s | ~27.2 | 76-core GPU |
| M3 Max | 400 GB/s | ~14.2 | 40-core GPU |
| M4 Max | 546 GB/s | ~17.8 | 40-core GPU |
| M5 (expected) | ~600 GB/s | ~25+ | Neural Accelerator TensorOps |

- Llama 3B (4-bit): ~50 tokens/s on M3 Max
- M5 shows 19-27% improvement over M4 in LLM workloads
- **Training gap**: Significant performance gap still exists vs NVIDIA GPUs; Apple Silicon is 3-10x slower for training depending on model size

### 5.5 Apple Neural Engine (ANE)

The **Orion** project (March 2026) is a breakthrough:
- First open system for ANE training + inference, bypassing CoreML
- Uses reverse-engineered `_ANEClient` and `_ANECompiler` private APIs
- GPT-2 124M inference: **170+ tokens/s** on M4 Max ANE
- 110M transformer training: 1,000 steps in 22 minutes on ANE
- 8.5x compilation speedup via weight patching (494ms vs 4,200ms)
- Documents 20 ANE constraints (14 previously unknown)

**Caveat**: Orion relies on private Apple APIs that could break with any macOS update. Not production-safe.

**Verdict**: MLX is viable for **Apple Silicon training islands** with separate codepath. Performance is competitive for inference but 3-10x slower than CUDA for training. ANE training is research-stage only.

---

## 6. Qualcomm AI Engine Direct (QNN)

### 6.1 SDK Overview

QNN provides a unified API for deploying models on Snapdragon hardware:

- **Backends**: HTP (Hexagon Tensor Processor / NPU), CPU, GPU (Adreno), LPAI
- **Current version**: QNN 2.42.0
- **Supported ops**: RMSNorm, ScatterElements, GatherND, STFT, RandomUniformLike, Gelu fusion, LPBQ quantization

### 6.2 Performance

- **100x speedup** over CPU execution on NPU
- **10x speedup** over GPU on NPU
- 56+ models run in under 5ms on Snapdragon 8 Elite Gen 5 NPU
- Optimized for INT8/INT4 quantized inference

### 6.3 Integration Paths

| Integration | Mechanism |
|-------------|-----------|
| ONNX Runtime | QNN Execution Provider (recommended) |
| LiteRT (TFLite) | QNN Delegate |
| ExecuTorch | Qualcomm Hexagon delegate |
| Direct SDK | C/C++ QNN API |

### 6.4 Training Support

**None.** QNN is inference-only. The NPU hardware is a fixed-function accelerator without backward pass support.

**Verdict**: QNN is excellent for **inference on Snapdragon devices** via ONNX Runtime QNN EP or ExecuTorch delegate. No training capability.

---

## 7. ExecuTorch (Meta)

### 7.1 Overview

ExecuTorch 1.0 (released October 2025) is PyTorch's official on-device inference framework:

- **50KB base runtime** — runs on microcontrollers
- **12+ hardware backends** via delegate system
- **No format conversion** — uses PyTorch's `torch.export` directly

### 7.2 Backend Delegates

| Delegate | Target | Status |
|----------|--------|--------|
| XNNPACK | CPU (ARM/x86) | Default, all pip builds |
| CoreML | Apple (CPU/GPU/ANE) | Enabled for macOS builds |
| MPS | Apple GPU (Metal) | Active |
| Qualcomm Hexagon | Snapdragon NPU | Active (Qualcomm contributed) |
| Arm Ethos-U | Cortex-M NPU | Active |
| Arm VGF | 2026 ARM GPUs | New (neural rendering) |
| Vulkan | Cross-platform GPU | Active |
| CUDA | NVIDIA GPU | Active |

### 7.3 Deployment Model

```python
import torch
from executorch.exir import to_edge

# Export model
exported = torch.export.export(model, example_inputs)

# Lower to edge
edge = to_edge(exported)

# Delegate to specific backend
edge = edge.to_backend(QualcommBackend())  # or CoreMLBackend, etc.

# Serialize
buffer = edge.to_executorch()
```

### 7.4 Training Support

**Inference only.** ExecuTorch is explicitly designed for deployment, not training.

**Verdict**: ExecuTorch is ideal for **deploying inference to edge/mobile** with hardware-specific acceleration. Complementary to Elysium's inference mesh for mobile workers.

---

## 8. Heterogeneous Distributed Training

### 8.1 The Fundamental Challenge

Different GPU vendors use incompatible:
- Instruction sets (PTX vs GCN/CDNA vs Metal IR)
- Memory management (CUDA unified memory vs HIP vs Metal unified memory)
- Communication libraries (NCCL vs RCCL vs Gloo)
- Driver interfaces

Traditional collective operations (`all_reduce`, `all_gather`) assume homogeneous hardware.

### 8.2 HetCCL (January 2026)

The first system enabling transparent multi-vendor GPU training:

- **Architecture**: Runtime API abstraction isolating CUDA and HIP implementations
- **Communication**: OpenMPI v5.0.2 + UCX v1.19.0 for GPU-aware MPI
- **Performance**: Up to 97% efficiency vs homogeneous baselines (avg ~90%)
- **Scaling**: Near-linear from 8 GPUs (4 AMD + 4 NVIDIA) to 16 GPUs
- **Speedup**: Up to 2.97x over AMD-only training by adding NVIDIA GPUs
- **Limitation**: Both vendors must run Linux; Windows not supported

### 8.3 Joint NVIDIA-AMD Training (February 2026)

Device-Direct Communication approach:
- Achieves **98% of homogeneous NVIDIA throughput** in heterogeneous clusters
- Stable large-scale pre-training with appropriate parallelization
- Requires careful model partitioning (assign compute-heavy layers to faster GPUs)

### 8.4 DiLoCo / OpenDiLoCo (Prime Intellect)

Best approach for **wide-area network** distributed training:

- **Core idea**: Each worker island trains independently for H inner steps, then synchronizes "pseudo gradients" (outer gradient) every H steps
- **Communication reduction**: 500-1000x less communication than synchronous SGD
- **Gradient compression**: FP32 → FP16 with no degradation
- **Demonstrated scale**: 10B parameters across 2 continents, 3 countries
- **Compute utilization**: 90-95% maintained over WAN
- **Bandwidth**: 4 Gb/s between data centers (40x improvement from early versions)
- **Implementation**: Hivemind DHT for metadata, PyTorch FSDP for intra-node

### 8.5 smolcluster

Educational library demonstrating heterogeneous training:
- Supports Mac minis, Raspberry Pi, GPUs, Windows machines
- Elastic Distributed Parallelism (EDP) with stale gradient tolerance
- Synchronous Parameter Server and FSDP modes
- Socket-based communication (no NCCL/RCCL dependency)

### 8.6 Practical Reality Check

| Scenario | Feasibility | Approach |
|----------|-------------|----------|
| NVIDIA + NVIDIA (same arch) | Production-ready | NCCL + FSDP/DDP |
| NVIDIA + AMD (Linux) | Research-ready | HetCCL / UCX+UCC |
| NVIDIA + Apple M-series | Experimental | DiLoCo islands (separate frameworks) |
| Any GPU + Snapdragon NPU | **Not possible for training** | NPU is inference-only |
| Any GPU + Intel Arc | Experimental | oneAPI/SYCL, very limited |
| Cross-WAN (any hardware) | Demonstrated | DiLoCo/OpenDiLoCo |

---

## 9. Geo-Aware Task Routing

### 9.1 CDN Routing Techniques

**Anycast**:
- Single IP assigned to multiple servers globally
- BGP routes to topologically nearest server
- Sub-millisecond routing decisions at network layer
- Used by Cloudflare, Google, major CDNs

**GeoDNS**:
- DNS resolver returns different IPs based on client geolocation
- More control than Anycast (can specify exact regions)
- Higher latency (DNS TTL-dependent)
- Supports rule-based routing (VIP customers, events)

**Best practice**: Anycast for baseline, GeoDNS for special cases. Both can coexist.

### 9.2 P2P Geo-Aware Networks

**libp2p / Kademlia DHT**:
- XOR-based distance metric for peer routing
- Peer discovery via rendezvous points in DHT
- KadRTT variant uses RTT-based lookup for proximity awareness
- No native geolocation — proximity is logical (XOR distance), not physical

**For Elysium**: Augment Kademlia with:
1. GPS/GeoIP coordinates in peer metadata
2. RTT-based proximity scoring
3. Region-aware k-bucket organization

### 9.3 Follow-the-Sun Computing

Google's carbon-intelligent computing platform:
- Compares day-ahead forecasts of carbon intensity per data center
- Shifts compute tasks to times/locations with lowest carbon intensity
- **40%+ of cloud workloads** can tolerate flexible scheduling (offline analytics, distributed training, backups)

Research findings (2025):
- **52% non-renewable energy reduction** with feasibility-aware scheduling
- **18% lower job completion time** with migration
- **< 2% migration overhead** with transfer-time constraints
- Applicable to distributed training checkpointing and migration

### 9.4 Edge Computing Mesh Architectures

| Pattern | Description | Relevance to Elysium |
|---------|-------------|---------------------|
| FastRoute (CDN) | Load-aware anycast routing | Model for request distribution |
| LiveMap | Dual-level bandwidth provisioning | Regional supply-demand balancing |
| GATS | Geography-Aware Task Scheduling | Convex optimization for profit maximization |
| Fog Computing | Hierarchical edge-cloud | Worker tier organization |

---

## 10. Recommended Architecture for Elysium

### 10.1 Compilation & Runtime Strategy

```
                    +-----------------------+
                    |  PyTorch Training Job  |
                    |  (user's script)       |
                    +-----------+-----------+
                                |
                    +-----------v-----------+
                    |   Elysium Compiler     |
                    |   Orchestrator         |
                    +-----------+-----------+
                                |
              +-----------------+-----------------+
              |                 |                 |
    +---------v------+  +------v--------+  +-----v---------+
    | CUDA Workers   |  | ROCm Workers  |  | MLX Workers   |
    | (RTX 3090/4090)|  | (RX 7900 XTX) |  | (M1-M5 Macs)  |
    | PyTorch native |  | PyTorch+HIP   |  | MLX native    |
    | NCCL           |  | RCCL          |  | mlx.distributed|
    +-------+--------+  +-------+-------+  +-------+-------+
            |                    |                  |
            +-------- DiLoCo outer sync -----------+
                    (every H inner steps)
                    FP16 pseudo-gradients
                    via Hivemind DHT
```

### 10.2 Training Pipeline

**Phase 1 (Now — Production)**:
1. Worker registers with hardware profile (GPU vendor, model, VRAM, OS)
2. Master assigns worker to a **homogeneous training island** (CUDA island, ROCm island, MLX island)
3. Within each island: standard FSDP/DDP with native collective library
4. Between islands: DiLoCo-style outer gradient sync every H steps
5. Gradient compression: FP16 pseudo-gradients over WAN

**Phase 2 (6-12 months — Research integration)**:
1. HetCCL-style mixed CUDA+ROCm islands (Linux only)
2. Automatic framework translation: PyTorch script → MLX equivalent for Apple workers
3. Dynamic island formation based on network topology

**Phase 3 (12-24 months — Full heterogeneous)**:
1. Unified compiler layer (TVM/IREE) for kernel generation
2. Cross-vendor collective operations via UCX/UCC
3. Automatic load balancing accounting for hardware asymmetry

### 10.3 Inference Pipeline

```
Client Request
    |
    v
+-------------------+
| Geo-Aware Router  |  (Anycast + GeoDNS)
+--------+----------+
         |
    +----v----+
    | Cascade |  (complexity-based routing)
    | Router  |
    +----+----+
         |
   +-----+------+-----+------+-----+
   |             |           |      |
   v             v           v      v
 CUDA          ROCm       Apple   Edge
 Worker        Worker     Worker  Worker
 (native)      (native)   (MLX)  (ONNX RT)
                                  QNN/CoreML
                                  ExecuTorch
```

For inference, the model distribution strategy:
1. **Export once**: PyTorch → ONNX (universal interchange)
2. **Compile per-target**: Cache compiled artifacts per (model_hash, target)
   - CUDA workers: TensorRT or native PyTorch
   - ROCm workers: ONNX Runtime ROCm EP or native PyTorch
   - Apple workers: MLX (via weight conversion) or CoreML
   - Snapdragon workers: ONNX Runtime QNN EP or ExecuTorch
   - Intel workers: ONNX Runtime OpenVINO EP
   - Browser: ONNX Runtime WebGPU EP or MLC-LLM/WebLLM
   - Vulkan fallback: ONNX Runtime or IREE vulkan-spirv

### 10.4 Geo-Aware Task Routing Implementation

```python
# Worker metadata extended with geo info
class WorkerProfile:
    worker_id: str
    gpu_vendor: str          # nvidia, amd, apple, qualcomm, intel
    gpu_model: str           # RTX 4090, RX 7900 XTX, M3 Max, etc.
    vram_gb: float
    compute_tflops: float
    os: str                  # linux, darwin, windows

    # Geo fields
    latitude: float
    longitude: float
    region: str              # us-east, eu-west, ap-southeast, etc.
    timezone: str
    carbon_intensity: float  # gCO2/kWh (from grid API)
    energy_source: str       # solar, wind, grid, etc.

    # Network
    bandwidth_mbps: float
    rtt_to_master_ms: float
    peer_rtts: dict          # {peer_id: rtt_ms}

# Routing decisions
class GeoAwareRouter:
    def route_training_task(self, job, available_workers):
        # 1. Filter by hardware compatibility
        compatible = self.filter_by_hardware(job, available_workers)

        # 2. Group into proximity islands (RTT < threshold)
        islands = self.cluster_by_proximity(compatible, max_rtt_ms=50)

        # 3. Select island with best aggregate compute
        best_island = max(islands, key=lambda i: i.total_tflops)

        # 4. If follow-the-sun enabled, prefer low-carbon islands
        if job.green_scheduling:
            best_island = min(islands,
                key=lambda i: i.avg_carbon_intensity,
                filter=lambda i: i.total_tflops >= job.min_tflops)

        return best_island

    def route_inference_request(self, request, available_workers):
        # 1. Anycast-style: find lowest-latency worker with model loaded
        candidates = self.workers_with_model(request.model_id)

        # 2. Least-connections among nearby workers
        nearby = sorted(candidates, key=lambda w: w.rtt_to_client)[:5]
        return min(nearby, key=lambda w: w.active_connections)
```

### 10.5 Key Implementation Decisions

| Decision | Recommendation | Rationale |
|----------|---------------|-----------|
| Training framework per vendor | PyTorch (CUDA/ROCm), MLX (Apple) | Separate but compatible — DiLoCo bridges them |
| Cross-island gradient sync | DiLoCo (H=100-500 inner steps) | 500-1000x less communication; proven at 10B scale |
| Gradient transport | Hivemind DHT + FP16 compression | Works over consumer internet (4 Gb/s demonstrated) |
| Inference compilation | ONNX export + per-target EP | Widest coverage, single source of truth |
| Edge/mobile inference | ExecuTorch + ONNX Runtime Mobile | PyTorch-native, 50KB runtime |
| NPU targeting | QNN EP (Qualcomm), CoreML (Apple) | Vendor SDKs are the only path to NPUs |
| Geo routing | Anycast IP + GeoDNS + RTT scoring | Production-proven at CDN scale |
| Green scheduling | Carbon-intensity API + checkpoint migration | 52% non-renewable reduction demonstrated |
| Model format | PyTorch (training) → ONNX (interchange) → target-specific | Industry standard pipeline |

### 10.6 What NOT to Pursue (Yet)

1. **TVM for training**: No production-ready backward pass support
2. **ANE training via Orion**: Private Apple APIs, will break on updates
3. **WebGPU training**: Browser sandbox limits memory and compute duration
4. **Snapdragon NPU training**: Hardware physically cannot do backpropagation
5. **Single unified compiler for all targets + training**: Does not exist; layered approach is the only viable path
6. **ExecuTorch for training**: Inference-only by design

### 10.7 Risk Assessment

| Risk | Severity | Mitigation |
|------|----------|------------|
| DiLoCo convergence degradation | Medium | Tune H (inner steps); monitor loss curves per island |
| MLX ↔ PyTorch weight incompatibility | Low | Both use safetensors; conversion is straightforward |
| ROCm consumer GPU driver issues | Medium | Pin ROCm version; test matrix on RX 7900 series |
| ONNX export operator coverage gaps | Medium | Maintain op compatibility list; fallback to PyTorch inference |
| Network partitions during DiLoCo sync | Low | Hivemind handles stragglers; elastic training tolerates dropouts |
| Apple breaking ANE private APIs | High | Do NOT use Orion in production; use MLX Metal path only |

---

## 11. Sources

### Apache TVM
- [Apache TVM Official Site](https://tvm.apache.org/)
- [TVM GitHub Repository](https://github.com/apache/tvm)
- [TVM Releases](https://github.com/apache/tvm/releases)
- [TVM Unity Vision](https://tvm.apache.org/2021/12/15/tvm-unity)
- [TVM Relax DistIR RFC](https://discuss.tvm.apache.org/t/rfc-unity-relax-distir-compilation-pipeline/15600)
- [TVM End-to-End Model Optimization](https://tvm.apache.org/docs/how_to/tutorials/e2e_opt_model.html)
- [TVM Relay Automatic Differentiation RFC](https://github.com/apache/tvm/issues/2237)
- [TVM Design and Architecture](https://tvm.apache.org/docs/arch/)
- [MLC-LLM GitHub](https://github.com/mlc-ai/mlc-llm)
- [MLC: Making AMD GPUs Competitive for LLM Inference](https://blog.mlc.ai/2023/08/09/Making-AMD-GPUs-competitive-for-LLM-inference)
- [Optimizing Mobile Deep Learning on ARM GPU with TVM](https://tvm.apache.org/2018/01/16/opt-mali-gpu)

### MLIR / IREE
- [torch-mlir GitHub](https://github.com/llvm/torch-mlir)
- [IREE Official Site](https://iree.dev/)
- [IREE Deployment Configurations](https://iree.dev/guides/deployment-configurations/)
- [IREE GPU Vulkan Guide](https://iree.dev/guides/deployment-configurations/gpu-vulkan/)
- [IREE GPU CUDA Guide](https://iree.dev/guides/deployment-configurations/gpu-cuda/)
- [IREE GPU ROCm Guide](https://iree.dev/guides/deployment-configurations/gpu-rocm/)
- [IREE PyTorch Integration](https://iree.dev/guides/ml-frameworks/pytorch/)
- [IREE RISC-V Microkernel Support](https://arxiv.org/html/2508.14899v1)

### ONNX Runtime
- [ONNX Runtime Execution Providers](https://onnxruntime.ai/docs/execution-providers/)
- [ONNX Runtime Training](https://onnxruntime.ai/training)
- [ORTModule Documentation](https://docs.pytorch.org/ort/ortmodule.html)
- [ONNX Runtime Training Examples](https://github.com/microsoft/onnxruntime-training-examples)
- [ONNX Runtime DirectML EP](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html)
- [ONNX Runtime CoreML EP](https://onnxruntime.ai/docs/execution-providers/CoreML-ExecutionProvider.html)
- [ONNX Runtime QNN EP](https://onnxruntime.ai/docs/execution-providers/QNN-ExecutionProvider.html)
- [ONNX Runtime OpenVINO EP](https://onnxruntime.ai/docs/execution-providers/OpenVINO-ExecutionProvider.html)
- [Accelerate PyTorch Training with ONNX Runtime](https://huggingface.co/docs/optimum-onnx/onnxruntime/usage_guides/trainer)

### Apple MLX
- [MLX GitHub Repository](https://github.com/ml-explore/mlx)
- [MLX Distributed Communication Docs](https://ml-explore.github.io/mlx/build/html/usage/distributed.html)
- [Exploring LLMs with MLX on M5](https://machinelearning.apple.com/research/exploring-llms-mlx-m5)
- [Apple M5 LLM Performance (9to5Mac)](https://9to5mac.com/2025/11/20/apple-shows-how-much-faster-the-m5-runs-local-llms-compared-to-the-m4/)
- [Benchmarking On-Device ML on Apple Silicon with MLX](https://arxiv.org/abs/2510.18921)
- [MLX Distributed Training Framework](https://github.com/jbarnes850/mlx-disitrubted-training)
- [WWDC25: Get Started with MLX](https://developer.apple.com/videos/play/wwdc2025/315/)
- [Orion: Programming Apple's Neural Engine](https://arxiv.org/abs/2603.06728)
- [ANEMLL Library](https://github.com/Anemll/Anemll)

### Qualcomm QNN
- [Qualcomm AI Engine Direct SDK](https://www.qualcomm.com/developer/software/qualcomm-ai-engine-direct-sdk)
- [LiteRT Qualcomm NPU Integration](https://ai.google.dev/edge/litert/next/qualcomm)
- [LiteRT Qualcomm Performance (Google Blog)](https://developers.googleblog.com/unlocking-peak-performance-on-qualcomm-npu-with-litert/)

### ExecuTorch
- [ExecuTorch Official Site](https://executorch.ai/)
- [ExecuTorch 1.0 Announcement](https://pytorch.org/blog/introducing-executorch-1-0/)
- [ExecuTorch GitHub](https://github.com/pytorch/executorch)
- [Arm Ethos-U + ExecuTorch](https://developer.arm.com/community/arm-community-blogs/b/ai-blog/posts/ethos-u-and-beyond-how-executorch-1-0-powers-ai-at-the-edge)

### Heterogeneous Training
- [HetCCL: Accelerating LLM Training with Heterogeneous GPUs](https://arxiv.org/html/2601.22585)
- [Joint Training on AMD and NVIDIA GPUs](https://arxiv.org/abs/2602.18007)
- [Distributed Training in MLOps: Break GPU Vendor Lock-In](https://home.mlops.community/public/blogs/distributed-training-in-mlops-break-gpu-vendor-lock-in-distributed-mlops-across-mixed-amd-and-nvidia-clusters)
- [Parallax: Decentralized Inference on Heterogeneous Hardware](https://gradient.network/parallax.pdf)
- [Cephalo: Harnessing Heterogeneous GPU Clusters](https://hpcrl.github.io/ICS2025-webpage/program/Proceedings_ICS25/ics25-58.pdf)
- [smolcluster](https://smolcluster.com/)
- [OpenDiLoCo (Prime Intellect)](https://www.primeintellect.ai/blog/opendiloco)
- [INTELLECT-1: Decentralized 10B Training](https://www.primeintellect.ai/blog/intellect-1)
- [State-of-the-art in Decentralized Training](https://www.primeintellect.ai/blog/our-approach-to-decentralized-training)

### AMD ROCm
- [ROCm on Radeon and Ryzen Docs](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/index.html)
- [ROCm vs CUDA Comparison (Dec 2025)](https://www.thundercompute.com/blog/rocm-vs-cuda-gpu-computing)
- [AMD ROCm 7.0 Release](https://www.phoronix.com/forums/forum/linux-graphics-x-org-drivers/open-source-amd-linux/1577749-amd-rocm-7-0-officially-released-with-many-significant-improvements/page3)

### Intel
- [OpenVINO 2025.3 Release Notes](https://www.intel.com/content/www/us/en/developer/articles/release-notes/openvino/2025-3.html)
- [OpenVINO GPU Configurations](https://docs.openvino.ai/2025/get-started/install-openvino/configurations/configurations-intel-gpu.html)
- [oneAPI 2025.1 Performance](https://www.intel.com/content/www/us/en/developer/articles/technical/productivity-performance-oneapi-2025-1.html)

### Geo-Aware Routing
- [Anycast vs GeoDNS Comparison 2025](https://webhosting.de/en/anycast-vs-geodns-smart-dns-routing-comparison-2025/)
- [Task Scheduling in Geo-Distributed Computing: A Survey](https://arxiv.org/html/2501.15504v1)
- [Follow-the-Sun Computing (ERCIM)](https://ercim-news.ercim.eu/en138/special/follow-the-sun-computing---merging-green-energy-with-smart-computing)
- [Google Carbon-Intelligent Computing](https://blog.google/inside-google/infrastructure/data-centers-work-harder-sun-shines-wind-blows/)
- [Don't Follow the Sun (Counterargument)](https://adrianco.medium.com/dont-follow-the-sun-scheduling-compute-workloads-to-chase-green-energy-can-be-counter-productive-b0cde6681763)
- [Renewable-Powered Micro Data Centers](https://arxiv.org/pdf/2511.16182)
- [libp2p Kademlia DHT](https://docs.libp2p.io/concepts/discovery-routing/kaddht/)
- [IPFS Kademlia DHT Spec](https://specs.ipfs.tech/routing/kad-dht/)

### WebGPU
- [AI in Browser with WebGPU 2025](https://aicompetence.org/ai-in-browser-with-webgpu/)
- [ONNX Runtime Web with WebGPU](https://opensource.microsoft.com/blog/2024/02/29/onnx-runtime-web-unleashes-generative-ai-in-the-browser-using-webgpu/)
- [WebGPU Chrome Blog](https://developer.chrome.com/blog/webgpu-io2023)

### torch.compile
- [State of torch.compile for Training (August 2025)](https://blog.ezyang.com/2025/08/state-of-torch-compile-august-2025/)
