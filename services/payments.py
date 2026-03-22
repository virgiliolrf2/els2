"""
Elysium Real Payment System (3.6)
Production Stripe + Polygon USDT integration.
Wallet management, auto-withdrawal, invoicing.
"""

import os
import time
import json
import hashlib
import threading
from typing import Optional, Dict, List
from datetime import datetime, timedelta


class StripePaymentProcessor:
    """Production Stripe payment processor."""

    def __init__(self, db, live_mode=False):
        import stripe
        self.stripe = stripe
        self.db = db
        self.live_mode = live_mode

        # Use live keys when live_mode is True
        if live_mode:
            self.stripe.api_key = os.environ.get('STRIPE_LIVE_SECRET_KEY', '')
            self.public_key = os.environ.get('STRIPE_LIVE_PUBLIC_KEY', '')
            self.webhook_secret = os.environ.get('STRIPE_LIVE_WEBHOOK_SECRET', '')
        else:
            self.stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
            self.public_key = os.environ.get('STRIPE_PUBLIC_KEY', '')
            self.webhook_secret = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

        if not self.stripe.api_key:
            print("[PAYMENTS] Stripe API key not configured. Payment features disabled.")

        self.mode_label = "LIVE" if live_mode else "TEST"
        print(f"[PAYMENTS] Stripe initialized in {self.mode_label} mode")

    def create_checkout_session(self, user_email, wallet_id, plan_id, success_url, cancel_url):
        """Create a Stripe Checkout session for subscription."""
        plans = self._get_plan_config()
        if plan_id not in plans:
            return None, "Invalid plan"

        plan = plans[plan_id]

        try:
            # Get or create Stripe customer
            customer_id = self._get_or_create_customer(user_email, wallet_id)

            session = self.stripe.checkout.Session.create(
                customer=customer_id,
                payment_method_types=['card'],
                line_items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {'name': plan['name']},
                        'unit_amount': plan['amount'],
                        'recurring': {'interval': 'month'},
                    },
                    'quantity': 1,
                }],
                mode='subscription',
                success_url=success_url,
                cancel_url=cancel_url,
                client_reference_id=wallet_id,
                metadata={'plan_id': plan_id, 'user_email': user_email}
            )
            return session, None
        except Exception as e:
            return None, str(e)

    def create_credit_purchase(self, user_email, wallet_id, amount_usd, success_url, cancel_url):
        """Create a one-time payment session for credits."""
        try:
            customer_id = self._get_or_create_customer(user_email, wallet_id)

            session = self.stripe.checkout.Session.create(
                customer=customer_id,
                payment_method_types=['card'],
                line_items=[{
                    'price_data': {
                        'currency': 'usd',
                        'product_data': {'name': f'Elysium Credits - ${amount_usd}'},
                        'unit_amount': int(amount_usd * 100),
                    },
                    'quantity': 1,
                }],
                mode='payment',
                success_url=success_url,
                cancel_url=cancel_url,
                client_reference_id=wallet_id,
                metadata={
                    'type': 'credits',
                    'amount': str(amount_usd),
                    'user_email': user_email
                }
            )
            return session, None
        except Exception as e:
            return None, str(e)

    def handle_webhook(self, payload, sig_header):
        """Process Stripe webhook events."""
        try:
            if self.webhook_secret and self.webhook_secret != 'whsec_xxx':
                event = self.stripe.Webhook.construct_event(payload, sig_header, self.webhook_secret)
            elif self.live_mode:
                # In live mode, NEVER accept unverified webhooks
                return False, "Webhook secret not configured in LIVE mode"
            else:
                # Test mode: allow unverified for local development
                print("[PAYMENTS] WARNING: Accepting unverified webhook (TEST mode only)")
                event = json.loads(payload)
        except (ValueError, self.stripe.error.SignatureVerificationError) as e:
            return False, str(e)

        event_type = event.get('type', '')
        session = event.get('data', {}).get('object', {})

        if event_type == 'checkout.session.completed':
            metadata = session.get('metadata', {})
            wallet_id = session.get('client_reference_id')
            user_email = metadata.get('user_email', '')

            if metadata.get('type') == 'credits':
                # One-time credit purchase
                amount = float(metadata.get('amount', 0))
                self.db.add_credits(wallet_id, amount)
                self.db.add_transaction(wallet_id, amount, f"Credit purchase via Stripe ({self.mode_label})")
                print(f"[PAYMENTS] Credits added: ${amount} to {wallet_id[:8]}")
            else:
                # Subscription
                plan_name = metadata.get('plan_id', 'pro')
                self.db.update_user_plan(wallet_id, plan_name)
                db_plan = self.db.get_plan_by_name(plan_name)
                plan_db_id = db_plan['id'] if db_plan else 1
                self.db.create_subscription(
                    wallet_id=wallet_id,
                    plan_id=plan_db_id,
                    stripe_customer_id=session.get('customer'),
                    stripe_subscription_id=session.get('subscription')
                )
                print(f"[PAYMENTS] Subscription created: {plan_name} for {wallet_id[:8]}")

        elif event_type == 'invoice.payment_succeeded':
            # Recurring subscription payment
            customer = session.get('customer', '')
            amount = session.get('amount_paid', 0) / 100
            print(f"[PAYMENTS] Recurring payment: ${amount} from customer {customer}")

        elif event_type == 'customer.subscription.deleted':
            customer = session.get('customer', '')
            # Mark subscription as cancelled
            sub = session.get('id', '')
            print(f"[PAYMENTS] Subscription cancelled: {sub}")

        return True, "ok"

    def cancel_subscription(self, stripe_subscription_id):
        """Cancel a Stripe subscription."""
        try:
            self.stripe.Subscription.delete(stripe_subscription_id)
            return True, None
        except Exception as e:
            return False, str(e)

    def create_invoice(self, customer_id, items, due_days=30):
        """Create a Stripe invoice for usage-based billing."""
        try:
            invoice = self.stripe.Invoice.create(
                customer=customer_id,
                collection_method='send_invoice',
                days_until_due=due_days,
                auto_advance=True,
            )

            for item in items:
                self.stripe.InvoiceItem.create(
                    customer=customer_id,
                    invoice=invoice.id,
                    description=item['description'],
                    amount=int(item['amount'] * 100),
                    currency='usd',
                )

            self.stripe.Invoice.finalize_invoice(invoice.id)
            self.stripe.Invoice.send_invoice(invoice.id)
            return invoice, None
        except Exception as e:
            return None, str(e)

    def _get_or_create_customer(self, email, wallet_id):
        """Get existing Stripe customer or create new one."""
        # Check DB for existing customer ID
        sub = self.db.get_user_subscription(wallet_id) if hasattr(self.db, 'get_user_subscription') else None
        if sub and sub.get('stripe_customer_id'):
            return sub['stripe_customer_id']

        # Create new customer
        try:
            customer = self.stripe.Customer.create(
                email=email,
                metadata={'wallet_id': wallet_id}
            )
            return customer.id
        except Exception:
            return None

    def _get_plan_config(self):
        return {
            'pro': {'amount': 2900, 'name': 'Pro Plan - 50 GPU Hours @ $0.45/hr'},
            'enterprise': {'amount': 19900, 'name': 'Enterprise Plan - 250 GPU Hours @ $0.35/hr'}
        }


