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
    {"docker ps": "python -m local_gis.cli datasets import-selection europe/me --apply"},
    {"docker ps": "python -m local_gis.cli pack restore /transfer/pack"},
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
    with pytest.raises(LauncherError, match="Manual confirmation"):
        getattr(fake, action)()
    prompted = Fake(answers, interactive=True)
    monkeypatch.setattr("builtins.input", lambda question: "")
    with pytest.raises(LauncherError, match="Cancelled"):
        getattr(prompted, action)()
    assert fake.streamed == prompted.streamed == []
    agreed = Fake(answers, yes=True)
    with pytest.raises(LauncherError, match="Manual confirmation"):
        getattr(agreed, action)()
    assert not agreed.streamed
    monkeypatch.setattr("builtins.input", lambda question: "yes")
    getattr(prompted, action)()
    assert prompted.streamed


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

CONFIG = {"pack_locations": {"local": "./backups"}, "default_pack_location": "local",
          "selected_areas": ["europe/me"], "default_contour_interval_m": 20}
PREFIX = "docker compose exec -T gis python -m local_gis.cli "
JOB = "a" * 64
ACTIONS = {"docker compose ps": RUNNING, PREFIX + "storage report": json.dumps(
    {"operator": CONFIG, "data_root": {"free_bytes": 2**40}}),
    PREFIX + "datasets list": '{"regions":[{"id":"europe/me","datasets":[{"component":"osm","ready":true}]}]}',
    PREFIX + "datasets osm-selection": json.dumps(dict(areas={"europe/me":"montenegro"}, inputs=[],
        download_remaining_bytes=10, estimated_build_seconds=60, estimated_db_peak_additional_bytes=100,
        estimated_work_bytes=50, db_free_bytes=1024, data_free_bytes=2048, warnings=[])),
    "cat config/country-choices": json.dumps({"observed": "test",
        "calibration": json.loads(Path("config/country-choices.json").read_bytes())["calibration"], "countries": {
        "me": {"name": "Montenegro", "pbf_bytes": 32000000, "extract_km2": 14000}}}),
    "docker compose run --detach": JOB, "docker inspect": "0"}


def test_choose_and_settings(monkeypatch, capsys):
    fake = Fake(ACTIONS, yes=True)
    fake.choose(["Balkans"])
    fake.pack_location("disk", DRIVE + r"\transfer", True)
    assert fake.streamed[0].endswith("launcher_host choose europe/me")
    assert fake.streamed[1].endswith("launcher_host location disk " + DRIVE + r"\transfer default")
    assert "installed layers" in capsys.readouterr().out
    for bad in (["typo"], ["all of Europe", "me"]):
        with pytest.raises(LauncherError):
            fake.choose(bad)
    with pytest.raises(LauncherError):
        fake.pack_location("-bad", "/tmp")
    assert len(fake.streamed) == 2


def test_import_and_reconnect(monkeypatch):
    fake = Fake(ACTIONS, yes=True)
    fake.import_selection()
    assert any(cmd[-5:] == ("import-selection", "europe/me", "--interval-m", "20", "--apply")
               for cmd, _ in fake.captured)
    assert "terrain-selection europe/me --interval-m 20 --dry-run" in fake.streamed[0]
    assert fake.streamed[-1].endswith(JOB)
    running = Fake({**ACTIONS, "docker ps -a": JOB}, yes=True)
    running.import_selection()
    running.import_progress()
    assert len(running.streamed) == 2 and all("logs --follow" in x for x in running.streamed)
    with pytest.raises(LauncherError, match="No launcher import"):
        fake.import_progress()
    failed = Fake({**ACTIONS, "docker inspect": "1"}, yes=True)
    with pytest.raises(LauncherError, match="exited with 1"):
        failed.import_selection()
    with pytest.raises(LauncherError, match="refused"):
        Fake({**ACTIONS, PREFIX + "datasets osm-selection": (1, "")}, yes=True).import_selection()
    with pytest.raises(LauncherError, match="Confirmation needed"):
        Fake(ACTIONS).import_selection()


