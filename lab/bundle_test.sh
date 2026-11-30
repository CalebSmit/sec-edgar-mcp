#!/bin/sh
# Does setup install from the zip's own wheels, and how long does it take?   sh lab/bundle_test.sh /path/to/sec-edgar.zip
# Four stand-ins for a sandbox. In A and B PyPI is unreachable during setup, so anything installed came from the zip.
#   A  Python 3.12 with current pandas, numpy, pyarrow, lxml      -> everything from the zip
#   B  Python 3.11 with versions older than edgartools asks for   -> the same, and the commands must still be right
#   C  Python 3.13 with nothing                                   -> the zip, plus the large four from PyPI
#   D  as A, but the old way (pip from PyPI), for the comparison
set -eu
ZIP="$1"
CMD="${CMD:-podman}"
WORK=$(mktemp -d)
cp "$ZIP" "$WORK/skill.zip"
chmod -R 777 "$WORK"
run() {   # name, python, packages there already, block PyPI (1/0), old way (1/0)
  echo "######## $1: python $2; there already: ${3:-nothing}; PyPI $( [ "$4" = 1 ] && echo blocked || echo open )"
  $CMD run --rm -v "$WORK:/work" -e SEC_RATE_LIMIT_PER_SEC=3 -e PRE="$3" -e BLOCK="$4" -e OLD="$5" docker.io/library/python:$2-slim sh -c '
    [ -z "$PRE" ] || pip install -q --root-user-action=ignore $PRE 2>&1 | grep -v notice | tail -2
    mkdir -p /mnt/skills && python -m zipfile -e /work/skill.zip /mnt/skills && chmod -R a+rX,a-w /mnt/skills
    [ "$BLOCK" = 0 ] || echo "127.0.0.1 pypi.org files.pythonhosted.org" >> /etc/hosts
    cd /mnt/skills/sec-edgar
    t0=$(date +%s)
    if [ "$OLD" = 1 ]; then pip install -q --root-user-action=ignore edgartools==6.4.0 openpyxl 2>&1 | grep -v notice | tail -2; echo "old way: $(( $(date +%s) - t0 )) s"
    else python scripts/sec.py setup; echo "setup wall time: $(( $(date +%s) - t0 )) s"; fi
    python scripts/sec.py doctor | sed -n 1,9p
    python scripts/sec.py margins OSK --no-mdna | sed -n 5,5p | cut -c1-120
    python scripts/sec.py multiples OSK CAT --prices OSK=128.4,CAT=561.31 --xlsx /tmp/m.xlsx | sed -n 5,6p | cut -c1-120
    python scripts/sec.py ask "backlog" OSK --limit 1 | sed -n 3,3p | cut -c1-80
  ' 2>&1 | tail -22
}
NEW="pandas numpy pyarrow lxml"
OLDV="pandas==2.2.3 numpy==1.26.4 pyarrow==17.0.0 lxml==5.3.0"
for s in ${ONLY:-A B C D}; do
  case $s in
    A) run A 3.12 "$NEW" 1 0 ;;
    B) run B 3.11 "$OLDV" 1 0 ;;
    C) run C 3.13 "" 0 0 ;;
    D) run D 3.12 "$NEW" 0 1 ;;
  esac
done
rm -rf "$WORK"