class PolygonUSDTProcessor:
    """Polygon USDT payment processor for worker payouts."""

    # Polygon USDT contract address
    USDT_CONTRACT = '0xc2132D05D31c914a87C6611C10748AEb04B58e8F'

    # Standard ERC20 ABI for transfer
    ERC20_ABI = json.loads('[{"constant":false,"inputs":[{"name":"_to","type":"address"},{"name":"_value","type":"uint256"}],"name":"transfer","outputs":[{"name":"","type":"bool"}],"type":"function"},{"constant":true,"inputs":[{"name":"_owner","type":"address"}],"name":"balanceOf","outputs":[{"name":"balance","type":"uint256"}],"type":"function"}]')

    def __init__(self, db):
        self.db = db
        self.enabled = False
        self.w3 = None
        self.contract = None
        self.admin_wallet = os.environ.get('POLYGON_ADMIN_WALLET', '')
        self.admin_key = os.environ.get('POLYGON_ADMIN_PRIVATE_KEY', '')
        self.rpc_url = os.environ.get('POLYGON_RPC_URL', 'https://polygon-rpc.com')
        self.min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))

        try:
            from web3 import Web3
            self.w3 = Web3(Web3.HTTPProvider(self.rpc_url))
            if self.w3.is_connected():
                self.contract = self.w3.eth.contract(
                    address=Web3.to_checksum_address(self.USDT_CONTRACT),
                    abi=self.ERC20_ABI
                )
                self.enabled = bool(self.admin_wallet and self.admin_key)
                if self.enabled:
                    balance = self.get_admin_balance()
                    print(f"[POLYGON] Connected. Admin balance: {balance:.2f} USDT")
                else:
                    print("[POLYGON] Connected but admin wallet not configured.")
            else:
                print("[POLYGON] Failed to connect to Polygon RPC.")
        except ImportError:
            print("[POLYGON] web3 not installed. Crypto payouts disabled.")
        except Exception as e:
            print(f"[POLYGON] Init error: {e}")

    def get_admin_balance(self) -> float:
        """Get USDT balance of admin wallet."""
        if not self.w3 or not self.contract:
            return 0.0
        try:
            from web3 import Web3
            balance = self.contract.functions.balanceOf(
                Web3.to_checksum_address(self.admin_wallet)
            ).call()
            return balance / 1e6  # USDT has 6 decimals
        except Exception:
            return 0.0

    def send_usdt(self, to_address: str, amount_usd: float) -> Optional[str]:
        """
        Send USDT on Polygon to a recipient.

        Args:
            to_address: Recipient wallet address
            amount_usd: Amount in USD (1:1 with USDT)

        Returns:
            Transaction hash string or None on failure
        """
        if not self.enabled:
            if not self.admin_wallet:
                print(f"[POLYGON] USDT payout SKIPPED (${amount_usd:.2f} to {to_address[:12]}...): "
                      "POLYGON_ADMIN_WALLET not configured. Set env vars to enable crypto payouts.")
            elif not self.admin_key:
                print(f"[POLYGON] USDT payout SKIPPED: POLYGON_ADMIN_PRIVATE_KEY not configured.")
            elif not self.w3:
                print(f"[POLYGON] USDT payout SKIPPED: web3 library not installed (pip install web3).")
            return None  # Return None instead of fake tx hash to signal failure clearly

        try:
            from web3 import Web3

            to_addr = Web3.to_checksum_address(to_address)
            admin_addr = Web3.to_checksum_address(self.admin_wallet)

            # Amount in USDT smallest unit (6 decimals)
            amount_wei = int(amount_usd * 1e6)

            # Check balance
            balance = self.contract.functions.balanceOf(admin_addr).call()
            if balance < amount_wei:
                print(f"[POLYGON] Insufficient USDT balance: {balance/1e6:.2f} < {amount_usd}")
                return None

            # Build transaction
            nonce = self.w3.eth.get_transaction_count(admin_addr)
            gas_price = self.w3.eth.gas_price

            tx = self.contract.functions.transfer(to_addr, amount_wei).build_transaction({
                'chainId': 137,  # Polygon Mainnet
                'gas': 100000,
                'gasPrice': gas_price,
                'nonce': nonce,
            })

            # Sign and send
            signed = self.w3.eth.account.sign_transaction(tx, self.admin_key)
            tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
            tx_hex = self.w3.to_hex(tx_hash)

            print(f"[POLYGON] USDT sent: ${amount_usd} to {to_address[:10]}... TX: {tx_hex}")
            return tx_hex

        except Exception as e:
            print(f"[POLYGON] Transfer error: {e}")
            return None

    def verify_incoming_payment(self, tx_hash: str) -> Optional[Dict]:
        """Verify an incoming USDT payment on Polygon."""
        if not self.w3:
            return None
        try:
            receipt = self.w3.eth.get_transaction_receipt(tx_hash)
            if receipt and receipt['status'] == 1:
                # Decode transfer event
                for log in receipt['logs']:
                    if log['address'].lower() == self.USDT_CONTRACT.lower():
                        # Simple decode: topics[1]=from, topics[2]=to, data=amount
                        amount = int(log['data'], 16) / 1e6
                        return {
                            'confirmed': True,
                            'amount': amount,
                            'tx_hash': tx_hash,
                            'block': receipt['blockNumber']
                        }
            return {'confirmed': False}
        except Exception:
            return None


