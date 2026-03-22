#!/usr/bin/env python3
"""Comprehensive test suite for all new Elysium modules."""
import sys
import os
import traceback
import json
import math
import tempfile
import shutil
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch
import torch.nn as nn
import numpy as np

PASS = 0
FAIL = 0

def test(name, fn):
    global PASS, FAIL
    try:
        fn()
        PASS += 1
        print(f"  [PASS] {name}")
    except Exception as e:
        FAIL += 1
        print(f"  [FAIL] {name}: {e}")
        traceback.print_exc()


# =====================================================================
# TEST 1: BitNet Core Quantization
# =====================================================================
print("\n=== TEST 1: BitNet Core Quantization ===")

from els.bitnet import (
    weight_quant_ternary, activation_quant_int8, round_ste, clamp_ste,
    BitLinear, BitRMSNorm, BitNetConfig, convert_to_bitnet,
    estimate_bitnet_savings, pack_bitnet_weights, BitNetWarmupCallback,
    quantize_ternary_gradient, dequantize_ternary_gradient,
    _pack_ternary, _unpack_ternary,
)

def test_round_ste():
    x = torch.tensor([0.3, 0.7, -0.4, 1.5, -1.8], requires_grad=True)
    y = round_ste(x)
    assert list(y.data) == [0.0, 1.0, 0.0, 2.0, -2.0], f"Got {y.data}"
    y.sum().backward()
    assert torch.allclose(x.grad, torch.ones_like(x)), f"Grad: {x.grad}"

test("round_ste forward+backward", test_round_ste)

def test_clamp_ste():
    x = torch.tensor([-2.0, -0.5, 0.0, 0.5, 2.0], requires_grad=True)
    y = clamp_ste(x, -1.0, 1.0)
    assert list(y.data) == [-1.0, -0.5, 0.0, 0.5, 1.0], f"Got {y.data}"
    y.sum().backward()
    assert torch.allclose(x.grad, torch.ones_like(x)), f"Grad: {x.grad}"

test("clamp_ste forward+backward", test_clamp_ste)

def test_weight_quant_groups1():
    w = torch.randn(64, 128)
    wq, scale = weight_quant_ternary(w, num_groups=1)
    assert wq.shape == w.shape, f"Shape: {wq.shape}"
    assert scale.dim() == 0, f"Scale should be scalar, got dim={scale.dim()}"
    unique = set(wq.unique().tolist())
    assert unique.issubset({-1.0, 0.0, 1.0}), f"Values: {unique}"

test("weight_quant_ternary groups=1", test_weight_quant_groups1)

def test_weight_quant_groups4():
    w = torch.randn(64, 128)
    wq, scale = weight_quant_ternary(w, num_groups=4)
    assert wq.shape == w.shape, f"Shape: {wq.shape}"
    assert scale.shape == (4, 1), f"Scale shape: {scale.shape}"
    unique = set(wq.unique().tolist())
    assert unique.issubset({-1.0, 0.0, 1.0}), f"Values: {unique}"

test("weight_quant_ternary groups=4", test_weight_quant_groups4)

def test_weight_quant_nonaligned_groups():
    w = torch.randn(63, 128)
    wq, scale = weight_quant_ternary(w, num_groups=4)
    assert wq.shape == w.shape
    assert scale.dim() == 0, f"Non-aligned should use scalar scale"

test("weight_quant_ternary non-aligned groups fallback", test_weight_quant_nonaligned_groups)

def test_activation_quant():
    x = torch.randn(2, 10, 128)
    xq, scale = activation_quant_int8(x)
    assert xq.shape == x.shape
    assert scale.shape == (2, 10, 1)
    assert xq.min() >= -128 and xq.max() <= 127

test("activation_quant_int8", test_activation_quant)

# =====================================================================
# TEST 2: BitLinear Layer
# =====================================================================
print("\n=== TEST 2: BitLinear Layer ===")

def test_bitlinear_2d():
    bl = BitLinear(128, 64, bias=False)
    x = torch.randn(4, 128)
    y = bl(x)
    assert y.shape == (4, 64), f"Shape: {y.shape}"

test("BitLinear 2D input", test_bitlinear_2d)

def test_bitlinear_3d():
    bl = BitLinear(128, 64, bias=False)
    x = torch.randn(2, 10, 128)
    y = bl(x)
    assert y.shape == (2, 10, 64), f"Shape: {y.shape}"

test("BitLinear 3D input", test_bitlinear_3d)

def test_bitlinear_bias():
    bl = BitLinear(128, 64, bias=True)
    assert bl.bias is not None
    x = torch.randn(4, 128)
    y = bl(x)
    assert y.shape == (4, 64)

test("BitLinear with bias", test_bitlinear_bias)

def test_bitlinear_backward():
    bl = BitLinear(128, 64, bias=True)
    x = torch.randn(2, 10, 128)
    y = bl(x)
    loss = y.sum()
    loss.backward()
    assert bl.weight.grad is not None
    assert bl.weight.grad.shape == (64, 128)
    assert bl.bias.grad is not None

test("BitLinear backward", test_bitlinear_backward)

