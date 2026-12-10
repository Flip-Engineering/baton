# /// script
# dependencies = ["cogapp==3.6.0"]
# ///
"""Regenerate source-backed sections in Markdown guides added to Git."""
import argparse
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="show stale sections and return their check result")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    matches = subprocess.run(
        ["git", "grep", "-lzF", "<!-- [[[cog", "--", "*.md"],
        stdout=subprocess.PIPE,
    )
    if matches.returncode == 1:
        return 0
    matches.check_returncode()
    documents = [os.fsdecode(path) for path in matches.stdout.split(b"\0") if path]
    mode = ["--check", "--diff"] if args.check else ["-r"]
    return subprocess.call([
        sys.executable, "-B", "-m", "cogapp", "-I", "docs", "-I", ".", *mode, *documents
    ])


if __name__ == "__main__":
    sys.exit(main())
