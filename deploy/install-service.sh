#!/usr/bin/env bash
# Installs the bot as a systemd service for the current user. Uses sudo.
#   --encrypt-login   keep the canteen login encrypted by systemd, not in a plain file
set -euo pipefail

project="$(cd "$(dirname "$0")/.." && pwd)"
config_dir="$HOME/.config/obedar"
login_file="$config_dir/septim-login"
credential_dir=/etc/credstore.encrypted
credential_name=septim-login
unit=/etc/systemd/system/obedar.service

case "${1:-}" in
    '') encrypt=no ;;
    --encrypt-login) encrypt=yes ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
esac
[[ "$project" != *[[:space:]]* ]] || { echo 'Move the project to a path without spaces.' >&2; exit 1; }

[[ -x "$project/.venv/bin/obedar" ]] || { echo 'Run "uv sync" first.' >&2; exit 1; }
[[ -f "$config_dir/config.toml" ]] || { echo 'Run "uv run obedar setup" first.' >&2; exit 1; }

credential_line=''
if [[ $encrypt == yes ]]; then
    credential_line="LoadCredentialEncrypted=$credential_name:$credential_dir/$credential_name"
    if [[ -f "$login_file" ]]; then
        sudo install -d -m 700 "$credential_dir"
        sudo systemd-creds encrypt --name="$credential_name" \
            "$login_file" "$credential_dir/$credential_name"
        shred -u "$login_file"
    elif ! sudo test -f "$credential_dir/$credential_name"; then
        echo 'No login saved. Run "uv run obedar setup" first.' >&2
        exit 1
    fi
fi

sudo tee "$unit" >/dev/null <<UNIT
[Unit]
Description=Obedar meal picker and Discord bot
Wants=network-online.target
After=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$project
$credential_line
ExecStart=$project/.venv/bin/obedar bot
Restart=on-failure
RestartSec=60
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable obedar
sudo systemctl restart obedar
systemctl --no-pager --lines=0 status obedar
