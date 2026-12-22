"""True PCM block streaming through the headless TalkToMe GrainSpeech engine."""
import os
import subprocess
from pathlib import Path

import numpy as np

VOICES = ("uk-serhiy", "uk-tetiana", "uk-mykyta", "uk-oleksa")


class GrainSpeech:
    rate = 22050
    max_chars = 180

    def __init__(self, root):
        self.root = Path(root)
        self.process = None

    @staticmethod
    def available(root):
        root = Path(root)
        return (root / "grain_stream").is_file() and all(
            (root / "models" / voice / "model.bin").is_file() for voice in VOICES)

    def load(self):
        if self.process is not None and self.process.poll() is None:
            return
        self.close()
        env = dict(os.environ, OMP_NUM_THREADS="4")
        self.process = subprocess.Popen([str(self.root / "grain_stream"), str(self.root / "models")],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        if self.process.stdout.readline() != b"READY\n":
            self.close()
            raise RuntimeError("Unable to initialize GrainSpeech")

    def stream(self, text, speaker, speed=1.0):
        if speed != 1.0:
            raise ValueError("GrainSpeech supports its native speech speed")
        self.load()
        line = speaker + "\t" + " ".join(text.split()) + "\n"
        finished = False
        try:
            self.process.stdin.write(line.encode("utf-8"))
            self.process.stdin.flush()
            while True:
                reply = self.process.stdout.readline().decode("utf-8").strip()
                if reply == "DONE":
                    finished = True
                    return
                if reply.startswith("ERROR "):
                    raise RuntimeError(reply[6:])
                if not reply.startswith("AUDIO "):
                    raise RuntimeError("Invalid response from GrainSpeech")
                count = int(reply[6:])
                if not 0 < count <= 44100 * 10:
                    raise RuntimeError("Invalid GrainSpeech sample count")
                audio = self.process.stdout.read(count * 2)
                if len(audio) != count * 2:
                    raise RuntimeError("Incomplete GrainSpeech audio")
                yield np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768
        finally:
            if not finished:
                self.close()

    def close(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
        self.process = None
