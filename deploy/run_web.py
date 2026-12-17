"""Start the root combined app; retained for existing DigitalOcean run commands."""
from pathlib import Path
import os
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    os.chdir(ROOT)
    command = [sys.executable, "-m", "gunicorn", "--config", str(ROOT / "gunicorn.conf.py"), "run:asgi"]
    os.execvpe(command[0], command, os.environ.copy())


if __name__ == "__main__":
    main()
