#!/usr/bin/env python3
"""Interactive launcher for geoservice. Runs on Windows or inside WSL.

A thin wrapper around Docker Compose and the local_gis CLI. Standard library only.
Imports run only after an operator confirms a plan. Existing data and credentials are retained.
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
BUSY = re.compile(r"local_gis\.cli\s+(?:datasets\s+(?:import-selection|import|osm-selection|terrain-selection)|backup|restore|pack\s+(?:export|restore))\b")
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


GROUPS = {
    "Balkans": "al ba bg gr hr me mk ro rs si xk",
    "Nordics": "dk fi fo is no se",
    "Central Europe": "at ch cz de hu li pl sk",
    "Western Europe": "be fr gb gg ie im je lu mc nl",
    "Southern Europe": "ad cy es it mt pt pt/mainland",
    "Eastern Europe": "by ee ge lt lv md ru tr ua",
    "Continental extract": "europe",
}


def country_groups(countries):
    return {name: sorted((c for c in codes.split() if c in countries), key=lambda c: countries[c]["name"])
            for name, codes in GROUPS.items()}


def select_countries(values, groups):
    known = {code for codes in groups.values() for code in codes}
    aliases = {name.lower(): codes for name, codes in groups.items()}
    aliases["all of europe"] = ["europe"]
    chosen = []
    for value in values:
        key = value.strip().lower().removeprefix("europe/")
        codes = aliases.get(key, [key])
        if any(c not in known for c in codes):
            raise LauncherError(f"Unknown country or group: {value}")
        chosen.extend(codes)
    if "europe" in chosen and len(set(chosen)) > 1:
        raise LauncherError("Choose All of Europe alone.")
    return list(dict.fromkeys("europe/" + c if c != "europe" else c for c in chosen))


def gib(n):
    return f"{n / 2**30:,.2f} GiB"


def country_estimate(row, measured):
    pbf = row["pbf_bytes"]
    area_ratio = row["extract_km2"] / measured["extract_km2"]
    raw = row.get("dem_source_bytes", max(measured["dem_source_bytes"] / measured["source_tiles"],
                                          area_ratio * measured["dem_source_bytes"]))
    cores = row.get("grid_cores", max(1, area_ratio * measured["grid_cores"]))
    osm = pbf / measured["pbf_bytes"]
    terrain = cores / measured["grid_cores"]
    flat_nodes = 128 << 30 if pbf >= 8 << 30 else 0
    osm_peak = pbf + osm * measured["osm_peak_db_bytes"] * measured["db_peak_margin"] + flat_nodes + (384 << 20)
    derived = sum(measured[k + "_bytes"] for k in ("dem", "contours", "hillshade"))
    terrain_peak = pbf + raw + osm * measured["osm_final_db_bytes"] + terrain * derived + (256 << 20)
    seconds = osm * measured["osm_build_seconds"] + terrain * sum(
        measured[k + "_seconds"] for k in ("dem", "contours", "hillshade"))
    return pbf + raw, max(osm_peak, terrain_peak), seconds


# --- Reading state --------------------------------------------------------------


def parse_ps(text: str, *, include_jobs: bool = False) -> dict[str, dict]:
    """`docker compose ps --format json` prints one object per line, or an array in older releases."""
    text = text.strip()
    if not text:
        return {}
    rows = json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
    services = {}
    for row in rows:
        oneoff = "com.docker.compose.oneoff=true" in row.get("Labels", "").lower().split(",")
        if not oneoff or include_jobs:
            key = row["Name"] if oneoff else row["Service"]
            services[key] = row
    return services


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
        services = parse_ps(done.stdout, include_jobs=True)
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
        if not self.term.interactive:
            raise LauncherError("Manual confirmation required to interrupt running work. Open the menu.")
        if self.request(f"{verb} anyway? [y/N] ").lower() not in ("y", "yes"):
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

    def checked_output(self, *command, timeout=60):
        result = self.capture(*command, timeout=timeout)
        self.check(result.returncode, result.stderr.strip() or "Command failed. Check the service and storage.")
        return result.stdout

    def request(self, prompt):
        try:
            return self.term.prompt(prompt).strip()
        except EOFError:
            raise LauncherError("Input ended. Operation cancelled.") from None

    def operator(self):
        return json.loads(self.checked_output("docker", "compose", *CLI, "storage", "report", "--json",
                                              timeout=180))

    def host(self, *args):
        self.check(self.stream("env", "PYTHONPATH=src", "python3", "-m", "local_gis.launcher_host", *args),
                   "Operator action failed")

    def choose(self, values=()):
        self.require_api()
        report = self.operator()
        book = json.loads(self.checked_output("cat", "config/country-choices.json"))
        catalog = json.loads(self.checked_output("docker", "compose", *CLI, "datasets", "list", "--json"))
        ready = {r["id"]: [d["component"] for d in r["datasets"] if d["ready"]] for r in catalog["regions"]}
        groups = country_groups(book["countries"])
        self.term.out(f"Planning snapshot {book['observed']}. Approximate uncached download, working disk "
                      "and build time (transfer time excluded). Live preflight runs before import.")
        self.term.out(f"DATA_ROOT free: {gib(report['data_root']['free_bytes'])}. "
                      f"Saved selection: {', '.join(report['operator']['selected_areas']) or 'none'}")
        for group, codes in groups.items():
            self.term.out("\n" + group + "   | download | working disk | build | installed layers")
            for code in codes:
                row = book["countries"][code]
                download, disk, seconds = country_estimate(row, book["calibration"])
                installed = ", ".join(ready.get("europe/" + code, [])) or "none"
                if code == "europe":
                    installed = f"{sum(bool(layers) for layers in ready.values())} installed areas"
                self.term.out(f"  {code:<12} {row['name']:<28} {gib(download):>11} {gib(disk):>12} "
                              f"{max(1, round(seconds/60)):>6} min   {installed}")
        if not values:
            values = self.request("\nCountry codes or group names (comma-separated, blank to keep): ").split(",")
            if not any(v.strip() for v in values):
                return
        selected = select_countries(values, groups)
        self.require_choice("Save " + ", ".join(selected) + " to the operator configuration?")
        self.host("choose", *selected)

    def require_choice(self, prompt):
        if not self.ask(prompt):
            raise LauncherError("Cancelled.")

    def pack_location(self, name=None, path=None, default=False):
        self.require_api()
        config = self.operator()["operator"]
        for key, value in config["pack_locations"].items():
            self.term.out(f"{key}: {value}" + (" (default)" if key == config["default_pack_location"] else ""))
        if name is None:
            name = self.request("Location name to add or edit (blank to keep): ")
            if not name:
                return
            path = self.request("Directory (Windows, WSL or relative to DATA_ROOT): ")
            default = self.ask("Make this the default pack location?")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name) or not path:
            raise LauncherError("Use a lowercase location name and a directory.")
        self.require_choice(f"Save {name} = {path}" + (" as default?" if default else "?"))
        self.host("location", name, path, "default" if default else "keep")

    def pack_export(self, location=None, sources=None):
        self.require_api()
        config = self.operator()["operator"]
        if sources is None:
            self.term.out("Locations: " + ", ".join(config["pack_locations"]))
            location = self.request(f"Export location [{config['default_pack_location']}]: ") or None
            sources = self.ask("Include raw provider sources?")
        name = location or config["default_pack_location"]
        if name not in config["pack_locations"]:
            raise LauncherError("Unknown pack location. Open Pack location settings.")
        path = config["pack_locations"][name]
        self.require_choice(f"Export to {name} ({path}), raw sources {'on' if sources else 'off'}?")
        self.host("export", path, *(["--include-sources"] if sources else []))

    def pack_list(self):
        self.require_api()
        self.host("list")

    def pack_verify(self, path=None):
        self.require_docker()
        self.require_env()
        self.host("verify", path or self.request("Pack directory: "))

    def pack_restore(self, path=None):
        self.require_api()
        path = path or self.request("Pack directory: ")
        self.host("restore", path, "--dry-run")
        if self.request("Type RESTORE to activate this pack and retain the previous data: ") != "RESTORE":
            raise LauncherError("Cancelled. The current installation is still active.")
        self.host("restore", path)
        self.datasets()

    def import_job(self, project, running=False):
        args = ["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}",
                "--filter", "label=geoservice.selection-job=1"]
        if running:
            args += ["--filter", "status=running"]
        ids = self.checked_output(*args, "--format", "{{.ID}}").splitlines()
        return ids[0] if ids else None

    def follow_job(self, job):
        self.term.out(f"Import job {job}. Closing this window or pressing Ctrl+C detaches the viewer. "
                      "Run import-progress to reconnect.")
        self.check(self.stream("docker", "logs", "--follow", "--tail", "100", job), "Cannot follow import log")
        code = self.checked_output("docker", "inspect", "--format", "{{.State.ExitCode}}", job).strip()
        if code != "0":
            raise LauncherError(f"Import exited with {code}. Correct the reported issue and run import-selection "
                                "again to reuse verified inputs and completed revisions.")

    def import_progress(self):
        state = self.require_api()
        job = self.import_job(state.services["gis"]["Project"])
        if not job:
            raise LauncherError("No launcher import in this Compose project.")
        self.follow_job(job)

    def import_selection(self):
        state = self.require_api()
        job = self.import_job(state.services["gis"]["Project"], running=True)
        if job:
            self.follow_job(job)
            return
        operator = self.operator()["operator"]
        areas = operator["selected_areas"]
        if not areas:
            raise LauncherError("Choose countries before importing.")
        self.term.out("Contacting Geofabrik for the OSM plan. No map data is downloaded by the plan.")
        result = self.capture("docker", "compose", *CLI, "datasets", "osm-selection", *areas, "--dry-run",
                              timeout=3600)
        if result.returncode:
            self.check(result.returncode, result.stderr.strip() or "OSM plan refused")
        try:
            plan = json.loads(result.stdout)
            planned = list(plan["areas"])
            for item in plan["inputs"]:
                self.term.out(f"{item['id']}: {item['action']}, {gib(item['bytes'])}")
            self.term.out(f"OSM download remaining {gib(plan['download_remaining_bytes'])}; estimated build "
                          f"{max(1, round(plan['estimated_build_seconds']/60))} min. "
                          f"Database peak additional {gib(plan['estimated_db_peak_additional_bytes'])}, "
                          f"work space {gib(plan['estimated_work_bytes'])}.")
            self.term.out(f"Free: database {gib(plan['db_free_bytes'])}, DATA_ROOT {gib(plan['data_free_bytes'])}.")
            for warning in plan["warnings"]:
                self.term.out(warning)
        except (ValueError, KeyError, TypeError) as exc:
            raise LauncherError("Cannot read the import plan. Check the service version before importing.") from exc
        interval = str(operator["default_contour_interval_m"])
        self.term.out(f"After OSM: acquire DEM, generate {interval} m contours, then hillshade for "
                      + ", ".join(planned))
        self.check(self.compose(*CLI, "datasets", "terrain-selection", *areas, "--interval-m", interval,
                                "--dry-run"), "Terrain plan refused")
        self.require_choice("Start this detached import? It may run for hours.")
        out = self.checked_output("docker", "compose", "run", "--detach", "--no-deps", "-T",
                                  "--label", "geoservice.selection-job=1", "gis", "python", "-m", "local_gis.cli",
                                  "datasets", "import-selection", *areas, "--interval-m", interval, "--apply")
        job = out.strip()
        if not re.fullmatch(r"[0-9a-f]{12,64}", job):
            raise LauncherError("Check import-progress for the detached job.")
        self.follow_job(job)

    def setup(self, restore_path=None) -> None:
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
        if restore_path:
            self.pack_restore(restore_path)
        elif not exists and self.term.interactive:
            action = self.request("Initial data: [r]estore pack, [i]mport selection, or Enter to finish: ").lower()
            if action == "r":
                self.pack_restore()
            elif action == "i":
                self.choose()
                self.import_selection()
        else:
            self.term.out("Use pack-restore or choose-countries and import-selection to load data.")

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
    Action("choose-countries", "Geographic data", "Choose countries", Launcher.choose),
    Action("import-selection", "Geographic data", "Plan and import selection", Launcher.import_selection),
    Action("import-progress", "Geographic data", "Reconnect to import progress", Launcher.import_progress),
    Action("pack-list", "Data packs", "List configured packs", Launcher.pack_list),
    Action("pack-export", "Data packs", "Export a pack", Launcher.pack_export),
    Action("pack-verify", "Data packs", "Verify a pack", Launcher.pack_verify),
    Action("pack-restore", "Data packs", "Restore and activate a pack", Launcher.pack_restore),
    Action("pack-location", "Storage", "Edit a pack location", Launcher.pack_location),
]
# The menu always shows the status, so this one is a direct command only.
COMMANDS = [*MENU, Action("status", "", "Show the status panel. Fails if the service is not ready", Launcher.status)]


def main(argv: list[str] | None = None) -> int:
    commands = "\n".join(f"  {action.name:<20}{action.label}" for action in COMMANDS)
    parser = argparse.ArgumentParser(
        prog="geoservice.py", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Manage geoservice. Run without a command for the menu.",
        epilog=f"commands:\n{commands}\n\nexit codes: 0 success, 1 failed or cancelled, 2 wrong usage, 130 interrupted")
    parser.add_argument("command", nargs="?", choices=["menu", *[a.name for a in COMMANDS]], metavar="command")
    parser.add_argument("values", nargs="*", help="country codes/groups, pack path, or location name and path")
    parser.add_argument("--location", help="configured export location")
    parser.add_argument("--include-sources", action="store_true", help="include raw sources in a pack export")
    parser.add_argument("--default", action="store_true", help="make the edited pack location the default")
    parser.add_argument("--restore-pack", help="restore this pack after first-time setup")
    parser.add_argument("--yes", action="store_true",
                        help="confirm ordinary setup, selection, import and export prompts")
    parser.add_argument("--required-bytes", type=int, default=0, help="minimum available pack space for storage")
    parser.add_argument("--json", action="store_true", help="machine-readable storage report")
    parser.add_argument("--plain", action="store_true", help="no colours or box characters")
    parser.add_argument("--distro", default=os.environ.get("GEOSERVICE_DISTRO"),
                        help="WSL distro (or set GEOSERVICE_DISTRO)")
    parser.add_argument("--project", default=os.environ.get("GEOSERVICE_PROJECT"),
                        help="Linux path of the checkout (or set GEOSERVICE_PROJECT)")
    args = parser.parse_intermixed_args(argv)
    for option, required in ((args.location, "pack-export"), (args.include_sources, "pack-export"),
                             (args.default, "pack-location"), (args.restore_pack, "setup")):
        if option and args.command != required:
            parser.error(f"This option requires {required}")
    counts = {"pack-verify": 1, "pack-restore": 1, "pack-location": 2}
    if args.command in counts and len(args.values) != counts[args.command]:
        parser.error(f"{args.command} needs {counts[args.command]} argument(s)")
    if args.values and args.command not in (*counts, "choose-countries"):
        parser.error("Unexpected positional arguments")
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
        if not args.command or args.command == "menu":
            if args.yes:
                parser.error("--yes is unavailable in the menu")
            terminal.interactive = True
            return launcher.menu()
        if args.command == "choose-countries":
            launcher.choose(args.values)
            return 0
        if args.command == "pack-export":
            launcher.pack_export(args.location, args.include_sources)
            return 0
        if args.command == "pack-location":
            launcher.pack_location(*args.values, default=args.default)
            return 0
        if args.command in ("pack-verify", "pack-restore"):
            next(a for a in COMMANDS if a.name == args.command).run(launcher, args.values[0])
            return 0
        if args.command == "setup":
            launcher.setup(args.restore_pack)
            return 0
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
