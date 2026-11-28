#!/bin/sh
# Run the built Skill the way Claude.ai's sandbox will: a clean python:3.12-slim container with no direct
# internet, only a TLS-intercepting proxy (mitmproxy, with its own CA), the proxy in lower-case
# https_proxy and the CA in REQUESTS_CA_BUNDLE. If the Skill works here, an egress proxy is no surprise.
#
#   sh eval/sandbox_test.sh /path/to/sec-edgar.zip
#
# Needs podman (CMD=docker for docker). Prints each command's seconds, peak memory and output size.
set -eu
ZIP="$1"
CMD="${CMD:-podman}"
$CMD rm -f edgar-mitm >/dev/null 2>&1 || true
$CMD run -d --name edgar-mitm docker.io/mitmproxy/mitmproxy:11.1.3 \
    mitmdump --listen-host 0.0.0.0 --listen-port 8080 --set block_global=false --set stream_large_bodies=256k >/dev/null
for i in $(seq 1 30); do $CMD exec edgar-mitm test -f /home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem && break; sleep 1; done
PROXY_IP=$($CMD inspect -f '{{.NetworkSettings.IPAddress}}' edgar-mitm)
# The client sees the SEC, PyPI and Yahoo at 127.0.0.1, so a direct connection fails and only the proxy works:
# through a proxy the client never resolves the target itself. (An --internal network would be closer, but
# the proxy then loses DNS.)
BLOCK=""
for h in www.sec.gov data.sec.gov efts.sec.gov pypi.org files.pythonhosted.org query1.finance.yahoo.com; do BLOCK="$BLOCK --add-host $h:127.0.0.1"; done
WORK=$(mktemp -d)
$CMD cp edgar-mitm:/home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem "$WORK/ca.pem"
cp "$ZIP" "$WORK/skill.zip"
cat > "$WORK/run.py" <<'EOF'
import resource, subprocess, sys, time
CMDS = [
    ["search", "alamo group"],
    ["financials", "SAP", "--years", "2"],
    ["margins", "CAT", "DE", "AGCO", "OSK"],
    ["ev", "CAT", "DE", "--prices", "CAT=561.31:373.73,DE=471.20:410.15"],
    ["ratios", "CAT", "OSK"],
    ["owners", "OSK", "--max-filings", "30"],
    ["changes", "OSK", "1A", "--max", "3"],
    ["screen", "--like", "CAT"],
    ["fulltext", "tariff", "--tickers", "CAT,DE", "--forms", "10-Q", "--start", "2026-01-01"],
    ["quarters", "OSK", "DE"],
    ["multiples", "CAT", "DE", "AGCO", "OSK", "--prices", "CAT=561.31,DE=471.20,AGCO=104.50,OSK=128.40", "--xlsx", "/work/m.xlsx"],
    ["pack", "CAT", "DE", "AGCO", "OSK", "--prices", "CAT=561.31:373.73,DE=471.20:410.15,AGCO=104.5,OSK=128.4", "--xlsx", "/work/p.xlsx"],
    ["footnotes", "OSK", "total compensation", "--form", "DEF 14A", "--max", "2"],
    ["margins", "SAP", "FDX", "UNH", "--no-mdna"],
    ["doctor"],
    ["multiples", "activision blizzard", "TTWO", "--as-of", "2021-12-31", "--prices", "activision blizzard=66.53,TTWO=177.7"],
    ["screen", "--sic", "6022", "--state", "IA,MN,WI,IL", "--min-assets", "500", "--max-assets", "5000"],
    ["financials", "TAP", "--years", "2", "--as-of", "2019-06-30"],
    ["margins", "caterpiller", "GSK", "THO", "--no-mdna"],
]
import os


def as_nobody():
    os.setgid(65534)
    os.setuid(65534)


# Claude.ai mounts a skill's folder read-only and runs as an ordinary user: the last command runs that way, from
# the skill folder, with a relative --xlsx. It must write the workbook somewhere writable and say where.
RO = ["pack", "CAT", "OSK", "--prices", "CAT=561.31,OSK=128.4", "--xlsx", "ro_test.xlsx"]
for args in CMDS + [RO]:
    t = time.time()
    extra = dict(cwd="/work/sec-edgar", preexec_fn=as_nobody,
                 env=dict(os.environ, HOME="/tmp/nobody", EDGAR_LOCAL_DATA_DIR="/tmp/nobody/edgar", SEC_EDGAR_OUTPUT_DIR="/tmp/nobody")) if args is RO else {}
    if args is RO:
        os.makedirs("/tmp/nobody", exist_ok=True)
        os.chmod("/tmp/nobody", 0o777)
        subprocess.run(["chmod", "a+rx", "/work"])
        subprocess.run(["chmod", "-R", "a+rX,a-w", "/work/sec-edgar"])
    p = subprocess.Popen([sys.executable, "/work/sec-edgar/scripts/sec.py"] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **extra)
    out, err = p.communicate()
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024
    first = next((l for l in out.splitlines() if l.strip()), "")
    bad = [l for l in out.splitlines() if l.startswith(("Error", "Not found", "Could not reach"))]
    print(f"== {' '.join(args)[:60]:60} exit {p.returncode}  {time.time() - t:5.0f} s  peak so far {peak:5.0f} MB  {len(out):7,} chars | {first[:70]}")
    for l in bad + (err.strip().splitlines()[-4:] if p.returncode else []):
        print("     ", l[:300])
    if args is RO:
        print("     ", [l for l in out.splitlines() if "Workbook written" in l][:1])
EOF
$CMD run --rm $BLOCK -v "$WORK:/work" -w /work --memory 4g \
    -e https_proxy=http://$PROXY_IP:8080 -e REQUESTS_CA_BUNDLE=/work/ca.pem -e PIP_CERT=/work/ca.pem \
    -e SEC_RATE_LIMIT_PER_SEC="${SEC_RATE_LIMIT_PER_SEC:-4}" \
    docker.io/library/python:3.12-slim sh -c "
      echo '== direct to sec.gov, no proxy (must fail):'; env -u https_proxy python -c \"import urllib.request as u; u.urlopen('https://www.sec.gov', timeout=5)\" 2>&1 | tail -1
      t0=\$(date +%s); pip install -q --root-user-action=ignore --proxy http://$PROXY_IP:8080 edgartools==6.4.0 openpyxl 2>&1 | tail -2
      echo \"== pip install: \$(( \$(date +%s) - t0 )) s\"
      python -m zipfile -e skill.zip /work >/dev/null
      python run.py
    "
$CMD rm -f edgar-mitm >/dev/null
rm -rf "$WORK"
