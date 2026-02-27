"""
Knowledge Bank API Routes

Endpoints for skill vector search, contribution, and marketplace.
"""

import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("routes.knowledge")

knowledge_bp = Blueprint('knowledge', __name__)


def init_knowledge_routes(knowledge_bank, auth_middleware=None):
    """Initialize routes with knowledge bank instance."""

    def _optional_auth(f):
        """Apply auth middleware if available."""
        if auth_middleware:
            return auth_middleware(f)
        return f

    @knowledge_bp.route('/api/knowledge/search', methods=['POST'])
    @_optional_auth
    def search_skills():
        """Search for relevant skill vectors."""
        data = request.get_json(silent=True) or {}
        query_tags = data.get('tags', [])
        base_model = data.get('base_model')
        top_k = data.get('top_k', 5)
        min_quality = data.get('min_quality', 0.0)

        results = knowledge_bank.find_relevant_skills(
            query_tags=query_tags,
            base_model=base_model,
            top_k=top_k,
            min_quality=min_quality,
        )

        return jsonify({
            'results': [
                {
                    'vector_id': sv.vector_id,
                    'source_model': sv.source_model,
                    'domain_tags': sv.domain_tags,
                    'quality_score': sv.quality_score,
                    'usage_count': sv.usage_count,
                    'description': sv.description,
                    'similarity_score': round(score, 4),
                }
                for sv, score in results
            ],
            'total': len(results),
        })

    @knowledge_bp.route('/api/knowledge/vectors', methods=['GET'])
    @_optional_auth
    def list_vectors():
        """List available skill vectors."""
        base_model = request.args.get('base_model')
        domain = request.args.get('domain')
        limit = int(request.args.get('limit', 50))

        vectors = knowledge_bank.list_vectors(
            base_model=base_model,
            domain=domain,
            limit=limit,
        )

        return jsonify({
            'vectors': [
                {
                    'vector_id': sv.vector_id,
                    'source_job_id': sv.source_job_id,
                    'source_model': sv.source_model,
                    'domain_tags': sv.domain_tags,
                    'quality_score': sv.quality_score,
                    'usage_count': sv.usage_count,
                    'owner_wallet_id': sv.owner_wallet_id,
                    'description': sv.description,
                    'is_public': sv.is_public,
                }
                for sv in vectors
            ],
            'total': len(vectors),
        })

    @knowledge_bp.route('/api/knowledge/vectors/<vector_id>', methods=['GET'])
    @_optional_auth
    def get_vector(vector_id):
        """Get details of a specific skill vector."""
        sv = knowledge_bank.get_vector(vector_id)
        if not sv:
            return jsonify({'error': 'Skill vector not found'}), 404

        return jsonify({
            'vector_id': sv.vector_id,
            'source_job_id': sv.source_job_id,
            'source_model': sv.source_model,
            'domain_tags': sv.domain_tags,
            'quality_score': sv.quality_score,
            'usage_count': sv.usage_count,
            'owner_wallet_id': sv.owner_wallet_id,
            'description': sv.description,
            'metadata': sv.metadata,
            'created_at': sv.created_at,
            'is_public': sv.is_public,
        })

    @knowledge_bp.route('/api/knowledge/contribute', methods=['POST'])
    @_optional_auth
    def contribute_skill():
        """Worker contributes a skill vector after training."""
        data = request.get_json(silent=True) or {}

        required = ['job_id', 'source_model', 'domain_tags']
        for field in required:
            if field not in data:
                return jsonify({'error': f'Missing required field: {field}'}), 400

        return jsonify({
            'status': 'accepted',
            'message': 'Skill vector contribution queued for processing',
            'job_id': data['job_id'],
        })

    @knowledge_bp.route('/api/knowledge/stats', methods=['GET'])
    @_optional_auth
    def knowledge_stats():
        """Get Knowledge Bank statistics."""
        stats = knowledge_bank.get_stats()
        return jsonify(stats)

    @knowledge_bp.route('/api/knowledge/marketplace', methods=['GET'])
    @_optional_auth
    def skill_marketplace():
        """Browse the skill vector marketplace."""
        domain = request.args.get('domain')
        sort_by = request.args.get('sort', 'quality')
        limit = int(request.args.get('limit', 20))

        vectors = knowledge_bank.list_vectors(domain=domain, limit=limit)

        if sort_by == 'usage':
            vectors.sort(key=lambda sv: sv.usage_count, reverse=True)
        elif sort_by == 'recent':
            vectors.sort(key=lambda sv: sv.created_at, reverse=True)

        return jsonify({
            'marketplace': [
                {
                    'vector_id': sv.vector_id,
                    'source_model': sv.source_model,
                    'domain_tags': sv.domain_tags,
                    'quality_score': sv.quality_score,
                    'usage_count': sv.usage_count,
                    'description': sv.description,
                }
                for sv in vectors
            ],
            'total': len(vectors),
        })

    return knowledge_bp
