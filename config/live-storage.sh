#!/bin/sh
# Used on the WSL side, before PostgreSQL initialization, and by the GIS CLI.
set -eu
mode=$1
shift
if [ "$mode" = postgres ]; then target=${PGDATA:?}; else target=$1; fi
path=$(realpath -m -- "$target")
while [ ! -e "$path" ]; do path=$(dirname -- "$path"); done
fs=$(findmnt -rn -o FSTYPE -T "$path")
root=$(findmnt -rn -o FSROOT -T "$path")
refuse() {
  echo "Unsupported live storage: $target ($fs). Choose a local Linux filesystem for DATA_ROOT and the PostgreSQL volume. Use Windows/removable disks for packs." >&2
  exit 1
}
for p in "$target" "$(realpath -m -- "$target")" "$root"; do
  case "$p/" in /mnt/[a-zA-Z]/*|/run/desktop/mnt/host/[a-zA-Z]/*|[a-zA-Z]:*) refuse ;; esac
done
case "$fs" in ext2|ext3|ext4|xfs|btrfs|zfs|f2fs|overlay) ;; *) refuse ;; esac
case ",$(findmnt -rn -o OPTIONS -T "$path")," in
  *,ro,*) echo "Read-only live storage at $target. Choose a writable Linux filesystem." >&2; exit 1 ;;
esac
if [ ! -d "$path" ] || [ ! -w "$path" ] || [ ! -x "$path" ]; then
  echo "Live target $target requires a writable directory. Check mount permissions." >&2
  exit 1
fi
if [ "$mode" = postgres ]; then
  if [ "${1:-}" != postgres ]; then exec /usr/local/bin/docker-entrypoint.sh "$@"; fi
  exec /usr/local/bin/docker-entrypoint.sh "$@" -c "geoservice.storage_fs=$fs"
fi
