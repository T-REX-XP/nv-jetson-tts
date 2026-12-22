#!/usr/bin/env python3
"""Exercise a separate coordinator with protocol fixtures and a real FFmpeg agent."""
import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Fixture:
    active = 0
    peak = 0
    lock = threading.Lock()

    def __init__(self, engines):
        self.engines = engines
        self.id = str(uuid.uuid4())
        self.token = secrets.token_hex(32)
        self.busy = False
        self.fail_once = False
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def authorized(self):
                if self.headers.get("Authorization") != "Bearer " + fixture.token:
                    self.send_error(403)
                    return False
                return True

            def do_GET(self):
                if not self.authorized():
                    return
                body = json.dumps({"ready": True, "busy": fixture.busy, "engines": fixture.engines,
                                   "hardware": {"ram_total_mib": 4096, "ram_used_mib": 256}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if not self.authorized():
                    return
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if request["engine"] not in fixture.engines:
                    self.send_error(400)
                    return
                if fixture.fail_once:
                    fixture.fail_once = False
                    self.send_error(503)
                    return
                if fixture.busy:
                    self.send_error(409)
                    return
                fixture.busy = True
                with Fixture.lock:
                    Fixture.active += 1
                    Fixture.peak = max(Fixture.peak, Fixture.active)
                try:
                    rate = 44100
                    count = rate // 8
                    pcm = struct.pack("<" + "h"*count, *(int(8000*math.sin(2*math.pi*220*i/rate)) for i in range(count)))
                    self.send_response(200)
                    self.send_header("X-Audio-Sample-Rate", str(rate))
                    self.end_headers()
                    def event(value):
                        self.wfile.write(json.dumps(value).encode()+b"\n")
                        self.wfile.flush()
                    event({"type":"progress","completed":0,"total":1,"work_completed":0,"work_total":10})
                    time.sleep(0.65)
                    event({"type":"audio","pcm":base64.b64encode(pcm).decode()})
                    event({"type":"progress","completed":1,"total":1,"work_completed":10,"work_total":10})
                    event({"type":"done","samples":count,"synthesis_seconds":0.65})
                finally:
                    fixture.busy = False
                    with Fixture.lock:
                        Fixture.active -= 1

        self.server = ThreadingHTTPServer(("127.0.0.1",0), Handler)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()

    def registration(self):
        return {"id":self.id,"token":self.token,"name":"Protocol fixture "+self.id[:5],
                "port":self.server.server_port,"roles":["tts"]}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary",required=True,type=Path)
    parser.add_argument("--research",type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    password=secrets.token_hex(24)
    authorization="Basic "+base64.b64encode(("admin:"+password).encode()).decode()
    def free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            return sock.getsockname()[1]
    port,discovery_port=free_port(),free_port()
    while discovery_port==port:
        discovery_port=free_port()
    origin=f"http://127.0.0.1:{port}"

    def api(path, body=None, auth=authorization, expected=200, raw=False):
        data=None if body is None else json.dumps(body).encode()
        request=urllib.request.Request(origin+path,data=data,headers={
            "Authorization":auth,"Content-Type":"application/json","X-TTS-Admin":"1"})
        try:
            with urllib.request.urlopen(request,timeout=15) as result:
                status,payload=result.status,result.read()
        except urllib.error.HTTPError as error:
            status,payload=error.code,error.read()
        assert status==expected,(path,status,payload[:200])
        return payload if raw else json.loads(payload)

    def until(check, timeout=30):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:
                result=check()
                if result:
                    return result
            except (OSError,AssertionError):
                pass
            time.sleep(0.2)
        raise AssertionError("Timed out waiting for expected cluster state")

    def state():
        return api("/api/state")

    def ticket(roles):
        return api("/api/cluster/tickets",{"roles":roles})["token"]

    def enroll(fixture, token):
        return api("/api/cluster/register",fixture.registration(),auth="Bearer "+token)

    def job(engine="supertonic-rknn-v3", fmt="wav"):
        return api("/api/jobs",{"text":"Synthetic scheduling test.","prefs":{
            "engine":engine,"voice":"M1","style":"neutral","format":fmt,"speed":1.0}})["id"]

    def complete(id):
        current=api("/api/jobs/"+id)
        if current["state"] in ("failed","cancelled"):
            raise RuntimeError(current)
        return current if current["state"]=="completed" else None

    fixtures=[Fixture(["supertonic-rknn-v3"]),Fixture(["supertonic-rknn-v3","supertonic-cm5-v3"])]
    agent=None
    coordinator=None
    report={}
    with tempfile.TemporaryDirectory(prefix="tts-cluster-smoke-") as directory:
        root=Path(directory)
        environment=dict(os.environ,TTS_ADMIN_PASSWORD=password,TTS_ADMIN_BIND=f"0.0.0.0:{port}",
            TTS_CLUSTER_DISCOVERY_PORT=str(discovery_port),TTS_LOCAL_WORKER="0",TTS_BOT_TOKEN="",
            TTS_CM5_URL="",TTS_CM5_TOKEN="",TTS_DATA_DIR=str(root/"db"),TTS_ARTIFACTS_DIR=str(root/"artifacts"),
            TTS_PYTHON=sys.executable,TTS_WORKER=str(args.research/"bot/tts_worker.py"))
        with (root/"coordinator.log").open("w") as log:
            try:
                def start():
                    return subprocess.Popen([str(args.binary.resolve())],env=environment,cwd=args.research/"bot",stdout=log,stderr=log)
                coordinator=start()
                until(lambda: api("/api/status"))
                invitation=ticket(["tts"])
                nonce=secrets.token_hex(16)
                signature=lambda message: hmac.new(invitation.encode(),message.encode(),hashlib.sha256).hexdigest()
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                    sock.settimeout(4)
                    sock.sendto(json.dumps({"kind":"jetson-tts-discover-v1","nonce":nonce,
                        "proof":signature("discover:"+nonce)}).encode(),("127.0.0.1",discovery_port))
                    response=json.loads(sock.recvfrom(1024)[0])
                    assert response["port"]==port and response["proof"]==signature(f"coordinator:{nonce}:{port}")
                report["authenticated_discovery"]=True
                assert api("/api/cluster/ticket-status",{"token":invitation})["state"]=="pending"
                wrong_role=fixtures[0].registration()
                wrong_role["roles"]=["storage"]
                api("/api/cluster/register",wrong_role,auth="Bearer "+invitation,expected=403)
                enroll(fixtures[0],invitation)
                assert api("/api/cluster/ticket-status",{"token":invitation})["node_id"]==fixtures[0].id
                api("/api/cluster/register",fixtures[1].registration(),auth="Bearer "+invitation,expected=403)
                enroll(fixtures[1],ticket(["tts"]))
                api("/api/cluster/register",fixtures[1].registration(),auth="Bearer "+fixtures[1].token)
                until(lambda: state()["synthesis_slots"]==2)
                assert len(api("/api/studio/projects")["engines"])==2
                report["single_use_enrollment_and_reconnect"]=True

                ids=[job(),job()]
                completed=[until(lambda id=id: complete(id)) for id in ids]
                assert {item["node_id"] for item in completed}=={fixture.id for fixture in fixtures}
                assert Fixture.peak==2
                report["same_engine_parallel_workers"]=Fixture.peak
                time.sleep(3.2)
                fixtures[0].fail_once=True
                retry_id=job()
                recovered=until(lambda:complete(retry_id))
                assert recovered["node_id"]==fixtures[1].id and recovered["synthesis_attempts"]==2
                report["unstarted_job_failover"]=True
                api("/api/nodes/"+fixtures[0].id+"/pause",{"paused":True})
                job_id=job()
                assert until(lambda: complete(job_id))["node_id"]==fixtures[1].id
                api("/api/nodes/"+fixtures[0].id+"/pause",{"paused":False})
                distinct_id=job("supertonic-cm5-v3")
                distinct=until(lambda: complete(distinct_id))
                assert distinct["node_id"]==fixtures[1].id
                report["pause_and_capability_routing"]=True

                with (root/"agent.log").open("w") as agent_log:
                    agent_env=dict(os.environ,TTS_JOIN_TOKEN=ticket(["transcode","storage"]),
                        TTS_COORDINATOR_URL=origin,TTS_NODE_NAME="FFmpeg storage QA",TTS_NODE_ROLES="transcode,storage",
                        TTS_NODE_PORT=str(free_port()),TTS_NODE_STATE=str(root/"agent"),TTS_SHARED_STORAGE=str(root/"shared"))
                    agent=subprocess.Popen([sys.executable,str(args.research/"src"/"cluster"/"cluster_agent.py"),"--bind","127.0.0.1"],
                        env=agent_env,stdout=agent_log,stderr=agent_log)
                    encoded_node=until(lambda: next((n for n in state()["nodes"] if n["name"]=="FFmpeg storage QA" and
                                                        n["online"] and "mp3" in (n["formats"] or [])),None))
                    for fmt,extension in (("mp3","mp3"),("opus","ogg"),("m4b","m4b")):
                        until(lambda:any(n["id"]==encoded_node["id"] and n["transcode_busy"] is False for n in state()["nodes"]))
                        encoded_id=job(fmt=fmt)
                        encoded=until(lambda: complete(encoded_id))
                        assert encoded["encoding_node"]==encoded_node["id"]
                        audio=(root/"artifacts"/"jobs"/encoded_id/("audio."+extension)).read_bytes()
                        assert len(audio)>64
                        if fmt=="mp3":
                            assert audio.startswith(b"ID3") or audio[0]==255
                        elif fmt=="opus":
                            assert audio.startswith(b"OggS")
                        else:
                            assert audio[4:8]==b"ftyp"
                    assert (root/"db"/"tts.sqlite3").is_file()
                    assert encoded_node["storage"]["free_bytes"]>0
                    report["remote_ffmpeg_encoding_and_separate_storage"]=True
                    report["remote_encoded_formats"]=["mp3","opus","m4b"]
                metrics=api("/metrics",raw=True).decode()
                assert "tts_node_storage_free_bytes" in metrics and "tts_node_online" in metrics
                report["prometheus_metrics"]=True
                coordinator.terminate()
                coordinator.wait(timeout=15)
                coordinator=start()
                until(lambda: len(state()["nodes"])==4 and state()["synthesis_slots"]==2)
                report["registry_persists_after_restart"]=True
                project=api("/api/studio/projects",{"title":"Synthetic parallel book","author":"Fixture",
                    "chapters":[{"title":"Chapter","text":"First paragraph.\n\nSecond paragraph.\n\nThird paragraph."}]})["id"]
                api("/api/studio/projects/"+project+"/render",{})
                def finished_book():
                    value=api("/api/studio/projects/"+project)
                    return value if all(c["state"]=="completed" for c in value["segments"]) else None
                clips=until(finished_book,timeout=60)
                assert len(clips["segments"])>=2
                assert any(p["id"]==project for p in api("/api/studio/projects")["projects"])
                assert api("/api/status")["nodes_online"]==4
                report["studio_parallel_clip_collection"]=True
                api("/api/cluster/nodes/"+fixtures[0].id+"/revoke",{})
                api("/api/cluster/register",fixtures[0].registration(),auth="Bearer "+fixtures[0].token,expected=403)
                report["revocation"]=True
            except Exception:
                log.flush()
                print((root/"coordinator.log").read_text()[-5000:],file=sys.stderr)
                if (root/"agent.log").exists():
                    print((root/"agent.log").read_text()[-2000:],file=sys.stderr)
                raise
            finally:
                for process in (agent,coordinator):
                    if process and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=12)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                for fixture in fixtures:
                    fixture.close()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
