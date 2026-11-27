#!/bin/sh
# Run the built Skill the way Claude.ai's sandbox will: a clean python:3.12-slim container with no direct
# internet, only a TLS-intercepting proxy (mitmproxy, its own CA), lower-case https_proxy and the CA in
# REQUESTS_CA_BUNDLE. If the Skill works here, a sandbox behind an egress proxy is not a surprise.
#
#   sh eval/sandbox_test.sh /path/to/dist/sec-edgar.zip [command args...]
#
# Needs podman (or docker as CMD=docker). Prints each command's seconds and peak memory.
set -eu
ZIP="$1"; shift
CMD="${CMD:-podman}"
NET=edgar-int
$CMD network exists $NET 2>/dev/null || $CMD network create --internal $NET >/dev/null
$CMD rm -f edgar-mitm >/dev/null 2>&1 || true
$CMD run -d --name edgar-mitm --network podman docker.io/mitmproxy/mitmproxy:11.1.3 \
    mitmdump --listen-port 8080 --set block_global=false >/dev/null
$CMD network connect $NET edgar-mitm
for i in $(seq 1 30); do $CMD exec edgar-mitm test -f /home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem && break; sleep 1; done
WORK=$(mktemp -d)
$CMD cp edgar-mitm:/home/mitmproxy/.mitmproxy/mitmproxy-ca-cert.pem "$WORK/ca.pem"
cp "$ZIP" "$WORK/skill.zip"
cat > "$WORK/run.py" <<'EOF'
import resource, subprocess, sys, time
t = time.time()
p = subprocess.run([sys.executable, "/work/sec-edgar/scripts/sec.py"] + sys.argv[1:], capture_output=True, text=True)
peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024
print(p.stdout[:1500] + ("\n[...]" if len(p.stdout) > 1500 else ""))
print(p.stderr[-800:])
print(f"== exit {p.returncode}, {time.time() - t:.0f} s, peak {peak:.0f} MB, {len(p.stdout):,} chars")
EOF
$CMD run --rm --network $NET -v "$WORK:/work" -w /work \
    -e https_proxy=http://edgar-mitm:8080 -e REQUESTS_CA_BUNDLE=/work/ca.pem -e PIP_CERT=/work/ca.pem \
    docker.io/library/python:3.12-slim sh -c "
      set -e
      echo '== direct egress must fail:'; python -c \"import urllib.request as u; u.urlopen('https://www.sec.gov', timeout=5)\" 2>&1 | tail -1 || true
      t0=\$(date +%s); pip install -q --root-user-action=ignore edgartools openpyxl 2>&1 | tail -2; echo \"== pip install \$(( \$(date +%s) - t0 )) s\"
      python -m zipfile -e skill.zip /work >/dev/null
      export HTTPS_PROXY= https_proxy=http://edgar-mitm:8080
      unset HTTPS_PROXY
      for q in $*; do :; done
      python run.py ${*:-search caterpillar}
    "
$CMD rm -f edgar-mitm >/dev/null
