#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/Library/Application Support/FactoryReleaseSteward"
VETO_DIR="${APP_DIR}/veto"
TARGET_RE='^(ALL|[a-zA-Z0-9._@-]{1,128})$'

usage() {
  echo "Usage: sudo $0 <target> | --clear <target> | --list" >&2
  exit 2
}

if [[ $# -lt 1 ]]; then
  usage
fi

if [[ "${1}" == "--list" ]]; then
  if [[ $# -ne 1 ]]; then
    usage
  fi
  if [[ -L "${VETO_DIR}" || ! -d "${VETO_DIR}" ]]; then
    echo "ERROR: invalid veto directory: ${VETO_DIR}" >&2
    exit 1
  fi
  ls -la "${VETO_DIR}"
  exit 0
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "ERROR: veto modifications must be run with sudo as root" >&2
  exit 1
fi

if [[ -L "${APP_DIR}" || ! -d "${APP_DIR}" || -L "${VETO_DIR}" || ! -d "${VETO_DIR}" ]]; then
  echo "ERROR: invalid steward/veto directory" >&2
  exit 1
fi

MODE="set"
TARGET=""
if [[ "${1}" == "--clear" ]]; then
  if [[ $# -ne 2 ]]; then
    usage
  fi
  MODE="clear"
  TARGET="${2}"
elif [[ $# -eq 1 ]]; then
  TARGET="${1}"
else
  usage
fi

if [[ ! "${TARGET}" =~ ${TARGET_RE} ]]; then
  echo "ERROR: invalid veto target: ${TARGET}" >&2
  exit 1
fi

MARKER="${VETO_DIR}/${TARGET}"
if [[ -L "${MARKER}" ]]; then
  echo "ERROR: refusing symlink marker: ${MARKER}" >&2
  exit 1
fi

if [[ "${MODE}" == "clear" ]]; then
  rm -f "${MARKER}"
  echo "Cleared veto marker: ${TARGET}"
else
  TMP="$(mktemp "${VETO_DIR}/.tmp.XXXXXX")"
  printf 'vetoed_at=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "${TMP}"
  chown root:wheel "${TMP}"
  chmod 0644 "${TMP}"
  mv -f "${TMP}" "${MARKER}"
  echo "Set veto marker: ${TARGET}"
fi
