#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: uninstall.sh must be run with sudo as root" >&2
  exit 1
fi

PLIST_PATH="/Library/LaunchDaemons/com.m6.release-steward.plist"
APP_DIR="/Library/Application Support/FactoryReleaseSteward"

launchctl bootout system/com.m6.release-steward 2>/dev/null || true
rm -f "${PLIST_PATH}"
rm -rf "${APP_DIR}"
echo "Uninstalled com.m6.release-steward"
