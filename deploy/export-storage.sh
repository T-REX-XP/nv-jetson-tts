#!/usr/bin/env bash
# On the designated storage host, after installing nfs-kernel-server.
set -euo pipefail
if [ "$(id -u)" -ne 0 ] || [ "$#" -ne 2 ]; then
    echo "Usage (root): $0 /absolute/artifact/directory trusted-client-ip-or-cidr" >&2
    exit 2
fi
directory="$1"
clients="$2"
if [[ "$directory" != /* || "$directory" == "/" || "$directory" =~ [[:space:]] || ! "$clients" =~ ^[0-9.]+(/[0-9]+)?$ ]]; then
    echo "Use a dedicated absolute path and an IPv4 address or subnet." >&2
    exit 2
fi
if [ ! -d "$directory" ]; then
    install -d -o 65534 -g 65534 -m 0770 "$directory"
fi
directory="$(realpath -e "$directory")"
if [ "$directory" == "/" ] || ! runuser -u nobody -- test -w "$directory"; then
    echo "The dedicated export must be writable by the root-squashed NFS user (UID 65534)." >&2
    exit 2
fi
runuser -u nobody -- touch "$directory/.tts-shared-volume"
entry="$directory $clients(rw,sync,root_squash,no_subtree_check)"
export_file=/etc/exports.d/jetson-tts.exports
if [ -e "$export_file" ] && [ "$(cat "$export_file")" != "$entry" ]; then
    echo "$export_file already contains a different export; update it explicitly." >&2
    exit 2
fi
install -d /etc/exports.d
printf '%s\n' "$entry" > "$export_file"
exportfs -ra
systemctl enable --now nfs-kernel-server
printf 'NFS storage export available at %s for %s\n' "$directory" "$clients"
