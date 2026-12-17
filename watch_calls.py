#!/usr/bin/env python3
"""Show saved call transcripts, intents, and replies, then follow new ones."""

import argparse
import json
import os
import subprocess
import time


def fetch_after(last_id):
    query = (
        "SELECT row_to_json(t) FROM ("
        "SELECT id, logged_at, call_id, transcript, intent, reply, reply_source "
        f"FROM test_calls WHERE id > {last_id} ORDER BY id"
        ") t"
    )
    result = subprocess.run(
        ["psql", "-X", "-q", "-A", "-t",
         "-p", os.environ.get("PGPORT", "5432"), "-d", "kaavish_demo", "-c", query],
        capture_output=True, text=True, check=True,
    )
    return [json.loads(line) for line in result.stdout.splitlines() if line]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Show saved calls and exit")
    parser.add_argument("--live", action="store_true", help="Show only new turns")
    args = parser.parse_args()
    last_id = 0
    try:
        if args.live:
            existing = fetch_after(0)
            last_id = existing[-1]["id"] if existing else 0
        while True:
            for row in fetch_after(last_id):
                last_id = row["id"]
                print(f"\n[{row['logged_at']}] Call {row['call_id']}")
                print(f"You: {row['transcript'] or '(no speech detected)'}")
                print(f"Intent: {row['intent']}")
                print(f"Reply: {row['reply']}")
                print(f"Source: {row['reply_source'] or 'unknown'}", flush=True)
            if args.once:
                return
            time.sleep(2)
    except KeyboardInterrupt:
        pass
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr.strip() or str(error)) from error


if __name__ == "__main__":
    main()
