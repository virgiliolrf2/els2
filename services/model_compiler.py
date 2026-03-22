"""
Universal Model Compiler — On-the-fly compilation for any target device.

Takes a PyTorch/HuggingFace model and compiles it to the optimal format
for the target worker's hardware:
  - CUDA/ROCm: Native PyTorch with torch.compile + device-specific optimizations
  - MPS (Apple): PyTorch MPS backend with float16
  - DirectML: ONNX with DirectML execution provider
  - OpenVINO: ONNX/OpenVINO IR for Intel hardware
  - CPU: ONNX optimized or torch.compile with CPU backend
  - WebGPU: ONNX quantized (INT4/INT8) for browser workers

Caches compiled artifacts to avoid recompilation.
"""

import os
import sys
import json
import time
import hashlib
import shutil
import threading
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Any, Tuple

try:
    from services.device_manager import DeviceType, DeviceProfile
except ImportError:
    # Allow standalone use
    class DeviceType:
        CUDA = "cuda"
        ROCM = "rocm"
        MPS = "mps"
        DIRECTML = "directml"
        OPENVINO = "openvino"
        WEBGPU = "webgpu"
        CPU = "cpu"
    DeviceProfile = None


@dataclass
class CompilationTarget:
    """Target specification for model compilation."""
    device_type: str = "cpu"         # DeviceType value
    format: str = "pytorch"          # pytorch, onnx, openvino, coreml, tvm
    quantization: str = "none"       # none, int8, int4, fp16, gptq, awq
    max_memory_mb: int = 0           # Max model size in MB (0 = unlimited)
    torch_compile: bool = False      # Use torch.compile() for PyTorch models
    optimize_for: str = "throughput" # throughput, latency, memory


@dataclass
class CompiledModel:
    """Result of model compilation."""
    model_id: str
    target: CompilationTarget
    output_path: str
    format: str
    size_mb: float
    compile_time_s: float
    metadata: Dict[str, Any] = field(default_factory=dict)


