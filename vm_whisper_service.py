"""Serve a preloaded Whisper model to a laptop through an SSH port forward."""

import io
import json
import os
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from faster_whisper import WhisperModel


MODEL_NAME = os.environ.get("FYP_WHISPER_MODEL", "large-v3")
MODEL_CACHE = os.path.expanduser(os.environ.get("FYP_WHISPER_MODEL_DIR", "~/fyp-whisper-models"))
MODEL = WhisperModel(MODEL_NAME, device="cuda", compute_type="float16",
                     download_root=MODEL_CACHE, local_files_only=True)
MODEL_LOCK = threading.Lock()
MAX_AUDIO_BYTES = 2_000_000


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"status": "ready", "model": MODEL_NAME})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/transcribe":
            self.send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 44 <= length <= MAX_AUDIO_BYTES:
            self.send_json(413, {"error": "invalid audio size"})
            return
        audio = self.rfile.read(length)
        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 8000:
                    raise ValueError("expected 8 kHz mono 16-bit WAV")
            with MODEL_LOCK:
                segments, _ = MODEL.transcribe(io.BytesIO(audio), task="translate", vad_filter=True)
                transcript = " ".join(segment.text.strip() for segment in segments)
            self.send_json(200, {"transcript": transcript})
        except (EOFError, ValueError, wave.Error) as error:
            self.send_json(400, {"error": str(error)})
        except Exception as error:
            self.send_json(500, {"error": f"{type(error).__name__}: {error}"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 8766), Handler)
    print(f"Whisper {MODEL_NAME} ready on 127.0.0.1:8766", flush=True)
    server.serve_forever()