class ElysiumWallet:
    """Integrated wallet management for users and workers."""

    def __init__(self, db, stripe_processor=None, polygon_processor=None):
        self.db = db
        self.stripe = stripe_processor
        self.polygon = polygon_processor
        self.auto_withdraw_threshold = float(os.environ.get('AUTO_WITHDRAW_THRESHOLD', '50.0'))
        self._running = False

    def get_balance(self, wallet_id: str) -> float:
        """Get wallet balance."""
        user = self.db.get_user_by_wallet(wallet_id) if hasattr(self.db, 'get_user_by_wallet') else None
        if user:
            return float(user.get('balance', 0) or 0)
        worker_bal = self.db.get_worker_balance_sum(wallet_id)
        return float(worker_bal or 0)

    def get_transaction_history(self, wallet_id: str, limit: int = 50) -> List[Dict]:
        """Get transaction history for a wallet."""
        txs = []
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT * FROM transactions WHERE wallet_id=%s ORDER BY timestamp DESC LIMIT %s"
                ), (wallet_id, limit))
                txs = cur.fetchall() or []
        except Exception:
            pass
        return [dict(t) for t in txs]

    def add_earnings(self, wallet_id: str, amount: float, description: str = "Training earnings"):
        """Add earnings to a worker wallet."""
        try:
            with self.db.get_cursor(commit=True) as cur:
                cur.execute(self.db._fix_query(
                    "INSERT INTO transactions (wallet_id, amount, timestamp, description) VALUES (%s, %s, %s, %s)"
                ), (wallet_id, amount, time.time(), description))
        except Exception as e:
            print(f"[WALLET] Error adding earnings: {e}")

    def process_withdrawal(self, wallet_id: str, amount: float, address: str,
                           method: str = "auto") -> Dict:
        """
        Process a withdrawal request.

        Args:
            wallet_id: User's wallet ID
            amount: Amount in USD
            address: Destination address (crypto wallet or bank info)
            method: "crypto" for USDT, "stripe" for bank transfer, "auto" to detect

        Returns:
            Dict with status and tx details
        """
        # Verify balance
        balance = self.get_balance(wallet_id)
        if balance < amount:
            return {"success": False, "error": "Insufficient balance"}

        min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))
        if amount < min_payout:
            return {"success": False, "error": f"Minimum withdrawal is ${min_payout:.2f}"}

        if not address:
            return {"success": False, "error": "Destination address is required"}

        # Auto-detect method
        if method == "auto":
            if address.startswith("0x") and len(address) == 42:
                method = "crypto"
            else:
                method = "stripe"

        tx_hash = None

        if method == "crypto" and self.polygon:
            tx_hash = self.polygon.send_usdt(address, amount)
            if not tx_hash:
                return {"success": False, "error": "Crypto transfer failed"}
            status = "PAID"
        else:
            # Queue for manual processing or Stripe payout
            tx_hash = f"pending_{int(time.time())}_{hashlib.md5(wallet_id.encode()).hexdigest()[:8]}"
            status = "PENDING"

        # Record withdrawal
        try:
            with self.db.get_cursor(commit=True) as cur:
                # Deduct balance
                cur.execute(self.db._fix_query(
                    "UPDATE users SET balance = balance - %s WHERE wallet_id=%s AND balance >= %s"
                ), (amount, wallet_id, amount))

                if cur.rowcount == 0:
                    # Try worker balance
                    cur.execute(self.db._fix_query(
                        "UPDATE workers SET balance = 0 WHERE owner_wallet_id=%s"
                    ), (wallet_id,))

                # Record withdrawal
                cur.execute(self.db._fix_query(
                    "INSERT INTO withdrawals (wallet_id, address, amount, status, timestamp, tx_hash) "
                    "VALUES (%s, %s, %s, %s, %s, %s)"
                ), (wallet_id, address, amount, status, time.time(), tx_hash))

                # Record transaction
                cur.execute(self.db._fix_query(
                    "INSERT INTO transactions (wallet_id, amount, timestamp, description) "
                    "VALUES (%s, %s, %s, %s)"
                ), (wallet_id, -amount, time.time(), f"Withdrawal to {address[:12]}... ({method})"))

        except Exception as e:
            return {"success": False, "error": str(e)}

        return {
            "success": True,
            "tx_hash": tx_hash,
            "amount": amount,
            "method": method,
            "status": status
        }

    def start_auto_withdraw_loop(self):
        """Start background thread for automatic worker payouts."""
        self._running = True
        threading.Thread(target=self._auto_withdraw_loop, daemon=True).start()
        print(f"[WALLET] Auto-withdraw loop started (threshold: ${self.auto_withdraw_threshold})")

    def _auto_withdraw_loop(self):
        """Check for workers with balance above threshold and auto-pay."""
        while self._running:
            try:
                workers = self.db.get_all_workers()
                for worker in workers:
                    balance = float(worker.get('balance', 0) or 0)
                    wallet_id = worker.get('owner_wallet_id', '')

                    if balance >= self.auto_withdraw_threshold and wallet_id:
                        # Check if worker has a registered payout address
                        payout_addr = self._get_worker_payout_address(wallet_id)
                        if payout_addr:
                            result = self.process_withdrawal(wallet_id, balance, payout_addr, method="auto")
                            if result.get('success'):
                                print(f"[WALLET] Auto-payout: ${balance:.2f} to {wallet_id[:8]}")
            except Exception as e:
                print(f"[WALLET] Auto-withdraw error: {e}")

            # Check every 6 hours
            time.sleep(6 * 3600)

    def _get_worker_payout_address(self, wallet_id: str) -> Optional[str]:
        """Get the registered payout address for a worker."""
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT address FROM withdrawals WHERE wallet_id=%s AND status='PAID' ORDER BY timestamp DESC LIMIT 1"
                ), (wallet_id,))
                result = cur.fetchone()
                return result['address'] if result else None
        except Exception:
            return None

    def generate_monthly_invoice(self, wallet_id: str) -> Optional[Dict]:
        """Generate a monthly invoice for a user's usage."""
        user = self.db.get_user_by_wallet(wallet_id) if hasattr(self.db, 'get_user_by_wallet') else None
        if not user:
            return None

        sub = self.db.get_user_subscription(wallet_id) if hasattr(self.db, 'get_user_subscription') else None
        plan = self.db.get_user_plan(wallet_id) if hasattr(self.db, 'get_user_plan') else None

        gpu_hours_used = float(sub.get('gpu_hours_used', 0)) if sub else 0
        gpu_hours_included = int(plan.get('gpu_hours_included', 0)) if plan else 0
        overage_rate = float(plan.get('price_per_extra_hour', 0.60)) if plan else 0.60
        plan_price = float(plan.get('price_monthly', 0)) if plan else 0

        overage_hours = max(0, gpu_hours_used - gpu_hours_included)
        overage_cost = overage_hours * overage_rate

        invoice = {
            'wallet_id': wallet_id,
            'email': user.get('email', ''),
            'period': datetime.now().strftime('%B %Y'),
            'plan_name': plan.get('name', 'free') if plan else 'free',
            'plan_price': plan_price,
            'gpu_hours_used': gpu_hours_used,
            'gpu_hours_included': gpu_hours_included,
            'overage_hours': overage_hours,
            'overage_rate': overage_rate,
            'overage_cost': overage_cost,
            'total': plan_price + overage_cost,
            'generated_at': time.time(),
        }

        # If Stripe is available and there's overage, create a Stripe invoice
        if self.stripe and overage_cost > 0 and sub and sub.get('stripe_customer_id'):
            items = [{
                'description': f'GPU Overage: {overage_hours:.1f} hours @ ${overage_rate}/hr',
                'amount': overage_cost
            }]
            stripe_invoice, error = self.stripe.create_invoice(
                sub['stripe_customer_id'], items
            )
            if stripe_invoice:
                invoice['stripe_invoice_id'] = stripe_invoice.id

        return invoice