def test_bitlinear_groups_3d():
    bl = BitLinear(128, 64, bias=False, num_groups=4)
    x = torch.randn(2, 5, 128)
    y = bl(x)
    assert y.shape == (2, 5, 64), f"Shape: {y.shape}"

test("BitLinear groups 3D", test_bitlinear_groups_3d)

def test_bitlinear_groups_2d():
    bl = BitLinear(128, 64, bias=False, num_groups=4)
    x = torch.randn(4, 128)
    y = bl(x)
    assert y.shape == (4, 64), f"Shape: {y.shape}"

test("BitLinear groups 2D", test_bitlinear_groups_2d)

# =====================================================================
# TEST 3: Model Conversion
# =====================================================================
print("\n=== TEST 3: Model Conversion ===")

def test_convert_basic():
    model = nn.Sequential(nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, 32))
    convert_to_bitnet(model)
    assert isinstance(model[0], BitLinear)
    assert isinstance(model[1], nn.ReLU)
    assert isinstance(model[2], BitLinear)

test("convert_to_bitnet basic", test_convert_basic)

def test_convert_preserves_embedding():
    class M(nn.Module):
        def __init__(self):
            super().__init__()
            self.embed = nn.Linear(128, 64)
            self.fc = nn.Linear(64, 32)
        def forward(self, x):
            return self.fc(self.embed(x))
    m = M()
    convert_to_bitnet(m, BitNetConfig(quantize_embeddings=False))
    assert isinstance(m.embed, nn.Linear), "Embedding should be preserved"
    assert isinstance(m.fc, BitLinear), "FC should be converted"

test("convert preserves embeddings", test_convert_preserves_embedding)

def test_convert_preserves_lm_head():
    class M(nn.Module):
        def __init__(self):
            super().__init__()
            self.fc1 = nn.Linear(128, 64)
            self.lm_head = nn.Linear(64, 1000)
        def forward(self, x):
            return self.lm_head(self.fc1(x))
    m = M()
    convert_to_bitnet(m, BitNetConfig(quantize_head=False))
    assert isinstance(m.fc1, BitLinear)
    assert isinstance(m.lm_head, nn.Linear)

test("convert preserves lm_head", test_convert_preserves_lm_head)

def test_estimate_savings():
    model = nn.Sequential(nn.Linear(1024, 512), nn.Linear(512, 256))
    convert_to_bitnet(model)
    info = estimate_bitnet_savings(model)
    assert info["savings_pct"] > 80, f"Got {info['savings_pct']:.1f}%"

test("estimate_bitnet_savings", test_estimate_savings)

def test_converted_forward_backward():
    model = nn.Sequential(nn.Linear(128, 64), nn.ReLU(), nn.Linear(64, 32))
    convert_to_bitnet(model)
    x = torch.randn(4, 128)
    y = model(x)
    assert y.shape == (4, 32)
    y.sum().backward()

test("converted model forward+backward", test_converted_forward_backward)

# =====================================================================
# TEST 4: Ternary Packing/Unpacking
# =====================================================================
print("\n=== TEST 4: Ternary Packing ===")

def test_pack_unpack_basic():
    values = torch.tensor([0, 1, 2, 1, 0, 2, 1, 0], dtype=torch.uint8)
    packed = _pack_ternary(values)
    unpacked = _unpack_ternary(packed, len(values))
    assert torch.equal(values, unpacked)

test("pack/unpack basic", test_pack_unpack_basic)

def test_pack_unpack_nonaligned():
    values = torch.tensor([0, 1, 2, 1, 0], dtype=torch.uint8)
    packed = _pack_ternary(values)
    unpacked = _unpack_ternary(packed, len(values))
    assert torch.equal(values, unpacked)

test("pack/unpack non-aligned", test_pack_unpack_nonaligned)

def test_gradient_compression():
    grads = {"l1.weight": torch.randn(64, 128), "l2.weight": torch.randn(32, 64)}
    packed, scales, shapes = quantize_ternary_gradient(grads)
    restored = dequantize_ternary_gradient(packed, scales, shapes)
    for key in grads:
        assert restored[key].shape == grads[key].shape
        cos_sim = torch.nn.functional.cosine_similarity(
            grads[key].flatten().unsqueeze(0), restored[key].flatten().unsqueeze(0)
        ).item()
        assert cos_sim > 0.3, f"Low cosine sim for {key}: {cos_sim}"

test("quantize/dequantize ternary gradient", test_gradient_compression)

def test_pack_bitnet_weights():
    model = nn.Sequential(nn.Linear(128, 64), nn.Linear(64, 32))
    convert_to_bitnet(model)
    packed = pack_bitnet_weights(model)
    assert len(packed) == 2

test("pack_bitnet_weights", test_pack_bitnet_weights)

# =====================================================================
# TEST 5: BitRMSNorm
# =====================================================================
print("\n=== TEST 5: BitRMSNorm ===")

def test_rmsnorm_shape():
    norm = BitRMSNorm(128)
    x = torch.randn(2, 10, 128)
    y = norm(x)
    assert y.shape == x.shape

