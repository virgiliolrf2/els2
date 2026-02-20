# Elysium Export Module - LoRA Merge & Model Export
"""
Provides functions for merging LoRA adapters with base models and exporting
to various formats: SafeTensors, GGUF, ONNX. Also includes post-training
quantization (GPTQ/AWQ) and Flask routes for the export API.

All heavy dependencies are optional and guarded by try/except so the module
can be imported even when only a subset of backends is installed.
"""

import os
import sys
import json
import time
import shutil
import threading
import traceback
from typing import Optional, Dict, Any, Tuple

import torch

# ---------------------------------------------------------------------------
# Optional dependency probing
# ---------------------------------------------------------------------------

try:
    from peft import PeftModel, PeftConfig
    HAS_PEFT = True
except ImportError:
    HAS_PEFT = False

try:
    from safetensors.torch import save_file as safetensors_save_file
    HAS_SAFETENSORS = True
except ImportError:
    HAS_SAFETENSORS = False

try:
    from auto_gptq import AutoGPTQForCausalLM, BaseQuantizeConfig
    HAS_AUTO_GPTQ = True
except ImportError:
    HAS_AUTO_GPTQ = False

try:
    from awq import AutoAWQForCausalLM
    HAS_AWQ = True
except ImportError:
    HAS_AWQ = False

try:
    import optimum
    from optimum.onnxruntime import ORTModelForCausalLM
    HAS_OPTIMUM = True
except ImportError:
    HAS_OPTIMUM = False

try:
    from transformers import AutoModelForCausalLM, AutoTokenizer
    HAS_TRANSFORMERS = True
except ImportError:
    HAS_TRANSFORMERS = False

try:
    from unsloth import FastLanguageModel
    HAS_UNSLOTH = True
except ImportError:
    HAS_UNSLOTH = False


# ---------------------------------------------------------------------------
# In-memory export job tracker (one per process)
# ---------------------------------------------------------------------------

_export_jobs: Dict[str, Dict[str, Any]] = {}
_export_lock = threading.Lock()


def _set_export_status(job_id: str, status: str, **extra):
    """Thread-safe helper to update an export job's status dict."""
    with _export_lock:
        if job_id not in _export_jobs:
            _export_jobs[job_id] = {}
        _export_jobs[job_id].update({"status": status, "updated_at": time.time()})
        _export_jobs[job_id].update(extra)


def _get_export_status(job_id: str) -> Dict[str, Any]:
    with _export_lock:
        return dict(_export_jobs.get(job_id, {}))


# ===================================================================
# 1. merge_lora_adapter
# ===================================================================

def merge_lora_adapter(
    base_model_id: str,
    adapter_path: str,
    output_path: str,
    device_map: str = "auto",
    trust_remote_code: bool = True,
    torch_dtype: Optional[torch.dtype] = None,
) -> Tuple[Any, Any]:
    """
    Merge a LoRA adapter into its base model and save the full merged weights.

    Tries Unsloth first (faster, lower VRAM) then falls back to PEFT + transformers,
    mirroring the load strategy in ``els.llm.load_model``.

    Args:
        base_model_id: HuggingFace model ID or local path of the *base* model.
        adapter_path:  Path to the saved LoRA adapter directory
                       (produced by ``model.save_pretrained(...)``).
        output_path:   Directory where the merged model + tokenizer will be saved.
        device_map:    Device mapping strategy (default ``"auto"``).
        trust_remote_code: Allow remote code execution for custom architectures.
        torch_dtype:   Override data type. Auto-detected if ``None``.

    Returns:
        Tuple of (merged_model, tokenizer).

    Raises:
        RuntimeError: If neither Unsloth nor PEFT is available.
    """
    os.makedirs(output_path, exist_ok=True)
    dtype = torch_dtype or torch.float16

    # --- Strategy A: Unsloth (preferred, lower VRAM) ---
    if HAS_UNSLOTH:
        try:
            print(f"[EXPORT] Loading base model via Unsloth: {base_model_id}")
            model, tokenizer = FastLanguageModel.from_pretrained(
                model_name=base_model_id,
                max_seq_length=4096,
                dtype=dtype,
                load_in_4bit=False,
                trust_remote_code=trust_remote_code,
            )
            # Load adapter on top
            model = PeftModel.from_pretrained(model, adapter_path) if HAS_PEFT else model
            model = model.merge_and_unload()

            model.save_pretrained(output_path, safe_serialization=True)
            tokenizer.save_pretrained(output_path)
            print(f"[EXPORT] Merged model saved to {output_path}")
            return model, tokenizer
        except Exception as e:
            print(f"[EXPORT] Unsloth merge failed ({e}), falling back to PEFT.")

    # --- Strategy B: PEFT + transformers ---
    if not HAS_PEFT:
        raise RuntimeError(
            "Neither Unsloth nor PEFT is installed. "
            "Install with: pip install peft   (or pip install unsloth)"
        )
    if not HAS_TRANSFORMERS:
        raise RuntimeError("transformers is required. pip install transformers")

    print(f"[EXPORT] Loading base model via transformers: {base_model_id}")
    base_model = AutoModelForCausalLM.from_pretrained(
        base_model_id,
        device_map=device_map,
        torch_dtype=dtype,
        trust_remote_code=trust_remote_code,
    )
    tokenizer = AutoTokenizer.from_pretrained(
        base_model_id,
        trust_remote_code=trust_remote_code,
    )
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    print(f"[EXPORT] Loading LoRA adapter from {adapter_path}")
    model = PeftModel.from_pretrained(base_model, adapter_path)

    print("[EXPORT] Merging LoRA weights into base model...")
    model = model.merge_and_unload()

    model.save_pretrained(output_path, safe_serialization=True)
    tokenizer.save_pretrained(output_path)
    print(f"[EXPORT] Merged model saved to {output_path}")
    return model, tokenizer


