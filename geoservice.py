#!/usr/bin/env python3
"""Interactive launcher for geoservice. Runs on Windows or inside WSL.

A thin wrapper around Docker Compose and the local_gis CLI. Standard library only.
It never imports map data, deletes volumes or replaces an existing .env.
"""

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import webbrowser
from dataclasses import dataclass, field
from typing import Callable
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

WINDOWS = os.name == "nt"
DEFAULT_PORT = 8000
UP = ("up", "--detach", "--wait", "--wait-timeout", "180")
CLI = ("exec", "-T", "gis", "python", "-m", "local_gis.cli")
# Work inside the containers that is lost when they stop.
BUSY = re.compile(r"local_gis\.cli\s+(?:datasets\s+(?:import|osm-selection|terrain-selection)|backup|restore|pack\s+(?:export|restore))\b")
WSL_PATH = re.compile(r"^\\\\(?:\?\\UNC\\)?(?:wsl\.localhost|wsl\$)\\([^\\]+)\\(.+)$", re.IGNORECASE)
COMPONENTS = {"osm": "OSM", "dem": "DEM", "contours": "Contours", "hillshade": "Shade"}


class LauncherError(Exception):
    """A failure explained to the user, with a next step."""


# --- Locating the project and building commands ---------------------------------


def split_wsl_path(path: str) -> tuple[str, str] | None:
    """Split a WSL UNC path into the registered distribution name and POSIX path."""
    match = WSL_PATH.match(path.replace("/", "\\"))
    if not match:
        return None
    return match[1], "/" + match[2].strip("\\").replace("\\", "/")


@dataclass(frozen=True)
class Target:
    project: str
    distro: str | None = None
    windows: bool = WINDOWS

    def argv(self, *command: str) -> list[str]:
        if not self.windows:
            return list(command)
        distro = ["-d", self.distro] if self.distro else []
        return ["wsl.exe", *distro, "--cd", self.project, "--exec", *command]


def find_target(script: str, distro: str | None, project: str | None, *, windows: bool = WINDOWS) -> Target:
    """Explicit settings win. Otherwise use the folder that holds this file."""
    if project and not project.startswith("/"):
        raise LauncherError(f"The project must be a full Linux path (received {project})")
    if not windows:
        return Target(project or os.path.dirname(os.path.realpath(script)), None, False)
    # realpath also turns a mapped drive into its \\wsl.localhost location.
    located = split_wsl_path(os.path.abspath(script)) or split_wsl_path(os.path.realpath(script))
    if project:
        return Target(project, distro or (located[0] if located else None), True)
    if not located:
        raise LauncherError(
            "This copy is outside WSL, so the geoservice folder is unknown.\n"
            "Pass --distro <distro> --project /home/<you>/projects/geoservice\n"
            "or set GEOSERVICE_DISTRO and GEOSERVICE_PROJECT.")
    return Target(located[1].rsplit("/", 1)[0] or "/", distro or located[0], True)


# --- Reading state --------------------------------------------------------------


def parse_ps(text: str) -> dict[str, dict]:
    """`docker compose ps --format json` prints one object per line, or an array in older releases."""
    text = text.strip()
    if not text:
        return {}
    rows = json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
    return {row["Service"]: row for row in rows}


def env_value(text: str, key: str, default: str) -> str:
    for line in text.splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip() == key:
            value = re.split(r"\s+#", value.strip())[0].strip("'\"")
            return value or default
    return default


def new_env(template: str, password: str) -> str:
    text, count = re.subn(r"^POSTGRES_PASSWORD=[ \t]*$", "POSTGRES_PASSWORD=" + password, template, flags=re.M)
    if count != 1:
        raise LauncherError(".env.example needs exactly one empty POSTGRES_PASSWORD= line. Restore it from Git.")
    return text


