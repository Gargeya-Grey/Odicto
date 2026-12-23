"""Read-only check that the Setup instance on --port is ours and worth driving. Exit 0 = healthy.

    .venv/bin/python .agents/skills/verify-odicto/scripts/doctor.py --port 18765 --data-root /abs/scratch/odicto-data
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0, help="optional; must match the recorded port")
    parser.add_argument("--data-root", required=True)
    args = parser.parse_args()
    import psutil  # os.kill(pid, 0) would terminate the process on Windows

    problems = []
    root = Path(args.data_root)
    pid_text = (root / "setup_serve.pid").read_text().strip() if (root / "setup_serve.pid").exists() else ""
    port_text = (root / "setup_serve.port").read_text().strip() if (root / "setup_serve.port").exists() else ""
    if not (pid_text.isdigit() and port_text.isdigit()):
        print(json.dumps({"healthy": False, "problems": ["this run did not start a Setup in that data root"]}))
        return 1
    pid, port = int(pid_text), int(port_text)
    if args.port and args.port != port:
        problems.append("Setup bound port %d, not %d (the requested port was taken)" % (port, args.port))
    try:
        process = psutil.Process(pid)
        connections = getattr(process, "net_connections", process.connections)(kind="tcp")
        owns = any(c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port for c in connections)
    except psutil.Error:
        owns = False
    if not owns:
        problems.append("pid %d is not the process listening on port %d" % (pid, port))
    base = "http://127.0.0.1:%d" % port
    try:
        page = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8")
    except OSError as error:
        print(json.dumps({"healthy": False, "problems": ["page unreachable: %s" % error]}))
        return 1
    for marker in ('meta name="odicto-token"', 'id="view-overview"', 'id="view-subtitles"'):
        if marker not in page:
            problems.append("page lacks %s (wrong build or not Odicto Setup)" % marker)
    try:
        status = json.loads(urllib.request.urlopen(base + "/status?c=doctor", timeout=5).read())
    except (OSError, ValueError) as error:
        status = {}
        problems.append("status unreadable: %s" % error)
    print(json.dumps({"healthy": not problems, "url": base, "pid": pid, "version": status.get("version"),
                      "running": status.get("running"), "problems": problems}, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
