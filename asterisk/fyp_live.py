#!/opt/kaavish-demo/venv/bin/python
"""Process one recorded Asterisk call turn."""

import json
import os
import select
import struct
import subprocess
import sys
import time
import wave
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

from test_pipeline import BRANCH_QUESTION, LOCAL_MODELS, generate_reply, store_call, translate_audio


def record_event(call_id, stage, **details):
    event = {
        "time": datetime.now(timezone.utc).isoformat(),
        "call_id": call_id,
        "stage": stage,
        **details,
    }
    path = os.environ.get("FYP_EVENT_PATH", "/var/log/asterisk/fyp_events.jsonl")
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        try:
            os.write(descriptor, (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(descriptor)
    except OSError as error:
        print(f"Kaavish event log {call_id}: {error}", file=sys.stderr)


def capture_speech(audio_fd, recording):
    """Collect a single question from 8 kHz, 16-bit EAGI audio."""
    frame = struct.Struct("<160h")
    preroll = deque(maxlen=15)
    captured = []
    pending = bytearray()
    deadline = time.monotonic() + 8
    loud_frames = quiet_frames = 0
    while (remaining := deadline - time.monotonic()) > 0:
        if not select.select([audio_fd], [], [], remaining)[0]:
            break
        chunk = os.read(audio_fd, frame.size - len(pending))
        if not chunk:
            break
        pending.extend(chunk)
        if len(pending) < frame.size:
            continue
        audio = bytes(pending)
        pending.clear()
        samples = frame.unpack(audio)
        loud = sum(sample * sample for sample in samples) >= len(samples) * 450 ** 2
        if not captured:
            preroll.append(audio)
            loud_frames = loud_frames + 1 if loud else 0
            if loud_frames >= 3:
                captured.extend(preroll)
                deadline = time.monotonic() + 20
            continue
        captured.append(audio)
        quiet_frames = 0 if loud else quiet_frames + 1
        if quiet_frames >= 150 or len(captured) >= 1000:
            break

    with wave.open(str(recording), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(b"".join(captured))


def main():
    agi = {}
    for line in sys.stdin:
        if not line.strip():
            break
        name, _, value = line.strip().partition(": ")
        agi[name] = value

    recording = Path(agi["agi_arg_1"])
    reply_wav = Path(agi["agi_arg_2"])
    call_id = agi["agi_uniqueid"]
    remote_config = Path("/etc/asterisk/fyp_remote.conf")
    if remote_config.is_file():
        for line in remote_config.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key in {"FYP_WHISPER_URL", "FYP_OLLAMA_URL", "FYP_WHISPER_MODEL"}:
                os.environ[key] = value.strip()
    whisper_cache = "/var/cache/asterisk/fyp-whisper"
    if not Path(whisper_cache, "models--Systran--faster-whisper-medium", "snapshots").is_dir():
        whisper_cache = "/opt/kaavish-demo/models"
    os.environ.setdefault("FYP_WHISPER_MODEL_DIR", whisper_cache)
    os.environ.setdefault("FYP_PIPER_MODEL", "/opt/kaavish-demo/voices/ur_PK-fasih-medium.onnx")
    os.environ.setdefault("PGDATABASE", "kaavish_demo")
    os.environ.setdefault("PGPORT", "5432")
    model = os.environ.get("FYP_WHISPER_MODEL", "medium")
    voice_mode = agi.get("agi_arg_3") == "voice"
    record_event(call_id, "call_started", extension=agi.get("agi_extension", ""))
    if voice_mode:
        record_event(call_id, "listening")
        capture_speech(3, recording)
    with wave.open(str(recording), "rb") as audio:
        has_audio = audio.getnframes() > 0
        audio_seconds = round(audio.getnframes() / audio.getframerate(), 2)
    record_event(call_id, "audio_captured", seconds=audio_seconds)
    if has_audio:
        record_event(call_id, "whisper_started", model=model)
    try:
        transcript = translate_audio(recording, model) if has_audio else ""
    except Exception as error:
        record_event(call_id, "whisper_error", message=f"{type(error).__name__}: {error}"[:180])
        raise
    record_event(call_id, "transcript", text=transcript, model=model)
    try:
        intent, score, programme, reply, reply_source, faq_id, faq_distance = generate_reply(
            transcript, reply_wav, awaiting_hospital=agi.get("agi_arg_4") == "hospital",
            llm_model=os.getenv("FYP_LLM_MODEL", LOCAL_MODELS[0]) if voice_mode else None,
            qwen_only=agi.get("agi_arg_5") == "strict",
            use_vector_search=True,
            event_sink=lambda stage, **details: record_event(call_id, stage, **details),
        )
    except Exception as error:
        record_event(call_id, "pipeline_error", message=f"{type(error).__name__}: {error}"[:180])
        raise
    record_event(call_id, "reply_ready", text=reply, source=reply_source)
    try:
        with open("/var/log/asterisk/fyp_transcripts.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps({
                "time": datetime.now(timezone.utc).isoformat(),
                "call_id": call_id,
                "text": transcript,
                "reply": reply,
                "reply_source": reply_source,
            }, ensure_ascii=False) + "\n")
    except OSError as error:
        print(f"Kaavish transcript log {call_id}: {error}", file=sys.stderr)
    try:
        store_call(call_id, transcript, intent, score, programme, reply, model, reply_source, faq_id, faq_distance)
        record_event(call_id, "saved")
    except (OSError, subprocess.SubprocessError) as error:
        record_event(call_id, "save_error", message=str(error))
        print(f"Kaavish call {call_id}: {error}", file=sys.stderr)
    if voice_mode:
        context = "none"
        if reply == BRANCH_QUESTION or (intent == "health_services" and faq_id is None and reply.endswith("?")):
            context = "hospital"
        print(f'SET VARIABLE FYP_CONTEXT "{context}"', flush=True)
        sys.stdin.readline()
        print(f'SET VARIABLE FYP_CONTINUE "{int(bool(transcript.strip()))}"', flush=True)
        sys.stdin.readline()


if __name__ == "__main__":
    main()
