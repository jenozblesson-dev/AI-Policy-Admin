"""Runs every code test of this folder, four files at the same time: python code-tests/run_all.py"""
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(file):
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", file.stem], cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return file.stem, done.returncode, done.stderr


if __name__ == "__main__":
    total, failed = 0, []
    with ThreadPoolExecutor(4) as pool:
        for name, code, words in pool.map(run, sorted(HERE.glob("test_*.py"))):
            total += int((re.search(r"Ran (\d+) test", words) or [0, 0])[1])
            if code:
                failed.append(name)
                print(f"===== {name}\n{words}")
    print(f"{total} tests. " + (f"FAILED: {', '.join(failed)}" if failed else "None failed."))
    sys.exit(bool(failed))
