"""Local, bounded screen analysis. No saved frames, text history, or network calls."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import io
from pathlib import Path
import re
import subprocess
import threading
import time
from PIL import Image, ImageChops, ImageOps

BASE = Path(__file__).resolve().parent / "ocr/usr"
if not (BASE / "bin/tesseract").is_file():
    BASE = Path("/usr")
TESS = BASE / "bin/tesseract"
LANG = BASE / "share/tesseract-ocr/5/tessdata"
TICK = 0.14


def thumbnail(image):
    return image.resize((320, max(1, round(320*image.height/image.width))),
                        Image.Resampling.BOX, reducing_gap=2)


def changes(before, after):
    """Find the changed rectangle, ignoring isolated compression noise."""
    if before is None or before.size != after.size:
        return (0, 0, *after.size)
    diff = ImageChops.difference(after, before).convert("L")
    mask = diff.point([0]*15 + [255]*241)
    if mask.histogram()[255] < 5:
        return None
    return mask.getbbox()


def scale(box, source, target):
    return tuple(round(v * target[i % 2] / source[i % 2]) for i, v in enumerate(box))


@dataclass(frozen=True)
class Line:
    text: str
    bounds: tuple


def labels_at(image, x, y, cancelled):
    """What the button or link under a point may say, read at two sizes: a button-sized cut
    reads coloured buttons that a wider one misses, a wider one keeps long labels whole."""
    scale_up = image.width / 1920
    with ThreadPoolExecutor(2) as pool:
        found = pool.map(lambda reach: label_at(image, x, y, cancelled, *(n * scale_up for n in reach)),
                         ((75, 18), (170, 26)))
        return [label for label in found if label]


def label_at(image, x, y, cancelled, across=170, down=26):
    """The words around a point: the run of words on that row, ended by any gap wider than a
    space. "" when nothing readable is there."""
    left, top = max(0, int(x - across)), max(0, int(y - down))
    crop = image.crop((left, top, min(image.width, int(x + across)), min(image.height, int(y + down))))
    px, py = (x - left) * 2, (y - top) * 2
    crop = ImageOps.autocontrast(crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BICUBIC).convert("L"))
    size = crop.size
    row = []
    for word in recognize(crop, cancelled, words=True):
        l, t, r, b = scale(word.bounds, (10000, 10000), size)
        if t - 8 <= py <= b + 8 and re.search(r"\w", word.text):
            row.append((l, r, b - t, word.text))
    row.sort()
    if not row:
        return ""
    nearest = min(range(len(row)), key=lambda i: max(row[i][0] - px, px - row[i][1], 0))
    space = max(14, row[nearest][2])
    if max(row[nearest][0] - px, px - row[nearest][1], 0) > space * 2.5:
        return ""
    first = last = nearest
    while first and row[first][0] - row[first - 1][1] < space:
        first -= 1
    while last + 1 < len(row) and row[last + 1][0] - row[last][1] < space:
        last += 1
    return " ".join(word for *_, word in row[first:last + 1])


def recognize(image, cancelled, words=False):
    """Lines of text, or each word on its own with `words`. Run a single local OCR child on a pipe. Cancel the child when sharing ends."""
    if cancelled.is_set():
        return []
    image.thumbnail((2200, 1500), Image.Resampling.BILINEAR)
    data = io.BytesIO()
    image.convert("L").save(data, "PPM")
    args = [str(TESS), "stdin", "stdout", "--tessdata-dir", str(LANG), "-l", "eng",
            "--psm", "11", "-c", "tessedit_create_tsv=1"]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,
                          env={"OMP_THREAD_LIMIT":"1", "LANG":"C.UTF-8"}) as child:
        end = time.monotonic()+12
        payload = data.getvalue()
        try:
            while not cancelled.is_set():
                try:
                    output, _ = child.communicate(payload, timeout=0.10)
                    break
                except subprocess.TimeoutExpired:
                    payload = None
                    if time.monotonic() > end:
                        raise TimeoutError("Local text scan took too long.")
            else:
                return []
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    if child.returncode:
        raise RuntimeError("Local OCR failed.")
    groups = {}
    for row in output.decode("utf-8", errors="replace").splitlines()[1:]:
        fields = row.split("\t",11)
        if len(fields)!=12 or fields[0]!="5" or float(fields[10]) < 35:
            continue
        word = fields[11].strip()
        if not word:
            continue
        x, y, w, h = map(int, fields[6:10])
        groups.setdefault(tuple(fields[1:5]), []).append((word,x,y,x+w,y+h))
    lines = []
    if words:
        return [Line(word, scale(tuple(box), image.size, (10000, 10000)))
                for row in groups.values() for word, *box in row]
    for words in groups.values():
        words, left, top, right, bottom = zip(*words)
        box = (min(left), min(top), max(right), max(bottom))
        lines.append(Line(" ".join(words),scale(box,image.size,(10000,10000))))
    return lines[:400]


class Observer:
    """Sample at ~7 Hz and read settled screens asynchronously, even between calls."""
    def __init__(self, capture, native, closed):
        self.capture, self.native, self.closed = capture, native, closed
        self.stopped = threading.Event()
        self.lock = threading.Condition()
        self.revision = self.read_revision = 0
        self.last_change = self.last_read = self.last_attempt = 0.0
        self.region = self.problem = None
        self.lines = self.added = ()
        self.workers = [threading.Thread(target=fn, daemon=True, name=name)
                        for fn, name in [(self._frames,"screen-changes"),(self._text,"screen-text")]]

    def start(self):
        for t in self.workers:
            t.start()

    def close(self):
        self.stopped.set()
        with self.lock:
            self.lock.notify_all()
        for worker in self.workers:
            if worker.is_alive():
                worker.join(timeout=0.6)
                if worker.is_alive():
                    self.closed.set()
        with self.lock:
            self.lines = self.added = ()

    def _frames(self):
        previous = stamp = None
        try:
            while not (self.closed.is_set() or self.stopped.is_set()):
                sample, size = self.capture.sample()
                if size != self.native:
                    self.closed.set()
                    break
                buf = sample.get_buffer()
                ident = (buf.pts, buf.offset, hash(buf))
                if stamp != ident:
                    stamp = ident
                    small = thumbnail(self.capture.frame(sample, size))
                    box = changes(previous, small)
                    if box:
                        previous = small
                        with self.lock:
                            self.revision += 1
                            self.region = scale(box,small.size,(10000,10000))
                            self.last_change = time.monotonic()
                            self.lock.notify_all()
                del sample, buf
                self.stopped.wait(TICK)
        except Exception:
            # Do not keep typing against a disconnected or stale video source.
            self.closed.set()
        finally:
            with self.lock:
                self.lock.notify_all()

    def _text(self):
        while not (self.closed.is_set() or self.stopped.is_set()):
            with self.lock:
                now = time.monotonic()
                if ((self.revision == self.read_revision and not self.problem) or now-self.last_attempt < 0.65 or
                    (now-self.last_change < 0.24 and now-self.last_attempt < 1.8)):
                    self.lock.wait(timeout=0.12)
                    continue
                rev, self.last_attempt = self.revision, now
            try:
                sample, size = self.capture.sample()
                image = self.capture.frame(sample, size)
                del sample
                result = recognize(image, self.stopped)
                del image
                error = None
            except Exception:
                result, error = [], "Text scan unavailable. Use the screenshot."
            with self.lock:
                if self.closed.is_set():
                    return
                prior = {line.text.casefold() for line in self.lines}
                self.added = tuple(line for line in result if line.text.casefold() not in prior)
                self.lines, self.problem = tuple(result), error
                self.last_read, self.read_revision = self.last_attempt, rev
                self.lock.notify_all()

    def settle(self, before, check):
        """Wait briefly for a changed scene and one quiet sampling interval."""
        deadline = time.monotonic() + .65
        with self.lock:
            while True:
                check()
                now = time.monotonic()
                changed = self.revision > before
                if changed and now - self.last_change >= TICK + .02:
                    return True
                if now >= deadline:
                    return False
                self.lock.wait(timeout=min(.04, deadline - now))

    def observe(self, after, target, timeout):
        """Wait for a new scene or a matching line, interruptibly and with a deadline."""
        end = time.monotonic() + timeout
        needle = " ".join(target.casefold().split())
        with self.lock:
            while not (self.closed.is_set() or self.stopped.is_set()):
                current = self.read_revision == self.revision > 0 and not self.problem
                matches = [line for line in self.lines if needle in line.text.casefold()] if current else []
                n = self.read_revision if needle else self.revision
                ready = (after is None or n > after) and (bool(matches) if needle else n > 0)
                remaining = end-time.monotonic()
                if ready or remaining <= 0:
                    now = time.monotonic()
                    return {
                        "revision":self.revision, "condition_met":ready,
                        "change_box":self.region, "ocr_revision":self.read_revision,
                        "ocr_age_ms":round((now-self.last_read)*1000) if self.read_revision else None,
                        "ocr_status":self.problem or ("current" if self.revision==self.read_revision>0 else "updating"),
                        "new_text":[line.text[:180] for line in self.added[:10]] if current and not needle else [],
                        "lines":matches[:12] if needle else matches[:50],
                    }
                self.lock.wait(timeout=min(remaining,0.08))
        raise PermissionError("Sharing stopped during observation.")
