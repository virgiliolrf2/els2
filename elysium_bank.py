import time
import os
import json
from typing import Optional, List, Dict, Any

import elysium_security

# Optional: from web3 import Web3


class ElysiumBank:
    def __init__(self, db_instance: Any, real_money: bool = False) -> None:
        """
        :param db_instance: An instance of ElysiumDB (from elysium_db.py)
        :param real_money: Boolean to toggle simulation vs real crypto transfers
        """
        self.db = db_instance
        self.real_money = real_money
        self.min_payout = float(os.environ.get('MIN_PAYOUT_USD', '1.0'))

        self.admin_wallet = os.environ.get("ADMIN_WALLET_ADDRESS", "")
        self.admin_key = os.environ.get("ADMIN_PRIVATE_KEY", "")

        # Initialize Polygon USDT processor for real money mode
        self.polygon = None
        if self.real_money:
            if not self.admin_wallet or not self.admin_key:
                raise ValueError(
                    "ADMIN_WALLET_ADDRESS and ADMIN_PRIVATE_KEY environment variables "
                    "are required when real_money=True. "
                    "Set them before starting the bank in production mode."
                )
            try:
                from services.payments import PolygonUSDTProcessor
                self.polygon = PolygonUSDTProcessor(db_instance)
                print("[BANK] PolygonUSDTProcessor initialized for real payouts.")
            except Exception as e:
                print(f"[BANK] PolygonUSDTProcessor unavailable: {e}")

        # Fixed Rate for MVP
        self.elys_price = 0.10  # $0.10 per ELYS credit (internal unit)

    def get_elys_price(self) -> float:
        return self.elys_price

    def process_pending_withdrawals(self) -> int:
        """
        Scans the withdrawals table for 'PENDING' requests and processes them.
        """
        print("🏦 [BANK] Starting Payout Cycle...", flush=True)
        
        try:
            # 1. Fetch Pending (Using DB Layer)
            pending = self.db.get_pending_withdrawals()
            
            if not pending:
                print("🏦 [BANK] No pending withdrawals.", flush=True)
                return 0

            print(f"🏦 [BANK] Processing {len(pending)} requests...", flush=True)
            
            processed_count = 0
            for tx in pending:
                # Handle RealDictCursor or tuple access
                tx_id = tx['id'] if isinstance(tx, dict) else tx[0]
                wallet_id = tx['wallet_id'] if isinstance(tx, dict) else tx[1]
                dest_addr = tx['address'] if isinstance(tx, dict) else tx[2]
                amount_usd = tx['amount'] if isinstance(tx, dict) else tx[3]
                
                # Privacy by Design: Decrypt destination if Wallet ID is Secure
                if wallet_id and wallet_id.startswith("ELYS-SECure-"):
                    try:
                        info = elysium_security.decrypt_payment_info(wallet_id, "master_payment_private.pem")
                        dest_addr = info['account']
                        print(f"   🔓 Decrypted Wallet ID: {info['type']} -> {dest_addr}", flush=True)
                    except Exception as e:
                        print(f"   ⚠️ Warning: Could not decrypt wallet {wallet_id}: {e}", flush=True)

                # Reject withdrawals below minimum payout
                if amount_usd < self.min_payout:
                    self.db.update_withdrawal_status(tx_id, 'REJECTED')
                    print(f"   ⏭️ Rejected #{tx_id}: ${amount_usd:.2f} below min ${self.min_payout:.2f}", flush=True)
                    continue

                print(f"   💸 Paying ${amount_usd:.2f} to {dest_addr}...", flush=True)

                # 2. Execute Transfer
                tx_hash = self._execute_transfer(dest_addr, amount_usd)

                if tx_hash:
                    # 3. Update Status via DB Layer
                    self.db.update_withdrawal_status(tx_id, 'PAID', tx_hash)
                    print(f"   ✅ Paid! TX: {tx_hash}", flush=True)
                    processed_count += 1
                elif tx_hash is None and dest_addr and not (dest_addr.startswith("0x") and len(dest_addr) == 42):
                    # Non-crypto address: keep as PENDING for manual/Stripe
                    print(f"   ⏳ #{tx_id} queued for manual/Stripe processing", flush=True)
                else:
                    self.db.update_withdrawal_status(tx_id, 'FAILED')
                    print(f"   ❌ Failed payout for #{tx_id}", flush=True)
            
            return processed_count
            
        except Exception as e:
            print(f"🏦 [BANK] Critical Error: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return 0

    def _resolve_payout_address(self, wallet_id: str) -> Optional[str]:
        """
        Resolve the payout address for a wallet ID.
        - ELYS-SECure-* wallets: decrypt with elysium_security
        - Others: look up last successful withdrawal address
        """
        if wallet_id and wallet_id.startswith("ELYS-SECure-"):
            try:
                info = elysium_security.decrypt_payment_info(wallet_id, "master_payment_private.pem")
                return info.get('account')
            except Exception as e:
                print(f"[BANK] Could not decrypt wallet {wallet_id}: {e}", flush=True)

        # Fallback: last successful withdrawal address
        try:
            with self.db.get_cursor() as cur:
                cur.execute(self.db._fix_query(
                    "SELECT address FROM withdrawals WHERE wallet_id=%s AND status='PAID' ORDER BY timestamp DESC LIMIT 1"
                ), (wallet_id,))
                result = cur.fetchone()
                if result:
                    return result['address'] if isinstance(result, dict) else result[0]
        except Exception as e:
            print(f"[BANK] Could not resolve payout address for {wallet_id}: {e}", flush=True)

        return None

    def _execute_transfer(self, to_address: str, amount_usd: float, max_retries: int = 3) -> Optional[str]:
        """
        Executes the actual crypto transfer with retry logic.
        Returns TX Hash string if successful, None otherwise.
        """
        if not self.real_money:
            # SIMULATION MODE
            time.sleep(1)  # Simulate blockchain latency
            return f"0xsimulatedhash_{int(time.time())}_{int(amount_usd*100)}"

        # REAL MODE: auto-detect payment method
        # 0x addresses (42 chars) -> Polygon USDT
        if to_address and to_address.startswith("0x") and len(to_address) == 42:
            if self.polygon:
                for attempt in range(1, max_retries + 1):
                    try:
                        tx_hash = self.polygon.send_usdt(to_address, amount_usd)
                        if tx_hash:
                            return tx_hash
                        # send_usdt returned None (e.g. insufficient balance) - don't retry
                        print(f"   [BANK] Polygon send_usdt returned None (attempt {attempt}).", flush=True)
                        return None
                    except Exception as e:
                        print(f"   [BANK] Polygon attempt {attempt}/{max_retries} failed: {e}", flush=True)
                        if attempt < max_retries:
                            backoff = 2 ** attempt
                            print(f"   [BANK] Retrying in {backoff}s...", flush=True)
                            time.sleep(backoff)
                print(f"   [BANK] All {max_retries} Polygon attempts failed.", flush=True)
                return None
            else:
                print("[BANK] Polygon processor not available for 0x address.", flush=True)
                return None

        # Non-0x addresses -> return None (PENDING for manual/Stripe processing)
        print(f"   [BANK] Non-crypto address detected. Queued for manual/Stripe processing.", flush=True)
        return None
