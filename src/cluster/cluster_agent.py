"""Enroll one Linux device and expose its configured TTS, encoding and storage roles."""

import argparse
from glob import glob as glob_files
import hmac
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

DISCOVERY = "jetson-tts-discover-v1"
FORMATS = {
    "mp3": ("mp3", ["-c:a", "libmp3lame", "-b:a", "64k"]),
    "opus": ("ogg", ["-c:a", "libopus", "-b:a", "48k", "-application", "voip", "-ar", "48000"]),
    "m4b": ("m4b", ["-c:a", "aac", "-b:a", "64k", "-f", "mp4", "-movflags", "+faststart",
                    "-metadata", "title=Jetson audiobook"]),
}
MAX_AUDIO = 512 * 1024 * 1024


def signed(secret, message):
    return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def discover(secret, port, identity=None):
    nonce = secrets.token_hex(16)
    request = {"kind": DISCOVERY, "nonce": nonce, "proof": signed(secret, "discover:" + nonce)}
    if identity:
        request["id"] = identity
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(4)
        sock.sendto(json.dumps(request).encode(), ("255.255.255.255", port))
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            sock.settimeout(max(0.1, deadline-time.monotonic()))
            try:
                body, peer = sock.recvfrom(1024)
                reply = json.loads(body)
                coordinator_port = int(reply["port"])
                proof = signed(secret, f"coordinator:{nonce}:{coordinator_port}")
                if (reply["kind"] == DISCOVERY and reply["nonce"] == nonce
                        and 0 < coordinator_port <= 65535
                        and hmac.compare_digest(reply["proof"], proof)):
                    return f"http://{peer[0]}:{coordinator_port}"
            except (TimeoutError, KeyError, TypeError, ValueError):
                continue
    return None


def write_identity(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(data, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def identity_file(path):
    if path.exists():
        return json.loads(path.read_text())
    data = {"id": str(uuid.uuid4()), "token": secrets.token_hex(32)}
    write_identity(path, data)
    return data


def register(url, data, credential):
    endpoint = urllib.parse.urlsplit(url)
    if endpoint.scheme not in ("http", "https") or not endpoint.hostname or endpoint.username or endpoint.path not in ("", "/"):
        raise ValueError("Invalid coordinator URL")
    # Avoid environment proxy interception of private LAN credentials.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(url.rstrip("/") + "/api/cluster/register",
                                     data=json.dumps(data).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + credential,
                                              "Content-Type": "application/json"})
    with opener.open(request, timeout=5) as response:
        reply = json.load(response)
    if reply.get("id") != data["id"] or reply.get("registered") is not True:
        raise ValueError("Coordinator returned an invalid enrollment response")
    return {entry[4][0] for entry in socket.getaddrinfo(endpoint.hostname, endpoint.port or 80,
                                                         type=socket.SOCK_STREAM)}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def registration(args, identity):
    """Enrollment request; the advertised port may differ from the bind port
    when a port mapping (docker-proxy, NAT) sits in front of the node."""
    return {"id": identity["id"], "name": args.name, "token": identity["token"],
            "roles": args.roles, "port": args.advertise_port or args.port,
            "exporter_port": args.exporter_port}


def enroll(server, args, identity, path):
    ticket = os.environ.get("TTS_JOIN_TOKEN", "")
    configured = os.environ.get("TTS_COORDINATOR_URL", "").strip()
    request = registration(args, identity)
    enrolled = bool(identity.get("enrolled"))
    while True:
        url = configured or identity.get("coordinator")
        credential = identity["token"] if enrolled else ticket
        try:
            if not url and credential:
                url = discover(credential, args.discovery_port, identity["id"] if enrolled else None)
            if url:
                if identity.get("coordinator") != url:
                    identity["coordinator"] = url
                    write_identity(path, identity)
                try:
                    allowed = register(url, request, identity["token"])
                except urllib.error.HTTPError as error:
                    if error.code not in (400, 401, 403) or not ticket or enrolled:
                        raise
                    allowed = register(url, request, ticket)
                server.allowed = allowed | {"127.0.0.1", "::1"}
                if identity.get("coordinator") != url or not enrolled:
                    identity["coordinator"] = url
                    identity["enrolled"] = True
                    write_identity(path, identity)
                    print(f"Enrolled {args.name} with {url}", flush=True)
                enrolled = True
                time.sleep(20)
                continue
        except (OSError, ValueError) as error:
            print(f"Enrollment waiting: {type(error).__name__}", flush=True)
            if not configured and credential:
                try:
                    url = discover(credential, args.discovery_port, identity["id"] if enrolled else None)
                    if url:
                        identity["coordinator"] = url
                except OSError:
                    pass
        time.sleep(5)


