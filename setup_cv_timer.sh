#!/usr/bin/env bash
#
# One-time setup, run as root ON THE SERVER: a weekly timer that puts the CV PDF from
# GitHub on the live site, so the figures that .github/workflows/update-cv.yml
# commits every Saturday go live without a deploy.
#
# From the project root on the PC (Git Bash), after setup_deploy_account.sh:
#   ssh root@SERVER 'bash -s' < setup_cv_timer.sh
#
# It only ever replaces two files, /srv/oganbayril/Ogan_Bayril_CV_EN.pdf and its copy
# cv.pdf, and runs as the ordinary account oganbayril, never as root. Everything else
# still waits for deploy.sh. A CV edit pushed to main but not deployed goes live as a
# PDF on the next Saturday.
#
# Installs:
#   /usr/local/bin/oganbayril-cv-update
#   /etc/systemd/system/oganbayril-cv.service and .timer
#
# Run it now:   systemctl start oganbayril-cv.service
# See the log:  journalctl -u oganbayril-cv.service
# Undo:         systemctl disable --now oganbayril-cv.timer
#               rm /usr/local/bin/oganbayril-cv-update /etc/systemd/system/oganbayril-cv.*
#               systemctl daemon-reload
#
# Safe to run again.

set -euo pipefail

ACCOUNT=oganbayril
SITE=/srv/oganbayril

[ "$(id -u)" = 0 ] || { echo "run this as root, stopping (nothing changed)" >&2; exit 1; }
id "$ACCOUNT" > /dev/null 2>&1 || {
  echo "no account $ACCOUNT: run setup_deploy_account.sh first (nothing changed)" >&2; exit 1; }
[ -s "$SITE/index.html" ] || { echo "$SITE has no site in it, stopping (nothing changed)" >&2; exit 1; }
command -v curl > /dev/null || { echo "curl is not installed, stopping (nothing changed)" >&2; exit 1; }

cat > /usr/local/bin/oganbayril-cv-update <<'SCRIPT'
#!/usr/bin/env bash
# Installed by personal-website/setup_cv_timer.sh: edit it there.
set -euo pipefail

URL="${CV_URL:-https://raw.githubusercontent.com/oganbayril/personal-website/main/public/Ogan_Bayril_CV_EN.pdf}"
SITE="${CV_SITE:-/srv/oganbayril}"
NAMES="Ogan_Bayril_CV_EN.pdf cv.pdf"

die() { echo "cv-update: $* (the live CV is unchanged)" >&2; exit 1; }

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"; rm -f "$SITE/.cv-update.tmp"' EXIT
new="$tmp/cv.pdf"

curl -fsSL --retry 3 --max-time 60 --max-filesize 2000000 -o "$new" "$URL" || die "download failed"

# a complete PDF of a believable size, not an error page or half a file
size="$(wc -c < "$new")"
[ "$size" -ge 10000 ] && [ "$size" -le 2000000 ] || die "unexpected size: $size bytes"
[ "$(head -c 5 "$new")" = "%PDF-" ] || die "not a PDF"
tail -c 32 "$new" | grep -aq '%%EOF' || die "the PDF is cut off"

changed=0
for name in $NAMES; do
  [ -f "$SITE/$name" ] || die "$SITE/$name does not exist"
  cmp -s "$new" "$SITE/$name" && continue
  # written next to the old file, then renamed: visitors never get half a file
  install -m 644 "$new" "$SITE/.cv-update.tmp"
  mv -f "$SITE/.cv-update.tmp" "$SITE/$name"
  changed=1
done
if [ "$changed" = 1 ]; then echo "cv-update: new CV is live"; else echo "cv-update: already up to date"; fi
SCRIPT
chown root:root /usr/local/bin/oganbayril-cv-update
chmod 755 /usr/local/bin/oganbayril-cv-update

cat > /etc/systemd/system/oganbayril-cv.service <<UNIT
[Unit]
Description=Put the latest CV PDF on oganbayril.com
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$ACCOUNT
Group=$ACCOUNT
ExecStart=/usr/local/bin/oganbayril-cv-update
TimeoutStartSec=10min

NoNewPrivileges=true
PrivateTmp=true
PrivateDevices=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$SITE
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
LockPersonality=true
UNIT

cat > /etc/systemd/system/oganbayril-cv.timer <<'UNIT'
[Unit]
Description=Weekly CV update for oganbayril.com

[Timer]
# The CV is rebuilt on GitHub at 08:37 UTC, but GitHub can start hours late.
OnCalendar=Sat 14:00 UTC
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
UNIT
chmod 644 /etc/systemd/system/oganbayril-cv.service /etc/systemd/system/oganbayril-cv.timer

systemctl daemon-reload
systemctl enable --now oganbayril-cv.timer
systemctl list-timers oganbayril-cv.timer --no-pager
echo "ready: the CV updates itself on Saturdays"
