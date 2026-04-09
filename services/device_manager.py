"""
Universal Device Abstraction Layer — Detect and manage ALL compute backends.

Replaces scattered `torch.cuda.is_available()` checks with a unified API that
detects CUDA, ROCm, MPS, DirectML, OpenVINO, Vulkan, WebGPU, and CPU.

Usage:
    dm = DeviceManager()
    profile = dm.detect()           # Full hardware profile
    device = dm.best_device()       # Best torch device string
    dm.optimize_env()               # Set optimal thread/backend env vars
"""

import os
import sys
import platform
import subprocess
import json
import time
from dataclasses import dataclass, field, asdict
from typing import List, Optional, Dict, Any
from enum import Enum


class DeviceType(str, Enum):
    CUDA = "cuda"           # NVIDIA GPU (CUDA)
    ROCM = "rocm"           # AMD GPU (ROCm/HIP)
    MPS = "mps"             # Apple Silicon (Metal Performance Shaders)
    DIRECTML = "directml"   # Windows DirectX ML (AMD/Intel/NVIDIA)
    OPENVINO = "openvino"   # Intel CPU/GPU/VPU (OpenVINO)
    VULKAN = "vulkan"       # Vulkan compute (cross-platform)
    WEBGPU = "webgpu"       # Browser-based (reported by JS worker)
    CPU = "cpu"             # Fallback CPU


@dataclass
class GPUInfo:
    """Normalized GPU information across all backends."""
    name: str = "Unknown"
    vendor: str = "unknown"          # nvidia, amd, apple, intel, qualcomm
    vram_mb: int = 0
    compute_capability: str = ""     # e.g. "8.9" for CUDA, "gfx1100" for ROCm
    driver_version: str = ""
    tflops_fp16: float = 0.0
    tflops_fp32: float = 0.0
    supports_bf16: bool = False
    supports_fp16: bool = True
    supports_int8: bool = False
    supports_int4: bool = False      # bitsandbytes/GPTQ quantization
    pcie_bandwidth_gbps: float = 0.0


@dataclass
class DeviceProfile:
    """Complete hardware profile for a worker node."""
    # Primary compute device
    device_type: DeviceType = DeviceType.CPU
    torch_device: str = "cpu"        # String for torch.device()

    # GPU(s)
    gpus: List[GPUInfo] = field(default_factory=list)
    gpu_count: int = 0
    total_vram_mb: int = 0

    # CPU
    cpu_name: str = ""
    cpu_cores: int = 1
    cpu_threads: int = 1
    cpu_arch: str = ""               # x86_64, arm64, aarch64

    # Memory
    ram_mb: int = 0

    # Capabilities
    supported_dtypes: List[str] = field(default_factory=lambda: ["float32"])
    supported_backends: List[str] = field(default_factory=lambda: ["cpu"])
    can_train: bool = True           # Can do backpropagation
    can_inference: bool = True
    has_unified_memory: bool = False  # Apple Silicon, some ARM

    # Performance estimates
    estimated_tflops: float = 0.1
    compute_score: float = 1.0       # Normalized 0-100 score

    # System
    os_name: str = ""
    os_version: str = ""
    python_version: str = ""
    torch_version: str = ""
    region: str = "GLOBAL"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["device_type"] = self.device_type.value
        d["gpus"] = [asdict(g) for g in self.gpus]
        return d


# ── GPU Performance Lookup Tables ──────────────────────────────────────

