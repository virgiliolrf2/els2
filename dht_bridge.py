#!/usr/bin/env python3
"""
Hivemind DHT Bridge — runs inside WSL, exposes HTTP API for Windows master.

The Windows master cannot import hivemind natively.  This script starts the
real hivemind DHT inside WSL/Linux and exposes a tiny HTTP server so the
master can call get_visible_maddrs() and DHT.get() over localhost.

Usage (from Windows):
    wsl bash -c "python3 /mnt/.../dht_bridge.py 8401"
"""

import json
import sys
import signal
from http.server import HTTPServer, BaseHTTPRequestHandler

import hivemind

DHT = None


class DHTHandler(BaseHTTPRequestHandler):
    """Minimal HTTP handler exposing DHT operations."""

    def do_GET(self):
        if self.path == "/health":
            self._respond(200, {"status": "ok", "dht": DHT is not None})

        elif self.path == "/maddrs":
            maddrs = [str(a) for a in DHT.get_visible_maddrs()] if DHT else []
            self._respond(200, {"maddrs": maddrs})

        elif self.path.startswith("/get/"):
            key = self.path[5:]
            entry = DHT.get(key, latest=True) if DHT else None
            if entry and entry.value is not None:
                val = entry.value
                if isinstance(val, bytes):
                    val = val.decode("utf-8", errors="replace")
                self._respond(200, {"value": val})
            else:
                self._respond(200, {"value": None})

        else:
            self._respond(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/store":
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            key = body.get("key")
            value = body.get("value")
            expiration = body.get("expiration")
            if DHT and key and value is not None:
                try:
                    DHT.store(key, value, expiration_time=expiration)
                    self._respond(200, {"stored": True})
                except Exception as e:
                    self._respond(500, {"error": str(e)})
            else:
                self._respond(400, {"error": "key and value required"})
        else:
            self._respond(404, {"error": "not found"})

    def _respond(self, code, data):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def log_message(self, fmt, *args):
        # Print with prefix instead of default stderr
        print(f"[DHT-BRIDGE] {fmt % args}", flush=True)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8401
    host_maddrs = ["/ip4/0.0.0.0/tcp/8001"]

    # Optional: initial peers from argv
    initial_peers = None
    if len(sys.argv) > 2:
        initial_peers = sys.argv[2:]

    print(f"[DHT-BRIDGE] Starting hivemind DHT (port {port})...", flush=True)

    global DHT
    kwargs = {"start": True, "host_maddrs": host_maddrs}
    if initial_peers:
        kwargs["initial_peers"] = initial_peers
    DHT = hivemind.DHT(**kwargs)

    maddrs = [str(a) for a in DHT.get_visible_maddrs()]
    print(f"[DHT-BRIDGE] DHT online. Peers: {maddrs}", flush=True)

    server = HTTPServer(("0.0.0.0", port), DHTHandler)
    print(f"[DHT-BRIDGE] HTTP bridge listening on 0.0.0.0:{port}", flush=True)

    def shutdown(sig, frame):
        print("[DHT-BRIDGE] Shutting down...", flush=True)
        server.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    server.serve_forever()


if __name__ == "__main__":
    main()
