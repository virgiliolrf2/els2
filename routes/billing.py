"""
Elysium Billing Routes
Stripe Elements integration — card stored on file, no redirects.
Supports both session-based and API-key-based authentication.
"""

import os
import json
import time
import hashlib
import threading
import flask
import stripe
from flask import jsonify, request, render_template_string


def init_billing_routes(app, db, log_fn, logo_svg, client_jobs_ref):
    """Register billing routes on the Flask app."""

    stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')

    PLAN_CATALOG = {
        'free': {
            'name': 'Starter',
            'amount': 0,
            'gpu_hours_included': 0,
            'price_per_extra_hour': 0.50,
        },
        'pro': {
            'name': 'Pro',
            'amount': 2900,            # $29.00/mo
            'gpu_hours_included': 50,
            'price_per_extra_hour': 0.45,
        },
        'enterprise': {
            'name': 'Enterprise',
            'amount': 19900,           # $199.00/mo
            'gpu_hours_included': 250,
            'price_per_extra_hour': 0.35,
        },
    }

    def log_master(msg, type="INFO"):
        log_fn(msg, type=type)

    from services.auth_helpers import resolve_user

    # ──────────────────── Stripe Customer Helper ────────────────────

    def _get_or_create_stripe_customer(user):
        """Ensure user has a Stripe customer_id. Returns customer_id."""
        wallet_id = user['wallet_id']
        cust_id = db.get_stripe_customer_id(wallet_id)
        if cust_id:
            return cust_id

        customer = stripe.Customer.create(
            email=user.get('email', ''),
            metadata={'wallet_id': wallet_id},
        )
        db.set_stripe_customer_id(wallet_id, customer.id)
        return customer.id

    # ──────────────────── Setup Intent (save card) ────────────────────

    @app.route('/api/client/billing/setup-intent', methods=['POST'])
    def api_setup_intent():
        """Create a Stripe SetupIntent so the frontend can collect card details."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        try:
            customer_id = _get_or_create_stripe_customer(user)
            intent = stripe.SetupIntent.create(
                customer=customer_id,
                payment_method_types=['card'],
                metadata={'wallet_id': user['wallet_id']},
            )
            return jsonify({
                'client_secret': intent.client_secret,
                'customer_id': customer_id,
            })
        except Exception as e:
            log_master(f"SetupIntent error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/client/billing/save-payment-method', methods=['POST'])
    def api_save_payment_method():
        """After Stripe Elements confirms the SetupIntent, save the payment method."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        data = request.json or {}
        payment_method_id = data.get('payment_method_id')
        if not payment_method_id:
            return jsonify({'error': 'payment_method_id required'}), 400

        try:
            wallet_id = user['wallet_id']
            customer_id = _get_or_create_stripe_customer(user)

            # Attach PM to customer and set as default
            stripe.PaymentMethod.attach(payment_method_id, customer=customer_id)
            stripe.Customer.modify(
                customer_id,
                invoice_settings={'default_payment_method': payment_method_id},
            )

            # Fetch card details to store locally
            pm = stripe.PaymentMethod.retrieve(payment_method_id)
            card = pm.card
            db.save_payment_method(wallet_id, {
                'payment_method_id': payment_method_id,
                'brand': card.brand,
                'last4': card.last4,
                'exp_month': card.exp_month,
                'exp_year': card.exp_year,
            })

            log_master(f"Payment method saved for {wallet_id[:8]} ({card.brand} ****{card.last4})")
            return jsonify({
                'success': True,
                'card': {
                    'brand': card.brand,
                    'last4': card.last4,
                    'exp_month': card.exp_month,
                    'exp_year': card.exp_year,
                },
            })
        except Exception as e:
            log_master(f"Save payment method error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/client/billing/payment-method', methods=['GET', 'DELETE'])
    def api_payment_method():
        """Get or remove the saved payment method."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']

        if request.method == 'DELETE':
            pm = db.get_payment_method(wallet_id)
            if pm and pm.get('payment_method_id'):
                try:
                    stripe.PaymentMethod.detach(pm['payment_method_id'])
                except Exception:
                    pass  # May already be detached
            db.delete_payment_method(wallet_id)
            return jsonify({'success': True})

        pm = db.get_payment_method(wallet_id)
        if pm:
            return jsonify({
                'has_card': True,
                'brand': pm.get('brand', ''),
                'last4': pm.get('last4', ''),
                'exp_month': pm.get('exp_month', 0),
                'exp_year': pm.get('exp_year', 0),
            })
        return jsonify({'has_card': False})

    # ──────────────────── Direct Charge (credits) ────────────────────

    @app.route('/api/client/billing/charge', methods=['POST'])
    def api_charge_credits():
        """Charge the saved card directly for credit purchase."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        data = request.json or {}
        amount = data.get('amount')
        if not amount or float(amount) <= 0:
            return jsonify({'error': 'Invalid amount'}), 400

        amount = float(amount)
        wallet_id = user['wallet_id']

        pm = db.get_payment_method(wallet_id)
        if not pm or not pm.get('payment_method_id'):
            return jsonify({'error': 'No payment method on file. Please add a card first.'}), 400

        try:
            customer_id = _get_or_create_stripe_customer(user)
            intent = stripe.PaymentIntent.create(
                amount=int(amount * 100),  # cents
                currency='usd',
                customer=customer_id,
                payment_method=pm['payment_method_id'],
                off_session=True,
                confirm=True,
                description=f'Elysium Credits — ${amount:.2f}',
                metadata={
                    'wallet_id': wallet_id,
                    'type': 'credits',
                    'amount': str(amount),
                },
            )

            if intent.status == 'succeeded':
                # Add credits to user balance
                db.add_user_balance(wallet_id, amount)
                db.record_transaction(wallet_id, amount,
                                      f'Credit purchase — ${amount:.2f}', 'completed')
                log_master(f"Credit purchase: ${amount:.2f} for {wallet_id[:8]}")
                new_balance = float(user.get('balance', 0) or 0) + amount
                return jsonify({'success': True, 'balance': new_balance})
            elif intent.status == 'requires_action':
                # 3D Secure or additional authentication needed
                return jsonify({
                    'requires_action': True,
                    'payment_intent_client_secret': intent.client_secret,
                }), 402
            else:
                return jsonify({'error': f'Payment status: {intent.status}'}), 400

        except stripe.error.CardError as e:
            err = e.error
            if err.payment_intent:
                # Card was declined — return details for frontend retry
                return jsonify({
                    'error': f'Card declined: {e.user_message}',
                    'decline_code': err.decline_code or 'unknown',
                    'payment_intent_id': err.payment_intent.get('id') if isinstance(err.payment_intent, dict) else str(err.payment_intent),
                    'requires_new_payment_method': err.decline_code in (
                        'insufficient_funds', 'lost_card', 'stolen_card',
                        'expired_card', 'card_not_supported',
                    ),
                }), 400
            return jsonify({'error': f'Card declined: {e.user_message}'}), 400
        except Exception as e:
            log_master(f"Charge error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    # ──────────────────── Subscribe (direct, no redirect) ────────────────────

    @app.route('/api/client/billing/subscribe', methods=['POST'])
    def api_subscribe():
        """Create a Stripe Subscription using saved payment method."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        data = request.json or {}
        plan_id = data.get('plan_id')

        if plan_id not in PLAN_CATALOG:
            return jsonify({'error': 'Invalid plan'}), 400

        wallet_id = user['wallet_id']
        plan = PLAN_CATALOG[plan_id]

        pm = db.get_payment_method(wallet_id)
        if not pm or not pm.get('payment_method_id'):
            return jsonify({'error': 'No payment method on file. Please add a card first.'}), 400

        try:
            customer_id = _get_or_create_stripe_customer(user)

            # Cancel existing subscription if any
            existing_sub = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
            if existing_sub and existing_sub.get('stripe_subscription_id'):
                try:
                    stripe.Subscription.delete(existing_sub['stripe_subscription_id'])
                except Exception:
                    pass

            # Create Stripe price + subscription
            subscription = stripe.Subscription.create(
                customer=customer_id,
                items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {'name': plan['name']},
                        'unit_amount': plan['amount'],
                        'recurring': {'interval': 'month'},
                    },
                }],
                default_payment_method=pm['payment_method_id'],
                metadata={'wallet_id': wallet_id, 'plan_id': plan_id},
            )

            # Update DB
            db.update_user_plan(wallet_id, plan_id)
            db_plan = db.get_plan_by_name(plan_id)
            plan_db_id = db_plan['id'] if db_plan else 1
            db.create_subscription(
                wallet_id=wallet_id,
                plan_id=plan_db_id,
                stripe_customer_id=customer_id,
                stripe_subscription_id=subscription.id,
            )
            db.record_transaction(wallet_id, -plan['amount'] / 100,
                                  f'Subscription: {plan["name"]}', 'completed')

            log_master(f"Subscription created: {plan_id} for {wallet_id[:8]}")
            return jsonify({
                'success': True,
                'plan': plan_id,
                'subscription_id': subscription.id,
            })

        except stripe.error.CardError as e:
            return jsonify({'error': f'Card declined: {e.user_message}'}), 400
        except Exception as e:
            log_master(f"Subscribe error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    # ──────────────────── Cancel Subscription ────────────────────

    @app.route('/api/client/billing/cancel', methods=['POST'])
    def api_cancel_subscription():
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']
        sub = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
        if sub and sub.get('stripe_subscription_id'):
            try:
                stripe.Subscription.delete(sub['stripe_subscription_id'])
                db.cancel_subscription(wallet_id)
                db.update_user_plan(wallet_id, 'free')
                log_master(f"Subscription cancelled for {wallet_id[:8]}")
                return jsonify({'success': True})
            except Exception as e:
                return jsonify({'error': str(e)}), 500
        return jsonify({'error': 'No active subscription'}), 400

    # ──────────────────── Billing Overview ────────────────────

    @app.route('/api/client/billing/overview')
    def api_billing_overview_full():
        """Complete billing overview for the dashboard."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']
        sub = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
        plan = db.get_user_plan(wallet_id) if hasattr(db, 'get_user_plan') else None
        txs = db.get_user_transactions(wallet_id) if hasattr(db, 'get_user_transactions') else []
        pm = db.get_payment_method(wallet_id)

        current_plan = user.get('plan', 'free')
        catalog_entry = PLAN_CATALOG.get(current_plan, PLAN_CATALOG['free'])
        gpu_hours_used = sub.get('gpu_hours_used', 0) if sub else 0
        gpu_hours_included = plan.get('gpu_hours_included', catalog_entry['gpu_hours_included']) if plan else catalog_entry['gpu_hours_included']

        # Calculate extra-training cost
        extra_hours = max(0, gpu_hours_used - gpu_hours_included) if gpu_hours_included > 0 else 0
        extra_rate = PLAN_CATALOG.get(current_plan, {}).get('price_per_extra_hour', 0.50)
        extra_cost = round(extra_hours * extra_rate, 2)

        if plan:
            plan_details = dict(plan)
            # Ensure price_monthly is always correct from catalog
            if not plan_details.get('price_monthly'):
                plan_details['price_monthly'] = catalog_entry['amount'] / 100
        else:
            plan_details = {
                'name': catalog_entry['name'],
                'gpu_hours_included': catalog_entry['gpu_hours_included'],
                'price_monthly': catalog_entry['amount'] / 100,
            }

        # Worker earnings available for transfer
        worker_earnings = 0.0
        try:
            worker_earnings = float(db.get_worker_balance_sum(wallet_id) or 0)
        except Exception:
            pass

        return jsonify({
            'balance': float(user.get('balance', 0) or 0),
            'plan': current_plan,
            'subscription': dict(sub) if sub else None,
            'plan_details': plan_details,
            'gpu_hours_used': gpu_hours_used,
            'gpu_hours_included': gpu_hours_included,
            'extra_hours': extra_hours,
            'extra_cost': extra_cost,
            'extra_rate': extra_rate,
            'worker_earnings': worker_earnings,
            'transactions': [dict(t) for t in (txs[:20] if txs else [])],
            'spending_limit': user.get('spending_limit'),
            'payment_method': {
                'has_card': True,
                'brand': pm.get('brand', ''),
                'last4': pm.get('last4', ''),
                'exp_month': pm.get('exp_month', 0),
                'exp_year': pm.get('exp_year', 0),
            } if pm else {'has_card': False},
            'stripe_publishable_key': os.environ.get('STRIPE_PUBLISHABLE_KEY', ''),
        })

    @app.route('/api/client/billing/transactions')
    def api_billing_transactions():
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401
        txs = db.get_user_transactions(user['wallet_id']) if hasattr(db, 'get_user_transactions') else []
        return jsonify({'transactions': [dict(t) for t in txs]})

    # ──────────────────── Spending Limit ────────────────────

    @app.route('/api/client/billing/spending-limit', methods=['GET', 'POST'])
    def api_billing_spending_limit():
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        if request.method == 'POST':
            data = request.json or {}
            limit = data.get('limit')
            db.set_spending_limit(user['email'], limit)
            return jsonify({'success': True, 'limit': limit})

        return jsonify({'limit': user.get('spending_limit')})

    # ──────────────────── Payout Address ────────────────────

    @app.route('/api/client/billing/payout-address', methods=['GET', 'POST'])
    def api_billing_payout_address():
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']
        if request.method == 'POST':
            data = request.json or {}
            address = (data.get('address') or '').strip()
            if not address:
                return jsonify({'error': 'Address is required'}), 400
            db.set_payout_address(wallet_id, address)
            return jsonify({'success': True, 'address': address})

        address = db.get_payout_address(wallet_id)
        return jsonify({'address': address})

    # ──────────────────── Auto-billing (end of month) ────────────────────

    @app.route('/api/client/billing/charge-extra', methods=['POST'])
    def api_charge_extra():
        """Charge extra-training usage to the saved card. Called by cron or admin."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']
        sub = db.get_user_subscription(wallet_id) if hasattr(db, 'get_user_subscription') else None
        if not sub:
            return jsonify({'error': 'No active subscription'}), 400

        gpu_hours_used = sub.get('gpu_hours_used', 0)
        gpu_hours_included = sub.get('gpu_hours_included', 0)
        extra_hours = max(0, gpu_hours_used - gpu_hours_included)

        if extra_hours <= 0:
            return jsonify({'extra_hours': 0, 'charge': 0})

        current_plan = user.get('plan', 'free')
        rate = PLAN_CATALOG.get(current_plan, {}).get('price_per_extra_hour', 0.50)
        charge_amount = round(extra_hours * rate, 2)

        # Check spending limit
        spending_limit = user.get('spending_limit')
        if spending_limit and charge_amount > float(spending_limit):
            return jsonify({'error': f'Charge ${charge_amount} exceeds spending limit ${spending_limit}'}), 400

        pm = db.get_payment_method(wallet_id)
        if not pm or not pm.get('payment_method_id'):
            return jsonify({'error': 'No payment method on file'}), 400

        try:
            customer_id = db.get_stripe_customer_id(wallet_id)
            intent = stripe.PaymentIntent.create(
                amount=int(charge_amount * 100),
                currency='usd',
                customer=customer_id,
                payment_method=pm['payment_method_id'],
                off_session=True,
                confirm=True,
                description=f'Elysium Extra Training — {extra_hours:.1f}h @ ${rate}/h',
                metadata={
                    'wallet_id': wallet_id,
                    'type': 'extra_training',
                    'extra_hours': str(extra_hours),
                },
            )

            if intent.status == 'succeeded':
                db.record_transaction(wallet_id, -charge_amount,
                                      f'Extra training: {extra_hours:.1f}h @ ${rate}/h', 'completed')
                db.reset_gpu_hours(wallet_id)
                log_master(f"Extra-training charge: ${charge_amount:.2f} for {wallet_id[:8]} ({extra_hours:.1f}h)")
                return jsonify({
                    'success': True,
                    'extra_hours': extra_hours,
                    'charge': charge_amount,
                })
            elif intent.status == 'requires_action':
                return jsonify({
                    'requires_action': True,
                    'payment_intent_client_secret': intent.client_secret,
                }), 402
            else:
                return jsonify({'error': f'Payment status: {intent.status}'}), 400

        except stripe.error.CardError as e:
            err = e.error
            return jsonify({
                'error': f'Card declined: {e.user_message}',
                'decline_code': getattr(err, 'decline_code', 'unknown'),
                'requires_new_payment_method': getattr(err, 'decline_code', '') in (
                    'insufficient_funds', 'lost_card', 'stolen_card',
                    'expired_card', 'card_not_supported',
                ),
            }), 400
        except Exception as e:
            log_master(f"Extra charge error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    # ──────────────────── Worker Earnings Transfer ────────────────────

    @app.route('/api/client/billing/transfer-earnings', methods=['POST'])
    def api_transfer_worker_earnings():
        """Transfer accumulated worker earnings to user's spendable balance."""
        user = resolve_user(db)
        if not user:
            return jsonify({'error': 'Unauthorized'}), 401

        wallet_id = user['wallet_id']
        worker_balance = float(db.get_worker_balance_sum(wallet_id) or 0)

        if worker_balance <= 0:
            return jsonify({'error': 'No worker earnings to transfer', 'amount': 0}), 400

        try:
            # Atomic: add to user balance, reset worker balances, record transaction
            with db.get_cursor(commit=True) as cur:
                cur.execute(db._fix_query(
                    "UPDATE users SET balance = balance + %s WHERE wallet_id = %s"
                ), (worker_balance, wallet_id))
                cur.execute(db._fix_query(
                    "UPDATE workers SET balance = 0 WHERE owner_wallet_id = %s"
                ), (wallet_id,))
                cur.execute(db._fix_query(
                    "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
                ), (wallet_id, worker_balance, time.time(), f"Worker earnings transfer (${worker_balance:.4f})"))

            new_balance = float(db.get_user_balance(wallet_id) or 0)
            log_master(f"Worker earnings transfer: ${worker_balance:.4f} → {wallet_id[:8]}. New balance: ${new_balance:.2f}")

            return jsonify({
                'success': True,
                'transferred': worker_balance,
                'new_balance': new_balance,
            })
        except Exception as e:
            log_master(f"Worker earnings transfer error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    # ──────────────────── Webhook (Stripe events) ────────────────────

    @app.route('/api/billing/webhook', methods=['POST'])
    def billing_webhook():
        payload = request.get_data(as_text=True)
        sig_header = request.headers.get('Stripe-Signature')
        endpoint_secret = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

        try:
            if endpoint_secret and endpoint_secret != 'whsec_xxx':
                event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
            elif os.environ.get('STRIPE_LIVE_MODE', '').lower() == 'true':
                # In live mode, NEVER accept unverified webhooks
                log_master("STRIPE_WEBHOOK_SECRET not configured in LIVE mode — rejecting webhook", type="ERROR")
                return 'Webhook secret not configured', 500
            else:
                # Test mode: warn but allow unverified (for local development)
                log_master("STRIPE_WEBHOOK_SECRET not set — accepting unverified webhook (TEST mode only)", type="WARN")
                event = json.loads(payload)
        except ValueError:
            return 'Invalid payload', 400
        except stripe.error.SignatureVerificationError as e:
            log_master(f"Stripe webhook signature verification failed: {e}", type="ERROR")
            return 'Invalid signature', 400

        event_type = event.get('type', '')
        obj = event.get('data', {}).get('object', {})

        if event_type == 'invoice.payment_succeeded':
            sub_id = obj.get('subscription')
            if sub_id:
                sub = db.get_subscription_by_stripe_id(sub_id)
                if sub:
                    wallet_id = sub.get('wallet_id')
                    if wallet_id:
                        db.reset_subscription_period(wallet_id)
                        log_master(f"Invoice paid for subscription {sub_id} — billing period reset for {wallet_id}")
                    else:
                        log_master(f"Invoice paid for subscription {sub_id}")

        elif event_type == 'invoice.payment_failed':
            sub_id = obj.get('subscription')
            if sub_id:
                log_master(f"Invoice payment FAILED for {sub_id}", type="ERROR")

        elif event_type == 'customer.subscription.deleted':
            sub_id = obj.get('id')
            sub = db.get_subscription_by_stripe_id(sub_id) if sub_id else None
            if sub:
                db.cancel_subscription(sub['wallet_id'])
                db.update_user_plan(sub['wallet_id'], 'free')
                log_master(f"Subscription {sub_id} deleted (webhook)")

        return 'OK', 200

    # ──────────────────── Plans (public) ────────────────────

    @app.route('/api/billing/plans')
    def api_billing_plans():
        plans = db.get_all_plans() if hasattr(db, 'get_all_plans') else []
        return jsonify({'plans': [dict(p) for p in plans]})

    # ──────────────────── Backward-compat billing routes (v1 parity) ────────────────────

    @app.route('/api/billing/checkout', methods=['POST'])
    def api_billing_checkout():
        """Create Stripe checkout session for subscription (v1-compat)."""
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        try:
            import stripe as _stripe
            if not _stripe.api_key:
                return jsonify({'error': 'Stripe not configured'}), 500
        except ImportError:
            return jsonify({'error': 'Stripe not available'}), 500

        data = request.json or {}
        plan_name = data.get('plan', 'pro')
        stripe_price_ids = {
            'pro': os.environ.get('STRIPE_PRICE_PRO', ''),
            'enterprise': os.environ.get('STRIPE_PRICE_ENTERPRISE', ''),
        }
        if plan_name not in stripe_price_ids or not stripe_price_ids[plan_name]:
            return jsonify({'error': 'Invalid plan'}), 400
        user = db.get_user_by_email(flask.session['user_id'])
        try:
            session = _stripe.checkout.Session.create(
                mode='subscription',
                payment_method_types=['card'],
                line_items=[{'price': stripe_price_ids[plan_name], 'quantity': 1}],
                success_url=request.host_url + 'client/dashboard?payment=success',
                cancel_url=request.host_url + 'client/pricing?payment=canceled',
                client_reference_id=user['wallet_id'],
                metadata={'plan': plan_name},
            )
            return jsonify({'checkout_url': session.url})
        except Exception as e:
            log_master(f"Stripe checkout error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    @app.route('/api/billing/create-checkout-session', methods=['POST'])
    def api_billing_create_checkout_session():
        """Create Stripe checkout session with dynamic pricing (v1-compat)."""
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        data = request.json or {}
        plan_id = data.get('plan_id', 'pro')
        plans = {
            'pro': {'amount': 2900, 'name': 'Pro Plan - 50 GPU Hours @ $0.45/hr'},
            'enterprise': {'amount': 19900, 'name': 'Enterprise Plan - 250 GPU Hours @ $0.35/hr'},
        }
        if plan_id not in plans:
            return jsonify({'error': 'Invalid plan'}), 400
        user = db.get_user_by_email(flask.session['user_id'])
        try:
            import stripe as _stripe
            session = _stripe.checkout.Session.create(
                payment_method_types=['card'],
                line_items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {'name': plans[plan_id]['name']},
                        'unit_amount': plans[plan_id]['amount'],
                        'recurring': {'interval': 'month'},
                    },
                    'quantity': 1,
                }],
                mode='subscription',
                success_url=request.host_url + 'client/dashboard?payment=success',
                cancel_url=request.host_url + 'client/dashboard?payment=cancelled',
                client_reference_id=user['wallet_id'],
                metadata={'plan_id': plan_id, 'user_email': user['email']},
            )
            return jsonify({'id': session.id, 'url': session.url})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @app.route('/api/billing/subscription')
    def api_billing_subscription():
        """Get current user subscription (v1-compat)."""
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = db.get_user_by_email(flask.session['user_id'])
        if not user:
            return jsonify({'error': 'User not found'}), 404
        sub = db.get_user_subscription(user['wallet_id']) if hasattr(db, 'get_user_subscription') else None
        if not sub and hasattr(db, 'get_plan_by_name') and hasattr(db, 'create_subscription'):
            free_plan = db.get_plan_by_name('free')
            if free_plan:
                db.create_subscription(user['wallet_id'], free_plan['id'])
                sub = db.get_user_subscription(user['wallet_id'])
        return jsonify({'subscription': dict(sub) if sub else None})

    @app.route('/api/billing/usage')
    def api_billing_usage():
        """Get GPU usage for current billing period (v1-compat)."""
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Unauthorized'}), 401
        user = db.get_user_by_email(flask.session['user_id'])
        sub = db.get_user_subscription(user['wallet_id']) if hasattr(db, 'get_user_subscription') else None
        if not sub:
            return jsonify({'hours_used': 0, 'hours_included': 0})
        sub = dict(sub) if sub else {}
        return jsonify({
            'hours_used': sub.get('gpu_hours_used', 0),
            'hours_included': sub.get('gpu_hours_included', 0),
            'overage_rate': sub.get('price_per_extra_hour', 0),
            'period_end': sub.get('current_period_end'),
        })

    @app.route('/api/client/billing/contact-sales', methods=['POST'])
    def api_contact_sales():
        """Enterprise sales inquiry (v1-compat)."""
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Not authenticated'}), 401
        data = request.json or {}
        company = data.get('company', '').strip()
        email = data.get('email', '').strip()
        gpu_hours = data.get('gpu_hours', '')
        message = data.get('message', '').strip()
        if not email:
            return jsonify({'error': 'Email is required'}), 400
        user = db.get_user_by_email(flask.session['user_id'])
        wallet_id = user['wallet_id'] if user else 'unknown'
        try:
            with db.get_cursor(commit=True) as cur:
                cur.execute(db._fix_query(
                    "CREATE TABLE IF NOT EXISTS sales_inquiries "
                    "(id INTEGER PRIMARY KEY AUTOINCREMENT, wallet_id TEXT, email TEXT, "
                    "company TEXT, gpu_hours TEXT, message TEXT, created_at REAL, "
                    "status TEXT DEFAULT 'new')"
                ))
                cur.execute(db._fix_query(
                    "INSERT INTO sales_inquiries (wallet_id, email, company, gpu_hours, message, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s)"
                ), (wallet_id, email, company, gpu_hours, message, time.time()))
        except Exception as e:
            log_master(f"Sales inquiry DB error: {e}", type="ERROR")
        log_master(f"Enterprise inquiry from {email} ({company}) - {gpu_hours} GPU hrs/mo")
        return jsonify({'success': True, 'message': 'Inquiry received'})

    @app.route('/api/client/billing/create-checkout-session', methods=['POST'])
    def api_client_create_checkout_session():
        """Create Stripe one-time payment checkout for credits (v1-compat)."""
        if 'user_id' not in flask.session:
            return jsonify({'error': 'Not authenticated'}), 401
        data = request.json or {}
        amount = float(data.get('amount', 10))
        try:
            import stripe as _stripe
            session = _stripe.checkout.Session.create(
                payment_method_types=['card'],
                line_items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {
                            'name': 'Elysium Compute Credits',
                            'description': 'Pay-per-use credits for AI Training',
                        },
                        'unit_amount': int(amount * 100),
                    },
                    'quantity': 1,
                }],
                mode='payment',
                success_url=request.host_url + 'client/billing?session_id={CHECKOUT_SESSION_ID}',
                cancel_url=request.host_url + 'client/billing',
                client_reference_id=flask.session['user_id'],
            )
            return jsonify({'id': session.id})
        except Exception as e:
            log_master(f"Stripe checkout error: {e}", type="ERROR")
            return jsonify({'error': str(e)}), 500

    # ──────────────────── Legacy SSR client billing page ────────────────────

    @app.route('/client/billing')
    def client_billing():
        if 'user_id' not in flask.session:
            return flask.redirect('/client/login')
        user = db.get_user_by_email(flask.session['user_id'])
        plans = db.get_all_plans() if hasattr(db, 'get_all_plans') else []
        sub = db.get_user_subscription(user['wallet_id']) if hasattr(db, 'get_user_subscription') else None
        from templates.billing import CLIENT_BILLING_TEMPLATE
        return render_template_string(CLIENT_BILLING_TEMPLATE,
                                      user=user, plans=plans, subscription=sub, logo=logo_svg)
