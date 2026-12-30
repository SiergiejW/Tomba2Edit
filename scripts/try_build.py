"""Opens a built program and checks that it starts: python scripts/try_build.py dist/Tomba2Edit.exe

It fails if the program closes by itself or writes to its crash.log within SECONDS.
"""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SECONDS = 40


def main(program):
    program = Path(program).resolve()
    log = program.with_name("crash.log")
    before = log.stat().st_size if log.is_file() else None
    problem = None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        env = {**os.environ, "TMP": temp, "TEMP": temp, "TMPDIR": temp}
        child = subprocess.Popen([str(program)], env=env, start_new_session=True)
        try:
            for _ in range(SECONDS):
                time.sleep(1)
                if child.poll() is not None:
                    problem = f"The program closed with code {child.returncode}."
                    break
                if log.is_file() and log.stat().st_size > (before or 0):
                    time.sleep(1)  # the rest of the report
                    break
        finally:
            _stop(child)
    if log.is_file():
        text = log.read_text(encoding="utf-8", errors="replace")[before or 0 :].strip()
        problem = "\n".join(filter(None, (problem, text))) or None
        if before is None:
            log.unlink()  # not a part of the build
    if problem:
        sys.exit(problem)
    print(f"{program.name} started and stayed open for {SECONDS} seconds.")


def _stop(child):
    """The program and the copy of itself that a one-file build runs."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)
    else:
        import signal

        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    child.wait()


if __name__ == "__main__":
    main(sys.argv[1])
