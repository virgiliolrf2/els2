"""
Elysium Webhook Dispatcher (C9)
Delivers webhook notifications to registered endpoints with retry logic.
"""

import time
import json
import hmac
import hashlib
import logging
import threading
from queue import Queue

logger = logging.getLogger(__name__)


class WebhookDispatcher:
    """
    Async webhook delivery with:
    - HMAC-SHA256 signature verification
    - Retry with exponential backoff (3 attempts)
    - Background delivery thread
    """

    # Supported event types
    EVENTS = {
        "job.created", "job.started", "job.completed", "job.failed",
        "worker.joined", "worker.left",
        "payment.received", "payment.withdrawal",
        "training.progress", "training.checkpoint",
    }

    def __init__(self, db, max_retries=3):
        self.db = db
        self.max_retries = max_retries
        self._queue = Queue()
        self._running = True
        # Start delivery workers
        for i in range(2):
            t = threading.Thread(target=self._delivery_loop, daemon=True, name=f"webhook-{i}")
            t.start()

    def dispatch(self, wallet_id, event, data):
        """
        Queue a webhook event for delivery to all registered endpoints.

        Args:
            wallet_id: Owner wallet ID (to find webhooks)
            event: Event type (e.g., "job.completed")
            data: Event payload dict
        """
        if event not in self.EVENTS:
            logger.warning(f"Unknown webhook event: {event}")
            return

        try:
            webhooks = self.db.get_webhooks(wallet_id)
        except Exception:
            webhooks = []

        for wh in webhooks:
            # Check if webhook subscribes to this event
            subscribed = wh.get('events', '')
            if subscribed != '*' and event not in subscribed:
                continue

            self._queue.put({
                'url': wh['url'],
                'secret': wh.get('secret', ''),
                'event': event,
                'data': data,
                'attempt': 0,
                'webhook_id': wh.get('id'),
            })

    def _delivery_loop(self):
        """Background thread: deliver webhooks from the queue."""
        import requests

        while self._running:
            try:
                item = self._queue.get(timeout=5)
            except Exception:
                continue

            payload = json.dumps({
                'event': item['event'],
                'data': item['data'],
                'timestamp': time.time(),
            }, default=str)

            headers = {
                'Content-Type': 'application/json',
                'X-Elysium-Event': item['event'],
            }

            # HMAC-SHA256 signature
            if item.get('secret'):
                sig = hmac.new(
                    item['secret'].encode('utf-8'),
                    payload.encode('utf-8'),
                    hashlib.sha256
                ).hexdigest()
                headers['X-Elysium-Signature'] = f"sha256={sig}"

            try:
                resp = requests.post(
                    item['url'],
                    data=payload,
                    headers=headers,
                    timeout=10
                )
                if resp.status_code < 400:
                    logger.debug(f"Webhook delivered: {item['event']} -> {item['url']}")
                else:
                    raise Exception(f"HTTP {resp.status_code}")
            except Exception as e:
                item['attempt'] += 1
                if item['attempt'] < self.max_retries:
                    # Exponential backoff: 2s, 4s, 8s
                    delay = 2 ** item['attempt']
                    logger.warning(
                        f"Webhook delivery failed ({item['attempt']}/{self.max_retries}): "
                        f"{item['url']} - {e}. Retrying in {delay}s."
                    )
                    threading.Timer(delay, lambda i=item: self._queue.put(i)).start()
                else:
                    logger.error(
                        f"Webhook delivery permanently failed: {item['event']} -> {item['url']}"
                    )

    def shutdown(self):
        self._running = False
