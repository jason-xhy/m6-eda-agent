#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: install.sh must be run with sudo as root" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="/Library/Application Support/FactoryReleaseSteward"
PLIST_PATH="/Library/LaunchDaemons/com.m6.release-steward.plist"
OPENSSL_BIN="/opt/local/bin/openssl"
EVAL_HOME="/Users/factory-evaluator"
EVAL_KEYS_DIR="${EVAL_HOME}/keys"
EVAL_KEY_PATH="${EVAL_KEYS_DIR}/evaluator.pem"

assert_not_symlink() {
  local target="${1}"
  if [[ -L "${target}" ]]; then
    echo "ERROR: refusing symlink path: ${target}" >&2
    exit 1
  fi
}

assert_safe_dir() {
  local dir="${1}"
  local expected_uid="${2}"
  assert_not_symlink "${dir}"
  if [[ ! -d "${dir}" ]]; then
    echo "ERROR: missing directory: ${dir}" >&2
    exit 1
  fi
  local meta
  meta="$(stat -f '%u %Op' "${dir}")"
  local actual_uid="${meta%% *}"
  local mode_oct="${meta##* }"
  if [[ "${actual_uid}" != "${expected_uid}" ]]; then
    echo "ERROR: unexpected owner UID ${actual_uid} on ${dir} (expected ${expected_uid})" >&2
    exit 1
  fi
  local mode_dec=$((8#${mode_oct: -3}))
  if (( (mode_dec & 8#022) != 0 )); then
    echo "ERROR: directory ${dir} is group/world writable (mode ${mode_oct})" >&2
    exit 1
  fi
}

assert_safe_file() {
  local file="${1}"
  local expected_uid="${2}"
  assert_not_symlink "${file}"
  if [[ ! -f "${file}" ]]; then
    echo "ERROR: missing file: ${file}" >&2
    exit 1
  fi
  local meta
  meta="$(stat -f '%u %Op' "${file}")"
  local actual_uid="${meta%% *}"
  local mode_oct="${meta##* }"
  if [[ "${actual_uid}" != "${expected_uid}" ]]; then
    echo "ERROR: unexpected owner UID ${actual_uid} on ${file} (expected ${expected_uid})" >&2
    exit 1
  fi
  local mode_dec=$((8#${mode_oct: -3}))
  if (( (mode_dec & 8#022) != 0 )); then
    echo "ERROR: file ${file} is group/world writable (mode ${mode_oct})" >&2
    exit 1
  fi
}

EVAL_UID="$(id -u factory-evaluator)"
assert_safe_dir "/" "0"
assert_safe_dir "/Library" "0"
assert_safe_dir "/Library/Application Support" "0"
assert_safe_dir "/Library/LaunchDaemons" "0"
assert_safe_dir "/Users" "0"
assert_safe_dir "${EVAL_HOME}" "${EVAL_UID}"
assert_safe_dir "${EVAL_KEYS_DIR}" "${EVAL_UID}"
assert_safe_file "${EVAL_KEY_PATH}" "${EVAL_UID}"

if [[ ! -x "${OPENSSL_BIN}" ]]; then
  echo "ERROR: missing executable ${OPENSSL_BIN}" >&2
  exit 1
fi

PUBKEY_HEX="$("${OPENSSL_BIN}" pkey -in "${EVAL_KEY_PATH}" -pubout -outform DER | tail -c 32 | xxd -p -c 64)"
if [[ ! "${PUBKEY_HEX}" =~ ^[0-9a-f]{64}$ ]]; then
  echo "ERROR: failed to derive valid 64-hex Ed25519 public key" >&2
  exit 1
fi

ensure_dir() {
  local dir="${1}"
  local owner="${2}"
  local mode="${3}"
  assert_not_symlink "${dir}"
  if [[ ! -d "${dir}" ]]; then
    mkdir "${dir}"
  fi
  chown -h "${owner}" "${dir}"
  chmod "${mode}" "${dir}"
}

ensure_dir "${APP_DIR}" "root:wheel" "0755"
ensure_dir "${APP_DIR}/state" "factory-evaluator:wheel" "0700"
ensure_dir "${APP_DIR}/outbox" "factory-evaluator:wheel" "0755"
ensure_dir "${APP_DIR}/veto" "root:wheel" "0755"
ensure_dir "${APP_DIR}/inbox" "root:staff" "1775"

install_file_atomic() {
  local src="${1}"
  local dst="${2}"
  local owner="${3}"
  local mode="${4}"
  assert_not_symlink "${src}"
  assert_not_symlink "${dst}"
  local tmp
  tmp="$(mktemp "${APP_DIR}/.tmp.XXXXXX")"
  cp "${src}" "${tmp}"
  chown "${owner}" "${tmp}"
  chmod "${mode}" "${tmp}"
  mv -f "${tmp}" "${dst}"
}

install_file_atomic "${SCRIPT_DIR}/steward.py" "${APP_DIR}/steward.py" "root:wheel" "0644"
install_file_atomic "${SCRIPT_DIR}/veto.sh" "${APP_DIR}/veto.sh" "root:wheel" "0755"

assert_not_symlink "${APP_DIR}/config.json"
CFG_TMP="$(mktemp "${APP_DIR}/.tmp.XXXXXX")"
cat > "${CFG_TMP}" <<EOF
{
  "repo": "jason-xhy/m6-eda-agent",
  "project_id": "m6-eda-agent",
  "rules_sha256_allowlist": [
    "8ee232f9a15b41706373cd8b546dd82d830a34edc70ba614ae694130c16db9aa"
  ],
  "public_key_hex": "${PUBKEY_HEX}",
  "inbox_dir": "${APP_DIR}/inbox",
  "outbox_dir": "${APP_DIR}/outbox",
  "state_dir": "${APP_DIR}/state",
  "veto_dir": "${APP_DIR}/veto",
  "veto_window_seconds": 1800,
  "openssl_path": "${OPENSSL_BIN}",
  "key_path": "${EVAL_KEY_PATH}",
  "evaluator_id_regex": "^antigravity-evaluator-[0-9a-f]{8}$",
  "evaluator_id_denylist": [],
  "workflow_path": ".github/workflows/test.yml",
  "workflow_name": "Offline tests",
  "allowed_workflow_blob_shas": [],
  "required_jobs": [
    "test",
    "whitebox-coverage",
    "updater-contract",
    "mcp-contract",
    "blackbox-contract"
  ]
}
EOF
chown root:wheel "${CFG_TMP}"
chmod 0644 "${CFG_TMP}"
mv -f "${CFG_TMP}" "${APP_DIR}/config.json"

assert_not_symlink "${PLIST_PATH}"
PLIST_TMP="$(mktemp "/Library/LaunchDaemons/.tmp.XXXXXX")"
cat > "${PLIST_TMP}" <<EOF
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
  <string>${APP_DIR}/state/steward.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>${APP_DIR}/state/steward.stderr.log</string>
</dict>
</plist>
EOF
chown root:wheel "${PLIST_TMP}"
chmod 0644 "${PLIST_TMP}"
mv -f "${PLIST_TMP}" "${PLIST_PATH}"

launchctl bootout system/com.m6.release-steward 2>/dev/null || true
launchctl bootstrap system "${PLIST_PATH}"
echo "Installed com.m6.release-steward"
