"""An OpenAI-compatible model server that plays a script: stands in for a model on an online GPU."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "server-password-2468"


class FakeServer:
    """Models: "sees" reads pictures and plans, "blind" does not. `steps` are the planner's turns."""
    def __init__(self, steps=()):
        self.steps, self.turns, self.pictures, self.keys = list(steps), 0, 0, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status, body, kind="application/json"):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.end_headers()
                self.wfile.write(body.encode())

            def allowed(self):
                outer.keys.append(self.headers.get("Authorization", ""))
                if outer.keys[-1] == "Bearer " + KEY:
                    return True
                self.reply(401, json.dumps({"error": {"message": "Unauthorized"}}))
                return False

            def do_GET(self):
                if self.path != "/v1/models":
                    self.reply(200, "<html>tunnel</html>", "text/html")
                elif self.allowed():
                    self.reply(200, json.dumps({"object": "list", "data": [{"id": "sees"}, {"id": "blind"}]}))

            def do_POST(self):
                ask = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self.allowed():
                    return
                seen = "image_url" in json.dumps(ask["messages"])
                outer.pictures += seen
                if ask["model"] == "blind" and seen:
                    self.reply(400, json.dumps({"error": {"message": "blind is not a multimodal model"}}))
                elif not ask.get("stream"):
                    self.reply(200, json.dumps({"choices": [{"message": {"content": "Red."}}]}))
                else:
                    words = outer.steps[min(outer.turns, len(outer.steps) - 1)]
                    outer.turns += 1
                    self.reply(200, "".join("data: " + json.dumps(part) + "\n\n" for part in (
                        {"choices": [{"delta": {"content": words + "\n"}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}))
                        + "data: [DONE]\n\n", "text/event-stream")

            def log_message(self, *_):
                pass
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()
