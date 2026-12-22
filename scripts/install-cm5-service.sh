#!/usr/bin/env bash
set -euo pipefail

root_dir="${TTS_CM5_DIR:-/opt/jetson-tts-worker}"
source_dir="${TTS_CM5_SOURCE_DIR:-$root_dir}"
bind="${TTS_CM5_BIND:-127.0.0.1}"
coordinator="${TTS_CM5_COORDINATOR:?Set TTS_CM5_COORDINATOR to the Jetson LAN IP}"
env_file=/etc/jetson-tts-cm5.env

test -x "$root_dir/.venv/bin/python"
test -f "$source_dir/src/cluster/cm5_worker.py"
test -f "$root_dir/models/lada/decoder-30.rknn"
test -f "$root_dir/models/medium/decoder-30.rknn"
if [ ! -f "$env_file" ]; then
    test "${#TTS_CM5_TOKEN}" -ge 32
    umask 077
    printf 'TTS_CM5_TOKEN=%s\n' "$TTS_CM5_TOKEN" > "$env_file"
fi
chmod 600 "$env_file"
cat >/etc/systemd/system/jetson-tts-cm5.service <<EOF
[Unit]
Description=Jetson TTS Orange Pi NPU worker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$root_dir
EnvironmentFile=$env_file
Environment=LD_LIBRARY_PATH=$root_dir/lib
Environment=PYTHONUNBUFFERED=1
ExecStart=$root_dir/.venv/bin/python $source_dir/src/cluster/cm5_worker.py --models $root_dir/models --bind $bind --coordinator $coordinator
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now jetson-tts-cm5