@dataclass
class State:
    docker: bool = False
    configured: bool = True
    services: dict = field(default_factory=dict)
    port: int = DEFAULT_PORT
    health: dict | None = None
    problem: str = ""

    def running(self, service: str) -> bool:
        return self.services.get(service, {}).get("State") == "running"

    def describe(self, service: str) -> str:
        if not self.docker:
            return "unknown"
        row = self.services.get(service)
        if not row:
            return "not running"
        if row.get("State") != "running":
            return "stopped"
        health = row.get("Health")
        return "running" if health in ("healthy", "", None) else health

    @property
    def ok(self) -> bool:
        return bool(self.health) and self.health.get("status") == "ok"

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}"


# --- Terminal -------------------------------------------------------------------


class Terminal:
    COLOURS = {"green": "32", "yellow": "33", "red": "31", "cyan": "36", "dim": "90", "bold": "1"}
    ASCII = str.maketrans({"╭": "+", "╮": "+", "╰": "+", "╯": "+", "─": "-", "│": "|",
                           "●": "*", "○": "o", "✓": "+", "✗": "x"})

    def __init__(self, plain: bool = False):
        self.interactive = sys.stdin.isatty() and sys.stdout.isatty()
        try:
            "╭─●○✓✗".encode(sys.stdout.encoding or "ascii")
            self.unicode = not plain
        except (UnicodeEncodeError, LookupError):
            self.unicode = False
        # Names from Docker or paths must never crash output on a legacy code page.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        self.colour = (not plain and sys.stdout.isatty() and not os.environ.get("NO_COLOR")
                       and os.environ.get("TERM") != "dumb")
        self.modes = self.read_console() if WINDOWS else {}
        if -10 in self.modes:
            # An earlier program may have left raw mode behind. Require Ctrl+C, whole lines
            # and echo (1, 2, 4), without raw key sequences (0x200).
            self.modes[-10] = (self.modes[-10] | 7) & ~0x200
        if self.colour and WINDOWS:
            output = self.modes.get(-11)
            # Bit 4 turns on colour codes. Very old consoles refuse it.
            self.colour = output is not None and self.set_console(-11, output | 4)
            if self.colour:
                self.modes[-11] = output | 4

    @staticmethod
    def kernel():
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        return kernel

    def read_console(self) -> dict[int, int]:
        from ctypes import byref, wintypes
        kernel, modes = self.kernel(), {}
        for handle in (-10, -11):  # Standard input and output
            mode = wintypes.DWORD()
            if kernel.GetConsoleMode(kernel.GetStdHandle(handle), byref(mode)):
                modes[handle] = mode.value
        return modes

    def set_console(self, handle: int, mode: int) -> bool:
        kernel = self.kernel()
        return bool(kernel.SetConsoleMode(kernel.GetStdHandle(handle), mode))

    def restore(self) -> None:
        """An interrupted wsl.exe leaves the console in raw mode, where Enter no longer works."""
        for handle, mode in self.modes.items():
            self.set_console(handle, mode)

    def prompt(self, text: str) -> str:
        self.restore()
        return input(text)

    def paint(self, text: str, colour: str) -> str:
        return f"\x1b[{self.COLOURS[colour]}m{text}\x1b[0m" if self.colour else text

    def out(self, text: str = "") -> None:
        print(text if self.unicode else text.translate(self.ASCII), flush=True)

    def clear(self) -> None:
        self.restore()
        if self.colour:
            print("\x1b[2J\x1b[H", end="", flush=True)

    def box(self, title: str, rows: list[list[tuple[str, str | None]]]) -> None:
        """Rows hold (text, colour) pieces, so padding ignores colour codes."""
        width = max([44, len(title) + 4, *(sum(len(text) for text, _ in row) for row in rows)])
        self.out("╭─ " + self.paint(title, "bold") + " " + "─" * (width - len(title) - 1) + "╮")
        for row in rows:
            body = "".join(self.paint(text, colour) if colour else text for text, colour in row)
            self.out("│ " + body + " " * (width - sum(len(text) for text, _ in row)) + " │")
        self.out("╰" + "─" * (width + 2) + "╯")


# --- Actions --------------------------------------------------------------------


