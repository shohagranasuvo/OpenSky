"""Transfer an approved GTK desktop session to one background turn.

Only the task-specific stdio child talks to this private Unix socket. The child
cannot request a new portal session, extend a grant or resume after takeover.
"""
from contextlib import contextmanager
import json
import socket
import socketserver
import threading

ACTIONS = ("desktop_status", "desktop_observe", "desktop_screenshot", "desktop_pointer",
           "desktop_scroll", "desktop_key", "desktop_type", "desktop_sequence", "desktop_control")
INPUT = ("desktop_key", "desktop_type", "desktop_pointer", "desktop_scroll", "desktop_sequence",
         "desktop_control")


def forward(path, name, args, kwargs):
    from mcp import types
    if name not in ACTIONS:
        raise PermissionError("Session changes require OpenSky.")
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(40)
        conn.connect(str(path))
        conn.sendall(json.dumps([name, args, kwargs]).encode() + b"\n")
        with conn.makefile("rb") as stream:
            result = json.loads(stream.readline())
    if "error" in result:
        raise PermissionError(result["error"])
    data = result["data"]
    if isinstance(data, str):
        return data
    return [(types.ImageContent if item["type"] == "image" else types.TextContent)
            .model_validate(item) for item in data]


@contextmanager
def bridge(directory, session, job):
    import server
    path = directory / "desktop.sock"

    class Request(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(3)
                name, args, kwargs = json.loads(self.rfile.readline(16384))
                if name not in ACTIONS or job.pause.is_set() or job.cancel.is_set():
                    raise PermissionError("Action unavailable.")
                if server.current is not session or session.expired() or session.paused.is_set():
                    raise PermissionError("Desktop access ended or paused.")
                sending = name in INPUT
                if sending:
                    job.input_failed = True
                data = getattr(server, name)(*args, **kwargs)
                if sending:
                    job.input_failed = False
                    job.unverified = True
                if isinstance(data, list) and any(item.type == "image" for item in data):
                    job.unverified = False
                if isinstance(data, list):
                    data = [part.model_dump(mode="json", exclude_none=True) for part in data]
                response = {"data": data}
            except Exception as exc:
                response = {"error": str(exc)}
            try:
                self.wfile.write(json.dumps(response).encode() + b"\n")
            except OSError:
                pass

    with socketserver.UnixStreamServer(str(path), Request) as host:
        session.active_job = job
        server.current = session
        worker = threading.Thread(target=host.serve_forever, args=(.05,), daemon=True)
        worker.start()
        try:
            yield
        finally:
            if session.remember and not job.cancel.is_set() and not session.expired():
                session.park()
            else:
                session.closed.set()
            host.shutdown()
            worker.join()
            session.active_job = None
            server.current = None
            path.unlink(missing_ok=True)