# ===================================================================
# 2. export_safetensors
# ===================================================================

def export_safetensors(model: Any, output_path: str) -> str:
    """
    Export a model's ``state_dict`` to the SafeTensors format.

    If the ``safetensors`` library is installed it writes a single
    ``model.safetensors`` file.  Otherwise it falls back to
    ``model.save_pretrained(..., safe_serialization=True)`` which is
    supported by recent versions of ``transformers``.

    Args:
        model:       A PyTorch / transformers model.
        output_path: Directory to write into.

    Returns:
        Path to the saved file or directory.
    """
    os.makedirs(output_path, exist_ok=True)

    if HAS_SAFETENSORS:
        safetensors_file = os.path.join(output_path, "model.safetensors")
        print(f"[EXPORT] Writing SafeTensors to {safetensors_file}")
        state_dict = {k: v.contiguous().cpu() for k, v in model.state_dict().items()}
        safetensors_save_file(state_dict, safetensors_file)
        print(f"[EXPORT] SafeTensors export complete ({os.path.getsize(safetensors_file) / 1e9:.2f} GB)")
        return safetensors_file

    # Fallback: transformers built-in safe serialization
    if hasattr(model, "save_pretrained"):
        print("[EXPORT] safetensors library not found; using save_pretrained(safe_serialization=True)")
        model.save_pretrained(output_path, safe_serialization=True)
        return output_path

    raise RuntimeError(
        "Cannot export to SafeTensors: install safetensors  (pip install safetensors)"
    )


# ===================================================================
# 3. export_gguf
# ===================================================================

