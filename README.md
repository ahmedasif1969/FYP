# Linphone voice assistant

Linphone calls Asterisk in Ubuntu/WSL. By default, the live extension captures
speech, transcribes it with faster-whisper medium, classifies the question,
retrieves Health or Community Services FAQ facts, and asks local Qwen to
compose a reply. PiperHub Fasih speaks the reply. The team can instead share
one GPU machine for Whisper large-v3, Qwen, and FAQ embeddings through SSH.
No cloud LLM API key is required.

## Use the already configured shared VM

Whisper large-v3, `qwen3:4b-instruct`, and `all-minilm` are already installed
on the team's VM. A collaborator who clones this repository does **not** need
to install or download those models. Start with **Set up each laptop for the
shared VM** below. The collaborator still needs university-approved SSH access
to the VM and must set up the laptop's Asterisk, PostgreSQL/pgvector, Piper,
and phone networking once. After that, follow **Start the shared GPU call
system** for each session. One team member starts the two VM services; each
collaborator opens their own SSH tunnel from their laptop.

## Set up a laptop with local models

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

## Set up each laptop for the shared VM

Each collaborator runs Asterisk, PostgreSQL with pgvector, the local Naive
Bayes intent classifier, the FAQ database, Piper, and the dashboard on their
own laptop. The shared VM runs Whisper large-v3, Ollama Qwen 4B, and Ollama
all-minilm. The path for a question is:

```text
Phone → laptop Asterisk → VM Whisper → laptop intent classifier
      → VM all-minilm embedding → laptop FAQ database → VM Qwen
      → laptop Piper → phone
```

Each laptop needs the WSL, phone networking, Asterisk, PostgreSQL/pgvector,
Python, FFmpeg, and curl prerequisites from the local setup section above.
It does not need a local Ollama installation or local model pulls. Each
collaborator needs university-approved SSH access to the VM; keep credentials
out of this repository. The VM operator installs the shared models and copies
`vm_whisper_service.py` once. Do not run the VM model installation separately
for every collaborator.

Before running the laptop setup script, start the shared VM services and the
SSH tunnel described below. From the repository in laptop WSL, create the
local PostgreSQL user and database and run:

```bash
export PGPORT=5434  # use 5432 if that is the laptop's PostgreSQL port
sudo -u postgres createuser -p "$PGPORT" "$USER"
sudo -u postgres createdb -p "$PGPORT" -O "$USER" kaavish_demo
FYP_REMOTE_MODELS=1 bash setup-linux-demo.sh
```

This mode installs Piper on the laptop, skips the local Whisper medium download,
indexes the FAQ database using the VM's all-minilm through the tunnel, and
configures Asterisk to use VM Whisper and Ollama. It creates a separate SIP
password for each laptop in its ignored `asterisk/pjsip_fyp.conf`. Run setup
once per laptop; use **Start the shared GPU call system** for later sessions.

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

The laptop's Naive Bayes classifier routes Health Services and Community
Services questions to the FAQ collections in `faq_sources/`. Qwen does not
classify intent. Hospital location questions require one
recognized branch name before searching that branch's FAQ. Qwen is called
when a FAQ matches. If Qwen fails or returns no text, extension `103` speaks
the stored FAQ answer. Other questions receive a scripted handoff message.

Call records are saved in PostgreSQL's `kaavish_demo.test_calls` table.
Transcripts and replies are also appended to
`/var/log/asterisk/fyp_transcripts.jsonl`. Call audio in
`/var/spool/asterisk/kaavish` is temporary. The ignored `tmp/` directory
holds downloaded voice files and local test output.

## Try the text pipeline without a phone

After setup, run this from the laptop's WSL shell. Keep the SSH tunnel open
when using the shared VM; the URL points this test at the VM's Qwen and MiniLM
through that tunnel. For local-only setup, omit `FYP_OLLAMA_URL`:

```bash
FYP_OLLAMA_URL=http://127.0.0.1:11435 PGDATABASE=kaavish_demo \
  .venv/bin/python test_pipeline.py \
  --vector --llm qwen3:4b-instruct \
  --text "Where is Alkhidmat Hospital in Korangi?" \
  --reply-wav tmp/korangi-reply.wav
```

The printed `reply_source` is `qwen3:4b-instruct` when Qwen wrote the reply,
`scripted_fallback` when a matched FAQ supplied the answer after Qwen failed,
or `scripted` when Qwen was not called.

## Shared VM: one-time operator setup

Each laptop keeps Asterisk, PostgreSQL, FAQ lookup, Piper, and the dashboard.
The shared VM runs Ollama with `qwen3:4b-instruct` and `all-minilm`, plus
`vm_whisper_service.py` with faster-whisper `large-v3`. The two model services
listen on the GPU machine's loopback interface. An SSH tunnel makes them
available only to the laptop's WSL instance.

