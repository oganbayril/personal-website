#!/usr/bin/env bash
#
# One-time setup, run as root ON THE SERVER: a weekly timer that puts the CV PDF and the
# Germany real estate screenshots from GitHub on the live site, so what
# .github/workflows/update-cv.yml commits every Saturday goes live without a deploy.
#
# From the project root on the PC (Git Bash), after setup_deploy_account.sh:
#   ssh root@SERVER 'bash -s' < setup_cv_timer.sh
#
# It only ever replaces five files in /srv/oganbayril: Ogan_Bayril_CV_EN.pdf, its copy
# cv.pdf, and in assets/img/projects/ germany-real-estate-predictor.png, -card.webp and
# -card-400.webp. It runs as the ordinary account oganbayril, never as root. Everything
# else still waits for deploy.sh. A CV edit pushed to main but not deployed goes live as
# a PDF on the next Saturday.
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
# Safe to run again (do so after changing this file).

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

BASE="${CV_BASE:-https://raw.githubusercontent.com/oganbayril/personal-website/main/public}"
SITE="${CV_SITE:-/srv/oganbayril}"

tmp="$(mktemp -d)"
target_tmp=""
trap 'rm -rf "$tmp"; [ -z "$target_tmp" ] || rm -f "$target_tmp"' EXIT

failed=0
problem() { echo "cv-update: $1: $2 (the live file is unchanged)" >&2; failed=1; }

# hex FILE FROM COUNT: those bytes, as one string of hex digits
hex() { od -An -v -tx1 -j "$2" -N "$3" "$1" | tr -d ' \n'; }

# A complete file of the type its name says, not an error page or half a file.
complete() {
  local size
  size="$(wc -c < "$1")"
  [ "$size" -ge 2000 ] && [ "$size" -le 2000000 ] || return 1
  case "$2" in
    *.pdf)  [ "$(hex "$1" 0 5)" = 255044462d ] && tail -c 32 "$1" | grep -aq '%%EOF' ;;
    *.png)  [ "$(hex "$1" 0 8)" = 89504e470d0a1a0a ] &&
            [ "$(hex "$1" $((size - 8)) 8)" = 49454e44ae426082 ] ;;
    *.webp) # RIFF <size of the rest, little-endian> WEBP
            [ "$(hex "$1" 0 4)" = 52494646 ] && [ "$(hex "$1" 8 4)" = 57454250 ] &&
            local b && b="$(hex "$1" 4 4)" &&
            [ $((16#${b:6:2}${b:4:2}${b:2:2}${b:0:2} + 8)) -eq "$size" ] ;;
    *) return 1 ;;
  esac
}

# update SOURCE TARGET...: put one file from GitHub in one or more places on the site
update() {
  local source="$1" new="$tmp/new" name
  shift
  curl -fsSL --retry 3 --max-time 60 --max-filesize 2000000 -o "$new" "$BASE/$source" || {
    problem "$source" "download failed"; return; }
  complete "$new" "$source" || { problem "$source" "not a complete file"; return; }
  for name in "$@"; do
    [ -f "$SITE/$name" ] || { problem "$name" "does not exist on the site"; continue; }
    cmp -s "$new" "$SITE/$name" && { echo "cv-update: $name: already up to date"; continue; }
    # written next to the old file, then renamed: visitors never get half a file
    target_tmp="$(dirname "$SITE/$name")/.cv-update.tmp"
    install -m 644 "$new" "$target_tmp"
    mv -f "$target_tmp" "$SITE/$name"
    echo "cv-update: $name: new version is live"
  done
}

IMG=assets/img/projects/germany-real-estate-predictor
update Ogan_Bayril_CV_EN.pdf Ogan_Bayril_CV_EN.pdf cv.pdf
for file in "$IMG.png" "$IMG-card.webp" "$IMG-card-400.webp"; do
  update "$file" "$file"
done
exit "$failed"
SCRIPT
chown root:root /usr/local/bin/oganbayril-cv-update
chmod 755 /usr/local/bin/oganbayril-cv-update

cat > /etc/systemd/system/oganbayril-cv.service <<UNIT
[Unit]
Description=Put the latest CV PDF and Germany screenshots on oganbayril.com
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
Description=Weekly CV and screenshot update for oganbayril.com

[Timer]
# GitHub rebuilds the files at 08:37 UTC, but GitHub can start hours late.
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
echo "ready: the CV and the Germany screenshots update themselves on Saturdays"
