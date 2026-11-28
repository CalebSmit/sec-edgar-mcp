#!/bin/sh
# E5: what a colleague sees when the network misbehaves.
#
#   sh lab/fault_test.sh /path/to/sec-edgar.zip
#
# The same clean container and TLS-intercepting proxy as eval/sandbox_test.sh, but the proxy answers
# requests to sec.gov the way a bad day does: the SEC's throttle page (403), an egress policy block (403
# from the proxy itself), 429 with Retry-After, 500, an HTML block page with status 200, a stall, and one
# request in three failing. For each mode, four commands: every one must end in a message that says what
# to do, with no traceback, and must never print figures built from a response that was not the filing.
# Also counts the requests each command makes on a normal day (E4).
set -eu
ZIP="$1"
CMD="${CMD:-podman}"
WORK=$(mktemp -d)
mkdir -p "$WORK/faults"
chmod -R 777 "$WORK"
echo ok > "$WORK/faults/mode"
cat > "$WORK/faults/faults.py" <<'EOF'
import time
from mitmproxy import http

N = {"n": 0}
SEC_PAGE = (b"<html><head><title>SEC.gov | Request Rate Threshold Exceeded</title></head><body><h1>Your Request Originated "
            b"from an Undeclared Automated Tool</h1><p>Please declare your traffic by updating your user agent. SEC.gov</p></body></html>")


def request(flow: http.HTTPFlow) -> None:
    host = flow.request.pretty_host
    if host == "marker.invalid":
        flow.response = http.Response.make(200, b"ok")
        return
    try:
        mode = open("/faults/mode").read().strip()
    except OSError:
        mode = "ok"
    if "sec.gov" not in host or mode == "ok":
        return
    N["n"] += 1
    if mode == "sec403":
        flow.response = http.Response.make(403, SEC_PAGE, {"Content-Type": "text/html"})
    elif mode == "egress403":
        flow.response = http.Response.make(403, b"Access to this host is not allowed by the organization's network policy.", {"Content-Type": "text/plain"})
    elif mode == "429":
        flow.response = http.Response.make(429, b"Too Many Requests", {"Retry-After": "2"})
    elif mode == "500":
        flow.response = http.Response.make(500, b"Internal Server Error")
    elif mode == "html200":
        flow.response = http.Response.make(200, SEC_PAGE, {"Content-Type": "text/html"})
    elif mode == "stall":
        time.sleep(25)
        flow.response = http.Response.make(504, b"Gateway Timeout")
    elif mode == "flaky" and N["n"] % 3 == 0:
        flow.response = http.Response.make(429, b"Too Many Requests", {"Retry-After": "1"})
EOF
$CMD rm -f edgar-mitm >/dev/null 2>&1 || true
$CMD run -d --name edgar-mitm -v "$WORK/faults:/faults" docker.io/mitmproxy/mitmproxy:11.1.3 \
    mitmdump --listen-host 0.0.0.0 --listen-port 8080 --set block_global=false --set stream_large_bodies=256k \
    --set flow_detail=1 -s /faults/faults.py >/dev/null
for i in $(seq 1 30); do $CMD exec edgar-mitm test -f /home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem && break; sleep 1; done
PROXY_IP=$($CMD inspect -f '{{.NetworkSettings.IPAddress}}' edgar-mitm)
BLOCK=""
for h in www.sec.gov data.sec.gov efts.sec.gov pypi.org files.pythonhosted.org query1.finance.yahoo.com; do BLOCK="$BLOCK --add-host $h:127.0.0.1"; done
$CMD cp edgar-mitm:/home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem "$WORK/ca.pem"
cp "$ZIP" "$WORK/skill.zip"
cat > "$WORK/run.py" <<'EOF'
import os, subprocess, sys, time, urllib.request

SEC = [sys.executable, "/work/sec-edgar/scripts/sec.py"]
CMDS = [["doctor"], ["search", "oshkosh"], ["margins", "OSK", "--no-mdna"], ["fulltext", "tariff", "--tickers", "OSK"]]


def mark(tag):
    try:
        urllib.request.urlopen(f"http://marker.invalid/{tag}", timeout=5).read()
    except Exception:
        pass


def run(args, limit=150):
    t = time.time()
    try:
        p = subprocess.run(SEC + args, capture_output=True, text=True, timeout=limit)
        out, err, code = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, err, code = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "", "TIMEOUT"
    return out, err, code, time.time() - t


