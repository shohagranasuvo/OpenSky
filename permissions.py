"""Private, per-user state for OpenSky portal grants. No tokens in logs or Git."""
import os
from pathlib import Path
import shutil
import stat
import tempfile


def root():
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")
    if not base.is_absolute():
        base = Path.home()/".local/state"
    return base / "opensky-access"


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError("Unsafe OpenSky permissions folder.")
    path.chmod(0o700)
    return path


def engine_home():
    return private_dir(private_dir(root()) / "linux")


def valid(value):
    return isinstance(value, str) and 0 < len(value) <= 4096 and value.isascii() and value.isprintable() and " " not in value


def take_token():
    """Consume before use. A cancellation must never cause an automatic retry."""
    try:
        path = private_dir(root()) / "drive-monitor.token"
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            path.unlink()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                return None
            token = stream.read(4097).decode("ascii")
            return token if valid(token) else None
    except (OSError, UnicodeError):
        return None


def save_token(token):
    if not valid(token):
        return False
    try:
        folder = private_dir(root())
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(token.encode("ascii"))
        os.replace(tmp.name, folder / "drive-monitor.token")
        return True
    except OSError:
        return False


def forget():
    """Called with no active task, after closing any idle portal grant."""
    path = private_dir(root())
    (path / "drive-monitor.token").unlink(missing_ok=True)
    home = path / "linux"
    if home.exists():
        private_dir(home)
        shutil.rmtree(home)


def auto_listen():
    try:
        return (root() / "listen-on-open").read_text() == "translate"
    except (OSError, UnicodeError):
        return False


def set_auto_listen(enabled):
    path = private_dir(root()) / "listen-on-open"
    if enabled:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(b"translate")
        os.replace(tmp.name, path)
    else:
        path.unlink(missing_ok=True)
