"""
Elysium Fairness & Bias Detection Engine
Computes bias metrics, feature importance, and generates model cards.
"""

import json
import math
import time
import logging
from typing import Dict, Any, Optional, List, Tuple

logger = logging.getLogger('elysium.fairness_engine')


class FairnessEngine:
    """
    Computes fairness metrics for trained models.
    Supports demographic parity, equalized odds, disparate impact, and more.
    """

    def __init__(self, db):
        self.db = db

    @staticmethod
    def _safe_float(value: float) -> float:
        """Replace NaN/inf with 0.0 for safe serialization."""
        if math.isnan(value) or math.isinf(value):
            return 0.0
        return value

    def evaluate(self, model_id: int, wallet_id: str,
                 predictions: List[int], labels: List[int],
                 protected_attribute: List[int],
                 feature_names: List[str] = None,
                 feature_values: List[List[float]] = None) -> int:
        """
        Run a full fairness evaluation.

        Args:
            model_id: ID in model_registry
            wallet_id: Owner's wallet
            predictions: Model predictions (0/1 for binary classification)
            labels: Ground truth labels (0/1)
            protected_attribute: Binary protected group membership (0=unprotected, 1=protected)
            feature_names: Names of input features
            feature_values: List of feature vectors for importance computation

        Returns:
            report_id: ID of the created fairness report
        """
        # Validate binary inputs
        for val in predictions:
            if val not in (0, 1):
                logger.warning("Non-binary prediction value detected: %s", val)
                break
        for val in labels:
            if val not in (0, 1):
                logger.warning("Non-binary label value detected: %s", val)
                break

        # Compute all bias metrics
        report = self._compute_bias_metrics(predictions, labels, protected_attribute)

        # Compute feature importance if data provided
        importance = {}
        if feature_names and feature_values:
            importance = self._compute_feature_importance(
                predictions, labels, feature_names, feature_values
            )

        # Save report
        report_id = self.db.create_fairness_report(
            model_id=model_id,
            wallet_id=wallet_id,
            report_data=json.dumps(report),
            feature_importance=json.dumps(importance),
        )
        return report_id

    def _compute_bias_metrics(self, predictions: List[int], labels: List[int],
                               protected: List[int]) -> Dict[str, Any]:
        """Compute comprehensive bias metrics."""
        n = len(predictions)
        if n == 0 or n != len(labels) or n != len(protected):
            return {'error': 'Invalid input data'}

        # Split by protected attribute
        group_0 = [(p, l) for p, l, g in zip(predictions, labels, protected) if g == 0]
        group_1 = [(p, l) for p, l, g in zip(predictions, labels, protected) if g == 1]

        if not group_0 or not group_1:
            return {'error': 'Need both protected and unprotected groups'}

        # Positive rates
        pr_0 = sum(1 for p, _ in group_0 if p == 1) / len(group_0)
        pr_1 = sum(1 for p, _ in group_1 if p == 1) / len(group_1)

        # True positive rates (recall)
        tp_0 = self._true_positive_rate(group_0)
        tp_1 = self._true_positive_rate(group_1)

        # False positive rates
        fp_0 = self._false_positive_rate(group_0)
        fp_1 = self._false_positive_rate(group_1)

        # Accuracy per group
        acc_0 = sum(1 for p, l in group_0 if p == l) / len(group_0)
        acc_1 = sum(1 for p, l in group_1 if p == l) / len(group_1)
        overall_acc = sum(1 for p, l in zip(predictions, labels) if p == l) / n

        # Metrics
        demographic_parity = pr_1 - pr_0
        disparate_impact = pr_1 / max(pr_0, 1e-10)
        equal_opportunity_diff = tp_1 - tp_0
        equalized_odds = max(abs(tp_1 - tp_0), abs(fp_1 - fp_0))
        statistical_parity_diff = abs(pr_1 - pr_0)

        # Theil index (inequality measure)
        theil = self._theil_index([acc_0, acc_1])

        sf = self._safe_float
        return {
            'demographic_parity': round(sf(demographic_parity), 6),
            'disparate_impact': round(sf(disparate_impact), 6),
            'equal_opportunity_difference': round(sf(equal_opportunity_diff), 6),
            'equalized_odds': round(sf(equalized_odds), 6),
            'statistical_parity_difference': round(sf(statistical_parity_diff), 6),
            'theil_index': round(sf(theil), 6),
            'overall_accuracy': round(sf(overall_acc), 6),
            'group_accuracies': {
                'unprotected': round(sf(acc_0), 6),
                'protected': round(sf(acc_1), 6),
            },
            'group_positive_rates': {
                'unprotected': round(sf(pr_0), 6),
                'protected': round(sf(pr_1), 6),
            },
            'group_true_positive_rates': {
                'unprotected': round(sf(tp_0), 6),
                'protected': round(sf(tp_1), 6),
            },
            'group_false_positive_rates': {
                'unprotected': round(sf(fp_0), 6),
                'protected': round(sf(fp_1), 6),
            },
            'group_sizes': {
                'unprotected': len(group_0),
                'protected': len(group_1),
            },
            'total_samples': n,
            'computed_at': time.time(),
            # Pass/fail assessment (4/5ths rule)
            'passes_four_fifths_rule': 0.8 <= sf(disparate_impact) <= 1.25,
            'passes_demographic_parity': abs(sf(demographic_parity)) <= 0.1,
            'passes_equalized_odds': sf(equalized_odds) <= 0.1,
        }

    def _true_positive_rate(self, group: List[Tuple[int, int]]) -> float:
        """TPR = TP / (TP + FN) for a group."""
        positives = [(p, l) for p, l in group if l == 1]
        if not positives:
            return 0.0
        return sum(1 for p, l in positives if p == 1) / len(positives)

    def _false_positive_rate(self, group: List[Tuple[int, int]]) -> float:
        """FPR = FP / (FP + TN) for a group."""
        negatives = [(p, l) for p, l in group if l == 0]
        if not negatives:
            return 0.0
        return sum(1 for p, l in negatives if p == 1) / len(negatives)

    def _theil_index(self, values: List[float]) -> float:
        """Compute Theil T index (generalized entropy)."""
        if not values or all(v == 0 for v in values):
            return 0.0
        mean = sum(values) / len(values)
        if mean == 0:
            return 0.0
        return sum((v / mean) * math.log(max(v / mean, 1e-10)) for v in values) / len(values)

    def _compute_feature_importance(self, predictions: List[int], labels: List[int],
                                     feature_names: List[str],
                                     feature_values: List[List[float]]) -> Dict[str, float]:
        """
        Compute feature importance using permutation importance.
        Simplified version: measures correlation between each feature and the prediction.
        """
        if not feature_values or not feature_names:
            return {}

        n = len(predictions)
        n_features = len(feature_names)
        importance = {}

        # Baseline accuracy
        baseline_acc = sum(1 for p, l in zip(predictions, labels) if p == l) / max(n, 1)

        for f_idx in range(min(n_features, len(feature_values[0]) if feature_values else 0)):
            # Compute correlation between feature and prediction
            feat_vals = [fv[f_idx] if f_idx < len(fv) else 0 for fv in feature_values]

            # Point-biserial correlation approximation
            pred_1_vals = [feat_vals[i] for i in range(n) if predictions[i] == 1]
            pred_0_vals = [feat_vals[i] for i in range(n) if predictions[i] == 0]

            if pred_1_vals and pred_0_vals:
                mean_1 = sum(pred_1_vals) / len(pred_1_vals)
                mean_0 = sum(pred_0_vals) / len(pred_0_vals)
                all_std = self._std(feat_vals)
                if all_std > 0:
                    r = abs(mean_1 - mean_0) / all_std
                    importance[feature_names[f_idx]] = round(self._safe_float(r), 6)
                else:
                    importance[feature_names[f_idx]] = 0.0
            else:
                importance[feature_names[f_idx]] = 0.0

        # Normalize to sum to 1
        total = sum(importance.values())
        if total > 0:
            importance = {k: round(v / total, 6) for k, v in importance.items()}

        return importance

    @staticmethod
    def _std(values: List[float]) -> float:
        if len(values) < 2:
            return 0.0
        mean = sum(values) / len(values)
        return math.sqrt(sum((x - mean) ** 2 for x in values) / (len(values) - 1))

    def generate_model_card(self, model_id: int, wallet_id: str) -> Dict[str, Any]:
        """Generate a comprehensive model card from registry + fairness data."""
        model = self.db.get_registry_model(model_id, wallet_id)
        reports = self.db.get_fairness_reports(wallet_id, model_id=model_id)

        card = {
            'model_name': model['name'] if model else f'Model #{model_id}',
            'version': model.get('version', 1) if model else 1,
            'description': model.get('description', '') if model else '',
            'stage': model.get('stage', 'draft') if model else 'unknown',
            'training_config': json.loads(model.get('config') or '{}') if model else {},
            'performance_metrics': json.loads(model.get('metrics') or '{}') if model else {},
            'tags': json.loads(model.get('tags') or '[]') if model else [],
            'created_at': model.get('created_at') if model else None,
        }

        # Add fairness data if available
        if reports:
            latest = reports[0]
            report_data = json.loads(latest.get('report_data') or '{}')
            feature_imp = json.loads(latest.get('feature_importance') or '{}')
            card['fairness_evaluation'] = report_data
            card['feature_importance'] = feature_imp
            card['ethical_considerations'] = self._generate_ethical_notes(report_data)
        else:
            card['fairness_evaluation'] = None
            card['feature_importance'] = {}
            card['ethical_considerations'] = ['No fairness evaluation has been performed yet.']

        card['limitations'] = [
            'Model performance may degrade on out-of-distribution inputs.',
            'Fairness metrics are computed on available evaluation data and may not cover all subgroups.',
        ]
        card['generated_at'] = time.time()
        return card

    @staticmethod
    def _generate_ethical_notes(report: Dict) -> List[str]:
        notes = []
        dp = report.get('demographic_parity')
        di = report.get('disparate_impact')
        eo = report.get('equalized_odds')

        if dp is not None:
            if abs(dp) > 0.1:
                notes.append(
                    f'Demographic parity difference of {dp:.4f} indicates potential '
                    f'bias in positive prediction rates across groups.'
                )
            else:
                notes.append('Demographic parity is within acceptable bounds (|diff| <= 0.1).')

        if di is not None:
            if not (0.8 <= di <= 1.25):
                notes.append(
                    f'Disparate impact ratio of {di:.4f} violates the 4/5ths rule '
                    f'(expected between 0.8 and 1.25).'
                )
            else:
                notes.append('Disparate impact ratio satisfies the 4/5ths rule.')

        if eo is not None:
            if eo > 0.1:
                notes.append(
                    f'Equalized odds gap of {eo:.4f} suggests unequal error rates across groups.'
                )

        if report.get('passes_four_fifths_rule') and report.get('passes_demographic_parity') and report.get('passes_equalized_odds'):
            notes.append('Model passes all standard fairness checks.')

        if not notes:
            notes.append('Run a fairness evaluation to generate ethical considerations.')

        return notes
