import sys
from PyQt6.QtWidgets import QApplication
from gui.i18n import tr as _tr

# Labels carry symbols a Windows console codepage cannot print (the gated
# mark); a print must never be what brings the app down.
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")

version = "0.5.3"

def _install_crash_report():
    import os
    import tempfile
    import traceback

    # A built exe unpacks into a folder that is wiped on exit: the log goes beside the exe.
    beside = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    if not os.access(beside, os.W_OK):
        beside = tempfile.gettempdir()
    log = os.path.join(beside, "crash.log")
    showing = []

    def hook(kind, value, tb):
        text = "".join(traceback.format_exception(kind, value, tb))
        sys.stderr.write(text)
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except Exception:
            pass
        if showing:             # an error in every repaint must not stack up windows
            return
        showing.append(True)
        try:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.critical(
                None, _tr("Tomba2Edit hit a bug"),
                _tr('{0}: {1}\n\nThe full traceback is in:\n{2}\n\nThe program has to close now. Anything already written to disc is fine; unsaved edits are not.').format(kind.__name__, value, log))
        except Exception:
            pass
        finally:
            showing.clear()

    sys.excepthook = hook
    # Native crashes (driver, Qt) skip the hook; faulthandler still writes
    # every thread's Python stack to the same log.
    try:
        import faulthandler
        global _fault_log
        _fault_log = open(log, "a", encoding="utf-8")
        faulthandler.enable(_fault_log, all_threads=True)
    except Exception:
        pass

def main():
    print(f"Tomba2Edit ver{version}")
    _install_crash_report()
    from gui import gl_profile, i18n
    # Before the QApplication, or every widget it builds keeps Qt's own
    # legacy default context and no shader here compiles - see
    # gui/gl_profile.py.
    gl_profile.install_default_format()
    from gui.main_window import MainWindow  # Move the import here to avoid circular import
    app = QApplication(sys.argv)
    i18n.install(app)
    window = MainWindow()
    window.show()
    from gui import updater
    updater.schedule_startup_check(window, version)
    # A freeze leaves no traceback: the window just stops answering. This timer re-arms a faulthandler
    # alarm every second while the main thread is alive; if it stops for 8 s, every thread's Python
    # stack is written to crash.log - where the program was stuck.
    try:
        import faulthandler
        from PyQt6.QtCore import QTimer
        stream = globals().get("_fault_log")
        if stream is not None:
            def rearm():
                faulthandler.dump_traceback_later(8, repeat=False, file=stream)
            rearm()
            window._hang_watch = QTimer(window)
            window._hang_watch.timeout.connect(rearm)
            window._hang_watch.start(1000)
    except Exception:
        pass
    app.exec()

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--voice-channel-worker":
        from formats.audio import voice_worker
        sys.exit(voice_worker.main(sys.argv[2]))
    if len(sys.argv) > 1 and sys.argv[1] == "--level-load-worker":
        from gui.level import load_worker
        sys.exit(load_worker.main(sys.argv[2:]))
    # A built exe has no `python -m`, so the level editor's events-done run
    # (gui/level/done_worker.py) starts this same exe with a flag instead.
    from gui.level.level_scene import DONE_WORKER_FLAG
    if len(sys.argv) > 1 and sys.argv[1] == DONE_WORKER_FLAG:
        from gui.level import done_worker
        sys.exit(done_worker.main(sys.argv[2:]))
    main()




