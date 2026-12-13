#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: uninstall.sh must be run with sudo as root" >&2
  exit 1
fi

PLIST_PATH="/Library/LaunchDaemons/com.m6.release-steward.plist"
APP_DIR="/Library/Application Support/FactoryReleaseSteward"

if [[ -L "${PLIST_PATH}" ]]; then
  echo "ERROR: refusing symlink path: ${PLIST_PATH}" >&2
  exit 1
fi
if [[ -L "${APP_DIR}" ]]; then
  echo "ERROR: refusing symlink path: ${APP_DIR}" >&2
  exit 1
fi

launchctl bootout system/com.m6.release-steward 2>/dev/null || true
rm -f "${PLIST_PATH}"
rm -rf "${APP_DIR}"
echo "Uninstalled com.m6.release-steward"
