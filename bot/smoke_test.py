"""Exercise the full bot, admin API, queue, engines and codecs against a local Telegram mock."""

import argparse
import base64
from email import policy
from email.parser import BytesParser
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import itertools
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--binary", type=Path, default=Path("target/release/jetson-tts-bot"))
    parser.add_argument("--output", type=Path, default=Path("smoke-results"))
    parser.add_argument("--article-url", help="Also exercise real article download and text extraction.")
    parser.add_argument("--article-min-characters", type=int, default=200)
    parser.add_argument("--guide-only", action="store_true", help="Test the welcome menu and guide without loading a speech model.")
    args = parser.parse_args()
    research = args.research.resolve()
    binary = args.binary.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    password = "local-smoke-test-password"
    auth = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()
    release = threading.Event()
    captured = []
    updates = []
    message_ids = itertools.count(1000)
    telegram_messages = {}

    def person(uid):
        return {"id": uid, "is_bot": False, "first_name": f"Test {uid}", "username": f"mock{uid}"}

    def message(uid, mid, **fields):
        updates.append({"update_id": len(updates) + 1, "message": {"message_id": mid, "from": person(uid), "chat": {"id": uid, "type": "private"}, **fields}})

    def callback(uid, choice):
        updates.append({"update_id": len(updates) + 1, "callback_query": {"id": str(len(updates) + 1), "from": person(uid), "data": choice, "message": {"chat": {"id": uid, "type": "private"}}}})

    message(101, 1, text="/start")
    message(101, 10, text="/help")
    callback(101,"guide")
    callback(101,"start")
    callback(101,"set:voice:Boyd")
    callback(101,"set:style:happy")
    forwarded_channel = {"type": "channel", "date": 1760000000, "chat": {"id": -1001234567890, "type": "channel", "title": "Example channel"}, "message_id": 76}
    forwarded_hidden = {"type": "hidden_user", "date": 1760000000, "sender_user_name": "Private original sender"}
    long_forward = " ".join(["Раді вітати вас! Сьогодні чудовий день."] * 25)
    message(101, 2, text=long_forward, forward_origin=forwarded_channel)
    message(101, 2, text=long_forward, forward_origin=forwarded_channel)  # repeated forward; one job
    message(202, 1, text="/start")
    callback(202,"set:engine:piper-lada")
    callback(202,"set:format:opus")
    callback(202,"set:speed:1.2")
    message(202, 2, text="/help Увага! Вхідні двері відчинені.", forward_origin=forwarded_hidden,
            entities=[{"type": "bot_command", "offset": 0, "length": 5}])
    message(202, 3, text="This extra job should hit the per-user queue limit.")
    message(303, 1, text="/start")
    callback(303,"set:engine:piper-english")
    callback(303,"set:format:m4b")
    message(303, 2, document={"file_id": "english-document", "file_name": "story.txt", "mime_type": "text/plain", "file_size": 100})
    message(404, 1, text="Доброго ранку. Цей тест буде скасовано.")
    callback(505,"set:format:wav")
    message(505, 1, text="Цей голос знову працює на графічному процесорі.")
    if args.guide_only:
        updates[:]=updates[:4]

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, result):
            body = json.dumps({"ok": True, "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try: self.wfile.write(body)
            except BrokenPipeError: pass

        def do_GET(self):
            body = b"The quiet morning light fell across the book. A new story was about to begin."
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            method = self.path.rsplit("/",1)[-1]
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.headers.get("Content-Type", "").startswith("multipart/"):
                envelope = (f"Content-Type: {self.headers['Content-Type']}\r\nMIME-Version: 1.0\r\n\r\n").encode() + body
                form = BytesParser(policy=policy.default).parsebytes(envelope)
                fields = {part.get_param("name", header="content-disposition"):part.get_payload(decode=True).decode("utf-8")
                          for part in form.iter_parts() if part.get_filename() is None}
                captured.append({"method":method,"chat":int(fields["chat_id"]),"reply":json.loads(fields["reply_parameters"]),"caption":fields["caption"],"size":len(body),"mp3":b"ID3" in body,"ogg":b"OggS" in body,"mp4":b"ftyp" in body,"at":time.monotonic()})
                self.reply({"message_id":900})
                return
            data = json.loads(body or b"{}")
            if method == "getUpdates":
                offset = data.get("offset",0)
                if release.is_set():
                    result = [update for update in updates if update["update_id"] >= offset]
                    if not result: time.sleep(0.3)
                else:
                    time.sleep(0.3); result=[]
                self.reply(result)
            elif method == "getMe": self.reply({"id":999,"is_bot":True,"first_name":"Mock bot","username":"mock_bot"})
            elif method == "getFile": self.reply({"file_path":"documents/english.txt"})
            elif method == "sendMessage":
                mid=next(message_ids)
                telegram_messages[(data["chat_id"],mid)]=data["text"]
                visible=html.unescape(re.sub(r"</?(?:b|code)>","",data["text"]))
                buttons=[button.get("callback_data") for row in data.get("reply_markup",{}).get("inline_keyboard",[]) for button in row]
                captured.append({"method":method,"chat":data["chat_id"],"id":mid,"text":visible,"parse_mode":data.get("parse_mode"),"reply":data.get("reply_parameters"),"buttons":buttons,"at":time.monotonic()})
                self.reply({"message_id":mid})
            elif method == "editMessageText":
                key=(data["chat_id"],data["message_id"])
                assert key in telegram_messages, "Progress edit targeted a different or unknown chat message"
                telegram_messages[key]=data["text"]
                visible=html.unescape(re.sub(r"</?(?:b|code)>","",data["text"]))
                captured.append({"method":method,"chat":data["chat_id"],"id":data["message_id"],"text":visible,"parse_mode":data.get("parse_mode"),"at":time.monotonic()})
                self.reply({"message_id":data["message_id"]})
            else:
                if method=="sendChatAction": captured.append({"method":method,"chat":data["chat_id"],"action":data["action"],"at":time.monotonic()})
                self.reply(True if method in {"setMyCommands","answerCallbackQuery","sendChatAction"} else {"message_id":901})

    server = ThreadingHTTPServer(("127.0.0.1",0),Mock)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); admin_port=sock.getsockname()[1]
    base=f"http://127.0.0.1:{admin_port}"

    def request(path,data=None,authenticated=True,csrf=True,raw=False):
        headers={}
        if authenticated: headers["Authorization"]=auth
        if data is not None:
            headers["Content-Type"]="application/json"
            if csrf: headers["X-TTS-Admin"]="1"
        req=Request(base+path,data=None if data is None else json.dumps(data).encode(),headers=headers)
        with urlopen(req,timeout=10) as response:
            body=response.read()
            return body if raw else json.loads(body)

    def await_state(predicate, seconds=100):
        deadline=time.monotonic()+seconds
        latest=None
        while time.monotonic()<deadline:
            try:
                latest=request("/api/state")
                if predicate(latest): return latest
            except (OSError,HTTPError): pass
            time.sleep(0.4)
        raise RuntimeError(f"Timed out; latest state: {json.dumps(latest,ensure_ascii=False)[:1800]}")

    def start(env,log):
        return subprocess.Popen([str(binary)],cwd=Path(__file__).resolve().parent,env=env,stdout=log,stderr=log)

    def statuses(job):
        prefix=f"Jetson TTS · Job {job[:8]}\n"
        return [event for event in captured if event["method"] in ("sendMessage","editMessageText") and event["text"].startswith(prefix)]

    def verify_guide():
        welcome=[item for item in captured if item["method"]=="sendMessage" and item["chat"]==101 and "Перетворюю текст на аудіо" in item["text"]]
        assert len(welcome)==2 and all(all(label in item["text"] for label in ("переслані повідомлення", "Статті за посиланням", "TXT та MD", "MP3, Opus, WAV та M4B", "живий прогрес")) for item in welcome)
        assert all("guide" in item["buttons"] for item in welcome)
        guides=[item for item in captured if item["method"]=="sendMessage" and item["chat"]==101 and item["text"].startswith("📖 Гайд Jetson TTS")]
        assert len(guides)==2 and all(all(label in item["text"] for label in ("/url", "/settings", "/jobs", "Piper English", "Активних завдань на користувача — до 1")) for item in guides)
        assert all(set(item["buttons"])=={"settings","jobs","start"} for item in guides)
        return {"welcome_capabilities":True,"ukrainian_guide_command":True,"ukrainian_guide_button":True,"guide_home_button":True}

    with tempfile.TemporaryDirectory(prefix="jetson-tts-smoke-") as temporary:
        data=Path(temporary)
        env=dict(os.environ,TTS_RESEARCH_DIR=str(research),TTS_DATA_DIR=str(data),TTS_ADMIN_BIND=f"127.0.0.1:{admin_port}",
                 TTS_ADMIN_PASSWORD=password,TTS_BOT_TOKEN="mock-token",TTS_TELEGRAM_BASE=f"http://127.0.0.1:{server.server_port}",
                 TTS_PER_USER_LIMIT="1",TTS_PREWARM_GPU="0" if args.guide_only else "1",RUST_LOG="info")
        log_path=output/"service.log"
        with log_path.open("wb") as log:
            process=start(env,log)
            try:
                await_state(lambda _:True,25)
                if args.guide_only:
                    release.set()
                    await_state(lambda _:sum(item["method"]=="sendMessage" and item["chat"]==101 for item in captured)==4,20)
                    report={"passed":True,**verify_guide()}
                    assert not request("/api/state")["jobs"]
                    (output/"summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
                    (output/"guide-messages.json").write_text(json.dumps([item for item in captured if item["method"]=="sendMessage"],indent=2,ensure_ascii=False),encoding="utf-8")
                    print(json.dumps(report,indent=2))
                    return
                try: request("/",authenticated=False,raw=True); raise AssertionError("Unauthenticated admin access")
                except HTTPError as error: assert error.code==401
                assert b"Synthesis console" in request("/",raw=True)
                try: request("/api/queue",{"paused":True},csrf=False);raise AssertionError("Missing CSRF guard")
                except HTTPError as error:assert error.code==403
                request("/api/queue",{"paused":True})
                release.set()
                state=await_state(lambda s:len(s["jobs"])==5 and len(s["users"])==5,40)
                assert state["paused"] and state["counts"]["queued"]==5
                assert len([j for j in state["jobs"] if j["user_id"]==101])==1
                assert len([j for j in state["jobs"] if j["user_id"]==202])==1
                assert {user["id"] for user in state["users"]} == {101,202,303,404,505}
                guide_report=verify_guide()
                channel_job=next(j for j in state["jobs"] if j["user_id"]==101)
                hidden_job=next(j for j in state["jobs"] if j["user_id"]==202)
                assert channel_job["preview"]==long_forward[:105] and channel_job["chars"]==len(long_forward)
                assert channel_job["prefs"]["voice"]=="Boyd" and channel_job["prefs"]["style"]=="happy"
                assert hidden_job["preview"]=="/help Увага! Вхідні двері відчинені."
                assert hidden_job["prefs"]["engine"]=="piper-lada" and hidden_job["prefs"]["format"]=="opus"
                await_state(lambda _:statuses(channel_job["id"]) and statuses(hidden_job["id"]),15)
                first_channel=statuses(channel_job["id"])[0]
                first_hidden=statuses(hidden_job["id"])[0]
                assert "Queue position: 1 (0 ahead)" in first_channel["text"]
                assert "Queue position: 2 (1 ahead)" in first_hidden["text"]
                assert "Estimated time remaining: Queue paused" in first_hidden["text"]
                assert "0%" in first_channel["text"]
                assert "Est. audio duration: ~" in first_channel["text"]
                assert first_channel["reply"]==first_hidden["reply"]=={"message_id":2,"allow_sending_without_reply":True}
                assert not any(item["method"]=="sendChatAction" for item in captured), "Queued jobs should not show typing"
                request("/api/users/404/block",{"blocked":True})
                local=request("/api/jobs",{"text":"Цей аудіофайл створено з панелі адміністратора.","prefs":{"engine":"piper-medium","voice":"tetiana","style":"neutral","format":"wav","speed":1.0}})["id"]
                request("/api/queue",{"paused":False})
                state=await_state(lambda s:s["counts"]["completed"]==5 and s["counts"]["cancelled"]==1 and sum(j["delivery"]=="sent" and j["state"]=="completed" for j in s["jobs"])==4,180)
                await_state(lambda _:any("✅ Audio delivered" in item["text"] for item in statuses(channel_job["id"])) and any("✅ Audio delivered" in item["text"] for item in statuses(hidden_job["id"])),15)
                channel_updates=statuses(channel_job["id"])
                hidden_updates=statuses(hidden_job["id"])
                assert sum(item["method"]=="sendMessage" for item in channel_updates)==1
                assert len({item["id"] for item in channel_updates})==1
                percentages=[int(re.search(r"(\d+)%",item["text"]).group(1)) for item in channel_updates]
                assert any(0<pct<100 for pct in percentages) and percentages==sorted(percentages) and percentages[-1]==100,percentages
                assert any("🎙 Synthesizing speech" in item["text"] and "Estimated time remaining: ~" in item["text"] for item in channel_updates)
                assert any("⏳ Queued" in item["text"] and "Estimated time remaining: ~" in item["text"] for item in hidden_updates)
                assert any("Queue position: 1 (processing now)" in item["text"] for item in hidden_updates)
                assert "✅ Audio delivered" in channel_updates[-1]["text"] and "Estimated time remaining: 0s" in channel_updates[-1]["text"]
                assert all(item["parse_mode"]=="HTML" for item in channel_updates+hidden_updates)
                assert any("🎧 Audio rendered:" in item["text"] and "⏱ Elapsed:" in item["text"] for item in channel_updates)
                assert all(label in channel_updates[-1]["text"] for label in ("🎧 Audio duration:","⚡ Generated in", "× real time", "⏱ Render time:"))
                rendered=next(job for job in state["jobs"] if job["id"]==channel_job["id"])
                assert rendered["work_total"]>0 and rendered["work_completed"]==rendered["work_total"]
                assert abs(rendered["rendered_seconds"]-rendered["duration"])<0.01
                (output/"progress-messages.json").write_text(json.dumps({"long_forward":[item["text"] for item in channel_updates],"queued_job":[item["text"] for item in hidden_updates]},indent=2,ensure_ascii=False),encoding="utf-8")
                expected={101:"mp3",202:"opus",303:"aac",505:"pcm_s16le",0:"pcm_s16le"};names={101:"gpu-mp3",202:"piper-voice",303:"english-audiobook",505:"gpu-interleaved",0:"admin-wav"};results=[]
                for job in state["jobs"]:
                    if job["state"]!="completed":continue
                    fmt=job["prefs"]["format"]; ext="ogg" if fmt=="opus" else fmt
                    path=data/"jobs"/job["id"]/f"audio.{ext}"
                    probe=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_entries","stream=codec_name,sample_rate","-of","json",str(path)]))
                    codec=probe["streams"][0]["codec_name"]
                    assert codec==expected[job["user_id"]],(fmt,codec)
                    shutil.copy2(path,output/f"{names[job['user_id']]}.{ext}")
                    results.append({"engine":job["prefs"]["engine"],"voice":job["prefs"]["voice"],"style":job["prefs"]["style"],"format":fmt,"codec":codec,"seconds":job["duration"],"delivery":job["delivery"],"synthesis_seconds":job["synthesis_seconds"]})
                assert request(f"/api/jobs/{local}/audio",raw=True).startswith(b"RIFF")
                uploads=[item for item in captured if item["method"] in ["sendAudio","sendVoice","sendDocument"]]
                assert sorted(item["method"] for item in uploads)==["sendAudio","sendDocument","sendDocument","sendVoice"],uploads
                expected_replies={101:2,202:2,303:2,505:1}
                for upload in uploads:
                    assert upload["reply"]=={"message_id":expected_replies[upload["chat"]],"allow_sending_without_reply":True},upload
                    assert all(label in upload["caption"] for label in ("🎧", "⚡ Generated in", "× real time", "🔊")),upload
                actions=[item for item in captured if item["method"]=="sendChatAction"]
                typing=[item for item in actions if item["chat"]==101]
                assert len(typing)>=2, "Expected typing to refresh during long GPU synthesis"
                assert all(item["action"]=="typing" for item in actions)
                assert all(item["chat"] not in (0,404) for item in actions)
                assert typing[0]["at"] < uploads[0]["at"]
                refresh_gaps=[round(b["at"]-a["at"],2) for a,b in zip(typing,typing[1:])]
                assert any(3.5<=gap<=5.2 for gap in refresh_gaps) and all(0<=gap<=5.2 for gap in refresh_gaps), refresh_gaps
                time.sleep(5)
                assert len([item for item in captured if item["method"]=="sendChatAction"])==len(actions), "Typing should stop after delivery"
                warm_job=next(j for j in state["jobs"] if j["user_id"]==505)
                assert warm_job["synthesis_seconds"]<5, "GPU model was not kept warm between CPU jobs"
                article_report={}
                if args.article_url:
                    before={job["id"] for job in state["jobs"]}
                    callback(101,"set:voice:Siren")
                    callback(101,"set:style:neutral")
                    message(101,3,text=args.article_url,forward_origin=forwarded_channel)
                    message(101,3,text=args.article_url,forward_origin=forwarded_channel)
                    extracted=await_state(lambda s:any(job["id"] not in before and job["user_id"]==101 for job in s["jobs"]),35)
                    article_job=next(job for job in extracted["jobs"] if job["id"] not in before and job["user_id"]==101)
                    assert article_job["chars"]>=args.article_min_characters and not article_job["preview"].startswith("http"),article_job["chars"]
                    extraction_notice=next(item for item in captured if item["method"]=="sendMessage" and item["chat"]==101 and "Extracting article text" in item["text"])
                    assert extraction_notice["reply"]=={"message_id":3,"allow_sending_without_reply":True}
                    delivered=await_state(lambda s:any(job["id"]==article_job["id"] and job["delivery"]=="sent" for job in s["jobs"]),180)
                    article_job=next(job for job in delivered["jobs"] if job["id"]==article_job["id"])
                    await_state(lambda _:any("✅ Audio delivered" in item["text"] for item in statuses(article_job["id"])),15)
                    article_updates=statuses(article_job["id"])
                    assert {item["id"] for item in article_updates}=={extraction_notice["id"]}
                    assert all(item["method"]=="editMessageText" for item in article_updates)
                    article_upload=next(item for item in captured if item["method"]=="sendAudio" and item["chat"]==101 and item["reply"]["message_id"]==3)
                    assert article_upload["mp3"] and article_job["duration"]>10
                    with sqlite3.connect(data/"tts.sqlite3") as connection:
                        article_text=connection.execute("SELECT text FROM jobs WHERE id=?",(article_job["id"],)).fetchone()[0]
                    assert len(article_text)==article_job["chars"] and args.article_url not in article_text
                    (output/"article-extracted.txt").write_text(article_text,encoding="utf-8")
                    shutil.copy2(data/"jobs"/article_job["id"]/"audio.mp3",output/"article.mp3")
                    # Explicit command and whole-message embedded link must both reject private targets.
                    message(101,4,text="/url http://127.0.0.1/")
                    message(101,5,text="Article",entities=[{"type":"text_link","offset":0,"length":7,"url":"http://192.168.1.1/"}])
                    await_state(lambda _:sum(item["method"]=="editMessageText" and "Only public web links are supported" in item["text"] for item in captured)==2,20)
                    state=await_state(lambda s:s["counts"]["completed"]==6,10)
                    assert len(state["jobs"])==len(before)+1
                    assert sum(item["method"]=="sendMessage" and item["chat"]==101 and "Extracting article text" in item["text"] and item["reply"]["message_id"]==3 for item in captured)==1
                    article_report={"article_url":args.article_url,"extracted_characters":article_job["chars"],"audio_seconds":article_job["duration"],"synthesis_seconds":article_job["synthesis_seconds"],"extraction_notice_to_progress_seconds":round(article_updates[0]["at"]-extraction_notice["at"],2),"forwarded_url_to_audio":True,"article_status_message_reused":True,"article_duplicate_ignored":True,"article_reply_to_source":True,"private_url_blocked":True,"embedded_private_url_blocked":True}
                # Restart with a paused, persisted job. Completed deliveries must stay sent.
                request("/api/queue",{"paused":True})
                message(505,2,text="Перевірка збереження стану після перезапуску.")
                paused=await_state(lambda s:any(j["user_id"]==505 and j["state"]=="queued" for j in s["jobs"]),15)
                persisted=next(j["id"] for j in paused["jobs"] if j["user_id"]==505 and j["state"]=="queued")
                await_state(lambda _:statuses(persisted),15)
                persisted_message_id=statuses(persisted)[0]["id"]
                process.terminate();process.wait(timeout=15)
                env["TTS_PREWARM_GPU"]="0";process=start(env,log)
                restored=await_state(lambda s:s["paused"] and any(j["id"]==persisted and j["state"]=="queued" for j in s["jobs"]),35)
                assert restored["counts"]["completed"]==5+bool(args.article_url) and len(restored["users"])==5
                request(f"/api/jobs/{persisted}/cancel",{})
                await_state(lambda _:any(item["method"]=="editMessageText" and "🛑 Cancelled" in item["text"] for item in statuses(persisted)),15)
                assert {item["id"] for item in statuses(persisted)}=={persisted_message_id}
                assert sum(item["method"]=="sendMessage" for item in statuses(persisted))==1
                report={"passed":True,"jobs":results,"public_users":5,"gpu_remained_warm":True,"deduplication":True,"forwarded_channel_text":True,"forwarded_hidden_user_text":True,"forwarded_command_read_as_text":True,"forwarding_user_preferences":True,"typing_during_processing":True,"typing_refreshes":len(typing),"typing_refresh_gaps_seconds":refresh_gaps,"typing_stops_after_delivery":True,"live_progress_in_place":True,"progress_percentages":percentages,"queue_position_updates":True,"estimated_remaining_time":True,"progress_message_persists_after_restart":True,"per_user_limit":True,"block_cancels_queued":True,"queue_pause_resume":True,"restart_persistence":True,"admin_auth":True,"csrf_guard":True,"admin_download":True,"mock_uploads":[{k:v for k,v in item.items() if k!="at"} for item in uploads]}
                report.update({"formatted_progress":True,"live_audio_duration":True,"generation_timing_and_speed":True,"audio_replies_to_original":True,"status_replies_to_original":True})
                report.update(guide_report)
                if article_report: report["article"]=article_report
                (output/"summary.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
                print(json.dumps(report,indent=2))
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=15)
                    except subprocess.TimeoutExpired:process.kill();process.wait()
    server.shutdown()


if __name__=="__main__": main()
