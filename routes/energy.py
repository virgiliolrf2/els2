"""
Energy API Routes — Network energy statistics and worker profiles.
"""

import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("routes.energy")

energy_bp = Blueprint('energy', __name__)


def init_energy_routes(energy_scheduler, auth_middleware=None):
    """Initialize energy routes with scheduler instance."""

    def _optional_auth(f):
        if auth_middleware:
            return auth_middleware(f)
        return f

    @energy_bp.route('/api/energy/map', methods=['GET'])
    @_optional_auth
    def energy_map():
        """Get global energy cost map."""
        stats = energy_scheduler.get_network_energy_stats()
        return jsonify(stats)

    @energy_bp.route('/api/energy/stats', methods=['GET'])
    @_optional_auth
    def energy_stats():
        """Get energy statistics summary."""
        stats = energy_scheduler.get_network_energy_stats()
        return jsonify(stats)

    @energy_bp.route('/api/energy/estimate', methods=['POST'])
    @_optional_auth
    def estimate_energy_cost():
        """Estimate energy cost for a training job."""
        data = request.get_json(silent=True) or {}
        gpu_hours = data.get('gpu_hours', 1.0)
        preference = data.get('energy_preference', 'balanced')

        estimate = energy_scheduler.estimate_job_cost(
            gpu_hours=gpu_hours,
            energy_preference=preference,
        )
        return jsonify(estimate)

    @energy_bp.route('/api/energy/worker/<worker_id>/profile', methods=['POST'])
    def update_worker_profile(worker_id):
        """Worker reports its energy profile."""
        data = request.get_json(silent=True) or {}
        data['worker_id'] = worker_id
        energy_scheduler.update_profile(worker_id, data)
        return jsonify({'status': 'updated'})

    @energy_bp.route('/api/energy/rankings', methods=['GET'])
    @_optional_auth
    def worker_rankings():
        """Get workers ranked by energy cost."""
        prefer_green = request.args.get('green', 'false').lower() == 'true'
        workers = list(energy_scheduler.worker_profiles.keys())
        ranked = energy_scheduler.rank_workers_by_cost(workers, prefer_green)
        return jsonify({
            'rankings': [
                {'worker_id': wid, 'effective_cost_gpu_hr': round(cost, 4)}
                for wid, cost in ranked[:50]
            ]
        })

    return energy_bp