class Launcher:
    def __init__(self, target: Target, terminal: Terminal, yes: bool = False):
        self.target, self.term, self.yes = target, terminal, yes
        self.env = dict(os.environ, WSL_UTF8="1")

    # Running commands

    def capture(self, *command: str, stdin: str | None = None, timeout: float = 20) -> subprocess.CompletedProcess:
        argv = self.target.argv(*command)
        source = {"input": stdin.encode()} if stdin is not None else {"stdin": subprocess.DEVNULL}
        try:
            done = subprocess.run(argv, capture_output=True, timeout=timeout, env=self.env,
                                  cwd=None if self.target.windows else self.target.project, **source)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(argv, 124, "", f"{command[0]} did not answer within {timeout:g} seconds.")
        except OSError as exc:
            return subprocess.CompletedProcess(argv, 127, "", f"Cannot run {argv[0]}: {exc.strerror}")
        return subprocess.CompletedProcess(argv, done.returncode, done.stdout.decode("utf-8", "replace"),
                                           done.stderr.decode("utf-8", "replace"))

    def stream(self, *command: str) -> int:
        """Show output live. Ctrl+C reaches the child too, so let it finish cleanly."""
        self.term.out(self.term.paint("> " + " ".join(command), "dim"))
        try:
            child = subprocess.Popen(self.target.argv(*command), stdin=subprocess.DEVNULL, env=self.env,
                                     cwd=None if self.target.windows else self.target.project)
        except OSError as exc:
            raise LauncherError(f"Cannot run {command[0]}: {exc.strerror}") from exc
        try:
            return child.wait()
        except KeyboardInterrupt:
            try:
                child.wait(timeout=10)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                child.kill()
            raise
        finally:
            self.term.restore()

    def compose(self, *arguments: str) -> int:
        return self.stream("docker", "compose", *arguments)

    def ask(self, question: str, *, default: bool = False) -> bool:
        if self.yes:
            return True
        if not self.term.interactive:
            raise LauncherError(f"{question}\nConfirmation needed. Run this in a terminal, or add --yes to agree.")
        try:
            answer = self.term.prompt(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
        except EOFError:
            return False
        return default if not answer else answer in ("y", "yes")

    # State

    def check_project(self) -> None:
        # wsl.exe --cd continues in another folder when the path is missing, so test it by full path.
        path = self.target.project.rstrip("/") + "/compose.yaml"
        probe = Target("/", self.target.distro, self.target.windows).argv("test", "-f", path)
        try:
            done = subprocess.run(probe, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, env=self.env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LauncherError("WSL did not respond. Check it with: wsl --status") from exc
        if done.returncode == 0:
            return
        detail = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
        if done.returncode == 1 and not detail:
            raise LauncherError(f"No geoservice project at {self.target.project}. Set --project or GEOSERVICE_PROJECT.")
        raise LauncherError(f"{detail}\nCannot open WSL distro {self.target.distro or '(default)'}. "
                            "List yours with: wsl -l -v\nThen set --distro or GEOSERVICE_DISTRO.")

    def has_env(self) -> bool:
        done = self.capture("test", "-e", ".env")
        if done.returncode not in (0, 1):
            raise LauncherError(f"{done.stderr.strip()}\nCannot read the project folder. Check WSL and try again.")
        return done.returncode == 0

    def setting(self, key: str, default: str) -> str:
        # Fetch only the requested line. The password stays in WSL.
        return env_value(self.capture("grep", "-E", f"^{key}=", ".env").stdout, key, default)

    def docker_problem(self) -> str:
        done = self.capture("docker", "version", "--format", "{{.Server.Version}}")
        return "" if done.returncode == 0 else (done.stderr or done.stdout).strip() or "Docker is not responding."

    def health(self, port: int) -> dict | None:
        try:
            # Ignore any system proxy for this local address.
            with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/health", timeout=4) as response:
                body = response.read()
        except HTTPError as exc:
            body = exc.read()
        except OSError:
            return None
        try:
            value = json.loads(body)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def state(self) -> State:
        state = State(configured=self.has_env())
        if not state.configured:
            state.problem = self.docker_problem()
            state.docker = not state.problem
            return state
        port = self.setting("API_PORT", str(DEFAULT_PORT))
        state.port = int(port) if port.isdigit() else DEFAULT_PORT
        done = self.capture("docker", "compose", "ps", "-a", "--format", "json")
        if done.returncode:
            state.problem = self.docker_problem()
            state.docker = not state.problem
            state.problem = state.problem or done.stderr.strip()
            return state
        state.docker = True
        state.services = parse_ps(done.stdout)
        if state.running("gis"):
            state.health = self.health(state.port)
        return state

    # Guards

    def require_docker(self) -> None:
        problem = self.docker_problem()
        if problem:
            raise LauncherError(f"{problem}\nDocker is not available. Choose Start to launch Docker Desktop.")

    def ensure_docker(self) -> None:
        problem = self.docker_problem()
        if not problem:
            return
        self.term.out(self.term.paint(problem, "dim"))
        manual = "Start Docker Desktop, or Docker Engine inside WSL, then try again."
        program = shutil.which("docker.exe")
        if not program:
            raise LauncherError("Docker is not running. " + manual)
        if not self.ask("Docker is not running. Start Docker Desktop now?", default=True):
            raise LauncherError("Docker is not running. " + manual)
        self.term.out("Starting Docker Desktop. This can take a few minutes...")
        try:
            subprocess.run([program, "desktop", "start"], stdin=subprocess.DEVNULL, timeout=240)
        except (OSError, subprocess.TimeoutExpired):
            pass  # The check below decides.
        deadline = time.monotonic() + 120
        while self.docker_problem():
            if time.monotonic() > deadline:
                raise LauncherError("Docker Desktop did not become ready. Check its window, and that "
                                    "Settings > Resources > WSL integration includes your distro.")
            time.sleep(3)

    def require_env(self) -> None:
        if self.has_env():
            return
        self.refuse_lost_password()
        raise LauncherError("This installation has no .env yet. Run First-time setup.")

    def refuse_lost_password(self) -> None:
        """A new password would not open an existing database volume."""
        # Only called without .env. The placeholder satisfies Compose, so no secret is read.
        done = self.capture("env", "POSTGRES_PASSWORD=unused", "docker", "compose", "config", "--format", "json")
        volumes = self.capture("docker", "volume", "ls", "--format", "{{.Name}}")
        if done.returncode or volumes.returncode:
            raise LauncherError((done.stderr + volumes.stderr).strip() + "\nCannot check for an existing database.")
        name = json.loads(done.stdout)["volumes"]["pgdata"]["name"]
        if name in volumes.stdout.split():
            raise LauncherError(
                f".env is missing, but the database volume {name} exists.\n"
                "Restore the original .env from your backup. A new password would not open this database.")

    def guard_running_work(self, verb: str) -> None:
        """Imports run inside the containers. The catalog state can be stale, so look at processes."""
        done = self.capture("docker", "compose", "ps", "-a", "--format", "json")
        if done.returncode:
            raise LauncherError(done.stderr.strip() + "\nCannot check for a running import. Nothing was changed.")
        services = parse_ps(done.stdout)
        if not any(row.get("State") == "running" for row in services.values()):
            return
        listings = []
        if services.get("gis", {}).get("State") == "running":
            listings.append(self.capture("docker", "compose", "top", "gis"))
        # Imports started with `docker compose run` live in their own container.
        project = next(iter(services.values()))["Project"]
        listings.append(self.capture("docker", "ps", "--no-trunc", "--filter",
                                     f"label=com.docker.compose.project={project}", "--format", "{{.Command}}"))
        if any(BUSY.search(item.stdout) for item in listings):
            warning = "An import, backup or restore is running. This would interrupt it."
        elif any(item.returncode for item in listings):
            warning = "Could not check whether an import is running. This would interrupt it."
        else:
            return
        self.term.out(self.term.paint(warning, "yellow"))
        if not self.ask(f"{verb} anyway?"):
            raise LauncherError("Cancelled. Nothing was changed.")

    def require_api(self) -> State:
        self.require_docker()
        self.require_env()
        state = self.state()
        if not state.running("gis"):
            raise LauncherError("The service is not running. Choose Start first.")
        return state

    @staticmethod
    def check(code: int, hint: str) -> None:
        if code:
            raise LauncherError(f"{hint} (exit code {code})")

    # Menu entries

    def up(self, *extra: str) -> None:
        self.ensure_storage_config()
        self.check(self.compose(*UP, *extra),
                   "The service did not start. Read the message above, then open Logs. "
                   "If the port is in use, change API_PORT in .env.")
        state = self.state()
        if not state.ok:
            raise LauncherError(f"The containers started, but {state.url}/health does not report ok. Open Logs.")
        self.term.out(self.term.paint(f"Ready at {state.url}", "green"))

    def start(self) -> None:
        self.ensure_docker()
        self.require_env()
        # Compose replaces the container when its settings changed, which also ends an import.
        self.guard_running_work("Start")
        self.up()

    def stop(self) -> None:
        self.require_docker()
        self.require_env()
        self.guard_running_work("Stop")
        self.check(self.compose("stop"), "The service did not stop. Read the message above.")
        self.term.out(self.term.paint("Stopped. Your data is kept.", "green"))

    def restart(self) -> None:
        self.ensure_docker()
        self.require_env()
        self.guard_running_work("Restart")
        self.check(self.compose("stop"), "The service did not stop. Read the message above.")
        self.up()

    def logs(self) -> None:
        self.require_docker()
        self.require_env()
        follow = ["--follow"] if self.term.interactive else []
        if follow:
            self.term.out("Press Ctrl+C to leave the logs.")
        try:
            code = self.compose("logs", "--tail", "60", *follow)
        except KeyboardInterrupt:
            self.term.out()
            return
        self.check(code, "Could not read the logs.")

    def docs(self) -> None:
        state = self.require_api()
        if not state.health:
            raise LauncherError(f"{state.url} does not answer yet. Try again shortly or open Logs.")
        url = state.url + "/docs"
        self.term.out(f"Opening {url}")
        explorer = None if WINDOWS else shutil.which("explorer.exe")
        if explorer:
            subprocess.run([explorer, url])  # Exits 1 even on success.
        elif not webbrowser.open(url):
            raise LauncherError("Could not open a browser. Copy the address above.")

    def status(self) -> None:
        state = self.state()
        self.panel(state)
        if not state.ok:
            raise LauncherError("The service is not ready.")

    def regions(self) -> list[str]:
        done = self.capture("docker", "compose", *CLI, "datasets", "list", "--json", timeout=60)
        if done.returncode:
            raise LauncherError(f"{done.stderr.strip()}\nCould not read the dataset catalog. Open Logs.")
        return [region["id"] for region in json.loads(done.stdout)["regions"]]

    def datasets(self) -> None:
        self.require_api()
        for region in self.regions():
            self.check(self.compose(*CLI, "datasets", "status", region), "Could not read the dataset status.")

    def updates(self) -> None:
        self.require_api()
        self.term.out("This contacts the data providers. It downloads no map data.")
        for region in self.regions():
            self.check(self.compose(*CLI, "datasets", "check-updates", region), "The update check failed.")

    def setup(self) -> None:
        self.ensure_docker()
        self.check(self.stream("docker", "compose", "version"), "Docker Compose is missing. Update Docker Desktop.")
        exists = self.has_env()
        if exists:
            self.guard_running_work("Rebuild")
            self.term.out("Keeping the existing .env.")
        else:
            self.refuse_lost_password()
            self.term.out("A new .env with a random password will be created.")
        if not self.ask("Build and start geoservice? The first build needs internet access.", default=True):
            raise LauncherError("Cancelled. Nothing was changed.")
        if not exists:
            self.create_env()
        self.prepare_data()
        self.up("--build")
        self.term.out("Map data is imported separately. See README.md.")

    def create_env(self) -> None:
        template = self.capture("cat", ".env.example")
        if template.returncode:
            raise LauncherError("Cannot read .env.example. Restore it from Git.")
        content = new_env(template.stdout, secrets.token_hex(32))
        # noclobber makes the shell refuse an .env that appeared meanwhile. The text goes through stdin.
        done = self.capture("sh", "-c", "umask 077; set -C; cat > .env", stdin=content)
        if done.returncode:
            raise LauncherError("Could not create .env. An existing file is never replaced. Check folder permissions.")
        self.term.out("Created .env. Keep a private copy: the database needs this password.")

    def ensure_storage_config(self):
        done = self.capture("sh", "-c", "test -e geoservice.yaml || cp -n geoservice.example.yaml geoservice.yaml")
        self.check(done.returncode, "Cannot initialize geoservice.yaml. Check the checkout and permissions")

    def storage(self, as_json=False, required=0):
        command = ["env", "PYTHONPATH=src", "python3", "-m", "local_gis.storage_host"]
        if required:
            command.extend(["--required-bytes", str(required)])
        if as_json:
            command.append("--json")
        done = self.capture(*command, timeout=180)
        if done.returncode:
            raise LauncherError(done.stderr.strip() or "Cannot inspect storage. Start the service and retry.")
        print(done.stdout, end="")

    def prepare_data(self) -> None:
        folder = self.setting("DATA_ROOT", "./data")
        guard = self.capture("sh", "config/live-storage.sh", "check", folder)
        self.check(guard.returncode, guard.stderr.strip() or "Check DATA_ROOT on the WSL filesystem")
        done = self.capture("mkdir", "-p", "--", folder)
        if done.returncode:
            raise LauncherError(f"{done.stderr.strip()}\nCannot create the data folder.")
        if self.capture("stat", "-c", "%u", "--", folder).stdout.strip() != "1000":
            self.term.out(self.term.paint(
                f"Warning: the service runs as user 1000, which does not own {folder}. It needs write access.", "yellow"))

    def rebuild(self) -> None:
        self.ensure_docker()
        self.require_env()
        self.guard_running_work("Rebuild")
        self.up("--build")

    def styles(self) -> None:
        self.require_api()
        self.check(self.compose(*CLI, "styles", "validate"), "A map style is invalid. Fix the field named above.")

    def smoke(self) -> None:
        self.require_api()
        self.check(self.stream("bash", "tests/smoke.sh"), "The smoke test failed. Read the message above.")
        self.term.out(self.term.paint("Smoke test passed.", "green"))

    # Screens

    def panel(self, state: State) -> None:
        def service(label: str, name: str, extra: str = "") -> list:
            text = state.describe(name)
            if name == "gis" and text == "running" and not state.ok:
                text = "not responding" if state.health is None else "unavailable"
            colour = {"running": "green", "starting": "yellow", "stopped": "dim", "not running": "dim",
                      "unknown": "dim"}.get(text, "red")
            dot = "○" if colour == "dim" else "●"
            return [(f"{label:<9}", "bold"), (f"{dot} {text}", colour), (extra, "cyan")]

        docker = ("● running", "green") if state.docker else ("○ not available", "red")
        rows = [[(f"{'Docker':<9}", "bold"), docker], service("Database", "db"),
                service("API", "gis", f"   {state.url}" if state.ok else "")]
        data = [(f"{'Data':<9}", "bold")]
        if state.ok:
            for item in state.health.get("components", []):
                name = COMPONENTS.get(item["component"], item["component"])
                data += [(name + " ", None), ("✓" if item["ready"] else "✗", "green" if item["ready"] else "red"),
                         ("  ", None)]
        else:
            data.append(("shown when the API is running", "dim"))
        self.term.box("Geoservice", rows + [data])
        if not state.configured:
            self.term.out(self.term.paint(" No .env found. Use First-time setup.", "yellow"))
        if state.problem:
            self.term.out(self.term.paint(" " + state.problem.splitlines()[0], "yellow"))

    def draw_menu(self, state: State) -> None:
        self.term.clear()
        self.panel(state)
        group = None
        for number, action in enumerate(MENU, 1):
            if action.group != group:
                group = action.group
                self.term.out("\n " + self.term.paint(group, "bold"))
            self.term.out(f" {self.term.paint(f'{number:>3}', 'cyan')}  {action.label}")
        self.term.out(f"\n {self.term.paint('  q', 'cyan')}  Quit (the service keeps running)\n")

    def menu(self) -> int:
        while True:
            try:
                self.term.clear()
                self.term.out(self.term.paint("Checking status...", "dim"))
                self.draw_menu(self.state())
                choice = self.term.prompt(" Choose: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                self.term.out()
                return 0
            if choice in ("q", "quit", "exit"):
                return 0
            if not choice:
                continue
            self.term.out()
            try:
                if re.fullmatch(r"[0-9]{1,3}", choice) and 1 <= int(choice) <= len(MENU):
                    MENU[int(choice) - 1].run(self)
                else:
                    self.term.out("Enter a number from the menu, or q.")
            except LauncherError as exc:
                self.term.out(self.term.paint(str(exc), "red"))
            except KeyboardInterrupt:
                self.term.out("\nInterrupted. Check the status before you continue.")
            try:
                self.term.prompt("\n Press Enter to return to the menu. ")
            except (EOFError, KeyboardInterrupt):
                self.term.out()


@dataclass(frozen=True)
class Action:
    name: str
    group: str
    label: str
    run: Callable[[Launcher], None]


# Menu numbers follow this order. Add new entries here.
MENU = [
    Action("start", "Service", "Start", Launcher.start),
    Action("stop", "Service", "Stop", Launcher.stop),
    Action("restart", "Service", "Restart", Launcher.restart),
    Action("logs", "Service", "Logs", Launcher.logs),
    Action("docs", "Service", "Open API docs in the browser", Launcher.docs),
    Action("datasets", "Data", "Dataset status", Launcher.datasets),
    Action("updates", "Data", "Check for updates (online, downloads no map data)", Launcher.updates),
    Action("setup", "Setup and maintenance", "First-time setup", Launcher.setup),
    Action("rebuild", "Setup and maintenance", "Rebuild after code changes", Launcher.rebuild),
    Action("styles", "Setup and maintenance", "Validate map styles", Launcher.styles),
    Action("smoke", "Setup and maintenance", "Smoke test", Launcher.smoke),
    Action("storage", "Data", "Inspect storage, disks and pack locations", Launcher.storage),
]
# The menu always shows the status, so this one is a direct command only.
COMMANDS = [*MENU, Action("status", "", "Show the status panel. Fails if the service is not ready", Launcher.status)]


def main(argv: list[str] | None = None) -> int:
    commands = "\n".join(f"  {action.name:<10}{action.label}" for action in COMMANDS)
    parser = argparse.ArgumentParser(
        prog="geoservice.py", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Manage geoservice. Run without a command for the menu.",
        epilog=f"commands:\n{commands}\n\nexit codes: 0 success, 1 failed or cancelled, 2 wrong usage, 130 interrupted")
    parser.add_argument("command", nargs="?", choices=[a.name for a in COMMANDS], metavar="command")
    parser.add_argument("--yes", action="store_true",
                        help="agree to every question, including interrupting a running import")
    parser.add_argument("--required-bytes", type=int, default=0, help="minimum available pack space for storage")
    parser.add_argument("--json", action="store_true", help="machine-readable storage report")
    parser.add_argument("--plain", action="store_true", help="no colours or box characters")
    parser.add_argument("--distro", default=os.environ.get("GEOSERVICE_DISTRO"),
                        help="WSL distro (or set GEOSERVICE_DISTRO)")
    parser.add_argument("--project", default=os.environ.get("GEOSERVICE_PROJECT"),
                        help="Linux path of the checkout (or set GEOSERVICE_PROJECT)")
    args = parser.parse_args(argv)
    if args.required_bytes < 0 or (args.required_bytes and args.command != "storage"):
        parser.error("--required-bytes requires storage and a nonnegative byte count")
    if args.json and args.command != "storage":
        parser.error("--json requires storage")
    if args.yes and not args.command:
        parser.error("--yes needs a command")
    terminal = Terminal(args.plain)
    if not args.command and not terminal.interactive:
        parser.print_help()
        return 2
    try:
        launcher = Launcher(find_target(__file__, args.distro, args.project), terminal, args.yes)
        launcher.check_project()
        if not args.command:
            return launcher.menu()
        if args.command == "storage":
            launcher.storage(args.json, args.required_bytes)
            return 0
        next(a for a in COMMANDS if a.name == args.command).run(launcher)
    except LauncherError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
