"""
Elysium Fairness & Bias Detection Routes
Bias metrics, SHAP explainability, and auto-generated model cards.
"""

import json
import time
import hashlib
import flask
from flask import jsonify, request


def init_fairness_routes(app, db, log_fn, fairness_engine=None):
    """Register fairness & bias detection routes."""

    def _resolve_user():
        api_key = request.headers.get('X-API-Key') or request.headers.get(
            'Authorization', '').replace('Bearer ', '')
        if api_key and api_key.startswith('elk_'):
            key_hash = hashlib.sha256(api_key.encode()).hexdigest()
            key_data = db.get_api_key_by_hash(key_hash)
            if key_data:
                wallet_id = key_data.get('wallet_id')
                if wallet_id:
                    user = db.get_user_by_wallet(wallet_id) if hasattr(db, 'get_user_by_wallet') else None
                    if user:
                        return user
                    email = key_data.get('user_email')
                    if email:
                        return db.get_user_by_email(email)
        if 'user_id' in flask.session:
            return db.get_user_by_email(flask.session['user_id'])
        return None

    # ── List reports ──
    @app.route('/api/client/fairness')
    def api_list_fairness():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        model_id = request.args.get('model_id', type=int)
        reports = db.get_fairness_reports(user['wallet_id'], model_id=model_id)
        result = []
        for r in reports:
            result.append({
                'id': r['id'],
                'model_id': r['model_id'],
                'report_data': json.loads(r.get('report_data') or '{}'),
                'feature_importance': json.loads(r.get('feature_importance') or '{}'),
                'created_at': r.get('created_at'),
            })
        return jsonify(result)

    # ── Get single report ──
    @app.route('/api/client/fairness/<int:report_id>')
    def api_get_fairness(report_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        r = db.get_fairness_report(report_id, user['wallet_id'])
        if not r:
            return jsonify({'error': 'Not found'}), 404
        return jsonify({
            'id': r['id'],
            'model_id': r['model_id'],
            'report_data': json.loads(r.get('report_data') or '{}'),
            'feature_importance': json.loads(r.get('feature_importance') or '{}'),
            'created_at': r.get('created_at'),
        })

    # ── Create report (or run full evaluation) ──
    @app.route('/api/client/fairness', methods=['POST'])
    def api_create_fairness():
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.get_json(force=True)
        model_id = data.get('model_id')
        if not model_id:
            return jsonify({'error': 'model_id required'}), 400

        # If evaluation data is provided and engine is available, run full evaluation
        if fairness_engine and data.get('predictions') and data.get('labels') and data.get('protected_attribute'):
            try:
                report_id = fairness_engine.evaluate(
                    model_id=model_id,
                    wallet_id=user['wallet_id'],
                    predictions=data['predictions'],
                    labels=data['labels'],
                    protected_attribute=data['protected_attribute'],
                    feature_names=data.get('feature_names'),
                    feature_values=data.get('feature_values'),
                )
                log_fn(f"[FAIRNESS] Full evaluation completed for model {model_id}")
                return jsonify({'id': report_id, 'success': True}), 201
            except Exception as e:
                log_fn(f"[FAIRNESS] Evaluation failed: {e}")
                return jsonify({'error': f'Evaluation failed: {str(e)}'}), 500

        # Fallback: store provided report data directly
        report_id = db.create_fairness_report(
            model_id=model_id,
            wallet_id=user['wallet_id'],
            report_data=json.dumps(data.get('report_data', {
                'demographic_parity': None,
                'equalized_odds': None,
                'disparate_impact': None,
                'statistical_parity_difference': None,
                'equal_opportunity_difference': None,
                'overall_accuracy': None,
                'group_accuracies': {},
            })),
            feature_importance=json.dumps(data.get('feature_importance', {})),
        )
        if not report_id:
            return jsonify({'error': 'Failed'}), 500
        return jsonify({'id': report_id, 'success': True}), 201

    # ── Generate model card ──
    @app.route('/api/client/fairness/<int:report_id>/model-card')
    def api_fairness_model_card(report_id):
        user = _resolve_user()
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        r = db.get_fairness_report(report_id, user['wallet_id'])
        if not r:
            return jsonify({'error': 'Not found'}), 404

        # Use FairnessEngine for comprehensive model card if available
        if fairness_engine:
            try:
                card = fairness_engine.generate_model_card(r['model_id'], user['wallet_id'])
                return jsonify(card)
            except Exception:
                pass

        # Fallback: build card manually
        report_data = json.loads(r.get('report_data') or '{}')
        feature_imp = json.loads(r.get('feature_importance') or '{}')
        model = None
        if hasattr(db, 'get_registry_model'):
            model = db.get_registry_model(r['model_id'], user['wallet_id'])
        model_name = model['name'] if model else f"Model #{r['model_id']}"
        model_desc = model.get('description', '') if model else ''
        card = {
            'model_name': model_name,
            'model_description': model_desc,
            'intended_use': 'General-purpose fine-tuned model for inference tasks.',
            'training_data': 'User-provided dataset.',
            'evaluation_metrics': report_data,
            'feature_importance': feature_imp,
            'ethical_considerations': _generate_ethical_notes(report_data),
            'limitations': 'Model performance may vary on out-of-distribution data.',
            'generated_at': time.time(),
        }
        return jsonify(card)


def _generate_ethical_notes(report_data):
    """Auto-generate ethical notes based on bias metrics."""
    notes = []
    dp = report_data.get('demographic_parity')
    if dp is not None:
        if abs(dp) > 0.1:
            notes.append(f'Demographic parity difference of {dp:.3f} indicates potential bias across groups.')
        else:
            notes.append('Demographic parity is within acceptable bounds.')
    di = report_data.get('disparate_impact')
    if di is not None:
        if di < 0.8 or di > 1.25:
            notes.append(f'Disparate impact ratio of {di:.3f} suggests disparate treatment of protected groups.')
        else:
            notes.append('Disparate impact ratio is within the 4/5ths rule range.')
    if not notes:
        notes.append('No bias metrics computed yet. Run a fairness evaluation to generate ethical considerations.')
    return notes
