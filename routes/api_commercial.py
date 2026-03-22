"""
Commercial API Routes — Pricing, model catalog, usage analytics.

Provides:
  GET  /api/inference/pricing         — Public pricing tiers & volume discounts
  GET  /api/inference/models/catalog  — Models with pricing metadata
  GET  /api/inference/usage/daily     — Daily-aggregated usage for charts
  GET  /api/inference/usage/analytics — Aggregated stats + per-model breakdown
  GET  /api/inference/api-overview    — Combined dashboard stats
"""

import time
import hashlib
from flask import request, jsonify

from routes.inference_mesh import PRICING_TIERS, VOLUME_DISCOUNTS, WORKER_SHARE, _resolve_tier


def init_api_commercial_routes(app, db, mesh, log_fn=None):
    log = log_fn or (lambda msg, **kw: print(f"[API-COMMERCIAL] {msg}", flush=True))

    def _get_wallet_id():
        api_key = request.headers.get("X-API-Key") or request.headers.get("Authorization", "").replace("Bearer ", "")
        if not api_key:
            return None
        try:
            if api_key.startswith("elk_"):
                key_hash = hashlib.sha256(api_key.encode()).hexdigest()
                key_data = db.get_api_key_by_hash(key_hash)
                if key_data:
                    return key_data.get("wallet_id")
        except Exception:
            pass
        return None

    # ── GET /api/inference/pricing — Public ────────────────────────────

    @app.route("/api/inference/pricing", methods=["GET"])
    def api_inference_pricing():
        tiers = []
        for key, t in PRICING_TIERS.items():
            tiers.append({
                "key": key,
                "label": t["label"],
                "max_params_b": t["max_params_b"] if t["max_params_b"] != float("inf") else None,
                "input": t["input"],
                "output": t["output"],
                "cached_input": t["cached_input"],
                "examples": t.get("examples", ""),
            })
        return jsonify({
            "tiers": tiers,
            "volume_discounts": VOLUME_DISCOUNTS,
            "worker_share": WORKER_SHARE,
            "currency": "USD",
            "unit": "per 1M tokens",
        })

    # ── GET /api/inference/models/catalog — Auth required ──────────────

    @app.route("/api/inference/models/catalog", methods=["GET"])
    def api_model_catalog():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        mesh_models = mesh.get_available_models()
        deployments = {d["model_id"]: d for d in (db.get_all_inference_deployments() or [])}

        catalog = []
        for m in mesh_models:
            mid = m.get("id", "")
            dep = deployments.get(mid, {})
            tier_key = _resolve_tier(mid, db)
            tier = PRICING_TIERS[tier_key]
            catalog.append({
                "id": mid,
                "tier": tier_key,
                "tier_label": tier["label"],
                "input_price": tier["input"],
                "output_price": tier["output"],
                "cached_price": tier["cached_input"],
                "workers": m.get("workers", 0),
                "status": dep.get("status", "ready"),
                "model_size_params": dep.get("model_size_params", 0),
                "quantization": dep.get("quantization", "none"),
                "created_at": dep.get("created_at", 0),
                "owned_by": m.get("owned_by", "elysium-mesh"),
            })
        return jsonify({"models": catalog})

    # ── GET /api/inference/usage/daily — Auth required ─────────────────

    @app.route("/api/inference/usage/daily", methods=["GET"])
    def api_usage_daily():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        days = request.args.get("days", 30, type=int)
        days = min(max(days, 1), 365)
        data = db.get_inference_usage_daily(wallet_id, days)
        return jsonify({"days": days, "data": data})

    # ── GET /api/inference/usage/analytics — Auth required ─────────────

    @app.route("/api/inference/usage/analytics", methods=["GET"])
    def api_usage_analytics():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        period_days = request.args.get("period", 30, type=int)
        since = time.time() - period_days * 86400

        stats = db.get_inference_usage_stats(wallet_id, since) or {}
        by_model = db.get_inference_usage_by_model(wallet_id, since)
        cache_rate = db.get_inference_cache_hit_rate(wallet_id, since)

        # Normalize stats row
        if hasattr(stats, 'keys'):
            s = dict(stats)
        elif isinstance(stats, (list, tuple)):
            s = {"requests": stats[0], "total_tokens": stats[1], "total_cost": stats[2], "avg_latency": stats[3]}
        else:
            s = {"requests": 0, "total_tokens": 0, "total_cost": 0, "avg_latency": 0}

        return jsonify({
            "period_days": period_days,
            "total_requests": s.get("requests", 0),
            "total_tokens": s.get("total_tokens", 0),
            "total_cost": round(s.get("total_cost", 0), 6),
            "avg_latency": round(s.get("avg_latency", 0), 1),
            "cache_hit_rate": round(cache_rate, 4),
            "by_model": by_model,
        })

    # ── GET /api/inference/api-overview — Auth required ─────────────────

    @app.route("/api/inference/api-overview", methods=["GET"])
    def api_overview():
        wallet_id = _get_wallet_id()
        if not wallet_id:
            return jsonify({"error": "Authentication required."}), 401

        since_30d = time.time() - 30 * 86400
        since_today = time.time() - 86400

        stats_30d = db.get_inference_usage_stats(wallet_id, since_30d) or {}
        stats_today = db.get_inference_usage_stats(wallet_id, since_today) or {}
        cache_rate = db.get_inference_cache_hit_rate(wallet_id, since_30d)

        def _val(row, key, idx, default=0):
            if hasattr(row, 'keys'):
                return row.get(key, default)
            if isinstance(row, (list, tuple)) and len(row) > idx:
                return row[idx]
            return default

        mesh_status = mesh.get_mesh_status()
        active_models = len(mesh_status.get("models", []))

        # Rate limit info
        rate_limits = {"free": 10, "pro": 100, "enterprise": 1000}
        user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
        plan = (user.get("plan") if user else None) or "free"

        return jsonify({
            "total_spend_30d": round(_val(stats_30d, "total_cost", 2), 6),
            "total_tokens_30d": _val(stats_30d, "total_tokens", 1),
            "total_requests_30d": _val(stats_30d, "requests", 0),
            "avg_latency": round(_val(stats_30d, "avg_latency", 3), 1),
            "requests_today": _val(stats_today, "requests", 0),
            "active_models": active_models,
            "cache_hit_rate": round(cache_rate, 4),
            "rate_limit": {
                "plan": plan,
                "limit_per_minute": rate_limits.get(plan, 10),
            },
            "mesh_healthy": mesh_status.get("healthy_workers", 0) > 0,
        })

    log("API commercial routes registered")