def telemetry():
    memory = psutil.virtual_memory()
    temperatures = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            temperatures[(zone / "type").read_text().strip()] = int((zone / "temp").read_text()) / 1000
        except (ValueError, OSError):
            continue
    try:
        npu = [int(x) for x in re.findall(r"Core\d+:\s*(\d+)%", Path("/sys/kernel/debug/rknpu/load").read_text())]
    except OSError:
        npu = []
    return {"cpu_percent": psutil.cpu_percent(), "ram_total_mib": memory.total // 1024**2,
            "ram_used_mib": (memory.total-memory.available) // 1024**2,
            "temperatures_c": temperatures, "npu_percent": npu}


# ---- Platform identity (openspec cluster-platform-visibility 1.1) ----

# Filesystem probes behind detect_platform; keys map to the paths the agent
# reads. Tests override these (and the touch callables) instead of the hosts.
PLATFORM_PROBES = {
    "compatible": "/proc/device-tree/compatible",
    "soc_machine": "/sys/devices/soc0/machine",
    "soc_family": "/sys/devices/soc0/family",
    "rknpu": "/dev/rknpu",
    "nvidia_devices": "/dev/nvidia*",
    "nvhost_devices": "/dev/nvhost*",
}


def _read_text(path):
    try:
        return Path(path).read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def detect_platform(machine=None, exists=None, read_text=None, which=None, glob=None,
                    probes=None):
    """Platform identity of this host: {"arch", "soc", "accelerator"}.

    Pure and fail-soft: every filesystem touch is injectable (the arch value,
    exists/read_text/which/glob callables, probe paths) so unit tests run on
    any host. An unreadable SoC source degrades to an empty soc and a missed
    accelerator probe to "cpu" — a broken probe never fails the agent.
    """
    probes = probes or PLATFORM_PROBES
    read_text = read_text or _read_text
    exists = exists or os.path.exists
    glob = glob or glob_files
    which = which or shutil.which
    soc = ""
    try:
        entries = [entry.strip() for entry in read_text(probes["compatible"]).split("\0")
                   if entry.strip()]
        # The last compatible entry names the silicon (e.g. rockchip,rk3588).
        soc = entries[-1] if entries else ""
    except (OSError, ValueError):
        soc = ""
    for key in ("soc_machine", "soc_family"):
        if soc:
            break
        try:
            value = read_text(probes[key]).strip()
        except (OSError, ValueError):
            value = ""
        if value:
            soc = value
    try:
        if exists(probes["rknpu"]):
            accelerator = "npu"
        elif glob(probes["nvidia_devices"]) or glob(probes["nvhost_devices"]) or which("nvidia-smi"):
            accelerator = "gpu"
        else:
            accelerator = "cpu"
    except OSError:
        accelerator = "cpu"
    return {"arch": platform.machine() if machine is None else machine,
            "soc": soc, "accelerator": accelerator}


def node_version(environ=None, version_file=None):
    """Build identity reported in health: TTS_NODE_VERSION (manual override)
    wins, then TTS_BUILD_VERSION (baked at image build), else a VERSION file
    next to this agent, else empty."""
    environ = os.environ if environ is None else environ
    for name in ("TTS_NODE_VERSION", "TTS_BUILD_VERSION"):
        raw = (environ.get(name) or "").strip()
        if raw:
            return raw
    try:
        return (version_file or Path(__file__).with_name("VERSION")).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def ffmpeg_capabilities():
    if not shutil.which("ffmpeg"):
        return [], []
    output = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True,
                            timeout=10, text=True, check=True).stdout
    encoders = {line.split()[1] for line in output.splitlines()
                if len(line.split()) >= 2 and re.match(r"^[VAS][A-Z.]{5}$", line.split()[0])}
    formats = [fmt for fmt, codec in (("mp3", "libmp3lame"), ("opus", "libopus"), ("m4b", "aac"))
               if codec in encoders]
    hardware = [name for name in sorted(encoders) if re.search(r"rkmpp|v4l2m2m|vaapi", name)]
    return formats, hardware


# ---- Model load/unload (openspec model-load-unload 1.2, fish-speech-batch-engine 2.3) ----

# Engines the node-host control helpers manage, mapped to the systemd unit
# each helper drives: mova_control.py drives mova-sidecar (127.0.0.1:8301),
# fishspeech_control.py drives fish-speech-sidecar (127.0.0.1:8311). Extend
# the dict when another engine gains a loadable host-side unit.
MANAGED_ENGINES = {"mova-tts": "mova-sidecar", "fish-speech-uk": "fish-speech-sidecar"}
MODEL_ROUTE = re.compile(r"/model/([a-z0-9._-]+)/(load|unload)")


