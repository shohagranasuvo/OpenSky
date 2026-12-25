"""List AT-SPI elements of apps in the nested desktop."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nested  # noqa: E402
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

shell = nested.Shell("/dev/null")
try:
    app = shell.launch("gnome-calculator")
    time.sleep(3)
    desktop = Atspi.get_desktop(0)
    t = time.monotonic(); n = 0
    for i in range(desktop.get_child_count()):
        a = desktop.get_child_at_index(i)
        print("APP", a.get_name())
        if "alculator" not in (a.get_name() or ""):
            continue
        stack = [a]
        while stack:
            o = stack.pop(); n += 1
            role = o.get_role_name(); name = o.get_name()
            try:
                c = o.get_component_iface()
                ext = c.get_extents(Atspi.CoordType.WINDOW) if c else None
                sext = c.get_extents(Atspi.CoordType.SCREEN) if c else None
            except Exception as e:
                ext = sext = None
            if name and role in ("push button", "button", "text", "entry", "toggle button", "label", "frame", "window"):
                print(f"  {role:14} {name!r:12} win={ext and (ext.x, ext.y, ext.width, ext.height)} scr={sext and (sext.x, sext.y)}")
            stack.extend(o.get_child_at_index(k) for k in range(o.get_child_count()))
    print("walked", n, "in %.2fs" % (time.monotonic() - t))
finally:
    shell.close()
