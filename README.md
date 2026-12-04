# Local Linphone voice assistant

Linphone calls Asterisk in Ubuntu/WSL. The live extension captures speech,
transcribes it with faster-whisper medium, classifies the question, retrieves
Health or Community Services FAQ facts, and asks local Qwen to compose a reply.
PiperHub Fasih speaks the reply. No cloud LLM API key is required.

## Set up on another device

Use Ubuntu 22.04 in WSL2 with mirrored networking when calling from a phone.
Install Asterisk, PostgreSQL with pgvector, Python 3 with venv support, FFmpeg,
curl, and Ollama. Put the phone and laptop on the same Wi-Fi. The included
`wslconfig-phone-test.ini` shows the mirrored networking setting for the
Windows user's `%USERPROFILE%\.wslconfig`; restart WSL after changing it.
Allow the phone's IP through the Windows Hyper-V firewall for UDP SIP port 5062
and UDP RTP ports 10000-20000.

Clone this repository and open the clone in Ubuntu/WSL. The setup script uses
PostgreSQL port 5434 by default; set `PGPORT=5432` if your PostgreSQL server
uses its usual port. Create a local PostgreSQL role for your Ubuntu user and
a database it owns, then run:

```bash
export PGPORT=5432  # change to your PostgreSQL port, or omit for 5434
sudo -u postgres createuser -p "$PGPORT" "$USER"
sudo -u postgres createdb -p "$PGPORT" -O "$USER" kaavish_demo
ollama pull all-minilm
ollama pull qwen3:4b-instruct
bash setup-linux-demo.sh
```

The script installs Python dependencies, downloads Whisper medium if missing,
downloads the PiperHub Fasih voice, indexes the FAQs, deploys the live Asterisk
handler and dialplan, and restarts Asterisk. It creates
`asterisk/pjsip_fyp.conf` with a private SIP password if needed. That file is
ignored by Git; open it locally to get the password.

## Call the assistant

In Linphone, register a Third-Party SIP Account with username `1001`, the
password in `asterisk/pjsip_fyp.conf`, the laptop's current Wi-Fi IP as the
server, UDP transport, and port `5062`. Dial `103`. Speak after each beep,
then pause. Ask one question at a time. If three consecutive turns contain no
speech, the call ends. The phone and laptop must remain on the same network.

Other extensions: `100` records and answers one turn without Qwen; `101`
echoes your voice; `102` plays your recording back; `104` is the strict
Qwen route.

To see each completed turn's Whisper transcript, intent, reply, and source
while the call is active, run from the cloned repository in WSL:

```bash
sudo python3 watch_calls.py --live
```

## Live dashboard

From a Windows PowerShell window, start the local dashboard using the WSL path
to your clone (quote it if the path contains spaces):

```powershell
wsl -d Ubuntu-22.04 -u root -- python3 "/mnt/c/path/to/Fyp/dashboard.py"
```

Leave that window open and visit `http://localhost:8765` in your laptop browser.
The dashboard can start Asterisk and shows service status, active calls, and
each live stage: audio capture, Whisper transcript, intent, FAQ result, Qwen,
Piper, and saved reply. New stages appear during the call as they complete.
The server listens on localhost only; call text is not exposed to the Wi-Fi.
Running the dashboard also keeps WSL active while it is open.

The classifier routes Health Services and Community Services questions to the
FAQ collections in `faq_sources/`. Hospital location questions require one
recognized branch name before searching that branch's FAQ. Qwen is called
when a FAQ matches. If Qwen fails or returns no text, extension `103` speaks
the stored FAQ answer. Other questions receive a scripted handoff message.

Call records are saved in PostgreSQL's `kaavish_demo.test_calls` table.
Transcripts and replies are also appended to
`/var/log/asterisk/fyp_transcripts.jsonl`. Call audio in
`/var/spool/asterisk/kaavish` is temporary. The ignored `tmp/` directory
holds downloaded voice files and local test output.

## Try the text pipeline without a phone

After setup, run:

```bash
PGDATABASE=kaavish_demo .venv/bin/python test_pipeline.py \
  --vector --llm qwen3:4b-instruct \
  --text "Where is Alkhidmat Hospital in Korangi?" \
  --reply-wav tmp/korangi-reply.wav
```

The printed `reply_source` is `qwen3:4b-instruct` when Qwen wrote the reply,
`scripted_fallback` when a matched FAQ supplied the answer after Qwen failed,
or `scripted` when Qwen was not called.
