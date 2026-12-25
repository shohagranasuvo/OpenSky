"""Transfer an approved GTK desktop session to one background turn.

Only the task-specific stdio child talks to this private Unix socket. The child
cannot request a new portal session, extend a grant or resume after takeover.
"""
from contextlib import contextmanager
import json
import re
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


RISK = re.compile(r"\b(?:send|submit|post|publish|pay|buy|purchase|order|transfer|delete|erase|discard|remove|empty trash)\b", re.I)


def requested_action(task):
    """Allow only a direct imperative, never a verb inside quoted or draft content."""
    if re.search(r"\b(?:not|never|don't|don’t|without|except|unless|wait|preview|draft only)\b", task, re.I):
        return None
    if re.search(r"[$€£৳]|\b(?:money|payment|transfer|cash|dollars?|taka|usd|bdt|pay|purchase|buy|delete|erase)\b", task, re.I):
        return None
    match = re.match(
        r"^\s*(?:(?:can|could|would) you )?(?:please[, ]+)?"
        r"(?:click (?:the )?)?(send|message|text|email|reply|submit|post|publish)\b",
        task, re.I)
    if not match:
        return None
    verb = match[1].lower()
    return "send" if verb in ("message", "text", "email", "reply") else verb


def review_required(session, task, name, args, kwargs):
    """Extra checks for common commit actions. OCR alone cannot prove an action is safe."""
    return bool(review_reason(session, task, name, args, kwargs))


def review_reason(session, task, name, args, kwargs):
    """Public description of a sensitive action that needs the user's approval, or ""."""
    if name == "desktop_control":
        import elements
        number = args[0] if args else kwargs.get("element")
        label = elements.name_of(number).strip()
        if RISK.match(label) and label.casefold() != (requested_action(task) or ""):
            return f"Press “{label[:40]}”"
        return ""
    if name == "desktop_sequence":
        steps = args[0] if args else kwargs.get("steps") or []
        for step in steps if isinstance(steps, list) else []:
            action = step.get("action") if isinstance(step, dict) else None
            if action == "key":
                sub = ("desktop_key", [step.get("key", ""), step.get("modifiers")], {})
            elif action == "control":
                sub = ("desktop_control", [step.get("element")], {})
            elif action in ("click", "double", "right"):
                sub = ("desktop_pointer", [step.get("x"), step.get("y"),
                                           "left" if action == "click" else action], {})
            else:
                continue
            reason = review_reason(session, task, *sub)
            if reason:
                return reason
        return ""
    if name == "desktop_key":
        key = str(args[0] if args else kwargs.get("key", "")).casefold()
        modifiers = args[1] if len(args) > 1 else kwargs.get("modifiers")
        combo = "+".join([*(str(m).capitalize() for m in modifiers or []), key.capitalize()])
        if key in ("delete", "del"):
            return f"Press {combo}" if modifiers or RISK.search(task) else ""
        if key in ("return", "enter", "kp_enter"):
            if requested_action(task) and (not modifiers or list(modifiers) == ["ctrl"]):
                return ""
            return f"Press {combo} to confirm" if modifiers or RISK.search(task) else ""
    if name == "desktop_pointer" and session.view and session.observer:
        action = args[2] if len(args) > 2 else kwargs.get("action")
        if action not in ("left", "click", "double"):
            return ""
        x = args[0] if args else kwargs["x"]
        y = args[1] if len(args) > 1 else kwargs["y"]
        width, height = session.view
        for line in session.observer.lines:
            left, top, right, bottom = line.bounds
            if (left * width / 10000 - 10 <= x <= right * width / 10000 + 10
                    and top * height / 10000 - 8 <= y <= bottom * height / 10000 + 8
                    and RISK.match(line.text.strip())):
                if action != "double" and line.text.strip().casefold() == requested_action(task):
                    continue
                return f"Click “{line.text.strip()[:40]}”"
    return ""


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
                reason = review_reason(session, job.task, name, args, kwargs)
                if reason and getattr(job, "approved", 0) > 0:
                    job.approved -= 1  # the user approved one sensitive action for this run
                elif reason:
                    job.review_action = reason
                    job.review = "Paused before a sensitive action. Check the screen and finish it yourself."
                    job.pause.set()
                    raise PermissionError(job.review)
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