The team has already installed the models and copied the service to the VM.
The following `scp` command is only needed if the service file must be
replaced later (replace `USER@HOST` with an authorized VM SSH login):

```bash
scp vm_whisper_service.py USER@HOST:~/vm_whisper_service.py
```

On the GPU machine, start Ollama in one terminal:

```bash
ollama serve
```

Before the first Whisper run, keep PyAV below version 19 when using the released
`faster-whisper` 1.2.1. PyAV 19 removed an audio-decoding option that this
release still uses. This changes only the PyAV package in the GPU machine's
Whisper venv; it does not download a Whisper model again:

```bash
~/fyp-whisper-venv/bin/python -m pip install --no-deps 'av==18.1.1'
```

In a second GPU-machine terminal, start Whisper. Set the library path before
Python starts so faster-whisper can load the CUDA libraries in its venv:

```bash
export LD_LIBRARY_PATH="$(~/fyp-whisper-venv/bin/python -c 'import os,nvidia.cublas,nvidia.cudnn; print(os.path.join(nvidia.cublas.__path__[0],"lib")+":"+os.path.join(nvidia.cudnn.__path__[0],"lib"))')"
~/fyp-whisper-venv/bin/python ~/vm_whisper_service.py
```

Leave both model terminals open. In a laptop WSL terminal, start the tunnel
and leave it open. The SSH client may ask to confirm the GPU machine's host
key and enter the SSH password:

```bash
ssh -N -L 127.0.0.1:11435:127.0.0.1:11434 \
  -L 127.0.0.1:8766:127.0.0.1:8766 USER@HOST
```

In another laptop WSL terminal, check both forwarded services:

```bash
curl http://127.0.0.1:11435/api/version
curl http://127.0.0.1:8766/health
```

For a laptop already configured with `setup-linux-demo.sh`, deploy the
updated call handler and set its model endpoints:

```bash
sudo install -m 644 test_pipeline.py faq_vectors.py /usr/share/asterisk/agi-bin/
sudo install -m 755 asterisk/fyp_live.py /usr/share/asterisk/agi-bin/fyp_live.py
sudo sed -i 's/\r$//' /usr/share/asterisk/agi-bin/fyp_live.py
sudo tee /etc/asterisk/fyp_remote.conf >/dev/null <<'EOF'
FYP_WHISPER_MODEL=large-v3
FYP_WHISPER_URL=http://127.0.0.1:8766
FYP_OLLAMA_URL=http://127.0.0.1:11435
EOF
```

The dashboard reads the same file to report the remote Ollama status. It is
run directly from the repository, so it does not need to be copied into
Asterisk's AGI directory.

The call handler reads this file on each turn. If the SSH tunnel or either
model service is stopped, remote model requests fail. To return to the local
models, remove `/etc/asterisk/fyp_remote.conf`; the original local defaults
remain available. The voice and FAQ models do not need to be copied to the
laptop again.

## Start the shared GPU call system

The model installation, `scp`, PyAV pin, and each laptop's Asterisk setup above
are one-time steps. One VM operator starts `ollama serve` and
`vm_whisper_service.py` in separate VM terminals using the commands above and
leaves them open. Do not start duplicate model services for each collaborator.
Each laptop starts its own `ssh -N` tunnel using that collaborator's authorized
SSH account and leaves it open. The same local tunnel ports can be used on
different laptops. Whisper requests on the VM are processed one at a time, so
parallel calls may wait longer.

Check the two tunnel endpoints from another laptop WSL terminal:

```bash
curl -fsS http://127.0.0.1:11435/api/version
curl -fsS http://127.0.0.1:8766/health
```

For a fast first call, load both Ollama models before dialing. The call code
keeps each model loaded for one hour after its latest request:

```bash
curl -fsS -o /dev/null http://127.0.0.1:11435/api/embed \
  -d '{"model":"all-minilm:latest","input":"startup","keep_alive":"1h"}'
curl -fsS -o /dev/null http://127.0.0.1:11435/api/generate \
  -d '{"model":"qwen3:4b-instruct","prompt":"","stream":false,"keep_alive":"1h","options":{"num_ctx":2048}}'
```

On each laptop, open the dashboard using the PowerShell command in **Live
dashboard** above. It can start that laptop's Asterisk if needed. Register
Linphone using that laptop's current
Wi-Fi IP, then dial `103` and speak after the beep. The phone's current IP
must be allowed through the Windows Hyper-V SIP and RTP firewall rules.
The first call after a model restart can take longer if the warm-up commands
were skipped.
