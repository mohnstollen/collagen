from __future__ import annotations

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from collagen.gui.watchdog import Watchdog  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(["test"])


def test_hang_is_logged_with_its_place(qapp, tmp_path):
    log = tmp_path / "haenger.log"
    dog = Watchdog(limit=1.0, path=log)
    try:
        QApplication.processEvents()

        def stuck_in_here():
            time.sleep(2.5)  # the GUI thread stands still

        stuck_in_here()
        deadline = time.monotonic() + 3
        while not log.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        text = log.read_text()
        assert "reagiert seit" in text and "stuck_in_here" in text
        assert dog.reports == 1
    finally:
        dog.stop()
