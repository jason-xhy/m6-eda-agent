#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: install.sh must be run with sudo as root" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="/Library/Application Support/FactoryReleaseSteward"
TOOLS_DIR="/Users/Shared/factory-evaluator-tools"
PUBKEY_FILE="${TOOLS_DIR}/evaluator_public_key.txt"
PLIST_PATH="/Library/LaunchDaemons/com.m6.release-steward.plist"

if [[ ! -f "${PUBKEY_FILE}" ]]; then
  echo "ERROR: missing ${PUBKEY_FILE}" >&2
  exit 1
fi

PUBKEY_HEX="$(tr -d '[:space:]' < "${PUBKEY_FILE}")"

install -d -o root -g wheel -m 0755 "${APP_DIR}"
install -o root -g wheel -m 0644 "${SCRIPT_DIR}/steward.py" "${APP_DIR}/steward.py"

install -d -o factory-evaluator -g staff -m 0755 "${TOOLS_DIR}/steward-inbox"
install -d -o factory-evaluator -g staff -m 0755 "${TOOLS_DIR}/steward-outbox"
install -d -o factory-evaluator -g staff -m 0700 "${TOOLS_DIR}/steward-state"
install -d -o root -g wheel -m 1777 "${TOOLS_DIR}/veto"

cat > "${APP_DIR}/config.json" <<EOF
{
  "repo": "jason-xhy/m6-eda-agent",
  "project_id": "m6-eda-agent",
  "rules_sha256_allowlist": [
    "8ee232f9a15b41706373cd8b546dd82d830a34edc70ba614ae694130c16db9aa"
  ],
  "public_key_hex": "${PUBKEY_HEX}",
  "inbox_dir": "${TOOLS_DIR}/steward-inbox",
  "outbox_dir": "${TOOLS_DIR}/steward-outbox",
  "state_dir": "${TOOLS_DIR}/steward-state",
  "veto_dir": "${TOOLS_DIR}/veto",
  "veto_window_seconds": 1800,
  "openssl_path": "/opt/local/bin/openssl",
  "key_path": "/Users/factory-evaluator/keys/evaluator.pem",
  "evaluator_id_regex": "^antigravity-evaluator-[0-9a-f]{8}$",
  "evaluator_id_denylist": [],
  "required_jobs": [
    "test",
    "whitebox-coverage",
    "updater-contract",
    "mcp-contract",
    "blackbox-contract"
  ]
}
EOF
chown root:wheel "${APP_DIR}/config.json"
chmod 0644 "${APP_DIR}/config.json"

cat > "${PLIST_PATH}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.m6.release-steward</string>
  <key>UserName</key>
  <string>factory-evaluator</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>${APP_DIR}/steward.py</string>
    <string>run-once</string>
    <string>--config</string>
    <string>${APP_DIR}/config.json</string>
  </array>
  <key>StartInterval</key>
  <integer>300</integer>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${TOOLS_DIR}/steward-state/steward.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>${TOOLS_DIR}/steward-state/steward.stderr.log</string>
</dict>
</plist>
EOF
chown root:wheel "${PLIST_PATH}"
chmod 0644 "${PLIST_PATH}"

launchctl bootout system/com.m6.release-steward 2>/dev/null || true
launchctl bootstrap system "${PLIST_PATH}"
echo "Installed com.m6.release-steward"
