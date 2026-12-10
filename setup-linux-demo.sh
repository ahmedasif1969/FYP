#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
project_dir=$PWD
export PGPORT=${PGPORT:-5434}
remote_models=${FYP_REMOTE_MODELS:-0}
if [[ "$remote_models" == 1 ]]; then
    export FYP_OLLAMA_URL=${FYP_OLLAMA_URL:-http://127.0.0.1:11435}
fi
target=/opt/kaavish-demo
sip_config=asterisk/pjsip_fyp.conf
venv_dir=.venv
model_cache=tmp/whisper-models/models--Systran--faster-whisper-medium
whisper_cache_dir="$target/models"
voice_dir=tmp/piper
fasih_model="$voice_dir/ur_PK-fasih-medium.onnx"
fasih_config="$fasih_model.json"

if [[ ! -d "$model_cache/snapshots" && -d /var/cache/asterisk/fyp-whisper/models--Systran--faster-whisper-medium/snapshots ]]; then
    model_cache=/var/cache/asterisk/fyp-whisper/models--Systran--faster-whisper-medium
    whisper_cache_dir=/var/cache/asterisk/fyp-whisper
fi
if [[ "$remote_models" != 1 && -x /opt/fyp-stt-venv/bin/python3 ]] && ! "$venv_dir/bin/python" -c 'import faster_whisper' 2>/dev/null; then
    venv_dir=/opt/fyp-stt-venv
fi
if [[ ! -x "$venv_dir/bin/python" && ! -x "$venv_dir/bin/python3" ]]; then
    python3 -m venv "$venv_dir"
fi
if [[ "$remote_models" == 1 ]]; then
    dependencies=('piper-tts>=1.4,<2')
else
    dependencies=(-r requirements.txt)
fi
if [[ "$venv_dir" == /opt/fyp-stt-venv ]]; then
    sudo -v
    sudo "$venv_dir/bin/pip" install "${dependencies[@]}"
else
    "$venv_dir/bin/pip" install "${dependencies[@]}"
fi
if [[ "$remote_models" != 1 && ! -d "$model_cache/snapshots" ]]; then
    mkdir -p tmp/whisper-models
    "$venv_dir/bin/python" -c 'from faster_whisper import WhisperModel; WhisperModel("medium", device="cpu", compute_type="int8", download_root="tmp/whisper-models")'
fi
mkdir -p "$voice_dir"
if [[ ! -s "$fasih_model" ]]; then
    curl --fail --location --retry 3 \
        https://huggingface.co/rhasspy/piper-voices/resolve/main/ur/ur_PK/fasih/medium/ur_PK-fasih-medium.onnx \
        --output "$fasih_model"
fi
if [[ ! -s "$fasih_config" ]]; then
    curl --fail --location --retry 3 \
        https://huggingface.co/rhasspy/piper-voices/resolve/main/ur/ur_PK/fasih/medium/ur_PK-fasih-medium.onnx.json \
        --output "$fasih_config"
fi

if [[ ! -f "$sip_config" ]]; then (
    umask 077
    sip_password=$(openssl rand -hex 16)
    sed "s/CHANGE_THIS_PASSWORD/$sip_password/" asterisk/pjsip_fyp.conf.example > "$sip_config"
); fi
if grep -q CHANGE_THIS_PASSWORD "$sip_config"; then
    echo "Set a private SIP password in $sip_config before continuing." >&2
    exit 1
fi

if [[ "$remote_models" != 1 ]]; then
    test -d "$model_cache/snapshots"
fi
test -s "$fasih_model"
test -s "$fasih_config"
sudo -v
sudo install -d -m 755 "$target" "$target/venv" "$target/models" "$target/voices"
sudo cp -a --no-preserve=ownership "$venv_dir"/. "$target/venv/"
if [[ "$remote_models" != 1 && "$whisper_cache_dir" == "$target/models" ]]; then
    sudo cp -a --no-preserve=ownership "$model_cache" "$target/models/"
fi
sudo install -m 644 "$fasih_model" "$fasih_config" "$target/voices/"
sudo install -m 644 intent_classifier.py intent_examples.json faq_vectors.py test_pipeline.py \
    /usr/share/asterisk/agi-bin/
sudo install -m 755 asterisk/fyp_live.py /usr/share/asterisk/agi-bin/fyp_live.py
sudo sed -i 's/\r$//' /usr/share/asterisk/agi-bin/fyp_live.py
sudo touch /var/log/asterisk/fyp_events.jsonl /var/log/asterisk/fyp_transcripts.jsonl
sudo chown asterisk:asterisk /var/log/asterisk/fyp_events.jsonl /var/log/asterisk/fyp_transcripts.jsonl
sudo chmod 640 /var/log/asterisk/fyp_events.jsonl /var/log/asterisk/fyp_transcripts.jsonl
sudo install -d -m 755 /usr/share/asterisk/agi-bin/faq_sources
sudo install -m 644 faq_sources/*.jsonl /usr/share/asterisk/agi-bin/faq_sources/
sudo install -d -m 700 -o asterisk -g asterisk /var/spool/asterisk/kaavish

psql -X -w -v ON_ERROR_STOP=1 -d kaavish_demo -f "$project_dir/test_calls.sql"
sudo -u postgres psql -X -w -v ON_ERROR_STOP=1 -d kaavish_demo <<'SQL'
SELECT 'CREATE ROLE asterisk LOGIN'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'asterisk')
\gexec
GRANT CONNECT ON DATABASE kaavish_demo TO asterisk;
GRANT USAGE ON SCHEMA public TO asterisk;
GRANT INSERT ON TABLE test_calls TO asterisk;
GRANT USAGE ON SEQUENCE test_calls_id_seq TO asterisk;
SQL

sudo -u postgres psql -X -w -v ON_ERROR_STOP=1 -d kaavish_demo \
    -c 'CREATE EXTENSION IF NOT EXISTS vector;'
psql -X -w -v ON_ERROR_STOP=1 -d kaavish_demo -f "$project_dir/faq_vectors.sql"
PGDATABASE=kaavish_demo "$venv_dir/bin/python" faq_vectors.py

sudo install -m 640 -o root -g asterisk "$sip_config" /etc/asterisk/pjsip_fyp.conf
sudo install -m 644 asterisk/extensions_live.conf /etc/asterisk/extensions_fyp.conf
if [[ "$remote_models" == 1 ]]; then
    printf 'FYP_WHISPER_MODEL=large-v3\nFYP_WHISPER_URL=http://127.0.0.1:8766\nFYP_OLLAMA_URL=%s\n' "$FYP_OLLAMA_URL" |
        sudo tee /etc/asterisk/fyp_remote.conf >/dev/null
fi
for config in pjsip extensions; do
    include="#include ${config}_fyp.conf"
    if ! sudo grep -Fxq "$include" "/etc/asterisk/$config.conf"; then
        printf '\n%s\n' "$include" | sudo tee -a "/etc/asterisk/$config.conf" >/dev/null
    fi
done
sudo systemctl restart asterisk
sudo asterisk -rx 'pjsip show endpoint 1001'
sudo asterisk -rx 'dialplan show 100@fyp-internal'
