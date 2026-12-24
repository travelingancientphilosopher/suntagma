#!/bin/sh
# Start-up inside the container: Git set up for a server (credentials kept in /data, which is the volume),
# a first account from VE_ADMIN_USER / VE_ADMIN_PASSWORD when there is none yet, then the app.
set -e
cd /data
git config --global credential.helper store            # the server's own; each person's tokens are kept apart (webspace.py)
git config --global init.defaultBranch main
git config --global pull.rebase false
[ -n "$GIT_NAME" ] && git config --global user.name "$GIT_NAME"
[ -n "$GIT_EMAIL" ] && git config --global user.email "$GIT_EMAIL"
mkdir -p /data/Documents/Volumes

if [ ! -s "$VE_ACCOUNTS_FILE" ] && [ ! -s "$VE_USERS_FILE" ] && [ -n "$VE_ADMIN_USER" ] && [ -n "$VE_ADMIN_PASSWORD" ]; then
    VE_PASSWORD="$VE_ADMIN_PASSWORD" python3 /app/webmode.py adduser "$VE_ADMIN_USER" --admin --name "$GIT_NAME" --email "$GIT_EMAIL"
fi

case "$1" in
    serve)   exec python3 /app/webmode.py serve ;;
    adduser|deluser|invite|check) exec python3 /app/webmode.py "$@" ;;
    *)       exec "$@" ;;
esac