def export_gguf(
    model_path: str,
    output_path: str,
    quantization: str = "q4_k_m",
    llama_cpp_path: Optional[str] = None,
) -> str:
    """
    Export / convert a model to GGUF format by invoking llama.cpp's
    ``convert_hf_to_gguf.py`` script followed by optional quantization
    via ``llama-quantize``.

    The function tries to locate the llama.cpp tools in the following
    order:

    1. ``llama_cpp_path`` argument
    2. ``LLAMA_CPP_PATH`` environment variable
    3. ``llama.cpp`` directory next to this file
    4. ``llama.cpp`` on ``PATH``

    Args:
        model_path:     Path to a HuggingFace-format model directory.
        output_path:    Where to write the resulting ``.gguf`` file.
        quantization:   GGUF quantization type (e.g. ``q4_k_m``, ``q5_k_m``,
                        ``q8_0``, ``f16``). Pass ``"f16"`` to skip quantization.
        llama_cpp_path: Explicit path to the llama.cpp repository root.

    Returns:
        Path to the final ``.gguf`` file.

    Raises:
        FileNotFoundError: If llama.cpp tools cannot be located.
        RuntimeError:      If the conversion or quantization subprocess fails.
    """
    import subprocess

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

    # --- Locate llama.cpp ---
    search_paths = [
        llama_cpp_path,
        os.environ.get("LLAMA_CPP_PATH"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "llama.cpp"),
    ]
    llama_dir = None
    for candidate in search_paths:
        if candidate and os.path.isdir(candidate):
            llama_dir = candidate
            break

    if llama_dir is None:
        # Last resort: check if convert script is on PATH
        if shutil.which("convert_hf_to_gguf.py") is None:
            raise FileNotFoundError(
                "Could not find llama.cpp. Set LLAMA_CPP_PATH env variable or "
                "pass llama_cpp_path= pointing to the llama.cpp repo root."
            )
        convert_script = "convert_hf_to_gguf.py"
        quantize_bin = shutil.which("llama-quantize") or shutil.which("quantize")
    else:
        convert_script = os.path.join(llama_dir, "convert_hf_to_gguf.py")
        quantize_bin = (
            os.path.join(llama_dir, "build", "bin", "llama-quantize")
            or os.path.join(llama_dir, "build", "bin", "quantize")
        )
        if not os.path.isfile(quantize_bin):
            # Try alternative common build location
            alt = os.path.join(llama_dir, "llama-quantize")
            if os.path.isfile(alt):
                quantize_bin = alt

    # Step 1: Convert HF -> F16 GGUF
    f16_path = output_path.replace(".gguf", "") + "-f16.gguf"
    print(f"[EXPORT] Converting HF model to F16 GGUF: {model_path} -> {f16_path}")

    convert_cmd = [
        sys.executable, convert_script,
        model_path,
        "--outfile", f16_path,
        "--outtype", "f16",
    ]
    result = subprocess.run(convert_cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"GGUF conversion failed (exit {result.returncode}):\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )
    print(f"[EXPORT] F16 GGUF created: {f16_path}")

    # Step 2: Quantize (unless f16 was requested)
    if quantization.lower() == "f16":
        # No further quantization needed
        if f16_path != output_path:
            shutil.move(f16_path, output_path)
        print(f"[EXPORT] GGUF export complete (f16): {output_path}")
        return output_path

    if not quantize_bin or not os.path.isfile(quantize_bin):
        print(f"[EXPORT] llama-quantize not found; returning F16 GGUF instead.")
        if f16_path != output_path:
            shutil.move(f16_path, output_path)
        return output_path

    print(f"[EXPORT] Quantizing {f16_path} -> {output_path} ({quantization})")
    quant_cmd = [quantize_bin, f16_path, output_path, quantization]
    result = subprocess.run(quant_cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"GGUF quantization failed (exit {result.returncode}):\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )

    # Clean up intermediate F16 file
    if os.path.isfile(f16_path) and f16_path != output_path:
        os.remove(f16_path)

    print(f"[EXPORT] GGUF export complete ({quantization}): {output_path}")
    return output_path


# ===================================================================
# 4. export_onnx
# ===================================================================

def export_onnx(
    model: Any,
    tokenizer: Any,
    output_path: str,
    opset_version: int = 14,
) -> str:
    """
    Export a causal LM model to ONNX format.

    Prefers ``optimum`` (HuggingFace ONNX Runtime integration) for a clean
    export.  Falls back to raw ``torch.onnx.export`` if optimum is not
    installed.

    Args:
        model:         A transformers / PyTorch causal LM model.
        tokenizer:     The matching tokenizer (needed by optimum and for
                       saving alongside the ONNX graph).
        output_path:   Directory to write the ONNX model into.
        opset_version: ONNX opset version (default 14).

    Returns:
        Path to the output directory or ``.onnx`` file.
    """
    os.makedirs(output_path, exist_ok=True)

    # --- Strategy A: optimum (recommended) ---
    if HAS_OPTIMUM:
        try:
            print(f"[EXPORT] Exporting to ONNX via optimum -> {output_path}")

            # Save HF model temporarily if it is not already on disk
            tmp_model_dir = os.path.join(output_path, "_tmp_hf_model")
            if hasattr(model, "save_pretrained"):
                model.save_pretrained(tmp_model_dir)
                tokenizer.save_pretrained(tmp_model_dir)
            else:
                raise ValueError("Model does not support save_pretrained; cannot use optimum path.")

            ort_model = ORTModelForCausalLM.from_pretrained(tmp_model_dir, export=True)
            ort_model.save_pretrained(output_path)
            tokenizer.save_pretrained(output_path)

            # Clean up temp dir
            shutil.rmtree(tmp_model_dir, ignore_errors=True)

            print(f"[EXPORT] ONNX export complete (optimum): {output_path}")
            return output_path
        except Exception as e:
            print(f"[EXPORT] optimum ONNX export failed ({e}), falling back to torch.onnx")

    # --- Strategy B: raw torch.onnx.export ---
    print(f"[EXPORT] Exporting to ONNX via torch.onnx.export -> {output_path}")
    model.eval()
    model_cpu = model.cpu()

    # Create dummy input
    dummy_text = "Hello world"
    encoded = tokenizer(dummy_text, return_tensors="pt")
    input_ids = encoded["input_ids"]
    attention_mask = encoded.get("attention_mask", torch.ones_like(input_ids))

    onnx_file = os.path.join(output_path, "model.onnx")

    torch.onnx.export(
        model_cpu,
        (input_ids, attention_mask),
        onnx_file,
        opset_version=opset_version,
        input_names=["input_ids", "attention_mask"],
        output_names=["logits"],
        dynamic_axes={
            "input_ids": {0: "batch_size", 1: "sequence_length"},
            "attention_mask": {0: "batch_size", 1: "sequence_length"},
            "logits": {0: "batch_size", 1: "sequence_length"},
        },
    )

    tokenizer.save_pretrained(output_path)
    print(f"[EXPORT] ONNX export complete (torch): {onnx_file}")
    return onnx_file


# ===================================================================
# 5. quantize_model
# ===================================================================

def quantize_model(
    model_path: str,
    method: str = "gptq",
    bits: int = 4,
    group_size: int = 128,
    dataset_for_calibration: Optional[str] = "c4",
    output_path: Optional[str] = None,
    trust_remote_code: bool = True,
) -> str:
    """
    Apply post-training quantization to a model on disk.

    Supports:
      - ``gptq`` via ``auto_gptq`` (default)
      - ``awq``  via ``autoawq``

    Args:
        model_path:               HuggingFace model ID or local path.
        method:                   ``"gptq"`` or ``"awq"``.
        bits:                     Number of bits (typically 4 or 8).
        group_size:               Group size for quantization (default 128).
        dataset_for_calibration:  Dataset used for calibration (GPTQ requires
                                  calibration data).  Accepts a HuggingFace
                                  dataset name or ``None`` to skip.
        output_path:              Where to save quantized model. Defaults to
                                  ``<model_path>-<method>-<bits>bit``.
        trust_remote_code:        Allow custom code from model repo.

    Returns:
        Path to the quantized model directory.

    Raises:
        RuntimeError: If the requested quantization backend is not installed.
    """
    method = method.lower().strip()
    if output_path is None:
        base = model_path.rstrip("/\\").rstrip(os.sep)
        output_path = f"{base}-{method}-{bits}bit"
    os.makedirs(output_path, exist_ok=True)

    # ---- GPTQ ----
    if method == "gptq":
        if not HAS_AUTO_GPTQ:
            raise RuntimeError(
                "auto_gptq is not installed. Install with: pip install auto-gptq"
            )

        print(f"[EXPORT] Quantizing with GPTQ ({bits}-bit, group_size={group_size})")

        quantize_config = BaseQuantizeConfig(
            bits=bits,
            group_size=group_size,
            desc_act=False,
        )

        model = AutoGPTQForCausalLM.from_pretrained(
            model_path,
            quantize_config=quantize_config,
            trust_remote_code=trust_remote_code,
        )
        tokenizer = AutoTokenizer.from_pretrained(
            model_path,
            trust_remote_code=trust_remote_code,
        )

        # Prepare calibration dataset
        calibration_data = _prepare_calibration_data(
            tokenizer, dataset_name=dataset_for_calibration
        )

        print("[EXPORT] Running GPTQ calibration (this may take a while)...")
        model.quantize(calibration_data)

        model.save_quantized(output_path)
        tokenizer.save_pretrained(output_path)
        print(f"[EXPORT] GPTQ quantized model saved to {output_path}")
        return output_path

    # ---- AWQ ----
    if method == "awq":
        if not HAS_AWQ:
            raise RuntimeError(
                "autoawq is not installed. Install with: pip install autoawq"
            )

        print(f"[EXPORT] Quantizing with AWQ ({bits}-bit, group_size={group_size})")

        model = AutoAWQForCausalLM.from_pretrained(
            model_path,
            trust_remote_code=trust_remote_code,
        )
        tokenizer = AutoTokenizer.from_pretrained(
            model_path,
            trust_remote_code=trust_remote_code,
        )

        quant_config = {
            "zero_point": True,
            "q_group_size": group_size,
            "w_bit": bits,
            "version": "GEMM",
        }

        print("[EXPORT] Running AWQ quantization...")
        model.quantize(tokenizer, quant_config=quant_config)

        model.save_quantized(output_path)
        tokenizer.save_pretrained(output_path)
        print(f"[EXPORT] AWQ quantized model saved to {output_path}")
        return output_path

    raise ValueError(f"Unknown quantization method: '{method}'. Supported: gptq, awq")


def _prepare_calibration_data(tokenizer, dataset_name="c4", n_samples=128, seq_len=512):
    """
    Build a small calibration dataset for GPTQ quantization.

    Returns a list of dicts with ``input_ids`` and ``attention_mask`` tensors.
    """
    try:
        from datasets import load_dataset
    except ImportError:
        print("[EXPORT] datasets library not available; returning empty calibration set.")
        return []

    try:
        print(f"[EXPORT] Loading calibration data from '{dataset_name}' ({n_samples} samples)...")
        if dataset_name == "c4":
            ds = load_dataset("allenai/c4", "en", split="train", streaming=True)
        else:
            ds = load_dataset(dataset_name, split="train", streaming=True)

        texts = []
        for i, sample in enumerate(ds):
            if i >= n_samples:
                break
            text = sample.get("text", "") or sample.get("content", "")
            if text:
                texts.append(text)

        calibration_data = []
        for text in texts:
            encoded = tokenizer(
                text,
                truncation=True,
                max_length=seq_len,
                padding="max_length",
                return_tensors="pt",
            )
            calibration_data.append(
                {"input_ids": encoded["input_ids"][0], "attention_mask": encoded["attention_mask"][0]}
            )

        print(f"[EXPORT] Calibration dataset ready: {len(calibration_data)} samples")
        return calibration_data

    except Exception as e:
        print(f"[EXPORT] Failed to load calibration data: {e}")
        return []


# ===================================================================
# Flask API Routes
# ===================================================================

def init_export_routes(app, db, storage_dir: str):
    """
    Register export-related Flask routes on the given ``app``.

    Args:
        app:         Flask application instance.
        db:          Database helper instance (e.g. ``ElysiumDB``).
        storage_dir: Root directory where job artifacts are stored.
                     Each job is expected at ``<storage_dir>/<job_id>/``.
    """
    from flask import request, jsonify, send_file

    def _job_dir(job_id: str) -> str:
        return os.path.join(storage_dir, job_id)

    def _adapter_path(job_id: str) -> str:
        """Return the most likely LoRA adapter directory for a given job."""
        job_root = _job_dir(job_id)
        candidates = [
            os.path.join(job_root, "checkpoints", "lora_adapter"),
            os.path.join(job_root, "outputs"),
            os.path.join(job_root, "checkpoints"),
            job_root,
        ]
        for c in candidates:
            adapter_config = os.path.join(c, "adapter_config.json")
            if os.path.isfile(adapter_config):
                return c
        return candidates[0]  # default even if not yet present

    def _exports_dir(job_id: str) -> str:
        d = os.path.join(_job_dir(job_id), "exports")
        os.makedirs(d, exist_ok=True)
        return d

    # ---------------------------------------------------------------
    # POST /api/jobs/<job_id>/merge
    # ---------------------------------------------------------------
    @app.route("/api/jobs/<job_id>/merge", methods=["POST"])
    def merge_lora_route(job_id):
        """
        Merge the LoRA adapter for a completed job back into its base model.

        JSON body (all optional):
            - base_model_id: str  (defaults to job config's model_id)
            - adapter_path:  str  (auto-detected from job directory)
            - output_path:   str  (defaults to <job_dir>/merged)

        The merge runs in a background thread. Returns immediately with status
        ``"started"``.  Poll ``/api/jobs/<job_id>/export/status`` for progress.
        """
        data = request.get_json(silent=True) or {}

        # Resolve base model
        base_model_id = data.get("base_model_id")
        if not base_model_id:
            config_file = os.path.join(_job_dir(job_id), "job_config.json")
            if os.path.isfile(config_file):
                with open(config_file, "r") as f:
                    job_cfg = json.load(f)
                params = job_cfg.get("hyperparameters") or job_cfg.get("HyperParameters", {})
                base_model_id = (
                    job_cfg.get("model_id")
                    or job_cfg.get("model_name")
                    or params.get("model_id")
                )
            if not base_model_id:
                return jsonify({"error": "base_model_id is required (not found in job config)"}), 400

        adapter = data.get("adapter_path") or _adapter_path(job_id)
        output = data.get("output_path") or os.path.join(_job_dir(job_id), "merged")

        _set_export_status(job_id, "merging", operation="merge", progress=0)

        def _do_merge():
            try:
                merge_lora_adapter(base_model_id, adapter, output)
                _set_export_status(
                    job_id, "completed", operation="merge", progress=100,
                    output_path=output,
                )
            except Exception as e:
                _set_export_status(
                    job_id, "failed", operation="merge",
                    error=str(e), traceback=traceback.format_exc(),
                )

        thread = threading.Thread(target=_do_merge, daemon=True)
        thread.start()

        return jsonify({
            "status": "started",
            "job_id": job_id,
            "operation": "merge",
            "base_model_id": base_model_id,
            "adapter_path": adapter,
            "output_path": output,
        }), 202

    # ---------------------------------------------------------------
    # POST /api/jobs/<job_id>/export
    # ---------------------------------------------------------------
    @app.route("/api/jobs/<job_id>/export", methods=["POST"])
    def export_model_route(job_id):
        """
        Export a model to the specified format.

        JSON body:
            - format: str           One of "safetensors", "gguf", "onnx" (required).
            - model_path: str       Path to HF model dir (defaults to <job>/merged or <job>/outputs).
            - quantization: str     GGUF quantization type (default "q4_k_m").
            - llama_cpp_path: str   Override for llama.cpp location.
            - output_path: str      Override output location.
        """
        data = request.get_json(silent=True) or {}
        fmt = data.get("format", "").lower().strip()

        if fmt not in ("safetensors", "gguf", "onnx"):
            return jsonify({
                "error": f"Unsupported format: '{fmt}'. Supported: safetensors, gguf, onnx"
            }), 400

        # Locate model on disk
        model_path = data.get("model_path")
        if not model_path:
            # Prefer merged model, fall back to outputs or checkpoints
            for candidate in ["merged", "outputs", os.path.join("checkpoints", "lora_adapter")]:
                p = os.path.join(_job_dir(job_id), candidate)
                if os.path.isdir(p) and (
                    os.path.isfile(os.path.join(p, "config.json"))
                    or os.path.isfile(os.path.join(p, "adapter_config.json"))
                ):
                    model_path = p
                    break
            if not model_path:
                return jsonify({
                    "error": "No model found. Run merge first or provide model_path."
                }), 404

        exports = _exports_dir(job_id)
        output_path = data.get("output_path") or os.path.join(exports, fmt)
        os.makedirs(output_path, exist_ok=True)

        _set_export_status(job_id, "exporting", operation=f"export_{fmt}", progress=0)

        def _do_export():
            try:
                if fmt == "safetensors":
                    if not HAS_TRANSFORMERS:
                        raise RuntimeError("transformers is required for safetensors export.")
                    model = AutoModelForCausalLM.from_pretrained(
                        model_path, device_map="cpu", torch_dtype=torch.float16
                    )
                    result_path = export_safetensors(model, output_path)
                    del model
                    torch.cuda.empty_cache() if torch.cuda.is_available() else None

                elif fmt == "gguf":
                    quant = data.get("quantization", "q4_k_m")
                    gguf_file = os.path.join(output_path, f"model-{quant}.gguf")
                    result_path = export_gguf(
                        model_path, gguf_file,
                        quantization=quant,
                        llama_cpp_path=data.get("llama_cpp_path"),
                    )

                elif fmt == "onnx":
                    if not HAS_TRANSFORMERS:
                        raise RuntimeError("transformers is required for ONNX export.")
                    model = AutoModelForCausalLM.from_pretrained(
                        model_path, device_map="cpu", torch_dtype=torch.float32
                    )
                    tokenizer = AutoTokenizer.from_pretrained(model_path)
                    result_path = export_onnx(model, tokenizer, output_path)
                    del model
                    torch.cuda.empty_cache() if torch.cuda.is_available() else None

                _set_export_status(
                    job_id, "completed", operation=f"export_{fmt}", progress=100,
                    output_path=result_path,
                )
            except Exception as e:
                _set_export_status(
                    job_id, "failed", operation=f"export_{fmt}",
                    error=str(e), traceback=traceback.format_exc(),
                )

        thread = threading.Thread(target=_do_export, daemon=True)
        thread.start()

        return jsonify({
            "status": "started",
            "job_id": job_id,
            "format": fmt,
            "model_path": model_path,
            "output_path": output_path,
        }), 202

    # ---------------------------------------------------------------
    # GET /api/jobs/<job_id>/export/status
    # ---------------------------------------------------------------
    @app.route("/api/jobs/<job_id>/export/status", methods=["GET"])
    def export_status_route(job_id):
        """
        Return the current status of the most recent export/merge operation
        for the given job.

        Response JSON:
            - status:    "merging" | "exporting" | "completed" | "failed" | "unknown"
            - operation: description of the operation in progress
            - progress:  0-100
            - error:     (present only on failure)
            - output_path: (present on completion)
        """
        status = _get_export_status(job_id)
        if not status:
            return jsonify({"status": "unknown", "job_id": job_id}), 200
        status["job_id"] = job_id
        return jsonify(status), 200

    # ---------------------------------------------------------------
    # GET /api/jobs/<job_id>/export/download
    # ---------------------------------------------------------------
    @app.route("/api/jobs/<job_id>/export/download", methods=["GET"])
    def export_download_route(job_id):
        """
        Download the exported model as a ZIP archive.

        Query params:
            - format: str   Which export to download (safetensors, gguf, onnx).
                            Defaults to auto-detecting whatever is available.
            - file:   str   Download a specific file from the export directory
                            instead of zipping the whole thing.
        """
        import zipfile
        import io

        exports = _exports_dir(job_id)
        fmt = request.args.get("format", "").lower().strip()
        specific_file = request.args.get("file", "").strip()

        # Locate the export directory
        if fmt:
            export_dir = os.path.join(exports, fmt)
        else:
            # Auto-detect: pick the first available
            for candidate in ("safetensors", "gguf", "onnx"):
                d = os.path.join(exports, candidate)
                if os.path.isdir(d) and os.listdir(d):
                    export_dir = d
                    fmt = candidate
                    break
            else:
                # Check if merged model exists
                merged = os.path.join(_job_dir(job_id), "merged")
                if os.path.isdir(merged) and os.listdir(merged):
                    export_dir = merged
                    fmt = "merged"
                else:
                    return jsonify({"error": "No exported model found for this job."}), 404

        if not os.path.isdir(export_dir) or not os.listdir(export_dir):
            return jsonify({"error": f"Export directory is empty: {export_dir}"}), 404

        # Serve a single file if requested
        if specific_file:
            file_path = os.path.join(export_dir, specific_file)
            # Security: prevent path traversal
            if not os.path.abspath(file_path).startswith(os.path.abspath(export_dir)):
                return jsonify({"error": "Invalid file path."}), 400
            if not os.path.isfile(file_path):
                return jsonify({"error": f"File not found: {specific_file}"}), 404
            return send_file(file_path, as_attachment=True)

        # Build a ZIP in memory
        zip_buffer = io.BytesIO()
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _dirs, files in os.walk(export_dir):
                for fname in files:
                    full = os.path.join(root, fname)
                    arcname = os.path.relpath(full, export_dir)
                    zf.write(full, arcname)
        zip_buffer.seek(0)

        zip_name = f"{job_id}_{fmt}_export.zip"
        return send_file(
            zip_buffer,
            mimetype="application/zip",
            as_attachment=True,
            download_name=zip_name,
        )


# ===================================================================
# Module exports
# ===================================================================

__all__ = [
    "merge_lora_adapter",
    "export_safetensors",
    "export_gguf",
    "export_onnx",
    "quantize_model",
    "init_export_routes",
]