test("BitRMSNorm shape", test_rmsnorm_shape)

def test_rmsnorm_normalization():
    norm = BitRMSNorm(128)
    x = torch.randn(1, 1, 128) * 100
    y = norm(x)
    rms = y.pow(2).mean().sqrt().item()
    assert rms < 10, f"RMS too large: {rms}"

test("BitRMSNorm normalization", test_rmsnorm_normalization)

# =====================================================================
# TEST 6: CPU Training Module
# =====================================================================
print("\n=== TEST 6: CPU Training ===")

from els.cpu_training import (
    CPUTrainingConfig, detect_cpu_capabilities,
    optimize_for_cpu, cpu_ternary_matmul,
    estimate_cpu_training_time, get_optimal_batch_size,
)

def test_detect_cpu():
    caps = detect_cpu_capabilities()
    assert "cpu_count" in caps
    assert "ram_total_gb" in caps
    assert caps["cpu_count"] > 0

test("detect_cpu_capabilities", test_detect_cpu)

def test_cpu_ternary_matmul():
    x = torch.randn(2, 4, 128)
    w_ternary = torch.randint(-1, 2, (64, 128)).float()
    scale_x = torch.tensor(1.0)
    scale_w = torch.tensor(1.0)
    y = cpu_ternary_matmul(x, w_ternary, scale_x, scale_w)
    assert y.shape == (2, 4, 64), f"Shape: {y.shape}"
    # Compare with standard matmul (scales=1.0 so should match)
    y_ref = x @ w_ternary.T
    assert torch.allclose(y, y_ref, atol=1e-5), "Ternary matmul mismatch"

test("cpu_ternary_matmul", test_cpu_ternary_matmul)

def test_optimize_for_cpu():
    model = nn.Sequential(nn.Linear(128, 64), nn.Linear(64, 32))
    config = CPUTrainingConfig()
    optimized = optimize_for_cpu(model, config)
    assert optimized is not None

test("optimize_for_cpu", test_optimize_for_cpu)

def test_estimate_time():
    est = estimate_cpu_training_time(
        model_params=1_000_000, dataset_size=10000,
        batch_size=8, epochs=1
    )
    assert "estimated_hours" in est
    assert est["estimated_hours"] > 0
    assert "total_steps" in est

test("estimate_cpu_training_time", test_estimate_time)

def test_optimal_batch_size():
    bs = get_optimal_batch_size(model_params=1_000_000, available_ram_gb=16, bitnet=True)
    assert bs > 0
    assert bs <= 32

test("get_optimal_batch_size", test_optimal_batch_size)

# =====================================================================
# TEST 7: Evolutionary Engine
# =====================================================================
print("\n=== TEST 7: Evolutionary Engine ===")

from training.evolutionary_engine import (
    EvolutionaryConfig, SharedNoiseTable, EvolutionaryEngine,
    serialize_fitness_results, deserialize_fitness_results,
    serialize_seeds, deserialize_seeds,
)

def test_shared_noise_table():
    table = SharedNoiseTable(size=10000, seed=42)
    slice1 = table.get(0, 100)
    slice2 = table.get(0, 100)
    assert np.array_equal(slice1, slice2), "Noise table not reproducible"
    slice3 = table.get(100, 100)
    assert not np.array_equal(slice1, slice3), "Different offsets should differ"

test("SharedNoiseTable reproducibility", test_shared_noise_table)

def test_noise_table_wraparound():
    table = SharedNoiseTable(size=1000, seed=42)
    slice_big = table.get(900, 200)
    assert slice_big.shape == (200,), f"Shape: {slice_big.shape}"

test("SharedNoiseTable wrap-around", test_noise_table_wraparound)

def test_evolutionary_engine_basic():
    model = nn.Sequential(nn.Linear(16, 8), nn.Linear(8, 4))
    config = EvolutionaryConfig(population_size=10, sigma=0.02, learning_rate=0.01)
    engine = EvolutionaryEngine(model, config, noise_table=SharedNoiseTable(size=10000))
    seeds = engine.generate_seeds()
    assert len(seeds) > 0

    # Simulate fitness evaluation with (seed, sign, fitness) tuples
    results = []
    for seed in seeds:
        results.append((seed, 1.0, float(np.random.randn())))
        if config.antithetic:
            results.append((seed, -1.0, float(np.random.randn())))

    stats = engine.aggregate_generation(results)
    assert engine.generation == 1
    assert "mean_fitness" in stats

test("EvolutionaryEngine basic", test_evolutionary_engine_basic)

def test_evolutionary_no_antithetic():
    model = nn.Sequential(nn.Linear(16, 8))
    config = EvolutionaryConfig(population_size=6, sigma=0.02, antithetic=False)
    engine = EvolutionaryEngine(model, config, noise_table=SharedNoiseTable(size=10000))
    seeds = engine.generate_seeds()
    assert len(seeds) == 6, f"Expected 6, got {len(seeds)}"

test("EvolutionaryEngine no antithetic", test_evolutionary_no_antithetic)

