"""Freeze reports: when the window stops responding, every thread's Python stack is written to a file.

A timer in the main thread re-arms faulthandler every second (more often for short limits). While the event loop runs (modal dialogs included)
the alarm never goes off; when the main thread is stuck for `seconds`, faulthandler's own thread writes the stack of
every thread to logs/hang-<time>.txt, and again every `seconds` while it stays stuck. The file holds code locations
only (file, line, function), never data. A session without a freeze leaves no file behind.
"""
from __future__ import annotations

import faulthandler
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer

HANG_SECONDS = 10


def remove_empty_reports(folder):
    """Delete the empty report files of sessions that ended without stop() (killed or crashed without a freeze)."""
    for path in Path(folder).glob('hang-*.txt'):
        try:
            if path.stat().st_size == 0:
                path.unlink()
        except OSError:
            pass


class HangRecorder(QObject):
    def __init__(self, folder, seconds=HANG_SECONDS, parent=None):
        super().__init__(parent)
        self.seconds = seconds
        self.path = self.file = None
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            remove_empty_reports(folder)
            self.path = Path(folder) / f'hang-{datetime.now():%Y%m%d-%H%M%S}.txt'
            self.file = open(self.path, 'w', encoding='utf-8')
        except OSError:
            self.path = self.file = None
            return
        self.timer = QTimer(self)
        self.timer.setInterval(min(1000, int(seconds * 250)))   # re-armed well before it can go off
        self.timer.timeout.connect(self.arm)
        self.arm()
        self.timer.start()

    def arm(self):
        if self.file is not None:
            faulthandler.dump_traceback_later(self.seconds, repeat=True, file=self.file)

    def stop(self):
        if self.file is None:
            return
        self.timer.stop()
        faulthandler.cancel_dump_traceback_later()
        self.file.close()
        self.file = None
        remove_empty_reports(self.path.parent)
