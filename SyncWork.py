from __future__ import annotations

import sys
from pathlib import Path

if sys.argv[1:2] == ['--cad-views']:   # the compiled exe draws STEP views in a copy of itself (cad_views.make_views)
    from syncwork.cad_views import main as draw_views
    raise SystemExit(draw_views())

if sys.platform == 'win32':
    # A venv launcher can start this script with the console python.exe, which opens a window of its own. Close that
    # window when no shell shares it (run from a terminal, the output stays where it is).
    import ctypes
    _kernel = ctypes.windll.kernel32
    if _kernel.GetConsoleWindow() and _kernel.GetConsoleProcessList((ctypes.c_uint * 2)(), 2) == 1:
        _kernel.FreeConsole()
        sys.stdin = sys.stdout = sys.stderr = None   # as under pythonw.exe
    # Show SyncWork's own icon on its taskbar button instead of Python's, as a program of its own.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('SyncWork')

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from syncwork.attachments import cleanup_stale_copies
from syncwork.i18n import load_language, tr
from syncwork.service import Service
from syncwork.storage import remove_leftovers
from syncwork.ui import Login, MainWindow, apply_language, configure_app
from syncwork.updater import clean_exe_update
from syncwork.watchdog import HangRecorder


def main():
    app=QApplication(sys.argv)
    configure_app(app)
    base=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    data=base/'data'
    data.mkdir(parents=True,exist_ok=True)
    apply_language(load_language(data))
    lock=QLockFile(str(data/'work_calendar.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.warning(None,tr('Uygulama zaten açık'),tr('Aynı veritabanı başka bir SyncWork penceresinde açık. Önce o pencereyi kapatın.'))
        return 1
    def exception_hook(kind,value,trace):
        QMessageBox.critical(None,tr('Beklenmeyen hata'),f'{kind.__name__}: {value}\n'+tr('Kaydedilmiş kayıtlar korunur.'))
    sys.excepthook=exception_hook
    recorder=HangRecorder(base/'logs')   # a freeze of 10 s or more writes every thread's stack to logs/hang-*.txt
    # Only after the lock: every SyncWork-* (or older IsTakibim-*) temp folder now belongs to an earlier session.
    cleanup_stale_copies()
    for folder in (data,data/'backups'):   # temporary files of a save interrupted by a crash
        remove_leftovers(folder)
    problem=clean_exe_update()   # the exe: a SyncWork.exe.new still here means the last update could not swap the files
    if problem:
        QMessageBox.warning(None,tr('Programı Güncelle'),problem)
    try:
        while True:
            login=Login(data/'work_calendar.wcal')
            if not login.exec(): return 0
            vault=login.vault
            service=None
            try:
                try:
                    service=Service(vault)
                except Exception as exc:
                    QMessageBox.critical(None,tr('Veritabanı açılamadı'),f'{exc}\n'+tr('Şifreli veritabanı değiştirilmedi.'))
                    return 1
                try:
                    service.collect_garbage()
                except OSError:
                    pass
                window=MainWindow(service)
                window.show()
                result=app.exec()
                window.hide()
                window.deleteLater()
                app.processEvents()
            finally:
                if service is not None:
                    service.close_open_copies()
                vault.close()
            if result!=42: return result
    finally:
        recorder.stop()
        lock.unlock()


if __name__=='__main__':
    raise SystemExit(main())
