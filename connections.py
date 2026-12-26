"""Which AI account or key OpenSky plans with, and whether it works right now.

ChatGPT: Codex's own `app-server` answers who is signed in, how much of the plan is used, and does
the sign-in. OpenSky never reads Codex's credential files. The account in use stays signed in until
another one is complete, so changing account can be cancelled.
API keys: `check` asks the vendor about the key without using a model (free). `test` sends one tiny
request, the only way to know that the account behind a key has credit. A key goes to its own
vendor and nowhere else, and no message shown here contains one.
"""
import json
import os
import queue
import re
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zlib
from base64 import b64encode
from contextlib import suppress
from typing import NamedTuple
from urllib.parse import urlsplit

from gi.repository import Gio, GLib

import antigravity
import fastdrive
from fastdrive import SERVER

NAMES = {"chatgpt": "ChatGPT", "antigravity": "Antigravity", "anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Google Gemini",
         "openrouter": "OpenRouter", "deepseek": "DeepSeek", "ollama": "Ollama", "lmstudio": "LM Studio",
         SERVER: "Your server"}
LOCAL = {"ollama": "http://127.0.0.1:11434/v1", "lmstudio": "http://127.0.0.1:1234/v1"}
BASE = {"anthropic": "https://api.anthropic.com/v1", "openai": "https://api.openai.com/v1",
        "gemini": "https://generativelanguage.googleapis.com/v1beta", "openrouter": "https://openrouter.ai/api/v1",
        "deepseek": "https://api.deepseek.com", **LOCAL}
# Services that speak the same language as an own server.
SERVICES = (("Your own server, such as an online GPU", ""), ("NVIDIA NIM", "https://integrate.api.nvidia.com/v1"),
            ("Groq", "https://api.groq.com/openai/v1"), ("Hugging Face", "https://router.huggingface.co/v1"),
            ("Mistral", "https://api.mistral.ai/v1"))
KEY_PAGES = {"anthropic": "https://console.anthropic.com/settings/keys", "openai": "https://platform.openai.com/api-keys",
             "gemini": "https://aistudio.google.com/apikey", "openrouter": "https://openrouter.ai/settings/keys",
             "deepseek": "https://platform.deepseek.com/api_keys", "ollama": "https://ollama.com/download",
             "lmstudio": "https://lmstudio.ai"}
NOT_PLANNERS = re.compile(r"embed|tts|whisper|dall-e|image|moderation|realtime|audio|transcri|sora|aqa|veo|imagen", re.I)
PLANS = {"prolite": "Pro Lite", "promax": "Pro Max", "edu": "Edu", "self_serve_business_prolite": "Business",
         "self_serve_business_usage_based": "Business", "ent26": "Enterprise", "enterprise_cbp_automation": "Enterprise",
         "enterprise_cbp_usage_based": "Enterprise", "unknown": ""}


class Check(NamedTuple):
    """state: "none" (not set up), "checking", "ok", "warn" (works in part or not now), "bad", "offline"."""
    state: str
    title: str
    detail: str = ""
    models: tuple = ()


def later(function, *args):
    GLib.idle_add(lambda: (function(*args), False)[1])


def background(function, *args):
    threading.Thread(target=function, args=args, daemon=True, name="opensky-connection").start()


# ---------------------------------------------------------------- API keys and local servers

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None                             # a key never follows a redirect to another address


_opener = urllib.request.build_opener(_NoRedirect)


def _headers(vendor, key):
    if vendor == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if vendor == "gemini":
        return {"x-goog-api-key": key}
    return {"Authorization": "Bearer " + key} if key else {}


def request(vendor, path, key="", body=None, timeout=15, base=""):
    """(status, parsed answer). Raises OSError when the vendor cannot be reached."""
    data = json.dumps(body).encode() if body is not None else None
    ask = urllib.request.Request((base or BASE.get(vendor) or fastdrive.settings()["server"]) + path, data=data, headers={
        "User-Agent": "OpenSky/1", "Accept": "application/json", **({"Content-Type": "application/json"} if data else {}),
        **_headers(vendor, key)})
    try:
        with _opener.open(ask, timeout=timeout) as reply:
            status, raw = reply.status, reply.read(8_000_000)
    except urllib.error.HTTPError as error:
        with error:
            status, raw = error.code, error.read(100_000)
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, {}


