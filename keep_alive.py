import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import storage

logger = logging.getLogger("AutoPollBot")

_SERVER_THREAD = None
_SERVER = None
_START_TIME = time.time()


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health", "/ping"):
            try:
                state = storage.load_state()
                payload = {
                    "status": "ok",
                    "service": "AutoPollBot",
                    "pending_polls": len(state.get("pending_polls", [])),
                    "total_posted": int(state.get("total_posted", 0)),
                    "auto_post_enabled": bool(state.get("auto_post_enabled", True)),
                    "uptime_seconds": int(time.time() - _START_TIME),
                }
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                body = b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_HEAD(self):
        self.send_response(200 if self.path in ("/", "/health", "/ping") else 404)
        self.end_headers()

    def log_message(self, format, *args):
        return  # Keep console logs clean


def start_keep_alive() -> None:
    global _SERVER_THREAD, _SERVER
    if not config.KEEP_ALIVE_ENABLED:
        logger.info("Keep-alive server disabled by KEEP_ALIVE_ENABLED=false.")
        return
    if _SERVER_THREAD is not None and _SERVER_THREAD.is_alive():
        return

    try:
        server = ThreadingHTTPServer(("0.0.0.0", config.PORT), _HealthHandler)
        _SERVER = server
        t = threading.Thread(target=server.serve_forever, daemon=True, name="KeepAliveHTTP")
        t.start()
        _SERVER_THREAD = t
        logger.info("Keep-alive HTTP server listening on port %d (/health).", config.PORT)
    except OSError as exc:
        logger.warning("Keep-alive server could not bind port %d: %s", config.PORT, exc)


def stop_keep_alive() -> None:
    global _SERVER
    if _SERVER is not None:
        try:
            _SERVER.shutdown()
            _SERVER.server_close()
        except Exception:
            pass
        _SERVER = None
