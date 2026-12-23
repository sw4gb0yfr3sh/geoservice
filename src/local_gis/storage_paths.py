"""Filesystem probes shared by native WSL and container reports. Standard library only."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path, PureWindowsPath


def normalize(value: str, base: Path) -> Path:
    if not value.strip() or any(ord(c) < 32 for c in value) or value.startswith(("~", "//", "\\\\")):
        raise ValueError("Use a local absolute path, a drive-absolute path, or a DATA_ROOT-relative path.")
    win = PureWindowsPath(value)
    if win.drive:
        if not re.fullmatch("[a-zA-Z]:", win.drive) or not win.is_absolute():
            raise ValueError("Specify the directory from the drive root.")
        path = Path("/mnt", win.drive[0].lower(), *win.parts[1:])
    else:
        if "\\" in value or ":" in value:
            raise ValueError("Use forward slashes for Linux paths.")
        path = Path(value)
    if ".." in path.parts:
        raise ValueError("Use a path without parent traversal.")
    return base / path


def probe(path: Path, *, drives=None, required=0, list_packs=True):
    """Report available blocks for this user. Never create a directory or a probe file."""
    result = dict(path=str(path), filesystem=None, free_bytes=None, packs=[], status="unavailable")
    try:
        ancestor = path
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        mount = json.loads(subprocess.check_output(
            ["findmnt", "-J", "-T", str(ancestor), "-o", "TARGET,FSTYPE,OPTIONS"],
            text=True, timeout=5))["filesystems"][0]
        drive = re.match(r"^/mnt/([a-zA-Z])(?:/|$)", str(path))
        if drive and not Path(mount["target"]).is_relative_to(Path("/mnt", drive[1])):
            raise ValueError("Drive is missing or not mounted here. Connect it, check the WSL mount or use the launcher report.")
        fs = mount["fstype"]
        if drive and drives:
            fs = drives.get(drive[1].upper(), fs)
        free = shutil.disk_usage(ancestor).free
        result.update(filesystem=fs, free_bytes=free)
        if not ancestor.is_dir():
            raise ValueError("Choose a directory, not a file.")
        if "ro" in mount["options"].split(",") or not os.access(ancestor, os.W_OK | os.X_OK):
            raise ValueError("Read-only location. Choose a writable directory or correct its permissions.")
        if free < required:
            raise ValueError(f"Insufficient space: {required} bytes required, {free} available.")
        result["status"] = "available" if path.exists() else "creatable"
        if list_packs and path.is_dir():
            result["packs"] = sorted(p.name for p in path.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.endswith(".partial")
                                     and ((p / "manifest.json").is_file() or (p / "backup.json").is_file()))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result.update(status="unavailable", error=str(exc))
    return result


def display(report, as_json):
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
        return
    def size(value):
        return f"{value / 1024**3:,.2f} GiB ({value:,} bytes)" if value is not None else "unknown"

    db = report["database"]
    print(f"PostgreSQL on {db['filesystem'] or 'unknown filesystem'}: {size(db['total_bytes'])}")
    for group, value in db["table_groups_bytes"].items():
        print(f"  {group}: {size(value)}")
    print(f"  system and other: {size(db['system_and_other_bytes'])}")
    if "free_bytes" in db:
        print(f"  volume free: {size(db['free_bytes'])}")
    root = report["data_root"]
    print(f"DATA_ROOT {root.get('host_path', root['path'])} ({root['filesystem']}), free {size(root['free_bytes'])}")
    if root.get("error"):
        print(f"  {root['error']}")
    for group, value in report["allocated_file_bytes"].items():
        print(f"  {group}: {size(value)}")
    operator = report["operator"]
    print(f"Live budget: {operator['live_budget_gib'] or 'unlimited'} GiB; reserve: {operator['free_space_reserve_gib']} GiB")
    for name, item in report["pack_locations"].items():
        default = " (default)" if name == operator["default_pack_location"] else ""
        print(f"Pack location {name}{default}: {item['path']} [{item['status']}]")
        print(f"  filesystem: {item['filesystem'] or 'unknown'}, free: {size(item['free_bytes'])}")
        if item.get("error"):
            print(f"  {item['error']}")
        else:
            print("  packs: " + (", ".join(item["packs"]) or "none"))
    for name, value in report["disk_images"].items():
        print(f"{name}: {value or 'undetected'}")