def _control_pair(environ, prefix):
    """(url, token) of one node-host control helper from
    TTS_<prefix>_CONTROL_URL / TTS_<prefix>_CONTROL_TOKEN, or None unless both
    are non-empty (compose passes empty strings for unset passthroughs)."""
    url = (environ.get(f"TTS_{prefix}_CONTROL_URL") or "").strip()
    token = (environ.get(f"TTS_{prefix}_CONTROL_TOKEN") or "").strip()
    return (url.rstrip("/"), token) if url and token else None


def mova_control(environ=None):
    """(url, token) of the mova node-host control helper, or None unless both
    env vars are non-empty; without it the node API keeps no mova /model/...
    route and health is unchanged."""
    return _control_pair(os.environ if environ is None else environ, "MOVA")


def fish_control(environ=None):
    """(url, token) of the fish-speech node-host control helper
    (TTS_FISH_CONTROL_URL / TTS_FISH_CONTROL_TOKEN), or None when unset."""
    return _control_pair(os.environ if environ is None else environ, "FISH")


def control_helpers(environ=None):
    """{engine: (url, token)} for every managed engine whose node-host control
    helper is configured; an engine without a helper keeps no /model/... route
    and is left out of the health managed_engines list."""
    environ = os.environ if environ is None else environ
    helpers = {}
    for engine, configure in (("mova-tts", mova_control), ("fish-speech-uk", fish_control)):
        pair = configure(environ)
        if pair is not None:
            helpers[engine] = pair
    return helpers