def test_serialize_seeds():
    seeds = [42, 123, 999, 0, 2**31 - 1]
    data = serialize_seeds(seeds, generation=5)
    gen, restored = deserialize_seeds(data)
    assert gen == 5
    assert seeds == restored

test("serialize/deserialize seeds", test_serialize_seeds)

def test_serialize_fitness():
    results = [(42, 1.0, 0.95), (123, -1.0, 0.87), (999, 1.0, 0.0)]
    data = serialize_fitness_results(results)
    restored = deserialize_fitness_results(data)
    assert len(restored) == len(results)
    for (s1, sign1, f1), (s2, sign2, f2) in zip(results, restored):
        assert s1 == s2
        assert abs(f1 - f2) < 1e-5

test("serialize/deserialize fitness", test_serialize_fitness)

# =====================================================================
# TEST 8: Forward-Forward Engine
# =====================================================================
print("\n=== TEST 8: Forward-Forward Engine ===")

from training.forward_forward_engine import (
    ForwardForwardConfig, ForwardForwardLayer, ForwardForwardEngine,
)

def test_ff_layer():
    linear = nn.Linear(128, 64)
    ff_layer = ForwardForwardLayer(linear, name="test_layer", config=ForwardForwardConfig())
    pos_data = torch.randn(4, 128)
    neg_data = torch.randn(4, 128)
    result = ff_layer.train_step(pos_data, neg_data)
    assert "loss" in result
    assert "goodness_pos" in result
    assert "goodness_neg" in result
    assert result["loss"] >= 0

test("ForwardForwardLayer train_step", test_ff_layer)

def test_ff_engine():
    model = nn.Sequential(
        nn.Linear(64, 32),
        nn.ReLU(),
        nn.Linear(32, 16),
        nn.ReLU(),
        nn.Linear(16, 8),
    )
    config = ForwardForwardConfig(threshold=2.0)
    engine = ForwardForwardEngine(model, config)
    pos = torch.randn(8, 64)
    result = engine.train_step(pos)
    assert "total_loss" in result
    assert "num_layers_trained" in result
    assert result["num_layers_trained"] > 0

test("ForwardForwardEngine train_step", test_ff_engine)

def test_ff_negative_generation():
    model = nn.Sequential(nn.Linear(32, 16), nn.ReLU(), nn.Linear(16, 8))
    config = ForwardForwardConfig(negative_data_strategy="random_replace")
    engine = ForwardForwardEngine(model, config)
    pos = torch.randn(4, 32)
    neg = engine.generate_negative_data(pos)
    assert neg.shape == pos.shape
    assert not torch.equal(pos, neg)

test("FF negative data generation", test_ff_negative_generation)

def test_ff_layer_assignment():
    model = nn.Sequential(nn.Linear(32, 16), nn.Linear(16, 8))
    config = ForwardForwardConfig()
    engine = ForwardForwardEngine(model, config)
    assignments = engine.get_layer_assignment(num_workers=2)
    assert len(assignments) > 0

test("FF layer assignment", test_ff_layer_assignment)

# =====================================================================
# TEST 9: Hybrid Coordinator
# =====================================================================
print("\n=== TEST 9: Hybrid Coordinator ===")

from training.hybrid_coordinator import (
    HybridCoordinator, HybridTrainingConfig,
    TrainingAlgorithm, WorkerCapabilities,
)

def test_assign_algorithm_gpu():
    coordinator = HybridCoordinator()
    caps = WorkerCapabilities(
        worker_id="w1", gpu_available=True, gpu_vram_gb=24.0,
        bandwidth_mbps=1000.0, reliability_score=0.99,
    )
    algo = coordinator.assign_algorithm(caps)
    assert algo in TrainingAlgorithm, f"Invalid algo: {algo}"

test("assign_algorithm GPU worker", test_assign_algorithm_gpu)

def test_assign_algorithm_cpu():
    coordinator = HybridCoordinator()
    caps = WorkerCapabilities(
        worker_id="w2", gpu_available=False, gpu_vram_gb=0.0,
        bandwidth_mbps=10.0, reliability_score=0.80,
    )
    algo = coordinator.assign_algorithm(caps)
    assert algo == TrainingAlgorithm.EVOLUTIONARY, f"CPU got {algo}"

test("assign_algorithm CPU worker", test_assign_algorithm_cpu)

def test_assign_algorithm_low_bandwidth():
    coordinator = HybridCoordinator()
    caps = WorkerCapabilities(
        worker_id="w3", gpu_available=True, gpu_vram_gb=8.0,
        bandwidth_mbps=5.0, reliability_score=0.95,
    )
    algo = coordinator.assign_algorithm(caps)
    assert algo == TrainingAlgorithm.EVOLUTIONARY, f"Low BW got {algo}"

test("assign_algorithm low bandwidth", test_assign_algorithm_low_bandwidth)

