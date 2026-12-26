"""OpenSky's design tokens for GTK, in light and dark, following the desktop. sky.css uses them;
the floating assistant (overlay/gnome) and its fallback window use the same colours."""
from pathlib import Path

from gi.repository import Gio, Gtk

DARK = {"accent": "#818CF8", "accent_hi": "#A5B4FC", "accent_text": "#A5B4FC", "accent_soft": "rgba(129,140,248,0.18)",
        "sky": "#38BDF8", "on_accent": "#101218",
        "ready": "#34D399", "ready_soft": "rgba(52,211,153,0.16)", "bad": "#F87171", "bad_soft": "rgba(248,113,113,0.16)", "warn": "#FBBF24",
        "ink": "#F8FAFC", "ink2": "#94A3B8", "line": "rgba(148,163,184,0.14)", "line_strong": "rgba(148,163,184,0.26)",
        "base": "#101218", "card": "#1C202A", "raised": "#262B38", "hover": "rgba(148,163,184,0.12)"}
LIGHT = {"accent": "#818CF8", "accent_hi": "#A5B4FC", "accent_text": "#4F46E5", "accent_soft": "rgba(99,102,241,0.12)",
         "sky": "#0EA5E9", "on_accent": "#101218",
         "ready": "#059669", "ready_soft": "rgba(5,150,105,0.12)", "bad": "#DC2626", "bad_soft": "rgba(220,38,38,0.10)", "warn": "#D97706",
         "ink": "#101218", "ink2": "#54617A", "line": "rgba(51,65,95,0.12)", "line_strong": "rgba(51,65,95,0.22)",
         "base": "#F5F6FB", "card": "#FFFFFF", "raised": "#FFFFFF", "hover": "rgba(51,65,95,0.07)"}


def colors(dark):
    return "".join(f"@define-color os_{name} {value};\n" for name, value in (DARK if dark else LIGHT).items())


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
