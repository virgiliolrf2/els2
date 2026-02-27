"""
Swarm AGI API Routes — Expert management, routing, and stats.
"""

import time
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("routes.swarm")

swarm_bp = Blueprint('swarm', __name__)


def init_swarm_routes(swarm_orchestrator, expert_router, continuous_learning=None, auth_middleware=None):
    """Initialize swarm routes with service instances."""

    def _optional_auth(f):
        if auth_middleware:
            return auth_middleware(f)
        return f

    @swarm_bp.route('/api/swarm/experts', methods=['GET'])
    @_optional_auth
    def list_experts():
        """List all experts in the swarm."""
        domain = request.args.get('domain')
        status = request.args.get('status')

        experts = swarm_orchestrator.registry.get_all()

        if domain:
            experts = [e for e in experts if e.domain == domain]
        if status:
            experts = [e for e in experts if e.status.value == status]

        return jsonify({
            'experts': [e.to_dict() for e in experts],
            'total': len(experts),
        })

    @swarm_bp.route('/api/swarm/experts/<expert_id>', methods=['GET'])
    @_optional_auth
    def get_expert(expert_id):
        """Get details of a specific expert."""
        expert = swarm_orchestrator.registry.get(expert_id)
        if not expert:
            return jsonify({'error': 'Expert not found'}), 404
        return jsonify(expert.to_dict())

    @swarm_bp.route('/api/swarm/experts', methods=['POST'])
    @_optional_auth
    def create_expert():
        """Manually create a new expert."""
        data = request.get_json(silent=True) or {}
        domain = data.get('domain')
        base_model = data.get('base_model', 'meta-llama/Llama-3-8B')

        if not domain:
            return jsonify({'error': 'domain is required'}), 400

        expert = swarm_orchestrator.auto_spawn_expert(domain, base_model)
        return jsonify(expert.to_dict()), 201

    @swarm_bp.route('/api/swarm/query', methods=['POST'])
    @_optional_auth
    def query_swarm():
        """Send a query to the swarm, routed to the best expert."""
        data = request.get_json(silent=True) or {}
        query = data.get('prompt', data.get('query', ''))
        domain_hint = data.get('domain')
        cascade = data.get('cascade', False)

        if not query:
            return jsonify({'error': 'prompt or query is required'}), 400

        # Record demand
        if domain_hint:
            swarm_orchestrator.record_demand(domain_hint)

        # Route
        if cascade:
            result = expert_router.route_with_cascade(query, domain_hint)
        else:
            routing = expert_router.route(query, domain_hint)
            result = {
                'experts': [routing.primary_expert_id],
                'confidences': [routing.primary_confidence],
                'strategy': routing.strategy_used,
                'routing_time_ms': routing.routing_time_ms,
            }

        return jsonify(result)

    @swarm_bp.route('/api/swarm/feedback', methods=['POST'])
    @_optional_auth
    def submit_feedback():
        """Submit feedback on expert routing quality."""
        data = request.get_json(silent=True) or {}
        expert_id = data.get('expert_id')
        domain = data.get('domain')
        score = data.get('score', 0.5)

        if expert_id and domain:
            expert_router.learn_from_feedback(expert_id, domain, score)
            return jsonify({'status': 'recorded'})

        return jsonify({'error': 'expert_id and domain required'}), 400

    @swarm_bp.route('/api/swarm/stats', methods=['GET'])
    @_optional_auth
    def swarm_stats():
        """Get comprehensive swarm statistics."""
        stats = swarm_orchestrator.get_stats()
        stats['router'] = expert_router.get_stats()
        if continuous_learning:
            stats['continuous_learning'] = continuous_learning.get_pipeline_stats()
        return jsonify(stats)

    @swarm_bp.route('/api/swarm/demand', methods=['GET'])
    @_optional_auth
    def demand_analysis():
        """Get demand analysis for the swarm."""
        analysis = swarm_orchestrator.analyze_demand()
        return jsonify(analysis)

    @swarm_bp.route('/api/swarm/routing-log', methods=['GET'])
    @_optional_auth
    def routing_log():
        """Get recent routing decisions."""
        limit = int(request.args.get('limit', 50))
        log = expert_router._routing_log[-limit:]
        return jsonify({'log': log, 'total': len(log)})

    return swarm_bp