def test_aggregate_updates():
    coordinator = HybridCoordinator()
    param_shape = (64, 128)
    base_state = {"layer.weight": torch.zeros(param_shape)}
    # Submit updates
    coordinator.receive_update(
        TrainingAlgorithm.DILOCO_BACKPROP.value,
        {"layer.weight": torch.randn(param_shape)},
        "w1"
    )
    coordinator.receive_update(
        TrainingAlgorithm.EVOLUTIONARY.value,
        {"layer.weight": torch.randn(param_shape)},
        "w2"
    )
    result, stats = coordinator.aggregate(base_state)
    assert "layer.weight" in result
    assert result["layer.weight"].shape == param_shape
    assert "algorithms_contributing" in stats

test("aggregate multi-algorithm updates", test_aggregate_updates)

# =====================================================================
# TEST 10: DiLoCo Ternary Compression
# =====================================================================
print("\n=== TEST 10: DiLoCo Ternary Compression ===")

from training.diloco_compression import (
    quantize_ternary, dequantize_ternary,
    serialize_ternary_gradient, deserialize_ternary_gradient,
    auto_compress, auto_decompress,
)

def test_diloco_ternary_roundtrip():
    grads = {"fc1.weight": torch.randn(256, 512), "fc2.weight": torch.randn(64, 256)}
    packed, scales, shapes = quantize_ternary(grads)
    restored = dequantize_ternary(packed, scales, shapes)
    for key in grads:
        assert restored[key].shape == grads[key].shape

test("diloco ternary round-trip", test_diloco_ternary_roundtrip)

def test_diloco_serialize_roundtrip():
    grads = {"w1": torch.randn(128, 64), "w2": torch.randn(32, 16)}
    packed, scales, shapes = quantize_ternary(grads)
    data = serialize_ternary_gradient(packed, scales, shapes)
    assert isinstance(data, bytes)
    restored, meta = deserialize_ternary_gradient(data)
    for key in grads:
        assert key in restored
        assert restored[key].shape == grads[key].shape

test("diloco serialize round-trip", test_diloco_serialize_roundtrip)

def test_auto_compress_decompress():
    grads = {"layer.weight": torch.randn(64, 32)}
    compressed = auto_compress(grads, model_type="bitnet")
    assert isinstance(compressed, bytes)
    restored, meta = auto_decompress(compressed)
    assert "layer.weight" in restored
    assert restored["layer.weight"].shape == (64, 32)

test("auto_compress/auto_decompress", test_auto_compress_decompress)

def test_compression_ratio():
    grads = {"big": torch.randn(512, 512)}
    original_size = 512 * 512 * 4  # float32
    compressed = auto_compress(grads, model_type="bitnet")
    ratio = original_size / len(compressed)
    assert ratio > 2.0, f"Compression ratio too low: {ratio:.1f}x"

test("compression ratio > 2x", test_compression_ratio)

# =====================================================================
# TEST 11: Speculative SGD
# =====================================================================
print("\n=== TEST 11: Speculative SGD ===")

from training.speculative_sgd import SpeculativeSGDConfig, SpeculativeSGD

def test_specsgd_local_step():
    model = nn.Sequential(nn.Linear(32, 16), nn.Linear(16, 8))
    config = SpeculativeSGDConfig(max_staleness=5)
    spec = SpeculativeSGD(model, config)
    optimizer = torch.optim.SGD(model.parameters(), lr=0.01)
    # Forward pass to get loss
    x = torch.randn(4, 32)
    loss = model(x).sum()
    result = spec.local_step(loss, optimizer)
    assert spec.local_version == 1
    assert result["local_version"] == 1
    assert "staleness" in result

test("SpeculativeSGD local_step", test_specsgd_local_step)

def test_specsgd_reconciliation():
    model = nn.Sequential(nn.Linear(32, 16))
    config = SpeculativeSGDConfig(max_staleness=10, min_cosine_similarity=0.0)
    spec = SpeculativeSGD(model, config)
    optimizer = torch.optim.SGD(model.parameters(), lr=0.001)

    # Do local steps
    for _ in range(3):
        x = torch.randn(4, 32)
        loss = model(x).sum()
        spec.local_step(loss, optimizer)

    # Receive global update
    global_params = {k: v.clone() for k, v in model.state_dict().items()}
    result = spec.receive_global_update(global_params, global_version=2)
    assert result["action"] in ("accepted", "rollback")

test("SpeculativeSGD reconciliation", test_specsgd_reconciliation)

def test_specsgd_staleness_correction():
    model = nn.Sequential(nn.Linear(16, 8))
    config = SpeculativeSGDConfig(staleness_correction="polynomial")
    spec = SpeculativeSGD(model, config)
    optimizer = torch.optim.SGD(model.parameters(), lr=0.001)

    for _ in range(5):
        x = torch.randn(4, 16)
        loss = model(x).sum()
        spec.local_step(loss, optimizer)

    global_params = {k: v.clone() for k, v in model.state_dict().items()}
    result = spec.receive_global_update(global_params, global_version=0)
    assert "staleness" in result

test("SpeculativeSGD staleness correction", test_specsgd_staleness_correction)

# =====================================================================
# TEST 12: Knowledge Bank
# =====================================================================
print("\n=== TEST 12: Knowledge Bank ===")

from services.knowledge_bank import KnowledgeBank, SkillVector

