"""Notes where the program stands when the window stops responding.

A timer in the GUI thread ticks twice a second; a background thread watches
it. If the ticks stay away for some seconds, it writes the GUI thread's
current call stack to ``~/.cache/collagen/haenger.log`` (and one line to the
terminal) – so a hang on someone else's computer can be found afterwards.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

LIMIT = 5.0  # seconds without a tick count as a hang
KEEP = 200_000  # bytes of log kept


def log_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
    return Path(base) / "collagen" / "haenger.log"


class Watchdog(QObject):
    def __init__(self, parent: QObject | None = None, limit: float = LIMIT, path: Path | None = None):
        super().__init__(parent)
        self.limit = limit
        self.path = path or log_path()
        self._main = threading.main_thread().ident
        self._tick = time.monotonic()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._beat)
        self._timer.start(500)
        self._stop = threading.Event()
        self.reports = 0
        threading.Thread(target=self._watch, daemon=True, name="haenger-wache").start()

    def _beat(self) -> None:
        self._tick = time.monotonic()

    def stop(self) -> None:
        self._stop.set()
        self._timer.stop()

    def _watch(self) -> None:
        reported = None
        while not self._stop.wait(1.0):
            tick = self._tick
            if time.monotonic() - tick < self.limit or reported == tick:
                continue
            reported = tick  # one report per hang
            self._report(time.monotonic() - tick)

    def _report(self, seconds: float) -> None:
        frame = sys._current_frames().get(self._main)
        if frame is None:
            return
        stack = "".join(traceback.format_stack(frame))
        text = f"--- {datetime.now():%Y-%m-%d %H:%M:%S}: Fenster reagiert seit {seconds:.0f} s nicht\n{stack}\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > KEEP:
                old = self.path.read_text(encoding="utf-8", errors="replace")[-KEEP // 2:]
                self.path.write_text(old, encoding="utf-8")
            with self.path.open("a", encoding="utf-8") as f:
                f.write(text)
            self.reports += 1
            print(f"Collagen hängt seit {seconds:.0f} s – die Stelle steht in {self.path}", file=sys.stderr)
        except OSError:
            pass
