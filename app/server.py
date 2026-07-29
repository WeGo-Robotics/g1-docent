from __future__ import annotations

import argparse
import json
import mimetypes
import signal
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .adapters.mock import MockSlamAdapter
from .adapters.unitree import UnitreeSlamAdapter, UnitreeUnavailable
from .controller import RosUdpReceiver, SpatialController, ValidationError
from .models import StateStore


ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


class ConsoleServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, controller, store):
        super().__init__(address, handler)
        self.controller = controller
        self.store = store


class Handler(BaseHTTPRequestHandler):
    server_version = "DocentSpatial/0.1"

    def log_message(self, fmt, *args):
        print(f"[web] {self.address_string()} - {fmt % args}")

    def _json(self, status: int, payload) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 64 * 1024:
            raise ValidationError("요청 본문이 너무 큽니다.")
        if length == 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValidationError("JSON 요청이 올바르지 않습니다.") from exc

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            snapshot = self.server.store.snapshot()
            self._json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "mode": snapshot["runtime_mode"],
                    "connection": snapshot["connection"],
                },
            )
            return
        if path == "/api/state":
            self._json(HTTPStatus.OK, self.server.store.snapshot())
            return
        if path == "/api/events":
            self._events()
            return
        self._static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        if not path.startswith("/api/"):
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        action = path[len("/api/") :].strip("/")
        try:
            result = self.server.controller.dispatch(action, self._body())
            self._json(HTTPStatus.OK, {"ok": True, "result": result})
        except ValidationError as exc:
            self._json(
                HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)}
            )
        except Exception as exc:
            self.server.store.event("error", "SERVER", str(exc))
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": str(exc)},
            )

    def _events(self):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            while True:
                payload = json.dumps(
                    self.server.store.snapshot(),
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()
                time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _static(self, path: str):
        if path == "/":
            path = "/index.html"
        requested = (STATIC / path.lstrip("/")).resolve()
        if requested != STATIC and STATIC not in requested.parents:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not requested.is_file():
            requested = STATIC / "index.html"
        content = requested.read_bytes()
        content_type, _ = mimetypes.guess_type(str(requested))
        self.send_response(HTTPStatus.OK)
        self.send_header(
            "Content-Type", content_type or "application/octet-stream"
        )
        self.send_header("Content-Length", str(len(content)))
        self.send_header(
            "Cache-Control",
            "no-cache" if requested.name == "index.html" else "public, max-age=60",
        )
        self.end_headers()
        self.wfile.write(content)


def build_parser():
    parser = argparse.ArgumentParser(description="G1 Docent Spatial Console")
    parser.add_argument("--mode", choices=("mock", "unitree"), default="mock")
    parser.add_argument("--interface", default="eth0")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--ros-port", type=int, default=8766)
    parser.add_argument(
        "--map-directory",
        default=str(ROOT / "data" / "maps"),
    )
    return parser


def main():
    args = build_parser().parse_args()
    store = StateStore(args.mode)
    if args.mode == "unitree":
        adapter = UnitreeSlamAdapter(store, args.interface)
    else:
        adapter = MockSlamAdapter(store)

    try:
        adapter.start()
    except UnitreeUnavailable as exc:
        raise SystemExit(str(exc)) from exc

    receiver = RosUdpReceiver(store, port=args.ros_port)
    receiver.start()
    controller = SpatialController(store, adapter, args.map_directory)
    server = ConsoleServer((args.host, args.port), Handler, controller, store)

    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    print(
        f"G1 Docent Spatial Console: http://{args.host}:{args.port} "
        f"(mode={args.mode})"
    )
    try:
        server.serve_forever()
    finally:
        receiver.close()
        adapter.close()
        server.server_close()


if __name__ == "__main__":
    main()
