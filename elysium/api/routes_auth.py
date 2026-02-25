"""
Elysium Auth API Routes

Handles authentication endpoints:
- mTLS node registration (challenge/response)
- Worker token management
"""

import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger(__name__)

auth_bp = Blueprint('auth_api', __name__, url_prefix='/api/node')


@auth_bp.route('/register/challenge', methods=['POST'])
def api_node_register_challenge():
    """Step 1: Node sends public key, gets a challenge."""
    try:
        from elysium_mtls import MasterCertificateAuthority
    except ImportError:
        return jsonify({"error": "mTLS not enabled"}), 503

    data = request.json or {}
    node_public_key_hex = data.get('public_key')
    if not node_public_key_hex:
        return jsonify({"error": "public_key required"}), 400

    try:
        node_public_key = bytes.fromhex(node_public_key_hex)
    except ValueError:
        return jsonify({"error": "Invalid public key format"}), 400

    # Get master CA from app config
    from flask import current_app
    services = current_app.config.get('SERVICES', {})
    master_ca = services.get('master_ca')
    if not master_ca:
        return jsonify({"error": "mTLS CA not initialized"}), 503

    challenge = master_ca.create_challenge(node_public_key)
    return jsonify({
        "challenge_id": challenge.challenge_id,
        "challenge": challenge.challenge_bytes.hex(),
        "ca_public_key": master_ca.get_public_key().hex()
    })


@auth_bp.route('/register/certificate', methods=['POST'])
def api_node_register_certificate():
    """Step 2: Node sends signed challenge, gets certificate."""
    try:
        from elysium_mtls import MasterCertificateAuthority
    except ImportError:
        return jsonify({"error": "mTLS not enabled"}), 503

    data = request.json or {}
    challenge_id = data.get('challenge_id')
    signature_hex = data.get('signature')

    if not challenge_id or not signature_hex:
        return jsonify({"error": "challenge_id and signature required"}), 400

    try:
        signature = bytes.fromhex(signature_hex)
    except ValueError:
        return jsonify({"error": "Invalid signature format"}), 400

    from flask import current_app
    services = current_app.config.get('SERVICES', {})
    master_ca = services.get('master_ca')
    if not master_ca:
        return jsonify({"error": "mTLS CA not initialized"}), 503

    cert = master_ca.verify_challenge_response(challenge_id, signature)
    if not cert:
        return jsonify({"error": "Challenge verification failed"}), 401

    return jsonify({
        "certificate": cert.to_bytes().hex(),
        "node_id": cert.node_id,
        "expires_at": cert.expires_at
    })
