"""OpenSky in the app list and the dock: launcher, icons and commands, for this user only.

    python desktop_entry.py install | remove
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
APP_ID = "org.opensky.Voice"
MARK = "X-OpenSky-Launcher=true"
COMMANDS = ("OpenSky", "opensky", "freeSky")
# StartupWMClass is what ties the running window to this entry: without it the dock shows a
# nameless grey icon, because the window calls itself org.opensky.Voice.
ENTRY = f"""[Desktop Entry]
Type=Application
Name=OpenSky
GenericName=Desktop Assistant
Comment=Control your desktop by text or voice
Exec=/bin/bash -lc "exec ~/.local/bin/OpenSky"
Terminal=false
Icon={APP_ID}
StartupNotify=true
StartupWMClass={APP_ID}
Categories=Utility;Accessibility;
Keywords=OpenSky;Voice;Assistant;AI;Codex;Desktop;Screen;
{MARK}
"""


def data():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def paths():
    icons = data() / "icons/hicolor"
    return data() / "applications/opensky.desktop", icons / f"scalable/apps/{APP_ID}.svg", icons / "scalable/apps/opensky.svg"


def refresh():
    """Desktops keep an index of icons. One written before ours was added hides it for good."""
    icons = data() / "icons/hicolor"
    if icons.is_dir():
        os.utime(icons)          # newer than its index, so the index is no longer trusted
        for tool in ("gtk-update-icon-cache", "gtk4-update-icon-cache"):
            if (icons / "icon-theme.cache").exists() and shutil.which(tool):
                subprocess.run([tool, "-q", "-t", "-f", str(icons)], check=False, stderr=subprocess.DEVNULL)
                break
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", "-q", str(data() / "applications")], check=False)


def install():
    entry, icon, old_icon = paths()
    commands = Path.home() / ".local/bin"
    if entry.is_symlink() or (entry.exists() and MARK not in entry.read_text(errors="replace")):
        sys.exit(f"Another program's launcher is at {entry}. Move it away, then install again.")
    for name in COMMANDS:
        link = commands / name
        if (link.exists() or link.is_symlink()) and not (link.is_symlink() and os.readlink(link).endswith("/OpenSky")):
            sys.exit(f"Another program is at {link}. Move it away, then install again.")
    for folder in (entry.parent, icon.parent, commands):
        folder.mkdir(parents=True, exist_ok=True)
    for name in COMMANDS:
        link = commands / name
        link.unlink(missing_ok=True)
        link.symlink_to(ROOT / "OpenSky")
    shutil.copyfile(ROOT / f"icons/{APP_ID}.svg", icon)
    old_icon.unlink(missing_ok=True)
    entry.write_text(ENTRY)
    refresh()


def remove():
    entry, icon, old_icon = paths()
    if entry.is_file() and MARK in entry.read_text(errors="replace"):
        entry.unlink()
    icon.unlink(missing_ok=True)
    old_icon.unlink(missing_ok=True)
    for name in COMMANDS:
        link = Path.home() / ".local/bin" / name
        if link.is_symlink() and Path(os.readlink(link)) == ROOT / "OpenSky":
            link.unlink()
    refresh()


if __name__ == "__main__":
    {"install": install, "remove": remove}[sys.argv[1]]()
