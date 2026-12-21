"""Run from a Git checkout. Examine tracked files only, including staged additions."""
import os
import pwd
import re
import subprocess
from pathlib import Path

# Historical task specifications contain the original path examples verbatim.
HISTORICAL = {("AGENTS.md", 31), ("AGENTS-v2.md", 99), ("promptlist-v2.md", 38)}
HOST_PATH = re.compile(r"(?<![a-zA-Z0-9])[a-zA-Z]:[\\/](?!/)|/mnt/[a-zA-Z](?:/|\b)|/home/[\w.-]+")


def main():
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
    username = os.getenv("PORTABILITY_USER") or pwd.getpwuid(os.getuid()).pw_name
    distro = os.getenv("PORTABILITY_DISTRO") or os.getenv("WSL_DISTRO_NAME")
    failures = []
    for name in filter(None, paths):
        raw = (root / name).read_bytes()
        if b"\0" in raw:
            continue
        for number, line in enumerate(raw.decode().splitlines(), 1):
            # Service UID's fixed image home and pinned hosted CI runner are portable.
            if name == "Dockerfile":
                line = line.replace(str(Path("/home", "gis")), "")
            if name == ".github/workflows/platform.yml" and re.fullmatch(r"runs-on: ubuntu-\d{2}\.\d{2}", line.strip()):
                continue
            path_leak = HOST_PATH.search(line) and (name, number) not in HISTORICAL
            user_leak = username not in {"root", "runner", "user", "gis"} and re.search(
                r"(?<![\w-])" + re.escape(username) + r"(?![\w-])", line, re.I)
            # Generic distribution documentation can name an OS family. Reject a
            # machine registration name in paths/options or a distinct versioned name.
            distro_leak = distro and re.search(
                (r"(?:wsl\.localhost[\\/]|--distro\s+)" if distro.lower() in {"ubuntu","debian"} else r"\b")
                + re.escape(distro) + r"\b", line, re.I)
            if path_leak or user_leak or distro_leak:
                failures.append(f"{name}:{number}")
    if failures:
        raise SystemExit("Check tracked host-specific values at " + ", ".join(failures))
    print("Tracked-file portability scan passed.")


if __name__ == "__main__":
    main()
