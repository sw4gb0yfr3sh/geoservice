"""Combine container measurements with the operator's mount namespace and Windows inventory."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from local_gis.storage_paths import display, normalize, probe

# No command fragments or filenames are interpolated into PowerShell.
WINDOWS_INVENTORY = r"""
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$drives = @{}
[IO.DriveInfo]::GetDrives() | Where-Object IsReady | ForEach-Object {
  $drives[$_.Name.Substring(0,1)] = $_.DriveFormat
}
$distros = @{}
Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' -ErrorAction SilentlyContinue |
  Get-ItemProperty | Where-Object { $_.DistributionName -and $_.BasePath } | ForEach-Object {
    $file = if ($_.VhdFileName) { $_.VhdFileName } else { 'ext4.vhdx' }
    $candidate = [IO.Path]::Combine($_.BasePath, $file)
    if ([IO.File]::Exists($candidate)) { $distros[$_.DistributionName] = $candidate }
}
$settings = Get-Content (Join-Path $env:APPDATA 'Docker\settings-store.json') -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
$roots = @($settings.dataFolder, $settings.diskImageLocation) | Where-Object { $_ }
if (!$roots) { $roots = @(Join-Path $env:LOCALAPPDATA 'Docker\wsl') }
$images = foreach ($root in $roots) {
  foreach ($rel in @('disk\docker_data.vhdx','data\ext4.vhdx','docker_data.vhdx','wsl\disk\docker_data.vhdx')) {
    $candidate = [IO.Path]::Combine($root,$rel)
    if ([IO.File]::Exists($candidate)) { $candidate }
  }
}
@{drives=$drives; distributions=$distros; docker_images=@($images | Select-Object -Unique)} | ConvertTo-Json -Compress
"""


def compose_json(*args):
    done = subprocess.run(["docker", "compose", *args], stdout=subprocess.PIPE, timeout=120, check=True)
    return json.loads(done.stdout)


def host_report(required=0):
    report = compose_json("exec", "-T", "gis", "python", "-m", "local_gis.cli", "storage", "report", "--json")
    config = compose_json("config", "--format", "json")
    source = next(v["source"] for v in config["services"]["gis"]["volumes"] if v["target"] == "/data")
    root = Path(source)
    drives = {}
    images = dict(wsl_distribution=None, docker_desktop=None, detection="Windows inventory unavailable")
    try:
        info = json.loads(subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_INVENTORY],
            timeout=15, stderr=subprocess.DEVNULL))
        drives = info["drives"]
        images["wsl_distribution"] = info["distributions"].get(os.environ.get("WSL_DISTRO_NAME"))
        candidates = info["docker_images"]
        images["docker_desktop"] = candidates[0] if len(candidates) == 1 else None
        images["detection"] = "Existing registry/settings or standard WSL disk paths; null means undetected."
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    report["disk_images"] = images
    report["data_root"]["host_path"] = str(root)
    report["pack_locations"] = {name: probe(normalize(value, root), drives=drives, required=required)
                                for name, value in report["operator"]["pack_locations"].items()}
    db = compose_json("exec", "-T", "db", "sh", "-c",
                      'findmnt -J -b -T "$PGDATA" -o TARGET,FSTYPE,AVAIL')["filesystems"][0]
    report["database"].update(filesystem=db["fstype"], free_bytes=int(db["avail"]))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--required-bytes", type=int, default=0)
    args = parser.parse_args()
    if args.required_bytes < 0:
        parser.error("--required-bytes must be nonnegative")
    try:
        display(host_report(args.required_bytes), args.json)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Storage report failed. Check Compose services, configuration and mounts. {exc}")