def problem(vendor, status, answer, key=""):
    """Turn a vendor's refusal into a state and plain words."""
    name = NAMES[vendor]
    if isinstance(answer, list):                # Gemini wraps some errors in a list
        answer = answer[0] if answer else {}
    error = answer.get("error") if isinstance(answer, dict) else None
    raw = json.dumps(error or answer).lower()
    words = str((error.get("message") if isinstance(error, dict) else error) or
                (answer.get("detail") if isinstance(answer, dict) else "") or "")
    if key:
        words = words.replace(key, "the key")
    words = " ".join(re.sub(r"\S*\*{3,}\S*", "the key", words).split())[:180]
    if status == 402 or re.search(r"insufficient_quota|credit balance is too low|insufficient (balance|credit)|billing_not_active", raw):
        return Check("bad", "Out of credit", f"{name} knows this key, but its account has no credit left. Add credit there, then test again.")
    if vendor == SERVER:
        if status == 401:
            return Check("bad", "Key rejected", "The server wants another key or password.")
        if status >= 500:
            return Check("bad", "Server not ready", "The address answers, but the model server behind it does not. "
                                                    "An online GPU may have stopped: start it again.")
    if status == 401 or "api_key_invalid" in raw or "invalid_api_key" in raw or "authentication_error" in raw:
        return Check("bad", "Key rejected", f"{name} does not accept this key. It may be mistyped, deleted or expired.")
    if status == 404 or "model_not_found" in raw:
        return Check("warn", "Model not available", f"The key works, but not with this model. Pick another one. {words}".strip())
    if status == 403:
        return Check("bad", "Not allowed", f"{name} knows this key but refuses this use. {words}".strip())
    if status == 429:
        return Check("warn", "Limit reached", f"{name} asks to wait before the next request. {words}".strip())
    if status >= 500:
        return Check("warn", f"{name} has a problem", "Their service did not answer properly. Try again in a few minutes.")
    return Check("bad", "Did not work", words or f"{name} answered with error {status}.")


def _offline(vendor):
    if vendor == SERVER:
        return Check("bad", "Not reachable", "Nothing answers at this address. An online GPU stops after some hours: "
                                             "start it again, and paste the new address if it changed.")
    return Check("offline", "No connection", f"Could not reach {NAMES[vendor]}. Check your internet connection.")


def model_list(vendor, answer):
    names = []
    for item in answer.get("models" if vendor == "gemini" else "data") or []:
        if vendor == "gemini" and "generateContent" not in item.get("supportedGenerationMethods", ["generateContent"]):
            continue
        name = str(item.get("name" if vendor == "gemini" else "id") or "").removeprefix("models/")
        if name and not NOT_PLANNERS.search(name) and fastdrive.SPEC.fullmatch(f"{vendor}:{name}"):
            names.append(name)
    return tuple(sorted(set(names), key=str.casefold))


def check_key(vendor, key):
    """Ask the vendor about the key. Uses no model and costs nothing."""
    try:
        if vendor == SERVER:
            return check_server(fastdrive.settings()["server"], key)
        if vendor in LOCAL:
            return check_local(vendor)
        if not key:
            return Check("none", "Not set", "")
        detail = ""
        if vendor == "openrouter":              # its model list is public, so it proves nothing about a key
            status, answer = request(vendor, "/key", key)
            if status != 200:
                return problem(vendor, status, answer, key)
            info = answer.get("data") or {}
            left = info.get("limit_remaining")
            if isinstance(left, (int, float)):
                if left <= 0:
                    return Check("bad", "Out of credit", "This key has reached its spending limit at OpenRouter.")
                detail = f"${left:,.2f} left on this key."
        elif vendor == "deepseek":
            status, answer = request(vendor, "/user/balance", key)
            if status != 200:
                return problem(vendor, status, answer, key)
            if answer.get("is_available") is False:
                return problem(vendor, 402, {})
            funds = (answer.get("balance_infos") or [{}])[0]
            if funds.get("total_balance"):
                detail = f"{funds['total_balance']} {funds.get('currency', '')} left."
        status, answer = request(vendor, "/models" + {"gemini": "?pageSize=1000", "anthropic": "?limit=1000"}.get(vendor, ""), key)
        if status == 403 and vendor == "openai":   # a restricted key may plan without listing models
            return Check("ok", "Key accepted", "A restricted key: it cannot list models. Test it to be sure.")
        if status != 200:
            return problem(vendor, status, answer, key)
        return Check("ok", "Key accepted", detail, model_list(vendor, answer))
    except (OSError, ValueError):
        return _offline(vendor)