def http_post(url, token, timeout=10):
    """POST an empty JSON body with the bearer token; returns (status, body).
    Error statuses still surface their body; transport failures raise OSError."""
    request = urllib.request.Request(url, data=b"{}", method="POST",
                                     headers={"Authorization": "Bearer " + token,
                                              "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def forward_control(url, token, action, timeout=10, fetch=None):
    """Proxy a load/unload action to the control helper; returns (status,
    payload). The helper's status and JSON pass through verbatim; a helper
    that is down or speaks non-JSON degrades to 502 {"error": ...}. fetch
    (url, token, timeout) -> (status, body) overrides http_post for tests."""
    try:
        status, body = (fetch or http_post)(url.rstrip("/") + "/" + action, token, timeout)
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("helper returned a non-object JSON body")
    except (OSError, ValueError) as error:
        return 502, {"error": f"Control helper request failed: {error}"}
    return status, payload


def prepare_runtime(server, args):
    # The agent stays registered and observable while downloading or loading models.
    try:
        if os.environ.get("TTS_PREPARE_SUPERTONIC") == "1":
            script = Path(__file__).resolve().parents[2] / "deploy" / "prepare-supertonic.sh"
            subprocess.run(["bash", str(script), str(args.models)], check=True)
        from src.cluster.cm5_worker import Runtime
        server.runtime = Runtime(args.models, args.reference, args.demo, allow_missing=True, verify_models=True)
        server.tts_state = "ready" if server.runtime.models else "no_models"
    except Exception as error:
        server.tts_state = "failed"
        server.tts_error = str(error)[:300]
        print(f"TTS preparation failed: {error}", flush=True)


class AgentHandler:
    protocol_version = "HTTP/1.0"

    def authorized(self):
        expected = "Bearer " + self.server.token
        if (self.client_address[0] not in self.server.allowed
                or not hmac.compare_digest(self.headers.get("Authorization", ""), expected)):
            self.send_error(403)
            return False
        return True

    def health(self):
        server = self.server
        runtime = server.runtime
        value = runtime.health() if runtime else {"busy": False, "engines": []}
        storage = None
        if "storage" in server.roles:
            disk = shutil.disk_usage(server.storage) if server.storage.is_dir() else None
            storage = {"path": str(server.storage), "total_bytes": disk.total if disk else None,
                       "free_bytes": disk.free if disk else None, "available": disk is not None}
        value.update(ready=True, node=server.name, node_id=server.node_id, roles=server.roles,
                     hardware=telemetry(), storage=storage, formats=server.formats,
                     hardware_encoders=server.hardware_encoders, transcode_busy=server.transcode_lock.locked(),
                     tts_state=server.tts_state, tts_error=server.tts_error, book_direction=runtime is not None,
                     uptime_seconds=int(time.monotonic()-server.started),
                     platform=detect_platform(), version=node_version())
        managed = [engine for engine in MANAGED_ENGINES if server.controls.get(engine)]
        if managed:
            value.update(managed_engines=managed)
        return value

    def send_payload(self, payload, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, status, payload):
        self.send_payload(json.dumps(payload).encode(), "application/json", status)

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == "/health":
            self.send_payload(json.dumps(self.health()).encode(), "application/json")
        elif self.path == "/metrics":
            health = self.health()
            lines = ["tts_worker_ready 1", f"tts_worker_busy {int(health['busy'])}",
                     f"tts_worker_transcode_busy {int(health['transcode_busy'])}"]
            for name in ("cpu_percent", "ram_total_mib", "ram_used_mib"):
                lines.append(f"tts_worker_{name} {health['hardware'][name]}")
            for index, value in enumerate(health["hardware"]["npu_percent"]):
                lines.append(f'tts_worker_npu_percent{{core="{index}"}} {value}')
            self.send_payload(("\n".join(lines)+"\n").encode(), "text/plain; version=0.0.4")
        else:
            self.send_error(404)

    def do_POST(self):
        if not self.authorized():
            return
        if self.path.startswith("/transcode/"):
            self.transcode(self.path.rsplit("/", 1)[-1])
        elif self.path.startswith("/model/"):
            self.model_action(self.path)
        elif self.server.runtime is not None and self.path in ("/render", "/mix-demo", "/direct-book", "/mix-book"):
            # The cm5 worker handler reads the request body itself, so a render
            # tuning object rides through to it unfiltered (engine-tuning-ui 2.2).
            super().do_POST()
        elif self.path in ("/render", "/mix-demo", "/direct-book", "/mix-book"):
            self.send_error(503, "Speech models are unavailable")
        else:
            self.send_error(404)

    def transcode(self, format):
        if format not in self.server.formats:
            self.send_error(400, "Audio codec unavailable")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 44 < length <= MAX_AUDIO or self.headers.get("Content-Type") != "audio/wav":
                raise ValueError("Invalid audio input")
        except ValueError:
            self.send_error(400)
            return
        if not self.server.transcode_lock.acquire(blocking=False):
            self.send_error(409, "Transcoder busy")
            return
        try:
            self.connection.settimeout(30)
            extension, arguments = FORMATS[format]
            with tempfile.TemporaryDirectory() as work:
                raw, output = Path(work)/"input.wav", Path(work)/("audio."+extension)
                with raw.open("wb") as file:
                    remaining = length
                    while remaining:
                        chunk = self.rfile.read(min(remaining, 1024*1024))
                        if not chunk:
                            raise ValueError("Incomplete audio input")
                        file.write(chunk)
                        remaining -= len(chunk)
                with raw.open("rb") as file:
                    header = file.read(12)
                    if header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                        raise ValueError("Invalid WAV header")
                subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                                "-i", str(raw), "-vn", "-ac", "1", *arguments, str(output)],
                               capture_output=True, timeout=850, check=True)
                size = output.stat().st_size
                if not 32 < size <= MAX_AUDIO:
                    raise ValueError("Invalid encoded file")
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                with output.open("rb") as file:
                    shutil.copyfileobj(file, self.wfile)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            self.log_error("Transcoding failed: %s", str(error)[:200])
            self.send_error(500, "Transcoding failed")
        finally:
            self.server.transcode_lock.release()

    def model_action(self, path):
        """POST /model/{engine}/load|unload: proxy the action to the engine's
        node-host control helper (mova_control.py on 127.0.0.1:8301,
        fishspeech_control.py on 127.0.0.1:8311) under the helper's own bearer
        token. Without the helper configured for the engine, or for engines
        outside MANAGED_ENGINES, the route does not exist here (404,
        fail-soft)."""
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            length = 0
        if 0 < length <= 1_000_000:
            self.rfile.read(length)  # drain: an unread body resets the reply connection
        match = MODEL_ROUTE.fullmatch(path)
        if match is None:
            self.send_json(404, {"error": "Unknown model action"})
            return
        if not self.server.controls:
            self.send_json(404, {"error": "No model control helper on this node"})
            return
        engine = match.group(1)
        if engine not in MANAGED_ENGINES:
            self.send_json(404, {"error": "Engine is not managed on this node"})
            return
        pair = self.server.controls.get(engine)
        if pair is None:
            self.send_json(404, {"error": "No model control helper for this engine"})
            return
        url, token = pair
        status, payload = forward_control(url, token, match.group(2))
        self.send_json(status, payload)


def env_int(name, default):
    """Int env var; empty or unset falls back to default.

    Compose passes empty strings for unset passthrough vars
    (${VAR:-}), and int("") would crash the agent at startup.
    """
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def model_bundles(path):
    """Model bundle directories discovered under the models root."""
    try:
        return sorted(entry.name for entry in path.iterdir()
                      if entry.is_dir() and not entry.name.startswith("."))
    except OSError:
        return []


