"""Launcher logic without Docker or WSL. Live Windows checks are recorded in the docs."""

import json
import re
import subprocess
from pathlib import Path

import pytest

import geoservice
from geoservice import Launcher, LauncherError, State, Target, Terminal, env_value, find_target, new_env, parse_ps

DRIVE = chr(65) + ":"
UNC = r"\\wsl.localhost\ExampleDistro\srv\operator\geo service\geoservice.py"
RUNNING = "\n".join(json.dumps({"Service": s, "State": "running", "Health": "healthy", "Project": "geo"})
                    for s in ("db", "gis"))
IMPORT = "gis 1 1000 python -m local_gis.cli datasets import europe/portugal/mainland --component dem"


@pytest.mark.parametrize("path, expected", [
    (UNC, ("ExampleDistro", "/srv/operator/geo service/geoservice.py")),
    (r"\\wsl$\SecondDistro\srv\x.py", ("SecondDistro", "/srv/x.py")),
    (r"\\?\UNC\WSL.LOCALHOST\Test-Release\srv\x.py", ("Test-Release", "/srv/x.py")),
    ("//wsl.localhost/ExampleDistro/srv/x.py", ("ExampleDistro", "/srv/x.py")),
    (DRIVE + r"\tools\geoservice.py", None),
    (r"\\server\share\geoservice.py", None),
])
def test_split_wsl_path(path, expected):
    assert geoservice.split_wsl_path(path) == expected


def test_target_and_overrides(monkeypatch):
    # Path functions differ per platform. The Windows cases here are already absolute.
    monkeypatch.setattr(geoservice.os.path, "abspath", lambda path: path)
    monkeypatch.setattr(geoservice.os.path, "realpath", lambda path: path)
    assert find_target(UNC, None, None, windows=True) == Target("/srv/operator/geo service", "ExampleDistro", True)
    assert find_target(UNC, "Other", "/srv/geo", windows=True) == Target("/srv/geo", "Other", True)
    assert find_target(DRIVE + r"\geoservice.py", None, "/srv/geo", windows=True) == Target("/srv/geo", None, True)
    assert find_target("/srv/geo/geoservice.py", None, None, windows=False) == Target("/srv/geo", None, False)
    with pytest.raises(LauncherError, match="--project"):
        find_target(DRIVE + r"\geoservice.py", None, None, windows=True)
    with pytest.raises(LauncherError, match="full Linux path"):
        find_target(UNC, None, "relative", windows=True)


def test_command_building():
    command = ("docker", "compose", "ps")
    assert Target("/srv/a b", "ExampleDistro", True).argv(*command) == [
        "wsl.exe", "-d", "ExampleDistro", "--cd", "/srv/a b", "--exec", *command]
    assert Target("/srv", None, True).argv(*command) == ["wsl.exe", "--cd", "/srv", "--exec", *command]
    assert Target("/srv", None, False).argv(*command) == list(command)


def test_status_parsing():
    assert parse_ps("") == {}
    services = parse_ps(RUNNING)
    assert services == parse_ps("[" + RUNNING.replace("\n", ",") + "]")
    state = State(docker=True, services=services)
    assert state.describe("gis") == "running" and not state.ok
    services["gis"]["Health"] = "unhealthy"
    services["db"]["State"] = "exited"
    assert [state.describe(s) for s in ("gis", "db", "x")] == ["unhealthy", "stopped", "not running"]
    assert State().describe("gis") == "unknown"


def test_env_parsing_and_template():
    assert env_value("A=1\nAPI_PORT='8010' # mine\n", "API_PORT", "8000") == "8010"
    assert env_value("API_PORT=\n", "API_PORT", "8000") == env_value("", "API_PORT", "8000") == "8000"
    template = "# help\nPOSTGRES_PASSWORD=\nX=1\n"
    assert new_env(template, "secret") == "# help\nPOSTGRES_PASSWORD=secret\nX=1\n"
    with pytest.raises(LauncherError):
        new_env("POSTGRES_PASSWORD=already\n", "secret")


class Fake(Launcher):
    """Answers captured commands from a table and records streamed ones."""

    def __init__(self, answers, *, yes=False, interactive=False):
        terminal = Terminal(plain=True)
        terminal.interactive = interactive
        super().__init__(Target("/srv/geo", "ExampleDistro", True), terminal, yes)
        self.answers, self.streamed, self.captured = answers, [], []

    def capture(self, *command, stdin=None, timeout=20):
        self.captured.append((command, stdin))
        if stdin is not None:
            self.answers = {**self.answers, "test -e .env": ""}  # .env now exists.
        line = " ".join(command)
        for prefix, answer in self.answers.items():
            if line.startswith(prefix):
                code, out = answer if isinstance(answer, tuple) else (0, answer)
                return subprocess.CompletedProcess(command, code, out, "")
        return subprocess.CompletedProcess(command, 0, "", "")

    def stream(self, *command):
        self.streamed.append(" ".join(command))
        return 0

    def health(self, port):
        return {"status": "ok", "components": []}