# NVIDIA (CUDA) — FP16 Tensor Core TFLOPS (dense, not sparse)
NVIDIA_TFLOPS = {
    # Data center / HPC
    "GH200": 989, "H200": 989, "H100": 756, "A100": 312,
    "L40S": 183, "L40": 181, "L4": 121, "A6000": 155,
    "A10G": 125, "A10": 125, "V100S": 130, "V100": 125,
    "T4": 65, "P100": 19, "P40": 12,
    # RTX 6000 Ada (workstation)
    "RTX 6000 Ada": 183,
    # RTX 50-series (Blackwell)
    "RTX 5090": 210, "RTX 5080": 113, "RTX 5070 Ti": 88,
    "RTX 5070": 62, "RTX 5060 Ti": 45, "RTX 5060": 35,
    # RTX 40-series (Ada Lovelace)
    "RTX 4090": 165, "RTX 4080 SUPER": 104, "RTX 4080": 97,
    "RTX 4070 Ti SUPER": 93, "RTX 4070 Ti": 81, "RTX 4070 SUPER": 70,
    "RTX 4070": 59, "RTX 4060 Ti": 44, "RTX 4060": 30, "RTX 4050": 23,
    # RTX 30-series (Ampere)
    "RTX 3090 Ti": 80, "RTX 3090": 71, "RTX 3080 Ti": 68, "RTX 3080": 60,
    "RTX 3070 Ti": 43, "RTX 3070": 41, "RTX 3060 Ti": 32, "RTX 3060": 25,
    "RTX 3050": 16,
    # RTX 20-series (Turing)
    "RTX 2080 Ti": 54, "RTX 2080 SUPER": 45, "RTX 2080": 40,
    "RTX 2070 SUPER": 36, "RTX 2070": 30, "RTX 2060 SUPER": 29, "RTX 2060": 26,
    # GTX 16-series (Turing, no Tensor Cores — FP16 CUDA core estimate)
    "GTX 1660 Ti": 10, "GTX 1660 SUPER": 10, "GTX 1660": 9,
    "GTX 1650 SUPER": 9.5, "GTX 1650": 7,
    # GTX 10-series (Pascal — FP16 CUDA core estimate)
    "GTX 1080 Ti": 11, "GTX 1080": 9, "GTX 1070": 6.5, "GTX 1060": 4.4,
    # TITAN
    "TITAN RTX": 65, "TITAN V": 110, "TITAN Xp": 12, "TITAN X": 11,
}

# AMD (ROCm) — FP16 TFLOPS
AMD_TFLOPS = {
    # Instinct (data center)
    "MI300X": 1307, "MI300A": 981, "MI250X": 383, "MI250": 362, "MI210": 181,
    "MI100": 185, "MI60": 29, "MI50": 26,
    # RDNA 3 consumer
    "RX 7900 XTX": 123, "RX 7900 XT": 103, "RX 7900 GRE": 92,
    "RX 7800 XT": 74, "RX 7700 XT": 59, "RX 7600 XT": 45, "RX 7600": 36,
    # RDNA 2 consumer
    "RX 6950 XT": 47, "RX 6900 XT": 46, "RX 6800 XT": 41, "RX 6800": 33,
    "RX 6700 XT": 27, "RX 6650 XT": 24, "RX 6600 XT": 21, "RX 6600": 18,
    # Workstation
    "W7900": 123, "W7800": 74, "W7600": 30, "W6800": 37, "W6600": 18,
}

# Apple Silicon — FP16 TFLOPS (GPU cores only, not ANE)
APPLE_TFLOPS = {
    "M4 Ultra": 54, "M4 Max": 27, "M4 Pro": 16, "M4": 8.3,
    "M3 Ultra": 44, "M3 Max": 22, "M3 Pro": 11, "M3": 7,
    "M2 Ultra": 27, "M2 Max": 14, "M2 Pro": 7, "M2": 3.6,
    "M1 Ultra": 21, "M1 Max": 11, "M1 Pro": 5.3, "M1": 2.6,
}

# Intel Arc — FP16 TFLOPS
INTEL_TFLOPS = {
    "Arc A770": 40, "Arc A750": 34, "Arc A580": 24, "Arc A380": 10, "Arc A310": 7,
    "Arc B580": 30, "Arc B570": 24,
}

# Qualcomm Adreno (Snapdragon X) — FP16 TFLOPS (GPU only)
QUALCOMM_TFLOPS = {
    "Snapdragon X Elite": 4.6, "Snapdragon X Plus": 3.8,
    "Adreno 780": 4.6, "Adreno 740": 3.8,
}


def _lookup_tflops(gpu_name: str) -> float:
    """Look up FP16 TFLOPS from name, searching all vendor tables."""
    name_upper = gpu_name.upper()
    for table in [NVIDIA_TFLOPS, AMD_TFLOPS, APPLE_TFLOPS, INTEL_TFLOPS, QUALCOMM_TFLOPS]:
        for model, tflops in table.items():
            if model.upper() in name_upper:
                return float(tflops)
    return 0.0