def test_knowledge_bank():
    tmpdir = tempfile.mkdtemp()
    try:
        kb = KnowledgeBank(storage_dir=tmpdir)
        model = nn.Sequential(nn.Linear(64, 32), nn.Linear(32, 16))
        base = nn.Sequential(nn.Linear(64, 32), nn.Linear(32, 16))
        base.load_state_dict(model.state_dict())
        with torch.no_grad():
            for p in model.parameters():
                p.add_(torch.randn_like(p) * 0.1)

        trained_sd = model.state_dict()
        base_sd = base.state_dict()

        vector = kb.extract_skill_vector(
            job_id="test-job-001",
            trained_state_dict=trained_sd,
            base_state_dict=base_sd,
            source_model="test-model",
            domain_tags=["test", "classification"],
        )
        assert vector is not None
        assert vector.source_job_id == "test-job-001"
        assert len(vector.domain_tags) == 2

        results = kb.find_relevant_skills(query_tags=["test"], top_k=5)
        assert len(results) >= 1
        assert results[0][0].source_job_id == "test-job-001"
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

test("KnowledgeBank extract + search", test_knowledge_bank)

def test_knowledge_bank_merge():
    tmpdir = tempfile.mkdtemp()
    try:
        kb = KnowledgeBank(storage_dir=tmpdir)
        model1 = nn.Sequential(nn.Linear(32, 16))
        model2 = nn.Sequential(nn.Linear(32, 16))
        base = nn.Sequential(nn.Linear(32, 16))
        base_sd = base.state_dict()
        model1.load_state_dict(base_sd)
        model2.load_state_dict(base_sd)
        with torch.no_grad():
            for p in model1.parameters():
                p.add_(torch.randn_like(p) * 0.05)
            for p in model2.parameters():
                p.add_(torch.randn_like(p) * 0.05)

        v1 = kb.extract_skill_vector("j1", model1.state_dict(), base_sd, "m1", ["math"])
        v2 = kb.extract_skill_vector("j2", model2.state_dict(), base_sd, "m2", ["science"])

        merged = kb.compose_initialization(
            skill_vectors=[v1, v2],
            strategy="task_arithmetic",
            weights=[0.5, 0.5],
        )
        assert merged is not None
        assert len(merged) > 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

test("KnowledgeBank merge strategies", test_knowledge_bank_merge)

# =====================================================================
# TEST 13: Energy Scheduler
# =====================================================================
print("\n=== TEST 13: Energy Scheduler ===")

from services.energy_scheduler import EnergyAwareScheduler, EnergyProfile

def test_energy_compute_cost():
    scheduler = EnergyAwareScheduler()
    scheduler.update_profile("w1", {
        "cost_kwh": 0.10, "source": "grid", "timezone": "UTC",
        "gpu_power_watts": 300, "renewable_fraction": 0.3,
    })
    cost = scheduler.compute_effective_cost("w1")
    assert cost > 0

test("EnergyAwareScheduler compute_effective_cost", test_energy_compute_cost)

def test_energy_rank_workers():
    scheduler = EnergyAwareScheduler()
    scheduler.update_profile("w1", {"cost_kwh": 0.05, "source": "hydro", "renewable_fraction": 0.95, "region": "NO"})
    scheduler.update_profile("w2", {"cost_kwh": 0.25, "source": "coal", "renewable_fraction": 0.1, "region": "DE"})
    scheduler.update_profile("w3", {"cost_kwh": 0.12, "source": "mixed", "renewable_fraction": 0.5, "region": "US"})

    ranked = scheduler.rank_workers_by_cost(["w1", "w2", "w3"])
    assert len(ranked) == 3
    assert ranked[0][0] == "w1", f"Cheapest should be w1, got {ranked[0][0]}"

test("rank_workers_by_cost", test_energy_rank_workers)

def test_energy_select_workers():
    scheduler = EnergyAwareScheduler()
    scheduler.update_profile("w1", {"cost_kwh": 0.05, "source": "hydro", "region": "NO"})
    scheduler.update_profile("w2", {"cost_kwh": 0.25, "source": "coal", "region": "DE"})

    selected = scheduler.select_workers(["w1", "w2"], num_needed=1)
    assert len(selected) == 1
    assert "w1" in selected

test("select_workers", test_energy_select_workers)

def test_energy_migration():
    scheduler = EnergyAwareScheduler()
    scheduler.update_profile("current", {"cost_kwh": 0.30, "source": "peak", "region": "JP"})
    scheduler.update_profile("candidate", {"cost_kwh": 0.03, "source": "solar", "region": "IS"})

    target = scheduler.should_migrate("current", ["candidate"])
    assert target == "candidate", "Should recommend migration for big cost difference"

test("should_migrate", test_energy_migration)

def test_energy_stats():
    scheduler = EnergyAwareScheduler()
    scheduler.update_profile("w1", {"cost_kwh": 0.05, "region": "NO"})
    scheduler.update_profile("w2", {"cost_kwh": 0.20, "region": "DE"})
    stats = scheduler.get_network_energy_stats()
    assert stats["workers_reporting"] == 2

