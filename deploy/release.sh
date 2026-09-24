#!/usr/bin/env bash
set -Eeuo pipefail

readonly APP_ROOT="${DIVA_APP_ROOT:-/srv/apps/diva-ai}"
readonly SERVICE="${DIVA_SERVICE:-diva-ai.service}"
readonly CANDIDATE="${1:?usage: release.sh /srv/apps/diva-ai/releases/<commit>}"
readonly CURRENT="${APP_ROOT}/current"
readonly RELEASES="${APP_ROOT}/releases"

candidate_real="$(realpath "${CANDIDATE}")"
case "${candidate_real}" in
    "${RELEASES}"/*) ;;
    *) echo "candidate must be below ${RELEASES}" >&2; exit 2 ;;
esac

readonly DIVA="${candidate_real}/.venv/bin/diva"
test -x "${DIVA}"
previous="$(readlink -f "${CURRENT}" 2>/dev/null || true)"

rollback() {
    if [[ -n "${previous}" && -d "${previous}" ]]; then
        ln -sfn "${previous}" "${CURRENT}.rollback"
        mv -Tf "${CURRENT}.rollback" "${CURRENT}"
        systemctl restart "${SERVICE}"
    fi
}
trap rollback ERR

"${DIVA}" --check-config --require-telegram
if [[ -f "${APP_ROOT}/var/diva.sqlite3" ]]; then
    "${DIVA}" --backup-dir "${APP_ROOT}/backups"
fi
"${DIVA}" --prepare-database

ln -sfn "${candidate_real}" "${CURRENT}.candidate"
mv -Tf "${CURRENT}.candidate" "${CURRENT}"
systemctl daemon-reload
systemctl restart "${SERVICE}"
systemctl is-active --quiet "${SERVICE}"
"${DIVA}" --health-check
"${DIVA}" --telegram-smoke

trap - ERR
echo "release healthy: ${candidate_real}"