def _compute_score(profile: DeviceProfile) -> float:
    """
    Compute a normalized performance score (0-100+).
    Basis: RTX 3060 = 10, RTX 4090 = 60, H100 = 300.
    """
    tflops = profile.estimated_tflops
    if tflops <= 0:
        # CPU fallback: estimate from core count
        return max(0.5, profile.cpu_cores * 0.15)

    # Roughly: score = tflops * 0.36 (maps H100 ~989 TF16 → 356, RTX 4090 ~165 → 60)
    base = tflops * 0.36

    # VRAM bonus (more VRAM = can run larger models)
    vram_bonus = 1.0
    if profile.total_vram_mb >= 80000:
        vram_bonus = 1.3
    elif profile.total_vram_mb >= 48000:
        vram_bonus = 1.2
    elif profile.total_vram_mb >= 24000:
        vram_bonus = 1.1

    # Multi-GPU bonus (diminishing returns)
    gpu_factor = 1.0
    if profile.gpu_count > 1:
        gpu_factor = 1 + (profile.gpu_count - 1) * 0.7  # 70% scaling per extra GPU

    return round(base * vram_bonus * gpu_factor, 1)


class DeviceManager:
    """
    Detects all available compute backends and provides unified device management.

    Call detect() once at startup, then use best_device(), get_profile(), etc.
    """

    def __init__(self, log_fn=None):
        self.log = log_fn or (lambda msg, **kw: print(f"[DEVICE] {msg}", flush=True))
        self._profile: Optional[DeviceProfile] = None
        self._torch_available = False
        self._torch = None

    def detect(self) -> DeviceProfile:
        """Run full hardware detection. Returns DeviceProfile."""
        profile = DeviceProfile()

        # System info
        profile.os_name = platform.system()
        profile.os_version = platform.version()
        profile.python_version = platform.python_version()
        profile.cpu_arch = platform.machine()
        profile.region = os.environ.get("ELYSIUM_REGION", "GLOBAL")

        # CPU info
        self._detect_cpu(profile)

        # RAM
        try:
            import psutil
            profile.ram_mb = psutil.virtual_memory().total // (1024 * 1024)
        except ImportError:
            profile.ram_mb = 0

        # PyTorch
        try:
            import torch
            self._torch = torch
            self._torch_available = True
            profile.torch_version = torch.__version__
        except ImportError:
            self._torch_available = False
            profile.torch_version = ""

        # Detect backends (priority order)
        backends_found = []

        if self._detect_cuda(profile):
            backends_found.append("cuda")
        if self._detect_rocm(profile):
            backends_found.append("rocm")
        if self._detect_mps(profile):
            backends_found.append("mps")
        if self._detect_directml(profile):
            backends_found.append("directml")
        if self._detect_openvino(profile):
            backends_found.append("openvino")

        # CPU always available
        backends_found.append("cpu")
        profile.supported_backends = backends_found

        # Select best device
        self._select_best_device(profile)

        # Compute dtype support
        self._detect_dtypes(profile)

        # Compute performance estimates
        total_tflops = sum(g.tflops_fp16 for g in profile.gpus) if profile.gpus else 0
        if total_tflops > 0:
            profile.estimated_tflops = total_tflops
        else:
            # CPU estimate: ~0.1 TFLOPS per core (rough)
            profile.estimated_tflops = profile.cpu_cores * 0.1

        profile.compute_score = _compute_score(profile)

        self._profile = profile
        self.log(f"Detected: {profile.device_type.value} | "
                 f"{profile.gpu_count} GPU(s) | "
                 f"{profile.total_vram_mb} MB VRAM | "
                 f"~{profile.estimated_tflops:.1f} TFLOPS | "
                 f"Score: {profile.compute_score}")

        return profile

    def get_profile(self) -> DeviceProfile:
        """Get cached profile (runs detect() if not yet done)."""
        if not self._profile:
            return self.detect()
        return self._profile

    def best_device(self) -> str:
        """Return the best torch device string (e.g., 'cuda', 'mps', 'cpu')."""
        p = self.get_profile()
        return p.torch_device

    def best_dtype(self):
        """Return the best training dtype for this device."""
        p = self.get_profile()
        torch = self._torch
        if not torch:
            return None

        if "bfloat16" in p.supported_dtypes:
            return torch.bfloat16
        elif "float16" in p.supported_dtypes:
            return torch.float16
        return torch.float32

    def optimize_env(self):
        """Set environment variables for optimal performance on detected hardware."""
        p = self.get_profile()

        if p.device_type == DeviceType.CPU:
            # Optimize CPU threading
            cores = str(p.cpu_cores)
            os.environ.setdefault("OMP_NUM_THREADS", cores)
            os.environ.setdefault("MKL_NUM_THREADS", cores)
            os.environ.setdefault("NUMEXPR_NUM_THREADS", cores)
            # Enable Intel MKL optimizations
            os.environ.setdefault("MKL_ENABLE_INSTRUCTIONS", "AVX512")
            if self._torch_available:
                self._torch.set_num_threads(p.cpu_cores)

        elif p.device_type == DeviceType.CUDA:
            # CUDA optimizations
            os.environ.setdefault("CUDA_LAUNCH_BLOCKING", "0")
            os.environ.setdefault("TORCH_CUDA_ARCH_LIST", "")
            if self._torch_available:
                self._torch.backends.cudnn.benchmark = True
                self._torch.backends.cuda.matmul.allow_tf32 = True
                self._torch.backends.cudnn.allow_tf32 = True

        elif p.device_type == DeviceType.ROCM:
            os.environ.setdefault("HSA_OVERRIDE_GFX_VERSION", "")  # May need for some AMD GPUs

        elif p.device_type == DeviceType.MPS:
            # Apple Silicon: enable fallback for unsupported ops
            os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.0")

        self.log(f"Environment optimized for {p.device_type.value}")

    def get_training_config(self) -> Dict[str, Any]:
        """Return optimal training configuration for detected hardware."""
        p = self.get_profile()
        config = {
            "device": p.torch_device,
            "fp16": False,
            "bf16": False,
            "gradient_checkpointing": False,
            "per_device_train_batch_size": 4,
            "optim": "adamw_torch",
            "dataloader_pin_memory": False,
            "dataloader_num_workers": 0,
        }

        if p.device_type == DeviceType.CUDA:
            config["fp16"] = "float16" in p.supported_dtypes and "bfloat16" not in p.supported_dtypes
            config["bf16"] = "bfloat16" in p.supported_dtypes
            config["dataloader_pin_memory"] = True
            config["dataloader_num_workers"] = min(4, p.cpu_cores)
            config["optim"] = "adamw_torch_fused"
            # Batch size based on VRAM
            if p.total_vram_mb >= 80000:
                config["per_device_train_batch_size"] = 32
            elif p.total_vram_mb >= 24000:
                config["per_device_train_batch_size"] = 8
            elif p.total_vram_mb >= 12000:
                config["per_device_train_batch_size"] = 4
            else:
                config["per_device_train_batch_size"] = 2
                config["gradient_checkpointing"] = True

        elif p.device_type == DeviceType.ROCM:
            config["fp16"] = True
            config["dataloader_pin_memory"] = True
            config["dataloader_num_workers"] = min(4, p.cpu_cores)
            if p.total_vram_mb >= 24000:
                config["per_device_train_batch_size"] = 8
            else:
                config["per_device_train_batch_size"] = 4

        elif p.device_type == DeviceType.MPS:
            config["fp16"] = True  # MPS supports fp16
            config["per_device_train_batch_size"] = 4
            config["optim"] = "adamw_torch"  # fused not supported on MPS
            # Apple unified memory — can use more RAM
            if p.ram_mb >= 64000:
                config["per_device_train_batch_size"] = 8
            elif p.ram_mb >= 32000:
                config["per_device_train_batch_size"] = 6

        elif p.device_type == DeviceType.CPU:
            config["per_device_train_batch_size"] = 2
            config["gradient_checkpointing"] = True
            config["dataloader_num_workers"] = min(2, p.cpu_cores)

        return config

    def get_inference_config(self) -> Dict[str, Any]:
        """Return optimal inference configuration."""
        p = self.get_profile()
        config = {
            "device": p.torch_device,
            "torch_dtype": "float32",
            "device_map": None,
            "low_cpu_mem_usage": True,
            "use_onnx_runtime": False,
            "onnx_providers": [],
        }

        if p.device_type == DeviceType.CUDA:
            config["torch_dtype"] = "float16"
            config["device_map"] = "auto"
        elif p.device_type == DeviceType.ROCM:
            config["torch_dtype"] = "float16"
            config["device_map"] = "auto"
        elif p.device_type == DeviceType.MPS:
            config["torch_dtype"] = "float16"
            config["device_map"] = None  # MPS doesn't support device_map="auto"
        elif p.device_type == DeviceType.DIRECTML:
            # DirectML: prefer ONNX Runtime with DML EP over torch
            config["use_onnx_runtime"] = True
            config["onnx_providers"] = ["DmlExecutionProvider", "CPUExecutionProvider"]
            config["device"] = "cpu"  # torch fallback is CPU
            config["torch_dtype"] = "float32"
        elif p.device_type == DeviceType.OPENVINO:
            # OpenVINO: use ONNX Runtime with OpenVINO EP or optimum-intel
            config["use_onnx_runtime"] = True
            config["onnx_providers"] = ["OpenVINOExecutionProvider", "CPUExecutionProvider"]
            config["device"] = "cpu"  # torch fallback is CPU
            config["torch_dtype"] = "float32"
        elif p.device_type == DeviceType.CPU:
            config["torch_dtype"] = "float32"

        return config

    def get_onnx_providers(self) -> list:
        """Return ordered ONNX Runtime execution providers for this device."""
        p = self.get_profile()
        providers = []
        if p.device_type == DeviceType.CUDA:
            providers.append("CUDAExecutionProvider")
        elif p.device_type == DeviceType.ROCM:
            providers.append("ROCMExecutionProvider")
        elif p.device_type == DeviceType.DIRECTML:
            providers.append("DmlExecutionProvider")
        elif p.device_type == DeviceType.OPENVINO:
            providers.append("OpenVINOExecutionProvider")
        providers.append("CPUExecutionProvider")
        return providers

    # ── Private Detection Methods ──────────────────────────────────────

    def _detect_cpu(self, profile: DeviceProfile):
        """Detect CPU information."""
        try:
            import psutil
            profile.cpu_cores = psutil.cpu_count(logical=False) or 1
            profile.cpu_threads = psutil.cpu_count(logical=True) or 1
        except ImportError:
            profile.cpu_cores = os.cpu_count() or 1
            profile.cpu_threads = os.cpu_count() or 1

        profile.cpu_name = platform.processor() or "Unknown CPU"

        # Better CPU name on Linux
        if platform.system() == "Linux":
            try:
                with open("/proc/cpuinfo") as f:
                    for line in f:
                        if "model name" in line:
                            profile.cpu_name = line.split(":")[1].strip()
                            break
            except Exception:
                pass

    def _detect_cuda(self, profile: DeviceProfile) -> bool:
        """Detect NVIDIA CUDA GPUs."""
        if not self._torch_available:
            return False

        torch = self._torch
        if not torch.cuda.is_available():
            return False

        gpu_count = torch.cuda.device_count()
        if gpu_count == 0:
            return False

        for i in range(gpu_count):
            props = torch.cuda.get_device_properties(i)
            gpu = GPUInfo(
                name=props.name,
                vendor="nvidia",
                vram_mb=props.total_memory // (1024 * 1024),
                compute_capability=f"{props.major}.{props.minor}",
                supports_bf16=props.major >= 8,  # Ampere+
                supports_fp16=True,
                supports_int8=props.major >= 7,   # Volta+
                supports_int4=props.major >= 7,
            )
            gpu.tflops_fp16 = _lookup_tflops(props.name)
            if gpu.tflops_fp16 == 0:
                # Compute-capability-aware estimate for unknown GPUs
                cc_major = props.major
                if cc_major >= 12:      # Blackwell
                    gpu.tflops_fp16 = max(1.0, gpu.vram_mb / 200)
                elif cc_major >= 9:     # Ada Lovelace
                    gpu.tflops_fp16 = max(1.0, gpu.vram_mb / 250)
                elif cc_major >= 8:     # Ampere
                    gpu.tflops_fp16 = max(1.0, gpu.vram_mb / 300)
                elif cc_major >= 7:     # Volta / Turing
                    gpu.tflops_fp16 = max(1.0, gpu.vram_mb / 400)
                else:                   # Older
                    gpu.tflops_fp16 = max(1.0, gpu.vram_mb / 500)

            # Driver version
            try:
                gpu.driver_version = str(torch.version.cuda or "")
            except Exception:
                pass

            profile.gpus.append(gpu)

        profile.gpu_count = gpu_count
        profile.total_vram_mb = sum(g.vram_mb for g in profile.gpus)
        return True

    def _detect_rocm(self, profile: DeviceProfile) -> bool:
        """Detect AMD ROCm GPUs."""
        # ROCm uses the same torch.cuda API when PyTorch is built with ROCm
        if not self._torch_available:
            return False

        # Check if this is actually ROCm (not CUDA)
        torch = self._torch
        is_rocm = hasattr(torch.version, 'hip') and torch.version.hip is not None

        if not is_rocm:
            # Also check via rocm-smi
            try:
                result = subprocess.run(
                    ["rocm-smi", "--showproductname", "--csv"],
                    capture_output=True, text=True, timeout=5,
                )
                if result.returncode == 0 and "GPU" in result.stdout:
                    is_rocm = True
            except Exception:
                pass

        if not is_rocm:
            return False

        # If ROCm is available but GPUs were already detected as "CUDA" by PyTorch,
        # re-label them as AMD
        for gpu in profile.gpus:
            if gpu.vendor == "nvidia":
                gpu.vendor = "amd"
                gpu.tflops_fp16 = _lookup_tflops(gpu.name) or gpu.tflops_fp16

        if not profile.gpus and torch.cuda.is_available():
            # Detect via torch (ROCm uses cuda API)
            for i in range(torch.cuda.device_count()):
                props = torch.cuda.get_device_properties(i)
                gpu = GPUInfo(
                    name=props.name,
                    vendor="amd",
                    vram_mb=props.total_memory // (1024 * 1024),
                    compute_capability=props.gcnArchName if hasattr(props, 'gcnArchName') else "",
                    supports_bf16=True,
                    supports_fp16=True,
                    supports_int8=True,
                )
                gpu.tflops_fp16 = _lookup_tflops(props.name) or max(1.0, gpu.vram_mb / 300)
                try:
                    gpu.driver_version = str(torch.version.hip or "")
                except Exception:
                    pass
                profile.gpus.append(gpu)

            profile.gpu_count = len(profile.gpus)
            profile.total_vram_mb = sum(g.vram_mb for g in profile.gpus)

        return len(profile.gpus) > 0

    def _detect_mps(self, profile: DeviceProfile) -> bool:
        """Detect Apple Silicon MPS (Metal Performance Shaders)."""
        if not self._torch_available:
            return False

        torch = self._torch
        if not hasattr(torch.backends, 'mps') or not torch.backends.mps.is_available():
            return False

        # Apple Silicon detected
        chip_name = self._detect_apple_chip()
        vram_mb = profile.ram_mb  # Unified memory — GPU shares system RAM

        gpu = GPUInfo(
            name=chip_name,
            vendor="apple",
            vram_mb=vram_mb,  # Unified memory
            compute_capability="metal3",
            supports_bf16=False,     # MPS doesn't support bf16 yet
            supports_fp16=True,
            supports_int8=False,
            supports_int4=False,
        )
        gpu.tflops_fp16 = _lookup_tflops(chip_name) or 5.0

        profile.gpus.append(gpu)
        profile.gpu_count = 1
        profile.total_vram_mb = vram_mb
        profile.has_unified_memory = True

        return True

    def _detect_apple_chip(self) -> str:
        """Detect Apple Silicon chip model."""
        if platform.system() != "Darwin":
            return "Apple Silicon"
        try:
            result = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode == 0:
                brand = result.stdout.strip()
                # Extract M-series name
                for chip in ["M4 Ultra", "M4 Max", "M4 Pro", "M4",
                             "M3 Ultra", "M3 Max", "M3 Pro", "M3",
                             "M2 Ultra", "M2 Max", "M2 Pro", "M2",
                             "M1 Ultra", "M1 Max", "M1 Pro", "M1"]:
                    if chip.replace(" ", "").upper() in brand.replace(" ", "").upper():
                        return f"Apple {chip}"
                return brand
        except Exception:
            pass
        return "Apple Silicon"

    def _detect_directml(self, profile: DeviceProfile) -> bool:
        """Detect DirectML support (Windows)."""
        if platform.system() != "Windows":
            return False
        try:
            import torch_directml
            return True
        except ImportError:
            pass
        # Also check ONNX Runtime DirectML EP
        try:
            import onnxruntime as ort
            if "DmlExecutionProvider" in ort.get_available_providers():
                return True
        except ImportError:
            pass
        return False

    def _detect_openvino(self, profile: DeviceProfile) -> bool:
        """Detect Intel OpenVINO support."""
        try:
            import openvino
            return True
        except ImportError:
            pass
        try:
            import onnxruntime as ort
            if "OpenVINOExecutionProvider" in ort.get_available_providers():
                return True
        except ImportError:
            pass
        return False

    def _select_best_device(self, profile: DeviceProfile):
        """Select the best available device as primary."""
        backends = profile.supported_backends

        if "cuda" in backends and profile.gpus:
            # Check if it's actually ROCm
            if any(g.vendor == "amd" for g in profile.gpus):
                profile.device_type = DeviceType.ROCM
                profile.torch_device = "cuda"  # ROCm uses cuda device string
            else:
                profile.device_type = DeviceType.CUDA
                profile.torch_device = "cuda"

        elif "mps" in backends:
            profile.device_type = DeviceType.MPS
            profile.torch_device = "mps"

        elif "directml" in backends:
            profile.device_type = DeviceType.DIRECTML
            # DirectML uses ONNX Runtime, torch fallback is CPU
            # "privateuseone" only works if torch_directml is initialized via torch_directml.device()
            try:
                import torch_directml
                profile.torch_device = str(torch_directml.device())
            except Exception:
                profile.torch_device = "cpu"  # Safe fallback — use ONNX Runtime DML EP instead

        elif "openvino" in backends:
            profile.device_type = DeviceType.OPENVINO
            profile.torch_device = "cpu"  # OpenVINO uses its own runtime, torch fallback is CPU

        else:
            profile.device_type = DeviceType.CPU
            profile.torch_device = "cpu"

    def _detect_dtypes(self, profile: DeviceProfile):
        """Determine supported data types."""
        dtypes = ["float32"]

        if profile.device_type == DeviceType.CUDA:
            dtypes.append("float16")
            if any(g.supports_bf16 for g in profile.gpus):
                dtypes.append("bfloat16")
            if any(g.supports_int8 for g in profile.gpus):
                dtypes.append("int8")
            if any(g.supports_int4 for g in profile.gpus):
                dtypes.append("int4")

        elif profile.device_type == DeviceType.ROCM:
            dtypes.extend(["float16", "bfloat16", "int8"])

        elif profile.device_type == DeviceType.MPS:
            dtypes.append("float16")

        elif profile.device_type == DeviceType.CPU:
            # CPU supports all dtypes via software emulation
            dtypes.extend(["float16", "bfloat16"])

        profile.supported_dtypes = dtypes

    # ── ONNX Runtime Execution Provider Selection ──────────────────────

    def get_onnx_providers(self) -> List[str]:
        """Return ordered list of ONNX Runtime execution providers for this device."""
        p = self.get_profile()
        providers = []

        if p.device_type == DeviceType.CUDA:
            providers.extend(["CUDAExecutionProvider", "TensorrtExecutionProvider"])
        elif p.device_type == DeviceType.ROCM:
            providers.append("ROCMExecutionProvider")
        elif p.device_type == DeviceType.DIRECTML:
            providers.append("DmlExecutionProvider")
        elif p.device_type == DeviceType.OPENVINO:
            providers.append("OpenVINOExecutionProvider")
        elif p.device_type == DeviceType.MPS:
            providers.append("CoreMLExecutionProvider")

        providers.append("CPUExecutionProvider")
        return providers

    # ── Compatibility Helpers ──────────────────────────────────────────

    def is_gpu_available(self) -> bool:
        """Check if any GPU is available (CUDA, ROCm, or MPS)."""
        p = self.get_profile()
        return p.device_type in (DeviceType.CUDA, DeviceType.ROCM, DeviceType.MPS)

    def get_gpu_name(self) -> str:
        """Get primary GPU name (for display/heartbeat)."""
        p = self.get_profile()
        if p.gpus:
            return p.gpus[0].name
        return "CPU"

    def get_vram_mb(self) -> int:
        """Get total VRAM in MB."""
        p = self.get_profile()
        return p.total_vram_mb

    def supports_quantization(self, bits: int = 4) -> bool:
        """Check if the device supports N-bit quantization."""
        p = self.get_profile()
        if bits == 4:
            return any(g.supports_int4 for g in p.gpus)
        elif bits == 8:
            return any(g.supports_int8 for g in p.gpus)
        return True  # FP16/32 always supported
