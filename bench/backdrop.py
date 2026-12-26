"""A colourful test window that writes down every click it receives."""
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402


def activate(app):
    window = Gtk.ApplicationWindow(application=app, title="Backdrop", decorated=False)
    light = "light" in sys.argv
    css = Gtk.CssProvider()
    css.load_from_string("""window { background: %s; } label { color: %s; font-size: 15px; }
        .block { min-width: 42px; min-height: 92px; }""" % (("#F2F5FA", "#1A1D26") if light else ("#1A1D26", "#E5E9F2"))
        + "".join(f".c{i} {{ background: {c}; }}" for i, c in enumerate(
            ("#F55A5A", "#FABF33", "#40BF73", "#338CF2", "#9966E6"))))
    Gtk.StyleContext.add_provider_for_display(window.get_display(), css, 800)
    area = Gtk.Overlay()
    text = Gtk.Label(label="\n".join(["The quick brown fox jumps over the lazy dog.  " * 5] * 40), xalign=0, yalign=0)
    grid = Gtk.Grid(column_spacing=30, row_spacing=30, margin_top=30)
    for row in range(6):
        for column in range(18):
            block = Gtk.Box()
            block.add_css_class("block")
            block.add_css_class(f"c{(row + column) % 5}")
            grid.attach(block, column, row, 1, 1)
    scroller = Gtk.ScrolledWindow(child=grid, can_target=False)
    area.set_child(text)
    area.add_overlay(scroller)
    click = Gtk.GestureClick()
    click.connect("pressed", lambda _g, _n, x, y: print(f"{x:.0f},{y:.0f}", file=log, flush=True))
    area.add_controller(click)
    window.set_child(area)
    window.maximize()
    window.present()


log = open(sys.argv[1], "w")
app = Gtk.Application(application_id="org.opensky.Backdrop")
app.connect("activate", activate)
app.run(None)
