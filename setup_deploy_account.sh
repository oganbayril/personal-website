#!/usr/bin/env bash
#
# One-time setup, run as root ON THE SERVER: an ordinary account for deploy.sh,
# so that updating this site never needs root.
#
# From the project root on the PC (Git Bash):
#   ssh root@SERVER 'bash -s' -- "'$(cat ~/.ssh/id_ed25519.pub)'" < setup_deploy_account.sh
# then in deploy.env:
#   DEPLOY_USER=oganbayril
#   DEPLOY_CHECKOUT=/var/lib/oganbayril/src/personal-website
#
# deploy.sh runs git and rsync on the server, so unlike the upload-only accounts of
# the map sites this one can run commands, but only as an ordinary user:
#  - it can write to /srv/oganbayril and its own checkout;
#  - it cannot write to the other sites, Caddy's configuration or anything else of
#    root's, has no sudo and no password, and cannot forward ports ("restrict");
#  - it cannot change its own SSH settings (they belong to root).
# It uses the same SSH key as root, so it protects against mistakes during a
# deploy, not against a stolen key.
#
# The SSH server's configuration is not touched. Safe to run again.
#
# Undo: chown -R root:root /srv/oganbayril; userdel oganbayril;
#       rm -r /var/lib/oganbayril; and the old values in deploy.env

set -euo pipefail

ACCOUNT=oganbayril
ACCOUNT_HOME=/var/lib/oganbayril
SITE=/srv/oganbayril
OLD_CHECKOUT=/root/src/personal-website
KEY="${1:-}"

case "$KEY" in
  "ssh-ed25519 "*) ;;
  *) echo "usage: setup_deploy_account.sh 'ssh-ed25519 AAAA... comment'" >&2; exit 2 ;;
esac
if [ ! -d "$SITE" ]; then
  echo "$SITE does not exist, stopping (nothing changed)" >&2
  exit 1
fi

if id "$ACCOUNT" > /dev/null 2>&1; then
  if [ "$(getent passwd "$ACCOUNT" | cut -d: -f6)" != "$ACCOUNT_HOME" ]; then
    echo "a different account called $ACCOUNT exists, stopping (nothing changed)" >&2
    exit 1
  fi
else
  useradd --system --user-group --no-create-home --home-dir "$ACCOUNT_HOME" \
    --shell /bin/bash "$ACCOUNT"
fi

# Owned by root: the account can read its SSH key file but not change it.
install -d -o root -g root -m 755 "$ACCOUNT_HOME" "$ACCOUNT_HOME/.ssh"
printf 'restrict %s\n' "$KEY" > "$ACCOUNT_HOME/.ssh/authorized_keys"
chmod 644 "$ACCOUNT_HOME/.ssh/authorized_keys"

# Where deploy.sh keeps its checkout. The two small files say which commit is live
# and which was live before; copying them keeps "deploy.sh --rollback" working.
install -d -o "$ACCOUNT" -g "$ACCOUNT" -m 755 "$ACCOUNT_HOME/src"
for name in deployed previous; do
  new="$ACCOUNT_HOME/src/personal-website.$name"
  if [ -f "$OLD_CHECKOUT.$name" ] && [ ! -e "$new" ]; then
    install -o "$ACCOUNT" -g "$ACCOUNT" -m 644 "$OLD_CHECKOUT.$name" "$new"
  fi
done

# Caddy only needs to read the files, and they are readable by everyone.
chown -R "$ACCOUNT:$ACCOUNT" "$SITE"

echo "ready: $ACCOUNT can deploy to $SITE"
