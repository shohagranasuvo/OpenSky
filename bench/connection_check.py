"""Settings > AI connection in a nested headless GNOME, in every state, with made-up accounts and keys.

    bench/isolated.sh bench/connection_check.py [light]
"""
import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "bench"), str(ROOT)]
import nested  # noqa: E402
from fake_server import KEY, FakeServer  # noqa: E402

THEME = "light" if "light" in sys.argv else "dark"
out = ROOT / "bench/results/connection" / THEME
out.mkdir(parents=True, exist_ok=True)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  {detail}" if not ok else ""), flush=True)


def main():
    shell = nested.Shell(out / "shell.log", settings={("org/gnome/desktop/interface", "color-scheme"): f"'prefer-{THEME}'"})
    os.environ.update(WAYLAND_DISPLAY=nested.DISPLAY, GDK_BACKEND="wayland", GSETTINGS_BACKEND="keyfile",
                      XDG_CONFIG_HOME=str(Path(shell.home) / "config"))
    os.environ.pop("DISPLAY", None)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk
    import connections
    import fastdrive
    from connections import Check, SignIn
    store = {}
    now = time.time()
    person = {"kind": "chatgpt", "email": "maya@example.com", "workspace": "Example Studio", "plan": "Team", "blocked": "",
              "credits": "", "windows": [("5-hour limit", 34, now + 7200), ("Weekly limit", 92, now + 300000)]}
    models = {"openai": ("gpt-6-luna", "gpt-6.3-astra"), "anthropic": ("claude-haiku-5-5", "claude-sonnet-5-5")}

    server = FakeServer()
    real = {name: getattr(connections, name) for name in ("check_key", "test_key")}

    def fake_check(vendor, key):
        if vendor == connections.SERVER:
            return real["check_key"](vendor, key)
        time.sleep(.3)
        if vendor in connections.LOCAL:
            return Check("ok", "Running", "1 model. Nothing leaves this computer.", ("qwen3-vl:8b",)) if vendor == "ollama" else \
                Check("none", "Not running", "Start LM Studio on this computer to use its models.")
        if not key:
            return Check("none", "Not set")
        if "bad" in key:
            return connections.problem(vendor, 401, {})
        return Check("ok", "Key accepted", "", models.get(vendor, ("model-one",)))
    replaced = [patch.object(connections, "read_account", lambda refresh=False: dict(person)),
                patch.object(connections, "check_key", fake_check),
                patch.object(connections, "test_key", lambda vendor, key, model: real["test_key"](vendor, key, model)
                             if vendor == connections.SERVER else Check("ok", "Working", f"{model} answered in 0.8 s.")
                             if vendor != "deepseek" else connections.problem(vendor, 402, {})),
                patch.object(fastdrive, "load_key", lambda vendor: store.get(vendor, "")),
                patch.object(fastdrive, "save_key", store.__setitem__),
                patch.object(fastdrive, "clear_key", lambda vendor: store.pop(vendor, None)),
                patch.object(connections, "open_page", lambda *_: None)]
    for item in replaced:
        item.start()
    import voice_window
    app = Gtk.Application(application_id="org.opensky.Voice")
    state = {}

    def on_main(function, *args):
        done, box = threading.Event(), []
        GLib.idle_add(lambda: (box.append(function(*args)), done.set(), False)[2])
        done.wait(10)
        return box[0] if box else None

    def scenario():
        session = nested.NestedSession()
        session.start()

        def shot(name):
            time.sleep(.7)
            session.screenshot()
            (out / f"{name}.jpg").write_bytes(session.capture.picture()[0])
        panel = state["panel"]
        time.sleep(2)
        dot = lambda: panel.planner_dot.get_css_classes()
        check("the main window shows a working account", "ready" in dot() and not panel.connection_notice.get_visible(), dot())
        on_main(panel.overlay_notice.set_visible, False)
        shot("0-main")
        store.update(openai="sk-good-openai-4321", deepseek="sk-good-deep-8765", gemini="bad-gemini-key-0000")
        on_main(panel.open_settings)
        time.sleep(1.2)
        page = panel.settings_window.connection
        scroll = lambda where: on_main(lambda: page.page.get_ancestor(Gtk.ScrolledWindow).get_vadjustment().set_value(where))
        shot("1-account")
        on_main(page.account.choose)
        shot("2-change-account")
        on_main(lambda: (page.account.ways.set_visible(False), SignIn.publish("waiting", "Open the page, sign in with the account you want, and enter this code.")))
        on_main(lambda: (setattr(SignIn, "code", "N758-R0FSI"), setattr(SignIn, "link", "https://example.com"), page.account.refresh()))
        shot("3-code")
        on_main(SignIn.cancel)
        check("cancelling keeps the account", SignIn.state[0] == "in" and "maya" in page.account.name.get_text())
        words = {v: page.rows[v].chip.words.get_text() for v in page.rows}
        check("each key shows its state", (words["openai"], words["gemini"], words["anthropic"], words["ollama"]) ==
              ("Key accepted", "Key rejected", "Not set", "Running"), words)
        rows = page.rows

        def saves(vendor, key):
            on_main(rows[vendor].open, True)
            on_main(rows[vendor].entry.set_text, key)
            on_main(rows[vendor].save)
            time.sleep(.8)
        saves("anthropic", "a-bad-key-for-anthropic")
        check("a rejected key is not saved", "anthropic" not in store and "Not saved" in rows["anthropic"].words.get_text())
        scroll(420)
        shot("4-rejected")
        saves("anthropic", "good-anthropic-key-9876")
        check("a good key is saved and its models are offered", store.get("anthropic") and len(rows["anthropic"].names) == 2, rows["anthropic"].names)
        on_main(rows["anthropic"].pick.set_selected, rows["anthropic"].names.index("claude-sonnet-5-5"))
        check("picking a model for an unused key changes nothing yet", fastdrive.settings()["provider"] == "")
        on_main(rows["anthropic"].use)
        check("Use plans with that model", fastdrive.settings()["provider"] == "anthropic:claude-sonnet-5-5", fastdrive.settings())
        on_main(rows["anthropic"].pick.set_selected, rows["anthropic"].names.index("claude-haiku-5-5"))
        check("then another model takes over at once", fastdrive.settings()["provider"] == "anthropic:claude-haiku-5-5")
        on_main(page.check_now)
        time.sleep(.8)
        check("Check now proves it", page.now_chip.words.get_text() == "Working", page.now_chip.words.get_text())
        shot("5-key-in-use")
        on_main(lambda: connections.Keys.test("deepseek", "deepseek-flash"))
        scroll(620)
        shot("6-keys")
        check("no credit is seen by a test", rows["deepseek"].chip.words.get_text() == "Out of credit")
        scroll(5000)
        shot("7-local")
        scroll(0)
        shot("8-top")
        check("the main window names the model", "haiku" in panel.planner_link.get_label().lower(), panel.planner_link.get_label())
        own = rows[connections.SERVER]
        chip = lambda: own.chip.words.get_text()

        def connect(address, key=""):
            on_main(own.open, True)
            on_main(own.address.set_text, address)
            on_main(own.entry.set_text, key)
            on_main(own.save)
            time.sleep(1)
            return own.words.get_text()
        words = connect("http://gpu.example.com")
        check("an unencrypted address is refused", "https://" in words and not own.ready(), words)
        words = connect(server.address, "wrong-password")
        check("a wrong password is not saved", "another key" in words and connections.SERVER not in store, words)
        scroll(1010)
        shot("12-server-refused")
        words = connect(server.address, KEY)
        check("the server is found, also without /v1", fastdrive.settings()["server"] == server.address + "/v1" and
              own.names == ["blind", "sees"], (words, own.names))
        on_main(own.pick.set_selected, 0)
        on_main(own.test.emit, "clicked")
        time.sleep(1)
        check("a model that cannot see is found out", chip() == "Cannot see images", chip())
        shot("13-server-blind")
        on_main(own.pick.set_selected, 1)
        on_main(own.use)
        on_main(own.test.emit, "clicked")
        time.sleep(1)
        check("a model that sees works", chip() == "Working" and fastdrive.settings()["provider"] == "openai-compatible:sees", chip())
        shot("14-server-in-use")
        connect(server.address.replace("127.0.0.1", "localhost"))
        check("another host never gets the saved key", server.keys[-1] == "" and store.get(connections.SERVER) == KEY, server.keys[-2:])
        server.close()
        on_main(connections.Keys.check, connections.SERVER)
        time.sleep(1)
        check("a stopped server is announced", chip() == "Not reachable" and panel.connection_notice.get_visible(), chip())
        on_main(connections.Keys.remove, connections.SERVER)
        time.sleep(.6)
        check("removing it forgets address and key", not own.ready() and connections.SERVER not in store)
        on_main(lambda: fastdrive.save_settings(provider="anthropic:claude-haiku-5-5"))
        on_main(connections.Keys.remove, "anthropic")
        time.sleep(.6)
        on_main(panel.settings_window.window.close)
        check("a missing key is announced", panel.connection_notice.get_visible() and "bad" not in store, panel.connection_notice.words.get_text())
        shot("9-notice")
        on_main(lambda: (fastdrive.save_settings(provider=""), person.update(kind=""), SignIn.check()))
        time.sleep(.8)
        check("signed out is announced with Sign in", panel.connection_notice.sign_in.get_visible())
        shot("10-signed-out")
        on_main(panel.open_settings)
        shot("11-signed-out-page")
        before = len(connections.Keys.listeners), len(SignIn.listeners)
        on_main(panel.settings_window.window.close)
        time.sleep(.3)
        after = len(connections.Keys.listeners), len(SignIn.listeners)
        check("a closed page stops listening", after == (before[0] - 1, before[1] - 1), (before, after))
        session.close()

    def run():
        try:
            scenario()
        except Exception as error:
            check("scenario", False, repr(error))
        GLib.idle_add(lambda: (app.release(), app.quit(), False)[2])

    def activate(application):
        fastdrive.save_settings(onboarded=True)
        state["panel"] = voice_window.Panel(application)
        application.hold()
        state["panel"].window.present()
        threading.Thread(target=run, daemon=True).start()
    app.connect("activate", activate)
    try:
        app.run(None)
    finally:
        shell.close()
    print(f"SUMMARY {sum(results)}/{len(results)} passed -> {out}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