def test_pack_actions_and_restore_consent(monkeypatch):
    fake = Fake(ACTIONS, yes=True)
    fake.pack_list()
    fake.pack_verify("/backup/x")
    fake.pack_export("local", True)
    fake.pack_export(None, False)
    assert [s.split("launcher_host ")[1] for s in fake.streamed] == [
        "list", "verify /backup/x", "export ./backups --include-sources", "export ./backups"]
    with pytest.raises(LauncherError, match="Unknown"):
        fake.pack_export("missing", True)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    with pytest.raises(LauncherError, match="Cancelled"):
        fake.pack_restore("/backup/x")
    assert fake.streamed[-1].endswith("restore /backup/x --dry-run")
    monkeypatch.setattr("builtins.input", lambda _: "RESTORE")
    fake.pack_restore("/backup/x")
    assert any(s.endswith("restore /backup/x") for s in fake.streamed)
    class Incompatible(Fake):
        def stream(self, *args):
            super().stream(*args)
            return 1 if "--dry-run" in args else 0
    failed = Incompatible(ACTIONS, yes=True)
    with pytest.raises(LauncherError):
        failed.pack_restore("/backup/x")
    assert len(failed.streamed) == 1


def test_setup_pack_option(monkeypatch):
    fake = Fake({**NO_ENV, **ACTIONS}, yes=True)
    monkeypatch.setattr("builtins.input", lambda _: "RESTORE")
    fake.setup("/backup/x")
    assert any(s.endswith("restore /backup/x") for s in fake.streamed)
    assert fake.streamed.index(next(s for s in fake.streamed if " up " in s)) < next(
        i for i, s in enumerate(fake.streamed) if s.endswith("--dry-run"))


def test_edit_preserves_unrelated_yaml_and_validates():
    from local_gis.launcher_settings import edit
    text = Path("geoservice.example.yaml").read_text().replace("local: ./backups", "local: './backups' # mine")
    result = edit(text, "location", ["external", DRIVE + r"\transfer", "default"])["text"]
    assert "local: './backups' # mine" in result
    assert result[result.index("# osm2pgsql"):] == text[text.index("# osm2pgsql"):]
    changed = edit(result, "choose", ["europe"])["text"]
    assert changed[:changed.index("selected_areas:")] == result[:result.index("selected_areas:")]
    with pytest.raises(ValueError):
        edit(text, "location", ["external", "../bad", "keep"])
    with pytest.raises(ValueError):
        edit(text, "choose", ["europe", "europe/me"])


def test_oneoff_job_does_not_replace_api_state():
    job = dict(Name="geo-gis-run-123", Service="gis", State="exited", Project="geo",
               Labels="com.docker.compose.oneoff=True")
    rows = RUNNING + "\n" + json.dumps(job)
    assert parse_ps(rows)["gis"]["State"] == "running"
    assert parse_ps(rows, include_jobs=True)[job["Name"]] == job

def test_selection_catalog_and_comment_backup_warning():
    from local_gis.launcher_settings import edit
    countries = json.loads(Path("config/country-choices.json").read_bytes())["countries"]
    groups = geoservice.country_groups(countries)
    assert sorted(code for codes in groups.values() for code in codes) == sorted(countries)
    assert geoservice.select_countries(["All of Europe"], groups) == ["europe"]
    assert geoservice.select_countries(["me", "europe/me"], groups) == ["europe/me"]
    text = Path("geoservice.example.yaml").read_text().replace(
        "  - europe/pt/mainland", "  - europe/me # first\n  - europe/hr")
    assert edit(text, "choose", ["europe"])["comment_warning"]
    crlf = text.replace("\n", "\r\n")
    changed = edit(crlf, "location", ["local2", "./new", "keep"])["text"]
    assert changed.replace('  local2: "./new"\r\n', '') == crlf

def test_host_pack_bind_preserves_geographic_tree_guard(tmp_path):
    from local_gis.launcher_host import export_directory
    for dest in (tmp_path / "global/x", tmp_path / "installations/token/global/x"):
        with pytest.raises(ValueError, match="geographic tree"):
            export_directory(dest, tmp_path)
        assert not dest.exists()
    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="existing data pack"):
        export_directory(pack / "nested", tmp_path)
