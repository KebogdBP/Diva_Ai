#!/usr/bin/env bash
set -Eeuo pipefail

readonly APP_ROOT="${DIVA_APP_ROOT:-/srv/apps/diva-ai}"
readonly APP_USER="${DIVA_APP_USER:-kebogd}"
readonly SERVICE="${DIVA_SERVICE:-diva-ai.service}"
readonly CANDIDATE="${1:?usage: release.sh /srv/apps/diva-ai/releases/<commit>}"
readonly CURRENT="${APP_ROOT}/current"
readonly RELEASES="${APP_ROOT}/releases"
readonly ENV_FILE="${APP_ROOT}/shared/.env"
readonly SERVICE_UNIT="/etc/systemd/system/${SERVICE}"

if [[ "${EUID}" -ne 0 ]]; then
    echo "release must run as root" >&2
    exit 2
fi
test -r "${ENV_FILE}"
set -a
# shellcheck disable=SC1090 -- fixed operator-owned path below APP_ROOT
source "${ENV_FILE}"
set +a
install -d -m 0700 -o "${APP_USER}" -g "${APP_USER}" "${APP_ROOT}/backups"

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

run_as_app() {
    runuser -u "${APP_USER}" -- "$@"
}

prune_old_releases() {
    local release release_real
    for release in "${RELEASES}"/*; do
        [[ -d "${release}" ]] || continue
        release_real="$(realpath "${release}")"
        case "${release_real}" in
            "${RELEASES}"/*) ;;
            *) continue ;;
        esac
        if [[ "${release_real}" != "${candidate_real}" && "${release_real}" != "${previous}" ]]; then
            rm -rf --one-file-system -- "${release_real}"
        fi
    done
}

run_as_app "${DIVA}" --check-config --require-telegram
if [[ -f "${APP_ROOT}/var/diva.sqlite3" ]]; then
    run_as_app "${DIVA}" --backup-now
fi
run_as_app "${DIVA}" --prepare-database

ln -sfn "${candidate_real}" "${CURRENT}.candidate"
mv -Tf "${CURRENT}.candidate" "${CURRENT}"
install -m 0644 "${candidate_real}/deploy/systemd/diva-ai.service" "${SERVICE_UNIT}"
systemctl daemon-reload
systemctl restart "${SERVICE}"
systemctl is-active --quiet "${SERVICE}"
run_as_app "${DIVA}" --health-check
run_as_app "${DIVA}" --telegram-smoke

trap - ERR
prune_old_releases
echo "release healthy: ${candidate_real}"
