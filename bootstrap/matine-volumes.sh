#!/usr/bin/env bash
# Matine storage: two fixed-size filesystems backed by sparse files. local-path does not
# enforce PVC sizes, so this is what stops the film library from filling the node disk.
# Idempotent. Run on the VPS as root. To grow the library: MEDIA_GB=40 ./matine-volumes.sh
set -euo pipefail
BASE=/srv/matine
install -d -m 711 "$BASE"

volume() { # name size_gb gid dirs...
  local name=$1 size=$2 gid=$3 img=$BASE/$1.img mnt=$BASE/$1; shift 3
  install -d -m 700 "$mnt"
  if [ ! -e "$img" ]; then
    (umask 077 && truncate -s "${size}G" "$img")
    mkfs.ext4 -q -m 0 -L "matine-$name" "$img"
  elif [ "$(stat -c %s "$img")" -lt $((size << 30)) ]; then
    truncate -s "${size}G" "$img"
    if mountpoint -q "$mnt"; then
      losetup -c "$(findmnt -no SOURCE "$mnt")" && resize2fs "$(findmnt -no SOURCE "$mnt")"
    else
      e2fsck -fp "$img" && resize2fs "$img"
    fi
  fi
  # discard gives deleted films back to the node disk; nothing on it can be executed.
  grep -q " $mnt " /etc/fstab ||
    echo "$img $mnt ext4 loop,nodev,nosuid,noexec,noatime,discard,nofail,x-systemd.before=k3s.service 0 2" >> /etc/fstab
  mountpoint -q "$mnt" || mount "$mnt"
  chmod 711 "$mnt"
  # Pods mount vol/, which only exists inside the image: if it is not mounted, they do not
  # start, instead of writing to the root disk.
  install -d -m 2770 -o 0 -g "$gid" "$mnt/vol"
  local d; for d in "$@"; do install -d -m 2770 -o 0 -g "$gid" "$mnt/vol/$d"; done
}

volume media "${MEDIA_GB:-28}" 10000 quarantine work state state/results library
volume config "${CONFIG_GB:-4}" 10010 jellyfin
systemctl daemon-reload
df -h "$BASE/media" "$BASE/config"
