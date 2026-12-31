"""Runs every test file in its own process, several at a time:

    python scripts/run_tests.py [name ...]

A name is a part of a file name, for example `quests`. Tests that need the game's files are skipped
where those are not in tomba2/. Without a screen, set QT_QPA_PLATFORM=offscreen: it has no OpenGL, so
the drawing tests are skipped too.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# The longest ones, started first.
SLOW = (
    "character_preview character_swap guests minigame_areas machines slide new_levels npc_page_flow warp_sounds "
    "warp_destinations native_cpu"
).split()
TIMEOUT = 1500


def run(path):
    """(file name, exit code, tests run, tests skipped, output)"""
    # Its own TEMP: the program deletes its old temporary folders when it starts.
    with tempfile.TemporaryDirectory(prefix="tests_", ignore_cleanup_errors=True) as temp:
        env = dict(os.environ, TEMP=temp, TMP=temp, TMPDIR=temp, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        env["PYTHONPATH"] = str(ROOT / "tests")
        command = [sys.executable, "-m", "unittest", "discover", "-v", "-t", ".", "-s", "tests", "-p", path.name]
        try:
            done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, timeout=TIMEOUT)
            code, text = done.returncode, done.stderr.decode("utf-8", "replace").replace("\r\n", "\n")
        except subprocess.TimeoutExpired:
            code, text = 1, f"no result after {TIMEOUT} seconds"
    ran = re.search(r"Ran (\d+) test", text)
    if not ran:
        code = code or 1  # it ended before unittest could report
    return path.name, code, int(ran[1]) if ran else 0, text.count("... skipped"), text


def brief(text):
    """The names of the failed tests and the last line of each error."""
    out = []
    for part in re.split(r"^=+\n", text, flags=re.M)[1:]:
        title, _, report = part.partition("\n")
        report = re.split(r"^-+\n", report, flags=re.M)[1:2]
        last = [line for line in "".join(report).splitlines() if line and not line.startswith(" ")]
        out += [title, *last[-1:]]
    return "\n".join(out) or text[-1500:].strip()


def main(names):
    files = [p for p in sorted((ROOT / "tests").glob("test_*.py")) if not names or any(n in p.name for n in names)]
    files.sort(key=lambda p: next((n for n, name in enumerate(SLOW) if p.stem == "test_" + name), len(SLOW)))
    with ThreadPoolExecutor(max(1, min(7, (os.cpu_count() or 2) - 1))) as pool:
        results = list(pool.map(run, files))
    failed = [r for r in results if r[1]]
    for name, code, _ran, _skipped, text in failed:
        print(f"\n=== {name} (exit code {code})\n{text[-6000:]}")
    if failed and os.environ.get("GITHUB_ACTIONS"):
        # Shown on the page of the run, which needs no signing in. One for all: it shows at most ten.
        report = "\n\n".join(f"{name}\n{brief(text)}" for name, _code, _ran, _skipped, text in failed)
        print("::error title=Failed tests::" + report.replace("%", "%25").replace("\n", "%0A"))
    print(f"\n{len(files)} files, {sum(r[2] for r in results)} tests, {sum(r[3] for r in results)} skipped")
    print("Failed: " + ", ".join(r[0] for r in failed) if failed else "All passed")
    return bool(failed) or not files


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