def clean_address(words):
    """An address as people paste it, made ready to use. Raises ValueError in plain words."""
    words = words.strip()
    if words and "://" not in words:
        words = ("http://" if re.match(r"(localhost|127\.0\.0\.1)(:|/|$)", words) else "https://") + words
    words = re.sub(r"/(chat/completions|models)/?$", "", words).rstrip("/")
    if words.startswith("http://") and not fastdrive.valid_server(words):
        raise ValueError("Use the https:// address. With http:// anyone on the way could see your screen.")
    if not fastdrive.valid_server(words):
        raise ValueError("Paste the server's address, for example https://name.trycloudflare.com/v1")
    return words


def find_server(address, key):
    """(address that answers, Check). People often leave out the /v1 at the end."""
    found = check_server(address, key)
    if found.title == "Not an AI server" and not address.endswith("/v1"):
        longer = check_server(address + "/v1", key)
        if longer.title != "Not an AI server":
            return address + "/v1", longer
    return address, found


def check_server(address, key):
    if not address:
        return Check("none", "Not set")
    try:
        status, answer = request(SERVER, "/models", key, base=address, timeout=20)
    except (OSError, ValueError):
        return _offline(SERVER)
    if status == 200 and isinstance(answer, dict) and isinstance(answer.get("data"), list):
        models = model_list(SERVER, answer)
        if not models:
            return Check("warn", "No models", "The server runs but has no model yet.")
        return Check("ok", "Server found", f"{len(models)} model{'s' if len(models) != 1 else ''}. Choose one and test it.", models)
    if status in (200, 404, 405) or 300 <= status < 400:
        return Check("bad", "Not an AI server", "Something answers here, but not with an OpenAI-compatible interface.")
    return problem(SERVER, status, answer, key)


def check_local(vendor):
    try:
        status, answer = request(vendor, "/models", timeout=3)
    except (OSError, ValueError):
        return Check("none", "Not running", f"Start {NAMES[vendor]} on this computer to use its models. No key, nothing leaves this computer.")
    if status != 200:
        return problem(vendor, status, answer)
    models = model_list(vendor, answer)
    if not models:
        return Check("warn", "No models", f"{NAMES[vendor]} is running but has no model yet.")
    return Check("ok", "Running", f"{len(models)} model{'s' if len(models) != 1 else ''}. Nothing leaves this computer.", models)


def red_square():
    """A small red PNG: a model that names its colour can see."""
    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    pixels = zlib.compress((b"\0" + b"\xff\0\0" * 128) * 128)
    raw = b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 128, 128, 8, 2, 0, 0, 0)) + part(b"IDAT", pixels) + part(b"IEND", b"")
    return "data:image/png;base64," + b64encode(raw).decode()


