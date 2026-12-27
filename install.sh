#!/bin/bash
# Install isolated shadow monitor. Does not touch varollab-trading, nginx, env, or panel.
set -euo pipefail
if [[ $(id -u) -ne 0 ]]; then
  echo "run as root" >&2
  exit 1
fi
SRC=${1:-/tmp/varollab-shadow}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BAK=/root/backups/varollab-shadow-preinstall-$STAMP
mkdir -p "$BAK"
# backup things that exist around our install (we do not write these except new unit files)
cp -a /etc/systemd/system/varollab-trading.service "$BAK/" 2>/dev/null || true
cp -a /etc/nginx/sites-enabled/varollab.online "$BAK/" 2>/dev/null || true
systemctl is-active varollab-trading nginx varollab-auth > "$BAK/services-before.txt" || true
stat -c '%y %n' /etc/systemd/system/varollab-trading.service /etc/varollab-trading/env /opt/varollab-trading/.env \
  /etc/nginx/sites-enabled/varollab.online > "$BAK/mtimes-before.txt" 2>/dev/null || true
sha256sum /etc/systemd/system/varollab-trading.service > "$BAK/trading-unit.sha256" 2>/dev/null || true
# do not copy env (secrets)

id vshadow >/dev/null 2>&1 || useradd --system --home /var/lib/varollab-shadow --shell /usr/sbin/nologin --user-group vshadow
mkdir -p /opt/varollab-shadow /var/lib/varollab-shadow /var/log/varollab-shadow /var/lib/varollab-shadow/reports
# copy tree except caches
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' --exclude '.git' "$SRC/" /opt/varollab-shadow/
# permissions: no access to trading env
chown -R vshadow:vshadow /opt/varollab-shadow /var/lib/varollab-shadow /var/log/varollab-shadow
chmod 0755 /opt/varollab-shadow /opt/varollab-shadow/bin
chmod 0750 /var/lib/varollab-shadow /var/log/varollab-shadow
chmod 0755 /opt/varollab-shadow/bin/shadow-run /opt/varollab-shadow/bin/shadow-report
ln -sfn /opt/varollab-shadow/bin/shadow-report /usr/local/bin/shadow-report
ln -sfn /opt/varollab-shadow/bin/shadow-run /usr/local/bin/shadow-run
# systemd units — new files only
cp /opt/varollab-shadow/systemd/varollab-shadow.service /etc/systemd/system/varollab-shadow.service
cp /opt/varollab-shadow/systemd/varollab-shadow.timer /etc/systemd/system/varollab-shadow.timer
# ensure no EnvironmentFile pointing at trading env
grep -q varollab-trading /etc/systemd/system/varollab-shadow.service && { echo "refusing: unit mentions trading"; exit 1; }
systemctl daemon-reload
systemctl enable varollab-shadow.timer
# do not restart or reload varollab-trading / nginx
echo "installed shadow to /opt/varollab-shadow backup=$BAK"
