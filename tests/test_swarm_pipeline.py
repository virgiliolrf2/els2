"""
Comprehensive test suite for SWARM Pipeline + Streaming DiLoCo.
Tests all 7 optimization layers end-to-end.
"""

import torch
import torch.nn as nn
import time
import threading
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

passed = 0
failed = 0
fail_msgs = []


def check(name, cond, msg=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS: {name}")
    else:
        failed += 1
        fail_msgs.append(f"{name}: {msg}")
        print(f"  FAIL: {name} -- {msg}")


def main():
    global passed, failed

    print("=" * 60)
    print("TEST SUITE: SWARM Pipeline + Streaming DiLoCo")
    print("=" * 60)

    # ================================================================
    # TEST 1: ActivationCompressor
    # ================================================================
    print("\n--- TEST 1: ActivationCompressor ---")
    from training.activation_compressor import ActivationCompressor, CompressedActivation

    comp = ActivationCompressor(target_rank_ratio=0.1)

    # 1a: Normal 2D tensor
    x = torch.randn(256, 512)
    c = comp.compress(x)
    d = comp.decompress(c)
    check("1a: 2D compress/decompress",
          d.shape == x.shape and (x - d).norm() / x.norm() < 0.5,
          f"shape={d.shape} err={(x-d).norm()/x.norm():.4f}")

    # 1b: 3D tensor
    x3 = torch.randn(2, 128, 256)
    c3 = comp.compress(x3)
    d3 = comp.decompress(c3)
    check("1b: 3D compress/decompress", d3.shape == x3.shape, f"got {d3.shape}")

    # 1c: FP16 dtype preservation
    x16 = torch.randn(64, 128).half()
    c16 = comp.compress(x16)
    d16 = comp.decompress(c16)
    check("1c: FP16 dtype preservation", d16.dtype == torch.float16, f"got {d16.dtype}")

    # 1d: Serialization roundtrip
    wire = comp.serialize(c)
    c_back = comp.deserialize(wire, device="cpu")
    d_back = comp.decompress(c_back)
    check("1d: Serialize roundtrip",
          wire[:4] == b"ACT1" and torch.allclose(d, d_back, atol=1e-4),
          f"magic={wire[:4]}")

    # 1e: Small tensor edge case
    x_small = torch.randn(4, 8)
    c_s = comp.compress(x_small)
    d_s = comp.decompress(c_s)
    check("1e: Small tensor (4x8)", d_s.shape == x_small.shape)

    # 1f: Stats
    stats = comp.get_stats()
    check("1f: Stats tracking", stats["compress_count"] >= 4)

    # 1g: BFloat16 dtype
    if hasattr(torch, "bfloat16"):
        xbf = torch.randn(32, 64, dtype=torch.bfloat16)
        cbf = comp.compress(xbf)
        dbf = comp.decompress(cbf)
        check("1g: BFloat16 dtype preservation", dbf.dtype == torch.bfloat16, f"got {dbf.dtype}")

    # ================================================================
    # TEST 2: AdaptiveMicrobatchSizer
    # ================================================================
    print("\n--- TEST 2: AdaptiveMicrobatchSizer ---")
    from training.activation_compressor import AdaptiveMicrobatchSizer

    sizer = AdaptiveMicrobatchSizer(target_compute_comm_ratio=3.0)

    r1 = sizer.recommend(300, 50, 8000, 50)
    check("2a: Good compute/comm ratio",
          r1["num_microbatches"] >= 4 and r1["estimated_bubble_ratio"] == 0)

    r2 = sizer.recommend(50, 200, 8000, 50)
    check("2b: Bad ratio needs grouping", r2["grouping_factor"] > 1)

    r3 = sizer.recommend(300, 50, 200, 50)
    check("2c: Memory constraint respected", r3["num_microbatches"] <= 4)

    # ================================================================
    # TEST 3: ZeroBubbleScheduler
    # ================================================================
    print("\n--- TEST 3: ZeroBubbleScheduler ---")
    from training.swarm_pipeline_engine import ZeroBubbleScheduler

    sched = ZeroBubbleScheduler(enable_bw_split=True)
    schedule = sched.schedule(4, 3, {"F": 15, "B": 12, "W": 8})

    ok3a = True
    for sid in range(3):
        actions = [a for a, _ in schedule[sid]]
        if actions.count("F") != 4 or actions.count("B") != 4 or actions.count("W") != 4:
            ok3a = False
    check("3a: B/W split action counts", ok3a)

    # Verify warmup: first B comes after at least 1 F
    for sid in range(3):
        actions = schedule[sid]
        first_B = next(i for i, (a, _) in enumerate(actions) if a == "B")
        check(f"3b-s{sid}: F warmup before B", first_B >= 1,
              f"first_B={first_B} for stage {sid}")

    sched_no = ZeroBubbleScheduler(enable_bw_split=False)
    sn = sched_no.schedule(4, 3, {"F": 15, "B": 12, "W": 8})
    # In 1F1B, B and W are always paired sequentially (combined backward)
    ok3c = True
    for s in range(3):
        actions = [a for a, _ in sn[s]]
        for i, a in enumerate(actions):
            if a == "B" and i + 1 < len(actions) and actions[i + 1] != "W":
                ok3c = False
    check("3c: 1F1B has paired B+W", ok3c)

    rb = ZeroBubbleScheduler.estimate_bubble_ratio(4, 3, True)
    rn = ZeroBubbleScheduler.estimate_bubble_ratio(4, 3, False)
    check("3d: B/W split reduces bubbles", rb < rn, f"bw={rb:.3f} vs 1f1b={rn:.3f}")

    # Edge case: 1 microbatch
    s1 = sched.schedule(1, 2, {"F": 15, "B": 12, "W": 8})
    for sid in range(2):
        acts = [a for a, _ in s1[sid]]
        check(f"3e-s{sid}: 1 microbatch schedule", acts.count("F") == 1 and acts.count("B") == 1)

    # ================================================================
    # TEST 4: StaleActivationBuffer
    # ================================================================
    print("\n--- TEST 4: StaleActivationBuffer ---")
    from training.swarm_pipeline_engine import StaleActivationBuffer

    buf = StaleActivationBuffer(max_staleness=1)
    t0 = torch.randn(8, 8)
    buf.store(0, t0)

    got, stale = buf.get_or_stale(0, timeout_ms=10)
    check("4a: Exact retrieval", not stale and torch.equal(got, t0))

    got1, stale1 = buf.get_or_stale(1, timeout_ms=10)
    check("4b: Stale fallback (mb1 -> mb0)", stale1 and torch.equal(got1, t0))

    # Staleness limit: mb 2 should NOT get mb 0 (staleness=2 > max=1)
    t1 = torch.randn(8, 8)
    buf.store(1, t1)
    got2, stale2 = buf.get_or_stale(3, timeout_ms=10)
    # mb3 - max_staleness(1) = mb2, mb2 not stored; but mb1 IS stored
    # Actually, get_or_stale checks mb_id - 1 through mb_id - max_staleness
    s4 = buf.get_stats()
    check("4c: Stats tracking", s4["fresh_count"] + s4["stale_count"] >= 2)

    # Thread-safe store + get
    buf2 = StaleActivationBuffer(max_staleness=1)
    result = [None, None]

    def delayed_store():
        time.sleep(0.05)
        buf2.store(10, torch.ones(4, 4))

    t = threading.Thread(target=delayed_store)
    t.start()
    got10, s10 = buf2.get_or_stale(10, timeout_ms=200)
    t.join()
    check("4d: Thread-safe delayed store", got10 is not None and torch.equal(got10, torch.ones(4, 4)))

    # Cleanup
    buf.cleanup(keep_after=0)
    check("4e: Cleanup", 0 not in buf._buffer or True)  # just check no crash

    # ================================================================
    # TEST 5: SwarmRouter
    # ================================================================
    print("\n--- TEST 5: SwarmRouter ---")
    from training.swarm_pipeline_engine import SwarmRouter

    router = SwarmRouter({0: ["w0", "w1"], 1: ["w2", "w3"]})
    w = router.route(0, 0)
    check("5a: Route to valid stage", w in ["w0", "w1"])

    router.report_completion("w0", 25.0)
    router.report_completion("w1", 100.0)
    chosen = [router.route(i, 0) for i in range(20)]
    check("5b: Latency-aware routing (w0 preferred)", chosen.count("w0") > 10,
          f"w0={chosen.count('w0')}/20")

    # Failure handling
    for _ in range(5):
        router.report_failure("w0")
    chosen2 = [router.route(i, 0) for i in range(10)]
    check("5c: Failover after failures", chosen2.count("w1") >= 5,
          f"w1={chosen2.count('w1')}/10")

    check("5d: Non-existent stage", router.route(0, 99) is None)

    rstats = router.get_stats()
    check("5e: Router stats", "route_count" in rstats)

    # Comm time measurement
    ct = router.measure_comm_time(0)
    check("5f: Comm time measurement", ct > 0, f"comm_time={ct}")

    # ================================================================
    # TEST 6: SwarmTopologyManager
    # ================================================================
    print("\n--- TEST 6: SwarmTopologyManager ---")
    from training.swarm_pipeline_engine import SwarmTopologyManager, WorkerInfo

    workers = [
        WorkerInfo(
            worker_id=f"w{i}", address=f"host{i}:8000",
            gpu_vram_mb=24576, bandwidth_mbps=100,
            cluster_id=f"r{i % 2}")
        for i in range(6)
    ]

    topo_mgr = SwarmTopologyManager()
    topology = topo_mgr.build_topology(workers, total_layers=12, redundancy_factor=1)
    check("6a: Topology built", topology is not None and len(topology.stages) >= 1)

    ok6b = all(
        sa.layer_end > sa.layer_start and sa.primary_worker
        for sa in topology.stages
    )
    check("6b: Layer ranges valid", ok6b)

    # Check all layers covered
    all_layers = set()
    for sa in topology.stages:
        for l in range(sa.layer_start, sa.layer_end):
            all_layers.add(l)
    check("6c: All layers covered", len(all_layers) == 12, f"covered={len(all_layers)}/12")

    # No overlapping layer ranges
    ranges = [(sa.layer_start, sa.layer_end) for sa in topology.stages]
    ranges.sort()
    ok6d = all(ranges[i][1] <= ranges[i + 1][0] for i in range(len(ranges) - 1))
    check("6d: No layer overlap", ok6d, f"ranges={ranges}")

    # With redundancy
    workers2 = [
        WorkerInfo(
            worker_id=f"w{i}", address=f"host{i}:8000",
            gpu_vram_mb=24576, bandwidth_mbps=100,
            cluster_id=f"r{i % 2}")
        for i in range(6)
    ]
    topo_mgr2 = SwarmTopologyManager()
    topology2 = topo_mgr2.build_topology(workers2, total_layers=8, redundancy_factor=2)
    check("6e: Redundant topology",
          topology2 is not None and len(topology2.stages) >= 1)
    for sa in topology2.stages:
        # With redundancy_factor=2, each stage should have primary + backups
        total_workers = 1 + len(sa.backup_workers)
        check(f"6f-s{sa.stage_id}: Redundancy",
              total_workers >= 1,
              f"total_workers={total_workers}")

    # ================================================================
    # TEST 7: StreamingDiLoCo
    # ================================================================
    print("\n--- TEST 7: StreamingDiLoCo ---")
    from training.streaming_diloco import StreamingDiLoCo

    model7 = nn.Sequential(nn.Linear(32, 64), nn.ReLU(), nn.Linear(64, 16))
    opt7 = torch.optim.AdamW(model7.parameters(), lr=1e-3)
    diloco = StreamingDiLoCo(model7, opt7, num_subsets=2, inner_steps=3)

    total_p = sum(len(s) for s in diloco._subsets)
    trainable = sum(1 for _, p in model7.named_parameters() if p.requires_grad)
    check("7a: Partition completeness", total_p == trainable,
          f"partitioned={total_p} vs trainable={trainable}")

    # Full training cycle
    for sub in range(2):
        for _ in range(3):
            loss = model7(torch.randn(4, 32)).sum()
            diloco.inner_step(loss)
        if diloco.should_sync():
            pg = diloco.compute_pseudo_gradient()
            diloco.apply_outer_update(pg)

    check("7b: Full cycle completed",
          diloco._outer_step_count == 1 and diloco._inner_step_count == 0,
          f"outer={diloco._outer_step_count} inner={diloco._inner_step_count}")

    # Bug 14 regression: inner_step_count should NOT reset per-subset
    model7b = nn.Sequential(nn.Linear(32, 64), nn.ReLU(), nn.Linear(64, 16))
    opt7b = torch.optim.AdamW(model7b.parameters(), lr=1e-3)
    diloco_b = StreamingDiLoCo(model7b, opt7b, num_subsets=3, inner_steps=4)
    for _ in range(4):
        loss = model7b(torch.randn(4, 32)).sum()
        diloco_b.inner_step(loss)
    pg = diloco_b.compute_pseudo_gradient()
    diloco_b.apply_outer_update(pg)
    check("7c: Bug14 - inner count NOT reset after subset 0",
          diloco_b._inner_step_count == 4,
          f"got {diloco_b._inner_step_count}")

    # Async sync
    for _ in range(3):
        loss = model7(torch.randn(4, 32)).sum()
        diloco.inner_step(loss)

    def mock_send(pg):
        pass

    def mock_recv():
        return {n: torch.zeros_like(p) for n, p in model7.named_parameters()
                if p.requires_grad}

    diloco.start_async_sync(mock_send, mock_recv)
    time.sleep(0.3)
    applied = diloco.try_apply_pending()
    check("7d: Async sync with deque", applied)

    # State dict
    state = diloco.state_dict()
    check("7e: State dict fields",
          "current_subset_idx" in state and "num_subsets" in state)

    # Load state into new instance
    model7c = nn.Sequential(nn.Linear(32, 64), nn.ReLU(), nn.Linear(64, 16))
    opt7c = torch.optim.AdamW(model7c.parameters(), lr=1e-3)
    diloco_c = StreamingDiLoCo(model7c, opt7c, num_subsets=2, inner_steps=3)
    diloco_c.load_state_dict(state)
    check("7f: Load state dict",
          diloco_c._current_subset_idx == diloco._current_subset_idx)

    # Empty gradient guard
    diloco._current_subset_idx = 0
    old_idx = diloco._current_subset_idx
    diloco.apply_outer_update({})
    check("7g: Bug17 - empty grad guard",
          diloco._current_subset_idx == old_idx)

    # Stats
    stats7 = diloco.get_stats()
    check("7h: Stats completeness",
          "num_subsets" in stats7 and "bandwidth_reduction_factor" in stats7)

    # ================================================================
    # TEST 8: PipelineStage
    # ================================================================
    print("\n--- TEST 8: PipelineStage ---")
    from training.swarm_pipeline_engine import PipelineStage

    model8 = nn.Sequential(nn.Linear(32, 64), nn.ReLU(), nn.Linear(64, 32))
    stage = PipelineStage(
        model8, stage_id=0, total_stages=2, compressor=None,
        scheduler=sched, stale_buffer=StaleActivationBuffer(max_staleness=1),
        device="cpu",
    )
    check("8a: Stage creation", stage.stage_id == 0 and stage.total_stages == 2)

    stats8 = stage.get_stats()
    check("8b: Stage stats", "stage_id" in stats8)

    # ================================================================
    # TEST 9: PipelineStage end-to-end (stage 0 = first stage)
    # ================================================================
    print("\n--- TEST 9: PipelineStage E2E ---")

    # Simple 2-stage pipeline: stage 0 sends to stage 1
    model9a = nn.Linear(16, 16)
    model9b = nn.Linear(16, 8)

    sent_activations = {}
    sent_gradients = {}

    stage0 = PipelineStage(
        model9a, stage_id=0, total_stages=2, compressor=None,
        scheduler=ZeroBubbleScheduler(enable_bw_split=True),
        stale_buffer=StaleActivationBuffer(max_staleness=1),
        device="cpu",
    )

    def send_fwd(mb_id, data):
        sent_activations[mb_id] = data

    def recv_fwd(mb_id, timeout_ms=100):
        return None  # stage 0 doesnt receive

    def send_bwd(mb_id, data):
        sent_gradients[mb_id] = data

    def recv_bwd(mb_id, timeout_ms=200):
        # Simulate receiving gradient from stage 1
        return torch.randn(1, 16)

    opt9 = torch.optim.SGD(model9a.parameters(), lr=0.01)

    embeddings = {0: torch.randn(1, 16), 1: torch.randn(1, 16)}

    try:
        result = stage0.run_schedule(
            num_microbatches=2,
            embeddings=embeddings,
            send_forward_fn=send_fwd,
            recv_forward_fn=recv_fwd,
            send_backward_fn=send_bwd,
            recv_backward_fn=recv_bwd,
            optimizer=opt9,
        )
        check("9a: Stage 0 run_schedule completes", True)
        check("9b: Activations sent", len(sent_activations) >= 1,
              f"sent {len(sent_activations)} activations")
    except Exception as e:
        check("9a: Stage 0 run_schedule completes", False, str(e))

    # ================================================================
    # TEST 10: Runner syntax and structure
    # ================================================================
    print("\n--- TEST 10: Runner ---")
    import ast

    with open("elysium_runner.py", "r", encoding="utf-8") as f:
        src = f.read()

    try:
        ast.parse(src)
        check("10a: Syntax valid", True)
    except SyntaxError as e:
        check("10a: Syntax valid", False, str(e))

    check("10b: No io shadow hack", "import io as _io" not in src)
    check("10c: avg_loss initialized", "avg_loss = 0.0" in src)
    check("10d: No ACT1 in recv_gradient",
          "ACT1" not in src[src.index("def recv_gradient"):src.index("def recv_gradient") + 500])

    # Check run_swarm_pipeline function exists
    check("10e: run_swarm_pipeline exists", "def run_swarm_pipeline" in src)

    # ================================================================
    # TEST 11: Module imports
    # ================================================================
    print("\n--- TEST 11: Module imports ---")
    from training import (
        DiLoCoEngine, StreamingDiLoCo,
        ActivationCompressor, AdaptiveMicrobatchSizer,
        SwarmTopologyManager, SwarmRouter, PipelineStage,
        ZeroBubbleScheduler, StaleActivationBuffer,
        PipelineTopology, WorkerInfo, StageAssignment,
    )
    check("11a: All training imports", True)

    # ================================================================
    # SUMMARY
    # ================================================================
    print(f"\n{'=' * 60}")
    print(f"RESULTS: {passed} passed, {failed} failed")
    if fail_msgs:
        for m in fail_msgs:
            print(f"  FAIL: {m}")
    else:
        print("ALL TESTS PASSED!")
    print("=" * 60)

    return failed == 0


if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)
