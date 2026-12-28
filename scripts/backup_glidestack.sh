#!/usr/bin/env bash
# GlideStack P2V Migration Platform — PostgreSQL & Config Backup Script
# Usage:
#   ./scripts/backup_glidestack.sh [BACKUP_DIR]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -f "${PROJECT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  set -a; source "${PROJECT_DIR}/.env"; set +a
fi

POSTGRES_USER="${POSTGRES_USER:-p2v_admin}"
POSTGRES_DB="${POSTGRES_DB:-p2v_migration}"
BACKUP_ROOT="${1:-${HOME}/glidestack_backups}"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUT_DIR="${BACKUP_ROOT}/${STAMP}"

mkdir -p "${OUT_DIR}"

run_docker() {
  if docker info >/dev/null 2>&1; then
    docker "$@"
  else
    sudo docker "$@"
  fi
}

echo "[1/3] PostgreSQL DB 백업 중 (${POSTGRES_DB})..."
run_docker exec p2v-postgres pg_dump \
  -U "${POSTGRES_USER}" \
  -d "${POSTGRES_DB}" \
  --clean --if-exists --no-owner --no-privileges \
  > "${OUT_DIR}/p2v_migration.sql"

if [[ ! -s "${OUT_DIR}/p2v_migration.sql" ]]; then
  echo "[ERROR] 백업 파일이 비어 있습니다: ${OUT_DIR}/p2v_migration.sql" >&2
  exit 1
fi

if ! grep -q "CREATE TABLE" "${OUT_DIR}/p2v_migration.sql"; then
  echo "[ERROR] 백업 SQL에 CREATE TABLE 구문이 없습니다. PostgreSQL이 정상 상태인지 확인하세요." >&2
  head -n 30 "${OUT_DIR}/p2v_migration.sql" >&2 || true
  exit 1
fi

echo "[2/3] 환경 설정 파일(.env, docker-compose.yml) 백업 중..."
[[ -f "${PROJECT_DIR}/.env" ]] && cp "${PROJECT_DIR}/.env" "${OUT_DIR}/.env"
[[ -f "${PROJECT_DIR}/docker-compose.yml" ]] && cp "${PROJECT_DIR}/docker-compose.yml" "${OUT_DIR}/docker-compose.yml"

echo "[3/3] SHA-256 체크섬 생성 중..."
(cd "${OUT_DIR}" && sha256sum p2v_migration.sql > SHA256SUMS)

echo ""
echo "============================================================"
echo " GlideStack 백업 완료: ${OUT_DIR}"
echo "============================================================"
ls -lh "${OUT_DIR}"
echo ""
echo "복원 명령 예시:"
echo "  ./scripts/reinstall_and_restore.sh \"${OUT_DIR}\""
