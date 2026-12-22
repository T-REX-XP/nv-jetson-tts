"""Configure a BotFather token without echoing it or putting it in the command line."""

import getpass
import os
from pathlib import Path
import re
import subprocess
import tempfile


def main():
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "jetson-tts-bot.env"
    if not config.exists():
        raise SystemExit("Run install-service.sh first.")
    token = getpass.getpass("Telegram bot token: ").strip()
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise SystemExit("Invalid BotFather token format.")
    settings = config.read_text(encoding="utf-8").splitlines()
    settings = [line for line in settings if not line.startswith("TTS_BOT_TOKEN=")]
    settings.append(f'TTS_BOT_TOKEN="{token}"')
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=config.parent, delete=False) as file:
        temporary = Path(file.name)
        file.write("\n".join(settings) + "\n")
    temporary.chmod(0o600)
    temporary.replace(config)
    subprocess.run(["systemctl", "--user", "restart", "jetson-tts-bot.service"], check=True)
    print("Telegram token configured. The service is restarting.")


if __name__ == "__main__": main()