def test_eyes(vendor, key, model):
    """For servers that may run any model: one small picture, because planning needs screenshots."""
    body = {"model": model, "max_tokens": 400, "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": red_square()}},
        {"type": "text", "text": "Which colour fills this picture? Answer with one word."}]}]}
    started = time.monotonic()
    try:
        status, answer = request(vendor, "/chat/completions", key, body, timeout=120)
    except (OSError, ValueError):
        return _offline(vendor)
    blind = Check("bad", "Cannot see images", f"{model} answers, but does not read screenshots. Choose a vision model.")
    if status != 200 or not isinstance(answer, dict) or answer.get("error"):
        raw = json.dumps(answer).lower()
        if status in (400, 415, 422, 500) and re.search(r"image|vision|multimodal|mmproj|content must be a string|str_type", raw):
            return blind
        return problem(vendor, status if status != 200 else 500, answer, key)
    message = ((answer.get("choices") or [{}])[0] or {}).get("message") or {}
    words = " ".join(str(message.get(name) or "") for name in ("content", "reasoning_content", "reasoning")).lower()
    took = time.monotonic() - started
    if not words.strip():
        return Check("warn", "Empty answer", f"{model} answered without words. Try another model.")
    if not re.search(r"\bred\b|#ff0000|scarlet|crimson", words):
        return blind
    if took > 12:
        return Check("warn", "Works, but slow", f"{model} needed {took:.0f} s for one picture. A task takes many.")
    return Check("ok", "Working", f"{model} sees pictures and answered in {took:.1f} s.")


def test_key(vendor, key, model):
    """One tiny real request: proves key, credit and model together."""
    if vendor == SERVER or vendor in LOCAL:
        return test_eyes(vendor, key, model)
    hello = "Reply with OK."
    chat = {"model": model, "messages": [{"role": "user", "content": hello}]}
    path, body = {
        "anthropic": ("/messages", dict(chat, max_tokens=8)),
        "openai": ("/responses", {"model": model, "input": hello, "max_output_tokens": 16}),
        "gemini": (f"/models/{model}:generateContent", {"contents": [{"parts": [{"text": hello}]}],
                                                        "generationConfig": {"maxOutputTokens": 8}}),
    }.get(vendor, ("/chat/completions", dict(chat, max_tokens=16)))
    started = time.monotonic()
    try:
        status, answer = request(vendor, path, key, body, timeout=40)
    except (OSError, ValueError):
        return _offline(vendor)
    if status != 200 or (isinstance(answer, dict) and answer.get("error")):
        return problem(vendor, status if status != 200 else 500, answer, key)
    return Check("ok", "Working", f"{model} answered in {time.monotonic() - started:.1f} s.")


# ---------------------------------------------------------------- Codex

class CodexError(RuntimeError):
    pass


