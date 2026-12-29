"""Local Codex metrics. Never persist prompts, commands, arguments or outputs."""
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOMSK = timezone(timedelta(hours=7))
LOG = Path.home() / ".local/state/muzalin-auto/tools.jsonl"


def tag(value):
    return hashlib.sha256(value.encode()).hexdigest()[:16] if isinstance(value, str) and value else None


def record(data):
    event = data.get("hook_event_name")
    row = dict(ms=time.time_ns() // 1_000_000, turn=tag(data.get("turn_id")), event=event)
    if event == "PostModelRequest":
        status = data.get("status")
        row["status"] = status if status in ("completed", "failed", "cancelled") else "unknown"
        usage = data.get("token_usage") or {}
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            n = usage.get(key)
            if type(n) is int and n >= 0:
                row[key] = n
    elif event in ("PreToolUse", "PostToolUse"):
        name = data.get("tool_name") or ""
        row["tool"] = name if re.fullmatch(r"[a-zA-Z0-9_.-]{1,180}", name) else "other"
        row["call"] = tag(data.get("tool_use_id"))
        if event == "PostToolUse":
            result = data.get("tool_response")
            row["status"] = "returned"
            if isinstance(result, dict):
                if result.get("isError") is True or result.get("is_error") is True:
                    row["status"] = "error"
                elif name == "Bash" and type(result.get("exit_code")) is int:
                    row["status"] = "error" if result["exit_code"] else "ok"
    else:
        return
    LOG.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as stream:
        stream.write(json.dumps(row) + "\n")


def report(day):
    counts, models, starts = Counter(), Counter(), {}
    total = measured = 0
    with LOG.open() as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            when = datetime.fromtimestamp(row["ms"] / 1000, TOMSK)
            key = (row["turn"], row.get("call"))
            if row["event"] == "PreToolUse":
                if key[1]:
                    starts[key] = row["ms"]
                continue
            start = starts.pop(key, None)
            if when.date().isoformat() != day:
                continue
            if row["event"] == "PostModelRequest":
                models[row["status"]] += 1
                if "total_tokens" in row:
                    measured += 1
                    total += row["total_tokens"]
            else:
                counts[row["tool"]] += 1
                elapsed = row["ms"] - start if start is not None else None
                print(when.strftime("%H:%M:%S"), row["turn"], row["tool"], row["status"],
                      f"{elapsed}ms" if elapsed is not None and elapsed >= 0 else "?")
    print(day, "tools", dict(counts), "requests", dict(models),
          "total_tokens", total if measured else "?", "coverage", f"{measured}/{sum(models.values())}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["report"]:
        if not LOG.exists():
            sys.exit("Нет записей. Проверьте /hooks в Codex.")
        report(sys.argv[2] if len(sys.argv) > 2 else datetime.now(TOMSK).date().isoformat())
    else:
        try:
            record(json.load(sys.stdin))
        except (OSError, ValueError, TypeError, AttributeError):
            print("Tool journal unavailable", file=sys.stderr)
