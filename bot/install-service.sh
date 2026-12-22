#!/usr/bin/env bash
set -euo pipefail

BOT_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
RESEARCH=$(cd -- "$BOT_DIR/.." && pwd)
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
ENV_FILE="$CONFIG_DIR/jetson-tts-bot.env"
UNIT_DIR="$CONFIG_DIR/systemd/user"

if [[ ! -x "$BOT_DIR/target/release/jetson-tts-bot" ]]; then
    echo "Build the Rust release binary first." >&2
    exit 1
fi
install -d -m 700 "$CONFIG_DIR" "$UNIT_DIR"
if [[ ! -f "$ENV_FILE" ]]; then
    umask 077
    "$RESEARCH/.venv/bin/python" - "$ENV_FILE" "$RESEARCH" "$BOT_DIR" <<'PY'
import secrets,sys
from pathlib import Path
env_path, research, bot = map(Path, sys.argv[1:])
password = secrets.token_urlsafe(27)
values = {
    'TTS_ADMIN_PASSWORD': password,
    'TTS_ADMIN_BIND': '0.0.0.0:8098',
    'TTS_BOT_TOKEN': '',
    'TTS_RESEARCH_DIR': str(research),
    'TTS_DATA_DIR': str(bot / 'data'),
    'TTS_PYTHON': str(research / '.venv/bin/python'),
    'TTS_WORKER': str(bot / 'tts_worker.py'),
    'TTS_PREWARM_GPU': '1',
    'TTS_MAX_CHARS': '50000',
    'TTS_DAILY_CHARS': '100000',
    'TTS_QUEUE_LIMIT': '50',
    'TTS_PER_USER_LIMIT': '3',
    'TTS_RETENTION_HOURS': '24',
    'RUST_LOG': 'info',
}
with env_path.open('x') as file:
    for key, value in values.items():
        value = value.replace('\\', '\\\\').replace('"', '\\"')
        file.write(f'{key}="{value}"\n')
PY
fi
chmod 600 "$ENV_FILE"

cat > "$UNIT_DIR/jetson-tts-bot.service" <<EOF
[Unit]
Description=Jetson TTS Telegram bot and administration console

[Service]
Type=simple
WorkingDirectory=$BOT_DIR
ExecStart=$BOT_DIR/target/release/jetson-tts-bot
EnvironmentFile=$ENV_FILE
Restart=on-failure
RestartSec=5
TimeoutStopSec=15
KillMode=control-group
UMask=0077

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable jetson-tts-bot.service
systemctl --user restart jetson-tts-bot.service
echo "Service started. The administrator password and bot token are configured in $ENV_FILE (permissions 600)."
echo "Enable user lingering for startup at boot: loginctl enable-linger $(id -un)"
