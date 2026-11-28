#!/bin/sh
# E6b: does the Skill run on every Python a sandbox might have?   sh lab/pyver_test.sh /path/to/sec-edgar.zip
# For each version: the pinned install, then doctor, one margins run, one multiples run with a workbook.
set -eu
ZIP="$1"
CMD="${CMD:-podman}"
WORK=$(mktemp -d)
cp "$ZIP" "$WORK/skill.zip"
chmod -R 777 "$WORK"
for v in ${VERSIONS:-3.10 3.11 3.13}; do
  echo "######## python $v"
  $CMD run --rm -v "$WORK:/work" -w /work -e SEC_RATE_LIMIT_PER_SEC=3 docker.io/library/python:$v-slim sh -c "
    t0=\$(date +%s)
    (pip install -q --root-user-action=ignore edgartools==6.4.0 openpyxl 2>&1 | grep -v notice | tail -3) || true
    echo \"install: \$(( \$(date +%s) - t0 )) s\"
    rm -rf /work/sec-edgar && python -m zipfile -e skill.zip /work >/dev/null
    python sec-edgar/scripts/sec.py doctor | tail -1
    python sec-edgar/scripts/sec.py margins OSK --no-mdna | sed -n 5,5p | cut -c1-110
    python sec-edgar/scripts/sec.py multiples OSK CAT --prices OSK=128.4,CAT=561.31 --xlsx /work/m.xlsx | sed -n 5,6p | cut -c1-110
    python sec-edgar/scripts/sec.py search 'caterpiller' | head -2 | cut -c1-110
  " 2>&1 | tail -12
done
rm -rf "$WORK"
