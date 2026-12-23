"""WSL-only launcher operations. Resolve Compose binds locally and keep credentials in WSL."""
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from local_gis.storage_host import compose_json
from local_gis.storage_paths import normalize, probe

GIS = ["docker", "compose", "exec", "-T", "gis", "python", "-m"]
RUN = ["docker", "compose", "run", "--rm", "--no-deps", "-T"]


def edit_settings(path, args):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Select a regular local operator configuration file.")
    with path.open("r+b") as output:
        fcntl.flock(output, fcntl.LOCK_EX)
        original = output.read(65537)
        if len(original) > 65536:
            raise ValueError("Maximum operator configuration size is 64 KiB.")
        rendered = subprocess.run([*GIS, "local_gis.launcher_settings", *args], input=original,
                                  stdout=subprocess.PIPE, check=True)
        result = json.loads(rendered.stdout)
        updated = result["text"].encode()
        if updated == original:
            print("Settings already match.")
            return
        backup = path.with_name(path.name + "." + uuid4().hex + ".bak")
        with backup.open("xb") as saved:
            saved.write(original)
        if result["comment_warning"]:
            print("Comments inside the replaced selection are retained in the backup.", flush=True)
        # Keep the inode bound read-only in the running API. Readers take the same flock.
        print(f"Previous settings: {backup}", flush=True)
        output.seek(0)
        output.write(updated)
        output.truncate()
        output.flush()
        os.fsync(output.fileno())


def export_directory(path, root):
    # The temporary container sees /transfer, so enforce the geographic-tree guard in the host namespace.
    destination = path.resolve()
    data = root.resolve()
    if destination.is_relative_to(data):
        parts = destination.relative_to(data).parts
        if parts[:1] == ("global",) or (parts[:1] == ("installations",) and parts[2:3] == ("global",)):
            raise ValueError("Choose a pack location outside the live geographic tree.")
    for ancestor in (destination, *destination.parents):
        if ancestor.name.endswith(".partial") or (ancestor / "manifest.json").is_file():
            raise ValueError("Choose a parent directory outside an existing data pack.")
    status = probe(destination, list_packs=False)
    if status["status"] == "unavailable":
        raise ValueError(status["error"])
    destination.mkdir(parents=True, exist_ok=True)
    return destination


def main(args):
    compose = compose_json("config", "--format", "json")
    binds = {v["target"]: Path(v["source"]) for v in compose["services"]["gis"]["volumes"]}
    action, *values = args
    if action in ("choose", "location"):
        edit_settings(binds["/app/geoservice.yaml"], args)
        return
    root = binds["/data"]
    mounts = []
    display_paths = {}
    if action == "list":
        # Mount each accessible directory read-only under a private namespace; report missing drives too.
        operator = compose_json("exec", "-T", "gis", "python", "-c",
                                "from local_gis.operator_config import load_operator; print(load_operator().model_dump_json())")
        names = list(operator["pack_locations"])
        for name, value in operator["pack_locations"].items():
            path = normalize(value, root)
            display_paths["/transfer/" + name] = str(path)
            if path.is_dir():
                mounts += ["--volume", f"{path}:/transfer/{name}:ro"]
        command = ["python", "-c", """import sys
from pathlib import Path
from local_gis.config import Settings
from local_gis.datasets.backup import list_packs, versions
from local_gis.db import connect
with connect(Settings().active()) as conn:
    list_packs({n: Path('/transfer')/n for n in sys.argv[1:]}, versions(conn))""", *names]
    else:
        value, *flags = values
        path = normalize(value, root)
        if action == "export":
            path = export_directory(path, root)
            mounts = ["--volume", f"{path}:/transfer/destination"]
            display_paths["/transfer/destination"] = str(path)
            tail = ["export", "--location", "/transfer/destination", *flags]
        else:
            if path.is_symlink() or path.name.endswith(".partial") or not (path / "manifest.json").is_file():
                raise ValueError("Select a complete pack directory containing manifest.json.")
            mounts = ["--volume", f"{path}:/transfer/pack:ro"]
            tail = [action, "/transfer/pack", *flags]
        command = ["python", "-m", "local_gis.cli", "pack", *tail]
    argv = [*RUN, *mounts, "gis", *command]
    if not display_paths:
        subprocess.run(argv, check=True)
        return
    # Print paths that the operator can paste into the next launcher command.
    with subprocess.Popen(argv, stdout=subprocess.PIPE, text=True) as child:
        for line in child.stdout:
            for mounted in sorted(display_paths, key=len, reverse=True):
                if mounted in line:
                    line = line.replace(mounted, display_paths[mounted], 1)
                    break
            print(line, end="", flush=True)
        if child.wait():
            raise subprocess.CalledProcessError(child.returncode, argv)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # Compose config output may include credentials. Never print its contents.
        sys.exit(str(exc) if isinstance(exc, (ValueError, OSError)) else "Launcher operation failed. See the diagnostic above.")