NO_ENV = {
    "test -e .env": (1, ""),
    "env POSTGRES_PASSWORD=unused docker compose config":
        json.dumps({"volumes": {"pgdata": {"name": "geo_pgdata"}}}),
    "cat .env.example": "POSTGRES_PASSWORD=\n",
    "stat": "1000\n",
}


@pytest.mark.parametrize("action", ["start", "stop", "setup", "rebuild"])
def test_missing_env_with_existing_database_is_refused(action):
    fake = Fake({**NO_ENV, "docker volume ls": "other\ngeo_pgdata\n"}, yes=True)
    with pytest.raises(LauncherError, match="original .env"):
        getattr(fake, action)()
    assert all(stdin is None for _, stdin in fake.captured)
    assert not any(" up " in line for line in fake.streamed)


def test_first_setup_hides_the_new_password(capsys):
    # A similarly named volume belongs to another project.
    fake = Fake({**NO_ENV, "docker volume ls": "my_geo_pgdata\n", "docker compose ps": RUNNING}, yes=True)
    fake.setup()
    (command, content), = [item for item in fake.captured if item[1] is not None]
    password, = re.fullmatch(r"POSTGRES_PASSWORD=([0-9a-f]{64})\n", content).groups()
    assert password not in " ".join([*command, *fake.streamed]) + capsys.readouterr().out
    assert any(" up " in line and "--build" in line for line in fake.streamed)


def test_env_shell_command_never_replaces(tmp_path):
    fake = Fake(NO_ENV)
    fake.create_env()
    command, content = fake.captured[-1]
    first = subprocess.run(command, input=content.encode(), cwd=tmp_path)
    env = tmp_path / ".env"
    assert first.returncode == 0 and env.read_text() == content and env.stat().st_mode & 0o777 == 0o600
    again = subprocess.run(command, input=b"replaced", cwd=tmp_path, capture_output=True)
    assert again.returncode and env.read_text() == content


def test_existing_env_is_kept():
    fake = Fake({"docker compose ps": RUNNING, "stat": "1000\n"}, yes=True)
    fake.setup()
    assert all(stdin is None for _, stdin in fake.captured)
    assert fake.streamed[-1] == "docker compose up --detach --wait --wait-timeout 180 --build"


@pytest.mark.parametrize("busy", [
    {"docker compose top": IMPORT},
    {"docker compose top": "python -m local_gis.cli datasets terrain-selection europe/me --apply"},
    {"docker compose top": "python -m local_gis.cli datasets osm-selection europe/me --apply"},
    {"docker ps": '"/sbin/docker-init -- python -m local_gis.cli datasets import x"'},
    {"docker compose top": "python -m local_gis.cli backup /data/backups/x"},
    {"docker compose top": (1, "")},
])
@pytest.mark.parametrize("action", ["start", "stop", "restart", "rebuild"])
def test_running_import_blocks_by_default(action, busy, monkeypatch):
    answers = {"docker compose ps": RUNNING, **busy}
    fake = Fake(answers)
    with pytest.raises(LauncherError, match="--yes"):
        getattr(fake, action)()
    prompted = Fake(answers, interactive=True)
    monkeypatch.setattr("builtins.input", lambda question: "")
    with pytest.raises(LauncherError, match="Cancelled"):
        getattr(prompted, action)()
    assert fake.streamed == prompted.streamed == []
    agreed = Fake(answers, yes=True)
    getattr(agreed, action)()
    assert agreed.streamed


def test_idle_service_stops_without_a_question():
    fake = Fake({"docker compose ps": RUNNING, "docker compose top": "gis 1 python -m local_gis"})
    fake.stop()
    assert fake.streamed == ["docker compose stop"]


def test_no_destructive_or_import_arguments():
    source = Path(geoservice.__file__).read_text("utf-8")
    assert not re.search(r"""["'](down|-v|--volumes|rm|prune|import|--force)["']""", source)


def test_no_menu_without_terminal(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", open("/dev/null"))
    assert geoservice.main([]) == 2
    assert "exit codes" in capsys.readouterr().out