class Codex:
    """A short conversation with `codex app-server` over its standard input and output."""
    def __init__(self, notice=None):
        binary = fastdrive.codex_binary()
        if not binary:
            raise CodexError("missing")
        env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k not in ("OPENAI_BASE_URL", "RUST_LOG")}
        self.notice, self.count, self.answers = notice, 0, queue.Queue()
        try:
            self.process = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, env=env, start_new_session=True)
        except OSError as error:
            raise CodexError(str(error)) from error
        threading.Thread(target=self._read, daemon=True, name="opensky-codex").start()
        try:
            self.call("initialize", {"clientInfo": {"name": "opensky", "title": "OpenSky", "version": "1"}})
            self._send({"method": "initialized"})
        except CodexError:
            self.close()
            raise

    def _read(self):
        for line in self.process.stdout:
            with suppress(ValueError):
                message = json.loads(line)
                if "id" in message and "method" not in message:
                    self.answers.put(message)
                elif self.notice and "method" in message:
                    self.notice(message["method"], message.get("params") or {})
        self.process.stdout.close()
        self.answers.put(None)
        if self.notice:
            self.notice("closed", {})

    def _send(self, message):
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise CodexError("Codex stopped.") from error

    def call(self, method, params=None, timeout=20):
        self.count += 1
        self._send({"id": self.count, "method": method, **({} if params is None else {"params": params})})
        end = time.monotonic() + timeout
        while True:
            try:
                answer = self.answers.get(timeout=max(.01, end - time.monotonic()))
            except queue.Empty:
                raise CodexError("Codex did not answer.") from None
            if answer is None:
                raise CodexError("Codex stopped.")
            if answer.get("id") == self.count:
                if "error" in answer:
                    raise CodexError(str(answer["error"].get("message") or "Codex refused.")[:200])
                return answer.get("result") or {}

    def close(self):
        with suppress(OSError):
            self.process.terminate()
        try:
            self.process.wait(3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        with suppress(OSError):
            self.process.stdin.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _span(minutes):
    if not minutes:
        return "Usage"
    if minutes >= 10080:
        return "Weekly limit" if minutes < 20160 else "Monthly limit"
    return f"{round(minutes / 60)}-hour limit" if minutes < 1440 else f"{round(minutes / 1440)}-day limit"


def when(stamp, now=None):
    if not stamp:
        return ""
    moment, now = time.localtime(stamp), now or time.time()
    return time.strftime("%H:%M" if stamp - now < 86400 else "%a %d %b, %H:%M", moment)


def describe(account, limits):
    """The account as the interface shows it, from Codex's two answers."""
    person = account.get("account") or {}
    kind = person.get("type") or ""
    if not kind:
        return {"kind": ""}
    plan = person.get("planType") or ""
    found = {"kind": kind, "email": person.get("email") or "", "workspace": person.get("workspaceName") or "",
             "plan": PLANS.get(plan, plan.replace("_", " ").title()), "windows": [], "blocked": "", "credits": ""}
    rates = limits.get("rateLimits") or {}
    for name in ("primary", "secondary"):
        if window := rates.get(name):
            found["windows"].append((_span(window.get("windowDurationMins")), min(100, max(0, window.get("usedPercent", 0))),
                                     window.get("resetsAt") or 0))
    credits = rates.get("credits") or {}
    paid = credits.get("unlimited") or credits.get("hasCredits")
    if credits.get("hasCredits") and credits.get("balance"):
        found["credits"] = str(credits["balance"])
    full = [w for w in found["windows"] if w[1] >= 100]
    reached = rates.get("rateLimitReachedType") or ""
    if limits.get("ordinaryUsageAllowed") is False and not paid or reached or rates.get("spendControlReached") or (full and not paid):
        ends = max((w[2] for w in full), default=0)
        found["blocked"] = ("The workspace has no credits left. Ask its owner, or use another account." if "credits" in reached else
                            f"The plan's limit is used up until {when(ends)}." if ends else "The plan's limit is used up.")
    return found


def read_account(refresh=False):
    """{"kind": "chatgpt" | "apiKey" | "" (signed out), ...}. Raises CodexError."""
    with Codex() as codex:
        account = codex.call("account/read", {"refreshToken": bool(refresh)}, 30)
        limits = {}
        if (account.get("account") or {}).get("type") == "chatgpt":
            with suppress(CodexError):
                limits = codex.call("account/rateLimits/read", None, 15)
        return describe(account, limits)


PRIVATE = (("brave", "--incognito"), ("chrom", "--incognito"), ("vivaldi", "--incognito"), ("edge", "--inprivate"),
           ("opera", "--private"), ("firefox", "--private-window"), ("librewolf", "--private-window"))


def private_browser():
    """The command that opens a private window of the default browser, or [] when it is unknown."""
    app = Gio.AppInfo.get_default_for_uri_scheme("https")
    if not app:
        return []
    command = [word for word in GLib.shell_parse_argv(app.get_commandline() or app.get_executable())[1]
               if not word.startswith("%") and word != "@@u" and word != "@@"]
    for name, flag in PRIVATE:
        if any(name in word.lower() for word in command):
            return [*command, flag]
    return []


def open_page(address, private=False):
    if private and (command := private_browser()):
        with suppress(OSError):
            subprocess.Popen([*command, address], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return
    with suppress(GLib.Error):
        Gio.AppInfo.launch_default_for_uri(address, None)


class SignIn:
    """The ChatGPT account, one sign-in at a time, shared by every window.

    States: checking, in, out, waiting (a sign-in is open), missing (no Codex), error."""
    LIMIT = 900
    listeners = []
    state = ("checking", "Checking ChatGPT sign-in…")
    account = {}
    link = code = ""                            # what the user needs while a sign-in is open
    private = False
    turn = 0                                    # an older sign-in or lookup never reports over a newer one
    codex = login = None

    @classmethod
    def publish(cls, state, words, account=None):
        cls.state = (state, words)
        if account is not None:
            cls.account = account
        for listener in list(cls.listeners):
            listener(state, words)

    @classmethod
    def running(cls):
        return cls.state[0] == "waiting"

    @classmethod
    def _begin(cls):
        cls.turn += 1
        return cls.turn

    @classmethod
    def _report(cls, turn, *what):
        def show():
            if turn == cls.turn:
                cls.publish(*what)
        later(show)

    @classmethod
    def _look(cls, refresh=False):
        """(state, words, account)"""
        try:
            account = read_account(refresh)
        except CodexError as error:
            if str(error) == "missing":
                return "missing", "Codex is not installed. Install it, or use an API key.", {}
            return "error", f"Could not check the ChatGPT sign-in. {error}", cls.account
        if not account["kind"]:
            return "out", "ChatGPT is signed out.", {}
        if account["kind"] != "chatgpt":
            return "in", "Codex uses an API key, not a ChatGPT plan.", account
        return "in", account["blocked"] or "Signed in to ChatGPT.", account

    @classmethod
    def check(cls, refresh=False):
        """Look up the account without changing it."""
        if cls.running():
            return
        turn = cls._begin()
        background(lambda: cls._report(turn, *cls._look(refresh)))

    @classmethod
    def start(cls, code=False, private=False):
        """Sign in, or change the account. The current one stays until the new one is complete."""
        if cls.running():
            return
        turn = cls._begin()
        cls.link = cls.code = ""
        cls.private = private
        cls.publish("waiting", "Preparing the sign-in…")
        background(cls._sign_in, turn, code, private)

    @classmethod
    def _sign_in(cls, turn, code, private):
        done, result = threading.Event(), {}

        def notice(method, params):
            if method == "closed" or (method == "account/login/completed" and params.get("loginId") == result.get("id")):
                result.setdefault("success", bool(params.get("success")))
                done.set()
        codex = None
        try:
            codex = Codex(notice)
            answer = codex.call("account/login/start", {"type": "chatgptDeviceCode" if code else "chatgpt"}, 40)
            result["id"] = answer.get("loginId")
            if turn != cls.turn:
                return
            cls.codex, cls.login = codex, result["id"]
            cls.link, cls.code = answer.get("authUrl") or answer.get("verificationUrl") or "", answer.get("userCode") or ""
            cls._report(turn, "waiting", "Open the page, sign in with the account you want, and enter this code." if code else
                        "Finish signing in on the page that just opened. Choose the account you want there.")
            if not code:
                open_page(cls.link, private)
            done.wait(cls.LIMIT)
            if turn != cls.turn:
                return                          # cancelled: cancel() already said so
            if result.get("success"):
                fastdrive.BRAIN.renew()         # the next task starts a planner with the new account
                cls._report(turn, *cls._look())
            else:
                state, words, account = cls._look()
                cls._report(turn, state, "The sign-in did not finish. " + (
                    "You are still signed in with the earlier account." if state == "in" else "Try again."), account)
        except CodexError as error:
            words = "Codex is not installed. Use an API key instead." if str(error) == "missing" else \
                f"The sign-in could not start. {error}"
            cls._report(turn, "missing" if str(error) == "missing" else "in" if cls.account.get("kind") else "out", words)
        finally:
            if cls.codex is codex:
                cls.codex = cls.login = None
                cls.link = cls.code = ""
            if codex:
                codex.close()

    @classmethod
    def cancel(cls):
        if not cls.running():
            return
        cls._begin()
        codex, cls.codex = cls.codex, None
        if codex:
            background(codex.close)             # ends the page's listener; nothing was changed
        cls.publish("in" if cls.account.get("kind") else "out",
                    "Cancelled. You are still signed in with this account." if cls.account.get("kind") else "Sign-in cancelled.")

    @classmethod
    def sign_out(cls):
        if cls.running():
            return
        turn = cls._begin()
        cls.publish("checking", "Signing out…")

        def work():
            try:
                with Codex() as codex:
                    codex.call("account/logout")
            except CodexError as error:
                cls._report(turn, "error", f"Could not sign out. {error}")
                return
            fastdrive.BRAIN.renew()
            cls._report(turn, *cls._look())
        background(work)


class Antigravity:
    """The Google account of the user's own `agy`, which signs in and keeps the account itself.

    States: checking, in, out, waiting (its sign-in page is open), missing, error."""
    LIMIT = 600
    listeners = []
    state = ("checking", "Checking the Antigravity sign-in…")
    person = ""
    models = {}                                 # model: (title, thinking levels)
    turn = 0
    process = None

    @classmethod
    def publish(cls, state, words, person="", models=None):
        cls.state, cls.person = (state, words), person
        if models is not None:
            cls.models = models or cls.models
        for listener in list(cls.listeners):
            listener()

    @classmethod
    def _work(cls, work, state, words):
        """Run `work()` in the background, then show the account unless something newer started."""
        cls.turn += 1
        turn = cls.turn
        cls.publish(state, words, cls.person)

        def body():
            trouble = work()
            found = antigravity.look()

            def show():
                if turn == cls.turn:
                    cls.publish(found[0], trouble if trouble and found[0] != "in" else found[1], *found[2:])
            later(show)
        background(body)

    @classmethod
    def check(cls):
        if cls.state[0] != "waiting":
            cls._work(lambda: "", "checking", "Checking the Antigravity sign-in…")

    @classmethod
    def sign_in(cls):
        """Google's own sign-in: `agy` opens the page and keeps the account. OpenSky sees neither."""
        def work():
            try:
                cls.process = subprocess.Popen([antigravity.binary(), "login"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL, env=antigravity.environment(), start_new_session=True)
                if cls.process.wait(cls.LIMIT) == 0:
                    return ""
            except subprocess.TimeoutExpired:
                cls.process.kill()
                cls.process.wait()
            except OSError:
                pass
            return "The sign-in did not finish. Try again, or run agy login in a terminal."
        if cls.state[0] != "waiting":
            cls._work(work, "waiting", "Finish signing in on Google's page in your browser.")

    @classmethod
    def cancel(cls):
        if cls.process and cls.process.poll() is None:
            cls.process.terminate()             # the sign-in ends, and the account is looked up again

    @classmethod
    def sign_out(cls):
        def work():
            with suppress(OSError):
                antigravity.ask("logout")
            return ""
        cls._work(work, "checking", "Signing out…")


def antigravity_check():
    state, words = Antigravity.state
    return {"in": Check("ok", "Connected", Antigravity.person), "out": Check("none", "Signed out", words),
            "missing": Check("none", "Not installed", words), "error": Check("offline", "Not checked", words),
            "waiting": Check("checking", "Signing in", words)}.get(state) or Check("checking", "Checking", "")


def chatgpt_check():
    """The ChatGPT account as a Check, like every other connection."""
    state, words = SignIn.state
    account = SignIn.account
    if state in ("checking", "waiting"):
        return Check("checking", "Checking" if state == "checking" else "Signing in", words)
    if state == "missing":
        return Check("none", "Codex missing", words)
    if state == "out":
        return Check("none", "Signed out", words)
    if state == "error":
        return Check("offline", "Not checked", words)
    if account.get("kind") != "chatgpt":
        return Check("warn", "API key", words)
    if account.get("blocked"):
        return Check("warn", "Limit reached", account["blocked"])
    return Check("ok", "Connected", words)


# ---------------------------------------------------------------- everything together

class Keys:
    """The saved keys' latest results. Listeners run on the main thread with the vendor's name."""
    results = {}
    hints = {}                                  # vendor: the key's last four characters
    listeners = []
    turns = {}

    @classmethod
    def publish(cls, vendor, result):
        cls.results[vendor] = result
        for listener in list(cls.listeners):
            listener(vendor)

    @classmethod
    def get(cls, vendor):
        return cls.results.get(vendor) or Check("none", "Not set" if vendor in fastdrive.KEYS else "Not checked")

    @classmethod
    def _run(cls, vendor, work):
        """Run `work(key)` in the background and show its result unless something newer started."""
        turn = cls.turns[vendor] = cls.turns.get(vendor, 0) + 1
        known = cls.get(vendor).models
        cls.publish(vendor, Check("checking", "Checking", "", known))

        def show(key, result):
            if cls.turns[vendor] == turn:
                cls.hints[vendor] = key[-4:] if len(key) > 12 else ""
                cls.publish(vendor, result if result.models else result._replace(models=known))

        def body():
            key = fastdrive.load_key(vendor) if vendor in fastdrive.KEYS else ""
            later(show, key, work(key))
        background(body)

    @classmethod
    def check(cls, vendor):
        cls._run(vendor, lambda key: check_key(vendor, key))

    @classmethod
    def test(cls, vendor, model):
        cls._run(vendor, lambda key: test_key(vendor, key, model) if key or vendor in LOCAL or vendor == SERVER else check_key(vendor, key))

    @classmethod
    def save(cls, vendor, key, done):
        """Check a pasted key, then store it. A rejected key never replaces the one that works.
        `done(saved, words)` runs on the main thread."""
        key = key.strip()

        def work():
            if not key or not key.isprintable() or len(key) > 400 or any(c.isspace() for c in key):
                later(done, False, "Paste the whole key without spaces.")
                return
            result = check_key(vendor, key)
            if result.title in ("Key rejected", "Not allowed"):
                later(done, False, "Not saved. " + result.detail)
                return
            try:
                fastdrive.save_key(vendor, key)
            except Exception as error:          # locked or missing keyring
                later(done, False, f"The keyring did not store it: {error}"[:200])
                return
            fastdrive.BRAIN.forget_keys()

            def show():
                cls.turns[vendor] = cls.turns.get(vendor, 0) + 1
                cls.hints[vendor] = key[-4:] if len(key) > 12 else ""
                cls.publish(vendor, result)
                done(True, "Saved in your keyring." + (" " + result.detail if result.state != "ok" else ""))
            later(show)
        background(work)

    @classmethod
    def save_server(cls, address, key, done):
        """Store an own server's address once something answers there. A saved key belongs to its
        address: with another host it is forgotten, never sent along."""
        try:
            address = clean_address(address)
        except ValueError as error:
            done(False, str(error))
            return
        key = key.strip()
        if key and (not key.isprintable() or len(key) > 400 or any(c.isspace() for c in key)):
            done(False, "Paste the whole key without spaces.")
            return

        def work():
            before = fastdrive.settings()["server"]
            same = urlsplit(before).netloc == urlsplit(address).netloc
            used = key or (fastdrive.load_key(SERVER) if same else "")
            final, result = find_server(address, used)
            if result.title in ("Not an AI server", "Key rejected", "Not reachable"):
                later(done, False, "Not saved. " + result.detail)
                return
            try:
                if key:
                    fastdrive.save_key(SERVER, key)
                elif not same:
                    fastdrive.clear_key(SERVER)
                fastdrive.save_settings(server=final)
            except Exception as error:
                later(done, False, f"Could not save it: {error}"[:200])
                return
            fastdrive.BRAIN.forget_keys()

            def show():
                cls.turns[SERVER] = cls.turns.get(SERVER, 0) + 1
                cls.hints[SERVER] = used[-4:] if len(used) > 12 else ""
                cls.publish(SERVER, result)
                done(True, "Saved. " + ("" if same or key or not before else "The earlier server's key was forgotten. ") + result.detail)
            later(show)
        background(work)

    @classmethod
    def remove(cls, *vendors):
        def work():
            if SERVER in vendors:
                fastdrive.save_settings(server="")
            for vendor in vendors:
                fastdrive.clear_key(vendor)
            fastdrive.BRAIN.forget_keys()

            def show():
                for vendor in vendors:
                    cls.turns[vendor] = cls.turns.get(vendor, 0) + 1
                    cls.hints.pop(vendor, None)
                    cls.publish(vendor, Check("none", "Not set"))
            later(show)
        background(work)


def active_vendor():
    choice = fastdrive.settings()
    return (choice["provider"] or fastdrive.DEFAULT_PROVIDER).split(":", 1)[0] if choice["engine"] == "fast" else "chatgpt"


def active():
    """(vendor, Check) for what the next task will use."""
    vendor = active_vendor()
    return vendor, chatgpt_check() if vendor == "chatgpt" else antigravity_check() if vendor == "antigravity" else Keys.get(vendor)


def check_active():
    vendor = active_vendor()
    SignIn.check() if vendor == "chatgpt" else Antigravity.check() if vendor == "antigravity" else Keys.check(vendor)
