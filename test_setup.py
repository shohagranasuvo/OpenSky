"""Offline input tests + live capability/handshake checks. No screen access or input."""
import asyncio
import io
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import server
from portal import Capture, Session, GLib, V, key_symbols


class Sandbox(Session):
    def __init__(self):
        self.path = "/test/portal/session"
        self.node = 42
        self.closed = threading.Event()
        self.paused = threading.Event()
        self.observer = self.guard = None
        self.started = self.last = time.monotonic()
        self.events = []
        self.logical = (1200, 800)
        self.view = None
        self.capture = Capture("videotestsrc is-live=true pattern=ball ! video/x-raw,width=1800,height=1200,framerate=3/1")
        self.native = self.capture.sample()[1]
        self.subscriptions = []
        self.fd = None

    def unlocked(self):
        return not self.closed.is_set()

    def call(self, interface, method, params=None, path=None):
        self.events.append((method, params.unpack()[2:] if params else None))


class Tests(unittest.TestCase):
    def setUp(self):
        self.session = server.current = Sandbox()

    def tearDown(self):
        server.desktop_stop()
        self.assertTrue(self.session.closed.is_set())

    def test_pointer(self):
        with self.assertRaises(PermissionError):
            server.desktop_pointer(1, 2, "left")
        self.session.screenshot()
        server.desktop_pointer(800, 534, "double")
        # The first move of a new pointer is sent twice: Mutter can drop it.
        self.assertEqual(len(self.session.events), 6)
        self.assertEqual(self.session.events[0], self.session.events[1])
        name, (node, x, y) = self.session.events[0]
        self.assertEqual((name, node), ("NotifyPointerMotionAbsolute", 42))
        self.assertAlmostEqual(x, 900, delta=1)
        self.assertAlmostEqual(y, 600, delta=2)
        self.assertEqual(self.session.events[-1], ("NotifyPointerButton", (272, 0)))
        server.desktop_scroll(-2)
        self.assertEqual(self.session.events[-1], ("NotifyPointerAxisDiscrete", (0, -2)))

    def test_rejected_position_requires_new_view(self):
        self.session.screenshot()
        with patch.object(self.session, "notify", side_effect=GLib.Error("Invalid position")) as notify:
            with self.assertRaisesRegex(ValueError, "fresh screenshot"):
                server.desktop_pointer(1077, 190, "left")
            self.assertEqual(notify.call_count, 1)
        self.assertIs(server.current, self.session)
        with self.assertRaises(PermissionError):
            server.desktop_pointer(1, 2, "left")
        self.assertEqual(self.session.events, [])
        server.desktop_screenshot()
        server.desktop_pointer(1, 2, "move")

    def test_fractional_scaling(self):
        self.session.logical = (1536, 960)
        self.session.native = (2560, 1600)
        self.session.view = (1600, 1000)
        x,y = self.session.point(800, 530)
        self.assertAlmostEqual(x, 1280.8)
        self.assertAlmostEqual(y, 848.8)

    def test_scaled_desktop_full_extent_and_drag(self):
        s = self.session
        s.logical, s.native, s.view = (1536, 960), (2560, 1600), (1600, 1000)
        position = [None, None]
        with patch.object(s, "delay"):
            for x, y in ((50, 80), (790, 529), (1510, 75), (80, 920), (1599, 999)):
                s.events.clear()
                s.pointer(x, y, "left")
                for method, args in s.events:
                    if method == "NotifyPointerMotionAbsolute":
                        self.assertTrue(0 <= args[1] < 1536 and 0 <= args[2] < 960)
                        position[:] = [args[1] * .6, args[2] * .6]
                    elif method == "NotifyPointerMotion":
                        position[0] += args[0]
                        position[1] += args[1]
                    elif method == "NotifyPointerButton" and args[1]:
                        self.assertAlmostEqual(position[0], (x + .5)*.96)
                        self.assertAlmostEqual(position[1], (y + .5)*.96)
            s.events.clear()
            s.pointer(1550, 880, "drag", 1250, 900)
            down = s.events.index(("NotifyPointerButton", (272, 1)))
            moves = s.events[down+1:-1]
            self.assertGreaterEqual(len(moves), 10)
            self.assertTrue(all(name == "NotifyPointerMotion" for name, args in moves))
            self.assertAlmostEqual(sum(args[0] for name,args in moves), -300*.96)
            self.assertEqual(s.events[-1], ("NotifyPointerButton", (272, 0)))

    def test_unicode_composition_and_chords(self):
        s = self.session
        with patch.object(s, "delay"):
            s.type_text("ব")
        downs = [args[0] for name, args in s.events if args[1] == 1]
        self.assertEqual(downs, [65507, 65505, ord("U"), ord("9"), ord("a"), ord("c"), 32])
        self.assertEqual(key_symbols("A", ["ctrl"]), key_symbols("a", ["ctrl"]))
        self.assertEqual(key_symbols("u", ["ctrl", "shift"])[-1], ord("U"))
        with self.assertRaises(ValueError):
            server.desktop_type("ব"*81)

    def test_preview_and_bounds(self):
        data, size = self.session.screenshot()
        self.assertEqual(Image.open(io.BytesIO(data)).size, size)
        self.assertEqual(size, (1600, 1067))
        self.assertEqual(server.desktop_screenshot()[1].mime_type, "image/jpeg")
        for x, y in [(-1, 0), (0, -1), (1600, 0), (0, 1067)]:
            with self.assertRaises(ValueError):
                server.desktop_pointer(x, y, "left")
        with self.assertRaises(ValueError):
            server.desktop_pointer(0, 0, "drag", 1600, 0)
        self.assertEqual(self.session.events, [])

    def test_keyboard(self):
        self.session.screenshot()
        server.desktop_key("a", ["ctrl"])
        self.assertEqual([v for _, v in self.session.events], [(65507, 1), (97, 1), (97, 0), (65507, 0)])
        server.desktop_type("Hello!")
        self.assertEqual(len(self.session.events), 16)
        with self.assertRaises(ValueError):
            server.desktop_type("x\n")
        with self.assertRaises(ValueError):
            key_symbols("ctrl+v", [])

    def test_disconnect(self):
        self.session.screenshot()
        self.session.last -= 301
        server.expire()
        self.assertIsNone(server.current)
        with self.assertRaises(PermissionError):
            server.desktop_type("x")
        self.assertEqual(self.session.events, [("Close", None)])

    def test_lock(self):
        self.session.closed.set()
        with self.assertRaises(PermissionError):
            server.desktop_screenshot()
        self.assertIsNone(server.current)

    def test_decline(self):
        server.desktop_stop()
        with patch.object(Session, "start", side_effect=PermissionError("Denied")):
            with self.assertRaises(PermissionError):
                server.desktop_start()
        self.assertIsNone(server.current)


async def smoke():
    config = StdioServerParameters(command=str(BASE / "OpenSky"), args=["--mcp"], cwd="/")
    async with stdio_client(config) as (reader, writer):
        async with ClientSession(reader,writer) as client:
            info = await client.initialize()
            assert info.server_info.name == "OpenSky"
            names = sorted(t.name for t in (await client.list_tools()).tools)
            assert len(names) == 13 and {"desktop_sequence", "desktop_control"} <= set(names), names
            print("Registered", ", ".join(names))
            status = await client.call_tool("desktop_status", {})
            print(status.content[0].text)
            assert not status.is_error and "Sharing is off" in status.content[0].text
            for op, args in [("screenshot", {}), ("key", {"key":"F5"}), ("type", {"text":"a"}),
                             ("pointer", {"x":0,"y":0,"action":"move"}), ("scroll", {"steps":1})]:
                result = await client.call_tool("desktop_"+op, args)
                assert result.is_error and "No sharing session" in result.content[0].text, result
            assert not (await client.call_tool("desktop_stop", {})).is_error
            print("MCP checks passed. No screen/input access while disconnected.")


if __name__ == "__main__":
    if not unittest.main(exit=False).result.wasSuccessful():
        sys.exit(1)
    asyncio.run(smoke())