test("get_network_energy_stats", test_energy_stats)

# =====================================================================
# TEST 14: Swarm AGI
# =====================================================================
print("\n=== TEST 14: Swarm AGI ===")

from services.swarm_agi import ExpertRegistry, SwarmOrchestrator, Expert, ExpertStatus

def test_expert_registry():
    registry = ExpertRegistry()
    expert = registry.register(domain="medical", base_model="llama-7b")
    assert expert.domain == "medical"
    assert expert.status == ExpertStatus.INITIALIZING

    fetched = registry.get(expert.expert_id)
    assert fetched is not None
    assert fetched.expert_id == expert.expert_id

    experts = registry.get_all()
    assert len(experts) == 1

    registry.update_status(expert.expert_id, ExpertStatus.READY)
    fetched = registry.get(expert.expert_id)
    assert fetched.status == ExpertStatus.READY

test("ExpertRegistry CRUD", test_expert_registry)

def test_expert_registry_filter():
    registry = ExpertRegistry()
    e1 = registry.register("medical", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)
    e2 = registry.register("legal", "llama")
    registry.update_status(e2.expert_id, ExpertStatus.READY)
    e3 = registry.register("medical", "mistral")
    registry.update_status(e3.expert_id, ExpertStatus.READY)

    medical = registry.get_by_domain("medical")
    assert len(medical) == 2

test("ExpertRegistry filter by domain", test_expert_registry_filter)

def test_swarm_orchestrator():
    registry = ExpertRegistry()
    orch = SwarmOrchestrator(registry)

    e1 = registry.register("medical", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)
    registry.update_quality(e1.expert_id, 0.9)

    stats = orch.get_stats()
    assert stats["total_experts"] == 1

test("SwarmOrchestrator stats", test_swarm_orchestrator)

def test_swarm_demand_analysis():
    registry = ExpertRegistry()
    orch = SwarmOrchestrator(registry)

    # Record demand for a domain that has no expert
    orch.record_demand("finance")
    orch.record_demand("finance")

    analysis = orch.analyze_demand()
    assert len(analysis["unserved_domains"]) >= 1

test("SwarmOrchestrator demand analysis", test_swarm_demand_analysis)

# =====================================================================
# TEST 15: Expert Router
# =====================================================================
print("\n=== TEST 15: Expert Router ===")

from services.expert_router import ExpertRouter, ExpertCombiner

def test_expert_router():
    registry = ExpertRegistry()
    e1 = registry.register("medical", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)
    registry.update_quality(e1.expert_id, 0.9)
    e2 = registry.register("legal", "llama")
    registry.update_status(e2.expert_id, ExpertStatus.READY)
    registry.update_quality(e2.expert_id, 0.8)

    router = ExpertRouter(registry)
    result = router.route("What are the symptoms of diabetes?", domain_hint="medical")
    assert result.primary_expert_id != ""
    assert result.primary_confidence >= 0.0

test("ExpertRouter route query", test_expert_router)

def test_expert_router_cascade():
    registry = ExpertRegistry()
    e1 = registry.register("general", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)
    registry.update_quality(e1.expert_id, 0.7)

    router = ExpertRouter(registry)
    result = router.route_with_cascade("Hello world")
    assert "experts" in result
    assert "strategy" in result

test("ExpertRouter cascade", test_expert_router_cascade)

def test_expert_feedback():
    registry = ExpertRegistry()
    e1 = registry.register("medical", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)

    router = ExpertRouter(registry)
    router.learn_from_feedback(e1.expert_id, "medical", 0.95)
    router.learn_from_feedback(e1.expert_id, "medical", 0.90)
    assert "medical" in router._domain_accuracy

test("ExpertRouter learn_from_feedback", test_expert_feedback)

def test_expert_combiner():
    combiner = ExpertCombiner(strategy="best_of_n")
    outputs = [
        {"text": "Answer A"},
        {"text": "Answer B"},
    ]
    confidences = [0.9, 0.7]
    result = combiner.combine(outputs, confidences)
    assert result["text"] == "Answer A"

test("ExpertCombiner best_of_n", test_expert_combiner)

# =====================================================================
# TEST 16: Continuous Learning
# =====================================================================
print("\n=== TEST 16: Continuous Learning ===")

from services.continuous_learning import (
    ContinuousLearningConfig, ContinuousLearningPipeline, DataBuffer,
)

def test_data_buffer():
    buf = DataBuffer(expert_id="e1", max_size=100)
    for i in range(50):
        buf.add({"text": f"sample {i}", "label": i % 3})
    assert buf.size == 50

    # Overflow with reservoir sampling
    for i in range(200):
        buf.add({"text": f"overflow {i}", "label": i % 5})
    assert buf.size == 100

test("DataBuffer basic", test_data_buffer)

def test_data_buffer_drain():
    buf = DataBuffer(expert_id="e1", max_size=100)
    for i in range(10):
        buf.add({"text": f"sample {i}"})
    samples = buf.drain()
    assert len(samples) == 10
    assert buf.size == 0

test("DataBuffer drain", test_data_buffer_drain)