class ModelCompiler:
    """
    Compiles PyTorch models to optimal format for any target device.
    Caches compiled artifacts for reuse.
    """

    def __init__(self, cache_dir: str = None, log_fn=None):
        self.cache_dir = Path(cache_dir or os.path.join(os.path.dirname(__file__), "..", ".model_cache"))
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.log = log_fn or (lambda msg, **kw: print(f"[COMPILER] {msg}", flush=True))
        self._lock = threading.Lock()
        self._compile_jobs: Dict[str, str] = {}  # model_id:target_hash -> status

    def compile(self, model_id: str, model_path: str, target: CompilationTarget) -> Optional[CompiledModel]:
        """
        Compile a model for the given target. Returns cached version if available.

        :param model_id: Unique model identifier
        :param model_path: Path to PyTorch model or HuggingFace model ID
        :param target: Compilation target specification
        :returns: CompiledModel or None on failure
        """
        cache_key = self._cache_key(model_id, target)
        cached = self._get_cached(cache_key)
        if cached:
            self.log(f"Cache hit: {model_id} -> {target.format}/{target.device_type}")
            return cached

        self.log(f"Compiling {model_id} for {target.device_type}/{target.format} (q={target.quantization})")
        t0 = time.time()

        try:
            if target.format == "onnx":
                result = self._compile_onnx(model_id, model_path, target, cache_key)
            elif target.format == "openvino":
                result = self._compile_openvino(model_id, model_path, target, cache_key)
            elif target.format == "coreml":
                result = self._compile_coreml(model_id, model_path, target, cache_key)
            elif target.format == "pytorch":
                result = self._compile_pytorch(model_id, model_path, target, cache_key)
            else:
                self.log(f"Unsupported format: {target.format}")
                return None

            if result:
                result.compile_time_s = round(time.time() - t0, 2)
                self._save_manifest(cache_key, result)
                self.log(f"Compiled {model_id}: {result.size_mb:.1f} MB in {result.compile_time_s}s")

            return result

        except Exception as e:
            self.log(f"Compilation failed for {model_id}: {e}")
            return None

    def get_best_target(self, device_profile: Any) -> CompilationTarget:
        """
        Determine the best compilation target for a device profile.

        :param device_profile: DeviceProfile from DeviceManager
        :returns: Optimal CompilationTarget
        """
        if device_profile is None:
            return CompilationTarget(device_type="cpu", format="pytorch")

        dt = device_profile.device_type if hasattr(device_profile, 'device_type') else "cpu"
        dt_val = dt.value if hasattr(dt, 'value') else str(dt)
        vram = device_profile.total_vram_mb if hasattr(device_profile, 'total_vram_mb') else 0

        target = CompilationTarget(device_type=dt_val)

        if dt_val == "cuda":
            target.format = "pytorch"
            target.torch_compile = True
            target.quantization = "none"
            if vram < 12000:
                target.quantization = "int8"
            if vram < 8000:
                target.quantization = "int4"

        elif dt_val == "rocm":
            target.format = "pytorch"
            target.torch_compile = True
            target.quantization = "none"
            if vram < 12000:
                target.quantization = "int8"

        elif dt_val == "mps":
            target.format = "pytorch"
            target.quantization = "fp16"
            # MPS doesn't support torch.compile well yet
            target.torch_compile = False

        elif dt_val == "directml":
            target.format = "onnx"
            target.quantization = "fp16"

        elif dt_val == "openvino":
            target.format = "openvino"
            target.quantization = "int8"

        elif dt_val == "webgpu":
            target.format = "onnx"
            target.quantization = "int4"
            max_buf = getattr(device_profile, 'max_buffer_mb', 256)
            target.max_memory_mb = max_buf

        else:  # CPU
            target.format = "onnx"
            target.quantization = "int8"
            target.optimize_for = "memory"

        return target

    def get_best_target_for_device(self, device_type_str: str) -> CompilationTarget:
        """
        Get best compilation target from a device type string (e.g. 'rocm', 'mps').
        Lightweight version of get_best_target() that doesn't need a full DeviceProfile.
        """
        dt = device_type_str.lower()
        target = CompilationTarget(device_type=dt)
        if dt == "rocm":
            target.format = "pytorch"
            target.torch_compile = True
            target.quantization = "int8"
        elif dt == "mps":
            target.format = "pytorch"
            target.quantization = "fp16"
            target.torch_compile = False
        elif dt == "directml":
            target.format = "onnx"
            target.quantization = "fp16"
        elif dt == "openvino":
            target.format = "openvino"
            target.quantization = "int8"
        elif dt == "webgpu":
            target.format = "onnx"
            target.quantization = "int4"
            target.max_memory_mb = 256
        else:
            target.format = "onnx"
            target.quantization = "int8"
            target.optimize_for = "memory"
        return target

    def list_cached(self, model_id: str = None) -> List[Dict[str, Any]]:
        """List cached compiled models, optionally filtered by model_id."""
        results = []
        for manifest_path in self.cache_dir.glob("*/manifest.json"):
            try:
                with open(manifest_path) as f:
                    data = json.load(f)
                if model_id and data.get("model_id") != model_id:
                    continue
                results.append(data)
            except Exception:
                pass
        return results

    def clear_cache(self, model_id: str = None):
        """Clear cached compilations."""
        if model_id:
            for d in self.cache_dir.iterdir():
                if d.is_dir() and d.name.startswith(model_id.replace("/", "_")):
                    shutil.rmtree(d, ignore_errors=True)
        else:
            shutil.rmtree(self.cache_dir, ignore_errors=True)
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ── Private Compilation Methods ────────────────────────────────────

    def _compile_onnx(self, model_id, model_path, target, cache_key) -> Optional[CompiledModel]:
        """Export model to ONNX format with optional quantization."""
        output_dir = self.cache_dir / cache_key
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = str(output_dir / "model.onnx")

        try:
            # Try optimum library first (best HuggingFace integration)
            from optimum.onnxruntime import ORTModelForCausalLM
            from optimum.exporters.onnx import main_export

            self.log(f"Exporting {model_id} to ONNX via optimum...")
            main_export(
                model_name_or_path=model_path,
                output=str(output_dir),
                task="text-generation",
                opset=17,
                fp16=target.quantization == "fp16",
            )

            # Quantize if requested
            if target.quantization in ("int8", "int4"):
                self._quantize_onnx(output_dir, target.quantization)

        except ImportError:
            # Fallback: torch.onnx.export
            self.log("optimum not available, using torch.onnx.export...")
            try:
                import torch
                from transformers import AutoModelForCausalLM, AutoTokenizer

                tokenizer = AutoTokenizer.from_pretrained(model_path)
                model = AutoModelForCausalLM.from_pretrained(model_path, torch_dtype=torch.float32)

                dummy_input = tokenizer("Hello", return_tensors="pt")
                torch.onnx.export(
                    model,
                    (dummy_input["input_ids"],),
                    output_path,
                    opset_version=17,
                    input_names=["input_ids"],
                    output_names=["logits"],
                    dynamic_axes={"input_ids": {0: "batch", 1: "seq"}, "logits": {0: "batch", 1: "seq"}},
                )
            except Exception as e:
                self.log(f"ONNX export failed: {e}")
                return None

        size = self._dir_size_mb(output_dir)
        return CompiledModel(
            model_id=model_id,
            target=target,
            output_path=str(output_dir),
            format="onnx",
            size_mb=size,
            compile_time_s=0,
            metadata={"quantization": target.quantization},
        )

    def _compile_openvino(self, model_id, model_path, target, cache_key) -> Optional[CompiledModel]:
        """Compile model to OpenVINO IR format (Intel hardware)."""
        output_dir = self.cache_dir / cache_key
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            from optimum.intel import OVModelForCausalLM

            self.log(f"Compiling {model_id} to OpenVINO IR...")
            model = OVModelForCausalLM.from_pretrained(
                model_path, export=True,
                compile=False,
            )

            if target.quantization == "int8":
                # Dynamic quantization
                from optimum.intel import OVQuantizer
                quantizer = OVQuantizer.from_pretrained(model)
                quantizer.quantize(save_directory=str(output_dir))
            else:
                model.save_pretrained(str(output_dir))

        except ImportError:
            self.log("optimum-intel not available for OpenVINO compilation")
            return None
        except Exception as e:
            self.log(f"OpenVINO compilation failed: {e}")
            return None

        size = self._dir_size_mb(output_dir)
        return CompiledModel(
            model_id=model_id, target=target,
            output_path=str(output_dir), format="openvino",
            size_mb=size, compile_time_s=0,
        )

    def _compile_coreml(self, model_id, model_path, target, cache_key) -> Optional[CompiledModel]:
        """Compile model to CoreML format (Apple devices)."""
        output_dir = self.cache_dir / cache_key
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            import coremltools as ct
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self.log(f"Compiling {model_id} to CoreML...")
            tokenizer = AutoTokenizer.from_pretrained(model_path)
            model = AutoModelForCausalLM.from_pretrained(model_path, torch_dtype=torch.float32)
            model.eval()

            dummy = tokenizer("Hello world", return_tensors="pt")
            traced = torch.jit.trace(model, (dummy["input_ids"],))

            mlmodel = ct.convert(
                traced,
                inputs=[ct.TensorType(name="input_ids", shape=dummy["input_ids"].shape)],
                compute_precision=ct.precision.FLOAT16 if target.quantization == "fp16" else ct.precision.FLOAT32,
            )
            output_path = str(output_dir / "model.mlpackage")
            mlmodel.save(output_path)

        except ImportError:
            self.log("coremltools not available for CoreML compilation")
            return None
        except Exception as e:
            self.log(f"CoreML compilation failed: {e}")
            return None

        size = self._dir_size_mb(output_dir)
        return CompiledModel(
            model_id=model_id, target=target,
            output_path=str(output_dir), format="coreml",
            size_mb=size, compile_time_s=0,
        )

    def _compile_pytorch(self, model_id, model_path, target, cache_key) -> Optional[CompiledModel]:
        """
        Optimize PyTorch model for native execution.
        Uses torch.compile() for CUDA/ROCm, device placement for MPS.
        """
        output_dir = self.cache_dir / cache_key
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self.log(f"Optimizing {model_id} for PyTorch ({target.device_type})...")

            # Determine load config
            load_kwargs = {"low_cpu_mem_usage": True}

            if target.device_type in ("cuda", "rocm"):
                load_kwargs["torch_dtype"] = torch.float16
                load_kwargs["device_map"] = "auto"
                if target.quantization == "int4":
                    try:
                        from transformers import BitsAndBytesConfig
                        load_kwargs["quantization_config"] = BitsAndBytesConfig(
                            load_in_4bit=True,
                            bnb_4bit_compute_dtype=torch.float16,
                        )
                    except ImportError:
                        pass
                elif target.quantization == "int8":
                    try:
                        from transformers import BitsAndBytesConfig
                        load_kwargs["quantization_config"] = BitsAndBytesConfig(load_in_8bit=True)
                    except ImportError:
                        pass

            elif target.device_type == "mps":
                load_kwargs["torch_dtype"] = torch.float16

            else:  # CPU
                load_kwargs["torch_dtype"] = torch.float32

            model = AutoModelForCausalLM.from_pretrained(model_path, **load_kwargs)

            # torch.compile for supported backends
            if target.torch_compile and hasattr(torch, 'compile'):
                try:
                    backend = "inductor"  # Default; works for CUDA, CPU
                    if target.device_type == "rocm":
                        backend = "inductor"  # ROCm uses Triton via inductor
                    model = torch.compile(model, backend=backend, mode="reduce-overhead")
                    self.log(f"torch.compile applied (backend={backend})")
                except Exception as e:
                    self.log(f"torch.compile failed (non-critical): {e}")

            # Save optimized model
            model.save_pretrained(str(output_dir), safe_serialization=True)

            # Save tokenizer too
            tokenizer = AutoTokenizer.from_pretrained(model_path)
            tokenizer.save_pretrained(str(output_dir))

        except Exception as e:
            self.log(f"PyTorch optimization failed: {e}")
            return None

        size = self._dir_size_mb(output_dir)
        return CompiledModel(
            model_id=model_id, target=target,
            output_path=str(output_dir), format="pytorch",
            size_mb=size, compile_time_s=0,
            metadata={"torch_compile": target.torch_compile, "quantization": target.quantization},
        )

    def _quantize_onnx(self, model_dir: Path, quantization: str):
        """Apply quantization to ONNX model."""
        try:
            from onnxruntime.quantization import quantize_dynamic, QuantType

            input_path = str(model_dir / "model.onnx")
            output_path = str(model_dir / "model_quantized.onnx")

            if quantization == "int8":
                quantize_dynamic(input_path, output_path, weight_type=QuantType.QInt8)
            elif quantization == "int4":
                quantize_dynamic(input_path, output_path, weight_type=QuantType.QUInt4x2)

            # Replace original with quantized
            os.replace(output_path, input_path)
            self.log(f"ONNX quantized to {quantization}")

        except ImportError:
            self.log("onnxruntime.quantization not available, skipping quantization")
        except Exception as e:
            self.log(f"ONNX quantization failed: {e}")

    # ── Cache Helpers ──────────────────────────────────────────────────

    def _cache_key(self, model_id: str, target: CompilationTarget) -> str:
        """Generate cache key from model ID and target."""
        raw = f"{model_id}:{target.device_type}:{target.format}:{target.quantization}:{target.max_memory_mb}"
        h = hashlib.md5(raw.encode()).hexdigest()[:12]
        safe_id = model_id.replace("/", "_").replace("\\", "_")
        return f"{safe_id}_{target.format}_{target.quantization}_{h}"

    def _get_cached(self, cache_key: str) -> Optional[CompiledModel]:
        """Check if a compiled model exists in cache."""
        manifest = self.cache_dir / cache_key / "manifest.json"
        if manifest.exists():
            try:
                with open(manifest) as f:
                    data = json.load(f)
                target = CompilationTarget(
                    device_type=data.get("device_type", "cpu"),
                    format=data.get("format", "pytorch"),
                    quantization=data.get("quantization", "none"),
                )
                return CompiledModel(
                    model_id=data["model_id"],
                    target=target,
                    output_path=data["output_path"],
                    format=data["format"],
                    size_mb=data.get("size_mb", 0),
                    compile_time_s=data.get("compile_time_s", 0),
                    metadata=data.get("metadata", {}),
                )
            except Exception:
                pass
        return None

    def _save_manifest(self, cache_key: str, result: CompiledModel):
        """Save compilation manifest for cache."""
        manifest_path = self.cache_dir / cache_key / "manifest.json"
        data = {
            "model_id": result.model_id,
            "format": result.format,
            "device_type": result.target.device_type,
            "quantization": result.target.quantization,
            "output_path": result.output_path,
            "size_mb": result.size_mb,
            "compile_time_s": result.compile_time_s,
            "compiled_at": time.time(),
            "metadata": result.metadata,
        }
        with open(manifest_path, "w") as f:
            json.dump(data, f, indent=2)

    def _dir_size_mb(self, path: Path) -> float:
        """Calculate total size of a directory in MB."""
        total = 0
        for f in path.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
        return round(total / (1024 * 1024), 1)
