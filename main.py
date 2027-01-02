import sys
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
from gui.i18n import tr as _tr

# Labels contain symbols that a Windows console codepage cannot print (the gated mark). Without
# this, a print could close the app.
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")

version = "0.5.4"
crash_log = None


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
        if showing:  # an error in every repaint must not stack up windows
            return
        showing.append(True)
        try:
            message = _tr(
                "{0}: {1}\n\nThe full traceback is in:\n{2}\n\nThe program has to close now. "
                "Saved files are not affected. Unsaved work can be restored from the last "
                "automatic copy at the next start."
            ).format(kind.__name__, value, log)
            try:
                from gui import crash_report

                crash_report.show_error(log, text, version, message)
            except Exception:
                from PyQt6.QtWidgets import QMessageBox

                QMessageBox.critical(None, _tr("Tomba2Edit hit a bug"), message)
        except Exception:
            pass
        finally:
            showing.clear()

    global crash_log
    crash_log = log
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
    from gui import console

    console.capture()
    print(f"Tomba2Edit ver{version}")
    _install_crash_report()
    from gui import gl_profile, i18n

    # Before the QApplication, or every widget it builds keeps Qt's own
    # legacy default context and no shader here compiles - see
    # gui/gl_profile.py.
    gl_profile.install_default_format()
    from gui.main_window.window import MainWindow

    app = QApplication(sys.argv)
    i18n.install(app)
    window = MainWindow()
    window.show()
    from gui import crash_report, updater

    def after_start():
        window.offer_restore()
        crash_report.offer_last(window, crash_log, version)

    QTimer.singleShot(0, after_start)

    updater.schedule_startup_check(window, version)
    # A freeze leaves no traceback. This timer restarts a faulthandler alarm every second while the
    # main thread is running; if it stops for 8 s, every thread's Python stack is written to
    # crash.log.
    try:
        import faulthandler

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
    try:
        faulthandler.cancel_dump_traceback_later()  # a slow exit is not a freeze
    except Exception:
        pass
    crash_report.mark_seen(crash_log)


def _run(function, *args):
    """Run it with errors printed: in a program without a console PyInstaller opens a message
    window for them, and a background process would wait there."""
    try:
        return function(*args)
    except Exception:
        sys.excepthook(*sys.exc_info())
        return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--voice-channel-worker":
        from formats.audio.voices import voice_worker

        sys.exit(_run(voice_worker.main, sys.argv[2]))
    if len(sys.argv) > 1 and sys.argv[1] == "--level-load-worker":
        from gui.level.loading import load_worker

        sys.exit(_run(load_worker.main, sys.argv[2:]))
    # A built exe has no `python -m`, so the level editor's events-done run
    # (gui/level/loading/done_worker.py) starts this same exe with a flag instead.
    from gui.level.scene.constants import DONE_WORKER_FLAG

    if len(sys.argv) > 1 and sys.argv[1] == DONE_WORKER_FLAG:
        from gui.level.loading import done_worker

        sys.exit(_run(done_worker.main, sys.argv[2:]))
    sys.exit(_run(main))