def storage_ready(path):
    """True when the shared storage directory exists and is readable."""
    try:
        return path.is_dir() and os.access(path, os.R_OK)
    except OSError:
        return False


def detect_roles(args, encoders, prepare_tts=False):
    """Detected enrollment roles (probe results injected; pure): tts when model
    bundles exist or TTS models are being provisioned here, transcode when
    FFmpeg exposed encoders, storage when the shared directory is readable.
    A runtime that later fails to load any engine never claims work through
    this role: the live health payload (tts_state, engines) stays the source
    of truth for routing."""
    roles = []
    if prepare_tts or model_bundles(args.models):
        roles.append("tts")
    if encoders:
        roles.append("transcode")
    if storage_ready(args.storage):
        roles.append("storage")
    return roles


def resolve_roles(requested, args, encoders, prepare_tts=False):
    """Enrollment roles: 'auto' (or empty) detects, an explicit comma-separated
    list replaces detection exactly as given."""
    if requested not in (None, "", "auto"):
        roles = [role.strip() for role in requested.split(",") if role.strip()]
        if (not roles or len(set(roles)) != len(roles)
                or any(role not in ("tts", "storage", "transcode") for role in roles)):
            raise ValueError("Choose unique roles from tts, transcode and storage")
        return roles
    return detect_roles(args, encoders, prepare_tts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default=os.environ.get("TTS_NODE_NAME", socket.gethostname()))
    parser.add_argument("--roles", default=os.environ.get("TTS_NODE_ROLES", "auto"),
                        help="Explicit role list (tts, transcode, storage); 'auto' or empty detects this machine")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=env_int("TTS_NODE_PORT", 8099))
    parser.add_argument("--advertise-port", type=int,
                        default=env_int("TTS_NODE_ADVERTISE_PORT", 0) or None,
                        help="Port the coordinator should connect to when it differs from --port (port mapping)")
    parser.add_argument("--discovery-port", type=int, default=env_int("TTS_DISCOVERY_PORT", 8100))
    parser.add_argument("--exporter-port", type=int, default=env_int("TTS_NODE_EXPORTER_PORT", 0) or None)
    parser.add_argument("--state", type=Path, default=Path(os.environ.get("TTS_NODE_STATE", "node-state")))
    parser.add_argument("--storage", type=Path, default=Path(os.environ.get("TTS_SHARED_STORAGE", "shared")))
    parser.add_argument("--models", type=Path, default=Path("models"))
    parser.add_argument("--reference", type=Path, default=Path("Audiobooker"))
    parser.add_argument("--demo", type=Path, default=Path("results/audiobooker"))
    args = parser.parse_args()
    try:
        formats, hardware = ffmpeg_capabilities()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"FFmpeg capability probe failed: {error}", flush=True)
        formats, hardware = [], []
    try:
        args.roles = resolve_roles(args.roles, args, hardware,
                                   prepare_tts=os.environ.get("TTS_PREPARE_SUPERTONIC") == "1")
    except ValueError as error:
        parser.error(str(error))
    if "storage" in args.roles:
        args.storage.mkdir(parents=True, exist_ok=True)
    args.state.mkdir(parents=True, exist_ok=True)
    path = args.state / "identity.json"
    identity = identity_file(path)
    if "tts" in args.roles:
        from cm5_worker import Handler
        base = Handler
    else:
        base = BaseHTTPRequestHandler
    handler = type("WorkerHandler", (AgentHandler, base), {})
    server = ThreadingHTTPServer((args.bind, args.port), handler)
    server.runtime = None
    server.token = identity["token"]
    server.node_id, server.name, server.roles = identity["id"], args.name, args.roles
    server.allowed = {"127.0.0.1", "::1"}
    server.started, server.storage = time.monotonic(), args.storage
    server.tts_state = "preparing" if "tts" in args.roles else "disabled"
    server.tts_error = None
    server.transcode_lock = threading.Lock()
    server.controls = control_helpers()  # node-host helpers for model load/unload, or {}
    server.formats, server.hardware_encoders = (formats, hardware) if "transcode" in args.roles else ([], [])
    threading.Thread(target=enroll, args=(server, args, identity, path), daemon=True).start()
    if "tts" in args.roles:
        threading.Thread(target=prepare_runtime, args=(server,args), daemon=True).start()
    print(f"Node agent listening on port {args.port} ({', '.join(args.roles)})", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if server.runtime:
            for engine in server.runtime.models.values():
                engine.close()


if __name__ == "__main__":
    main()