def test_continuous_learning_pipeline():
    # ContinuousLearningPipeline needs a swarm_orchestrator to route data
    registry = ExpertRegistry()
    e1 = registry.register("medical", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)

    orch = SwarmOrchestrator(registry)
    config = ContinuousLearningConfig(min_samples_to_retrain=5)
    pipeline = ContinuousLearningPipeline(swarm_orchestrator=orch, config=config)

    for i in range(10):
        pipeline.ingest_data({"text": f"Patient report {i}"}, domain_tags=["medical"])

    buf = pipeline.get_or_create_buffer(e1.expert_id)
    assert buf.size == 10

    check = pipeline.should_retrain(e1.expert_id)
    assert check["should_retrain"], "Should want to retrain with 10 samples"

test("ContinuousLearningPipeline ingest + should_retrain", test_continuous_learning_pipeline)

def test_continuous_learning_prepare_job():
    registry = ExpertRegistry()
    e1 = registry.register("legal", "llama")
    registry.update_status(e1.expert_id, ExpertStatus.READY)

    orch = SwarmOrchestrator(registry)
    config = ContinuousLearningConfig(min_samples_to_retrain=3, validation_split=0.2)
    pipeline = ContinuousLearningPipeline(swarm_orchestrator=orch, config=config)

    for i in range(10):
        pipeline.ingest_data({"text": f"Legal case {i}"}, domain_tags=["legal"])

    job = pipeline.prepare_retrain_job(e1.expert_id)
    assert job is not None
    assert "train_data" in job
    assert "val_data" in job
    assert len(job["train_data"]) + len(job["val_data"]) == 10

test("ContinuousLearningPipeline prepare_retrain_job", test_continuous_learning_prepare_job)

# =====================================================================
# TEST 17: Routes Import Check
# =====================================================================
print("\n=== TEST 17: Routes Import Check ===")

def test_import_knowledge_routes():
    from routes.knowledge import init_knowledge_routes
    assert callable(init_knowledge_routes)

test("import routes.knowledge", test_import_knowledge_routes)

def test_import_energy_routes():
    from routes.energy import init_energy_routes
    assert callable(init_energy_routes)

test("import routes.energy", test_import_energy_routes)

def test_import_swarm_routes():
    from routes.swarm import init_swarm_routes
    assert callable(init_swarm_routes)

test("import routes.swarm", test_import_swarm_routes)

# =====================================================================
# TEST 18: SDK Methods Check
# =====================================================================
print("\n=== TEST 18: SDK Method Verification ===")

def test_sdk_methods():
    import elysium_sdk
    client_cls = getattr(elysium_sdk, "Client", None)
    assert client_cls is not None, "Client class not found"

    expected_methods = [
        "search_skills", "list_skill_vectors", "get_skill_vector",
        "knowledge_bank_stats", "train_bitnet",
        "list_experts", "get_expert", "query_swarm",
        "swarm_stats", "submit_swarm_feedback",
        "get_energy_map", "get_energy_stats", "estimate_energy_cost",
    ]
    for method in expected_methods:
        assert hasattr(client_cls, method), f"Missing SDK method: {method}"

test("SDK has all new methods", test_sdk_methods)

# =====================================================================
# TEST 19: Module Exports
# =====================================================================
print("\n=== TEST 19: Module Exports ===")

def test_els_init():
    import els
    assert hasattr(els, "bitnet")
    assert hasattr(els, "cpu_training")

test("els module exports", test_els_init)

def test_training_init():
    import training
    expected = [
        "EvolutionaryEngine", "EvolutionaryConfig", "SharedNoiseTable",
        "ForwardForwardEngine", "ForwardForwardConfig",
        "HybridCoordinator", "HybridTrainingConfig", "TrainingAlgorithm",
        "SpeculativeSGD", "SpeculativeSGDConfig",
    ]
    for name in expected:
        assert hasattr(training, name), f"training.{name} missing"

test("training module exports", test_training_init)

# =====================================================================
# TEST 20: BitNetWarmupCallback
# =====================================================================
print("\n=== TEST 20: BitNetWarmupCallback ===")

def test_warmup_callback():
    model = nn.Sequential(nn.Linear(64, 32), nn.Linear(32, 16))
    config = BitNetConfig()
    cb = BitNetWarmupCallback(model, warmup_steps=5, config=config)

    cb.on_step_end(step=3)
    assert not cb.converted
    assert not isinstance(model[0], BitLinear)

    cb.on_step_end(step=5)
    assert cb.converted
    assert isinstance(model[0], BitLinear)

    # Idempotent
    cb.on_step_end(step=10)

test("BitNetWarmupCallback", test_warmup_callback)


# =====================================================================
# SUMMARY
# =====================================================================
print("\n" + "=" * 60)
total = PASS + FAIL
print(f"RESULTS: {PASS}/{total} passed, {FAIL} failed")
if FAIL == 0:
    print("ALL TESTS PASSED!")
else:
    print(f"FAILURES: {FAIL}")
print("=" * 60)
sys.exit(0 if FAIL == 0 else 1)