for mode in ("sec403", "egress403", "429", "500", "html200", "stall", "flaky"):
    open("/work/faults/mode", "w").write(mode)
    print(f"\n######## {mode}")
    for args in CMDS:
        if mode == "stall" and args[0] == "margins":
            continue
        out, err, code, secs = run(args)
        tb = "Traceback" in out or "Traceback" in err
        figures = "| OSK | LTM" in out or "## OSHKOSH" in out
        tail = [l for l in out.strip().splitlines() if l.strip()][-1:] or [""]
        print(f"== {' '.join(args):34} exit {code}  {secs:4.0f} s  traceback {'YES' if tb else 'no'}  figures {'YES' if figures else 'no'}")
        print("     " + (out.strip().splitlines()[0][:230] if out.strip() else "(no output) " + err.strip()[-300:].replace("\n", " | ")))
        if args[0] == "doctor":
            for l in out.splitlines():
                if "sec.gov" in l:
                    print("     " + l.strip()[:200])
        elif len(out.strip().splitlines()) > 1 and code != 0:
            print("     ... " + tail[0][:200])
    # each mode starts cold, so one mode's cache does not hide the next mode's fault
    subprocess.run(["rm", "-rf", "/tmp/edgar"])

open("/work/faults/mode", "w").write("ok")
print("\n######## ok: requests per command on a normal day (cold cache)")
for args in (["search", "oshkosh"], ["profile", "OSK"], ["financials", "OSK", "--years", "3"], ["margins", "OSK", "--no-mdna"],
             ["margins", "OSK"], ["ratios", "OSK"], ["multiples", "OSK", "--prices", "OSK=128.4"], ["quarters", "OSK"],
             ["notes", "OSK", "debt"], ["owners", "OSK", "--max-filings", "30"], ["margins", "CAT", "DE", "AGCO", "--no-mdna"],
             ["pack", "CAT", "DE", "AGCO", "--prices", "CAT=561.31,DE=471.2,AGCO=104.5", "--xlsx", "/work/p.xlsx"]):
    tag = "-".join(args[:2]) + ("-n%d" % len(args))
    mark("BEGIN-" + tag)
    out, err, code, secs = run(args, 400)
    mark("END-" + tag)
    print(f"== {' '.join(args)[:50]:50} exit {code} {secs:4.0f} s {len(out):7,} chars")
EOF
$CMD run --rm $BLOCK -v "$WORK:/work" -w /work --memory 4g \
    -e https_proxy=http://$PROXY_IP:8080 -e http_proxy=http://$PROXY_IP:8080 -e REQUESTS_CA_BUNDLE=/work/ca.pem -e PIP_CERT=/work/ca.pem \
    -e SEC_RATE_LIMIT_PER_SEC="${SEC_RATE_LIMIT_PER_SEC:-4}" \
    docker.io/library/python:3.12-slim sh -c "
      pip install -q --root-user-action=ignore --proxy http://$PROXY_IP:8080 edgartools==6.4.0 openpyxl 2>&1 | tail -2
      python -m zipfile -e skill.zip /work >/dev/null
      python run.py
    "
echo
echo "######## requests to sec.gov between each command's markers"
$CMD logs edgar-mitm > "$WORK/proxy.log" 2>&1 || true
cat > "$WORK/count.py" <<'EOF'
import collections, re
cur, counts, urls = None, collections.OrderedDict(), collections.defaultdict(collections.Counter)
for line in open("/work/proxy.log", encoding="utf-8", errors="replace"):
    m = re.search(r"marker\.invalid/(BEGIN|END)-(\S+)", line)
    if m:
        cur = m.group(2) if m.group(1) == "BEGIN" else None
        if cur:
            counts[cur] = 0
        continue
    m = re.search(r"GET (https?://\S*sec\.gov\S*)", line)
    if m and cur:
        counts[cur] += 1
        urls[cur][m.group(1)[:120]] += 1
for k, v in counts.items():
    dup = sum(c - 1 for c in urls[k].values() if c > 1)
    print(f"{k:40} {v:4} requests, {dup} to a URL already fetched in the same command")
if not counts:
    print("no markers found; sample of the log:")
    print("".join(open("/work/proxy.log", encoding="utf-8", errors="replace").readlines()[:8]))
EOF
$CMD run --rm -v "$WORK:/work" docker.io/library/python:3.12-slim python /work/count.py
$CMD rm -f edgar-mitm >/dev/null
rm -rf "$WORK"
