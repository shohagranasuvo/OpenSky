"""Freefall's design tokens (Theme.swift, MIT) for GTK, in light and dark, following the desktop."""
from pathlib import Path

from gi.repository import Gio, Gtk

LIGHT = {"canopy": "#FF6233", "canopy_hi": "#FF8F61", "canopy_deep": "#E34A1C", "canopy_soft": "rgba(255,98,51,0.12)",
         "hold": "#D48A00", "cutaway": "#E3365A", "cutaway_soft": "rgba(227,54,90,0.14)", "landed": "#1FA971",
         "ink": "#15171C", "ink2": "#5A606C", "ink3": "#737985", "hairline": "rgba(21,23,28,0.10)",
         "hairline_strong": "rgba(21,23,28,0.16)", "surface": "#FFFFFF", "sunken": "#F2F3F5"}
DARK = {"canopy": "#FF7246", "canopy_hi": "#FF9C73", "canopy_deep": "#F0582B", "canopy_soft": "rgba(255,114,70,0.16)",
        "hold": "#FFBB2E", "cutaway": "#FF5577", "cutaway_soft": "rgba(255,85,119,0.16)", "landed": "#38C98B",
        "ink": "#F3F4F7", "ink2": "#A4A9B5", "ink3": "#858B98", "hairline": "rgba(255,255,255,0.09)",
        "hairline_strong": "rgba(255,255,255,0.16)", "surface": "#1D1F26", "sunken": "#15171C"}


def colors(dark):
    return "".join(f"@define-color ff_{name} {value};\n" for name, value in (DARK if dark else LIGHT).items())


def apply(display):
    """Load the stylesheet and keep it in step with the desktop's light or dark setting.
    Returns what must stay referenced for that to keep working."""
    tokens, sheet = Gtk.CssProvider(), Gtk.CssProvider()
    source = Gio.SettingsSchemaSource.get_default()
    known = source and source.lookup("org.gnome.desktop.interface", True)
    settings = Gio.Settings.new("org.gnome.desktop.interface") if known and known.has_key("color-scheme") else None

    def update(*_):
        dark = settings is not None and settings.get_string("color-scheme") == "prefer-dark"
        tokens.load_from_string(colors(dark))
        Gtk.Settings.get_for_display(display).set_property("gtk-application-prefer-dark-theme", dark)
    update()
    if settings is not None:
        settings.connect("changed::color-scheme", update)
    sheet.load_from_path(str(Path(__file__).with_name("sky.css")))
    for provider in (tokens, sheet):
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return tokens, sheet, settings
