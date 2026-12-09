"""Run work in the Qt thread pool and report back on the GUI thread."""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _Signals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)


# The signal objects live on the GUI thread and are kept here until their result
# arrived; the runnable itself is owned and deleted by the thread pool.
_alive: set[_Signals] = set()


class Worker(QRunnable):
    def __init__(self, signals: _Signals, fn: Callable[..., Any], args, kwargs):
        super().__init__()
        self.signals, self.fn, self.args, self.kwargs = signals, fn, args, kwargs

    def run(self) -> None:
        signals = self.signals
        try:
            try:
                result = self.fn(*self.args, **self.kwargs)
            except Exception as exc:  # noqa: BLE001 - reported to the user
                traceback.print_exc()
                signals.failed.emit(f"{type(exc).__name__}: {exc}")
            else:
                signals.finished.emit(result)
        except RuntimeError:  # the program is ending: nobody waits for the result any more
            pass


def run_async(fn, *args, on_done=None, on_error=None, on_progress=None, **kwargs) -> None:
    signals = _Signals()
    _alive.add(signals)
    if on_progress is not None:
        kwargs["progress"] = lambda done, total: signals.progress.emit(done, total)
        signals.progress.connect(on_progress)
    if on_done:
        signals.finished.connect(on_done)
    if on_error:
        signals.failed.connect(on_error)
    signals.finished.connect(lambda _r: _alive.discard(signals))
    signals.failed.connect(lambda _m: _alive.discard(signals))
    QThreadPool.globalInstance().start(Worker(signals, fn, args, kwargs))
