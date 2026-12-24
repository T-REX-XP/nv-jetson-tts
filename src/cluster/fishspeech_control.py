"""Authenticated systemctl helper for node-host model load/unload (fish-speech).

Runs on the node host itself, installed as a root systemd unit next to the
fish-speech-sidecar unit it controls: GET /status, POST /load, POST /unload and
POST /restart start/stop/restart that unit, so the board's RAM can be freed
when fish-speech is not needed and brought back without SSH. The cluster agent
runs inside the worker container and reaches this helper on 127.0.0.1 because
the worker compose service uses host networking; FISH_CONTROL_TOKEN (shared
with the agent's TTS_FISH_CONTROL_TOKEN, at least 32 characters) is the only
gate and every request must carry it as a bearer token.

Mirrors src/cluster/mova_control.py (which drives the mova-sidecar unit on
127.0.0.1:8301); this instance drives fish-speech-sidecar on 127.0.0.1:8311.
"""
import argparse
import hmac
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SYSTEMCTL = "systemctl"
ACTIONS = {"/load": "start", "/unload": "stop", "/restart": "restart"}
RUN_TIMEOUT = 30  # systemctl is local and quick; a hung call must not pin the thread


def systemctl_runner(binary=SYSTEMCTL):
    """Default runner: `systemctl <arguments>` (never through a shell);
    returns (exit code, stderr). Tests inject a same-signature fake instead."""
    def run(arguments):
        result = subprocess.run([binary, *arguments], capture_output=True,
                                timeout=RUN_TIMEOUT, text=True)
        return result.returncode, (result.stderr or result.stdout).strip()
    return run


def unit_active(unit, runner=None):
    """`systemctl is-active <unit>` exit code 0 means the unit is running."""
    try:
        code, _ = (runner or systemctl_runner())(["is-active", unit])
    except (OSError, subprocess.SubprocessError):
        return False
    return code == 0


def control_unit(unit, action, runner=None):
    """Run one start/stop/restart; None on success, else a short error message
    for the 500 reply (a systemctl failure never escapes into the socket loop)."""
    try:
        code, message = (runner or systemctl_runner())([action, unit])
    except (OSError, subprocess.SubprocessError) as error:
        return f"systemctl {action} failed: {error}"
    if code != 0:
        return message or f"systemctl {action} exited with code {code}"
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def authorized(self):
        expected = "Bearer " + self.server.token
        if not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
            self.send_error(403)
            return False
        return True

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def drain_body(self):
        """Consume the request body (clients POST an empty JSON object the
        helper ignores); replying over an unread body makes the close race
        into a connection reset on the client side."""
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            return
        if 0 < length <= 1_000_000:
            self.rfile.read(length)

    def do_GET(self):
        if not self.authorized():
            return
        try:
            if self.path != "/status":
                self.send_error(404)
                return
            self.reply(200, {"active": unit_active(self.server.unit, runner=self.server.runner),
                             "unit": self.server.unit})
        except Exception as error:  # never raise into the socket loop
            self.reply(500, {"error": str(error)[:200]})

    def do_POST(self):
        self.drain_body()  # before auth: even a rejected POST must close cleanly
        if not self.authorized():
            return
        action = ACTIONS.get(self.path)
        if action is None:
            self.send_error(404)
            return
        try:
            error = control_unit(self.server.unit, action, runner=self.server.runner)
            if error is not None:
                self.reply(500, {"error": error})
                return
            # 202-style ok: start answers while the unit may still be activating.
            self.reply(202 if action == "start" else 200,
                       {"ok": True, "active": unit_active(self.server.unit, runner=self.server.runner)})
        except Exception as error:  # never raise into the socket loop
            self.reply(500, {"error": str(error)[:200]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default=os.environ.get("FISH_CONTROL_BIND", "127.0.0.1:8311"))
    parser.add_argument("--unit", default=os.environ.get("FISH_UNIT", "fish-speech-sidecar"))
    args = parser.parse_args()
    token = os.environ.get("FISH_CONTROL_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Set FISH_CONTROL_TOKEN to a random secret of at least 32 characters")
    host, port = args.bind.rsplit(":", 1)
    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.token, server.unit, server.runner = token, args.unit, None
    print("fish-speech control helper ready", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
