"""Drive the Subtitles routes the way the page does: upload a file, poll, save SRT / VTT / TXT as evidence.

    .venv/bin/python .agents/skills/verify-odicto/scripts/subtitles_journey.py --port 18765 \
        --data-root /abs/scratch/odicto-data --file /abs/speech.m4a --out /abs/evidence/subtitles [--engine local] [--model base]

Prints a JSON summary. Exit 0 only when the job finished with at least one cue, the three files were
written, and the upload spool in the data root is empty afterwards.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def post(url, data, headers, timeout=120):
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--engine", default="local", help="an engine id from POST /subtitles/engines")
    parser.add_argument("--model", default="base", help="a local model id from POST /local-models (ignored for cloud engines)")
    parser.add_argument("--language", default="auto")
    parser.add_argument("--timeout", type=float, default=900)
    args = parser.parse_args()
    base = "http://127.0.0.1:%d" % args.port
    page = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    token = re.search(r'<meta name="odicto-token" content="([^"]+)"', page).group(1)
    body = Path(args.file).read_bytes()
    fields = {"engine": args.engine, "model": args.model if args.engine == "local" else "", "language": args.language}
    if args.engine != "local":
        # The page sends the origin it showed the user; the server refuses an upload whose origin moved since.
        _c, engines = post(base + "/subtitles/engines", b"", {"X-Odicto-Token": token,
                                                            "Content-Type": "application/x-www-form-urlencoded"})
        chosen = next((e for e in engines.get("engines", []) if e.get("id") == args.engine), {})
        fields["destination"] = chosen.get("destination", "")
    query = urllib.parse.urlencode(fields)
    started = time.monotonic()
    code, reply = post(base + "/transcribe/upload?" + query, body,
                       {"X-Odicto-Token": token, "Content-Type": "application/octet-stream"})
    summary = {"upload_status": code, "upload_reply": reply, "stages": []}
    status = {}
    if code == 202:
        deadline = started + args.timeout
        while time.monotonic() < deadline:
            _c, status = post(base + "/transcribe/status", urllib.parse.urlencode({"job": reply["job"]}).encode(),
                              {"X-Odicto-Token": token, "Content-Type": "application/x-www-form-urlencoded"})
            if not summary["stages"] or summary["stages"][-1] != status.get("state"):
                summary["stages"].append(status.get("state"))
            if status.get("state") in ("done", "error", "cancelled", "missing"):
                break
            time.sleep(0.7)
    summary.update({"state": status.get("state"), "error": status.get("error"), "language": status.get("language"),
                    "engine": status.get("engine"), "model": status.get("model"), "parts": status.get("parts"),
                    "timing": status.get("timing"), "retry_after": status.get("retry_after"),
                    "cues": len(status.get("cues") or []), "seconds": round(time.monotonic() - started, 1)})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if status.get("state") == "done":
        for fmt, text in status["files"].items():
            (out / ("journey." + fmt)).write_text(text, encoding="utf-8")
        summary["files"] = sorted(str(p) for p in out.glob("journey.*"))
    time.sleep(1.0)
    spool = Path(args.data_root) / "transcribe-spool"
    summary["spool_left"] = sorted(p.name for p in spool.iterdir()) if spool.exists() else []
    (out / "journey-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    text_only = status.get("timing") == "none"  # no timings: only the text file is real
    has_result = bool(status.get("text")) if text_only else summary["cues"] > 0
    ok = status.get("state") == "done" and has_result and len(summary.get("files", [])) == 3 \
        and not summary["spool_left"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
