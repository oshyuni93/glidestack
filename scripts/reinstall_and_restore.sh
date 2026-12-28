#!/usr/bin/env bash
# GlideStack P2V Migration Platform — Full Reinstall (Docker -> NBD -> DB Restore -> Start)
#
# Usage:
#   ./scripts/reinstall_and_restore.sh [BACKUP_DIR_OR_SQL_FILE]
#
# Examples:
#   ./scripts/reinstall_and_restore.sh ~/glidestack_backup_20261228_103500
#   ./scripts/reinstall_and_restore.sh ~/glidestack_backup_20261228_103500/p2v_migration.sql
#   ./scripts/reinstall_and_restore.sh   # Fresh install without DB restore
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_ARG="${1:-}"

BACKUP_DIR=""
SQL_FILE=""

if [[ -n "${BACKUP_ARG}" ]]; then
  if [[ -d "${BACKUP_ARG}" ]]; then
    BACKUP_DIR="$(cd "${BACKUP_ARG}" && pwd)"
    if [[ -f "${BACKUP_DIR}/p2v_migration.sql" ]]; then
      SQL_FILE="${BACKUP_DIR}/p2v_migration.sql"
    elif [[ -f "${BACKUP_DIR}/p2v_migration.sql.gz" ]]; then
      SQL_FILE="${BACKUP_DIR}/p2v_migration.sql.gz"
    else
      echo "[ERROR] 백업 디렉터리에 p2v_migration.sql(.gz) 파일이 없습니다: ${BACKUP_DIR}" >&2
      exit 1
    fi
  elif [[ -f "${BACKUP_ARG}" ]]; then
    SQL_FILE="$(realpath "${BACKUP_ARG}")"
    BACKUP_DIR="$(dirname "${SQL_FILE}")"
  else
    echo "[ERROR] 백업 경로를 찾을 수 없습니다: ${BACKUP_ARG}" >&2
    exit 1
  fi
fi

# ----------------------------------------------------------------------
# 1. Docker Engine & Docker Compose v2 Plugin 설치 + 일반유저 권한 설정
# ----------------------------------------------------------------------
configure_docker_non_root() {
  sudo groupadd -f docker

  if [[ "${EUID}" -ne 0 ]]; then
    if ! getent group docker | grep -qw "${USER}"; then
      sudo usermod -aG docker "${USER}"
      echo "[INFO] 사용자 '${USER}'를 docker 그룹에 추가했습니다."
    fi

    # Wait briefly for docker.sock to appear after daemon start
    for _i in $(seq 1 15); do
      [[ -S /var/run/docker.sock ]] && break
      sleep 1
    done

    if [[ -S /var/run/docker.sock ]]; then
      sudo chgrp docker /var/run/docker.sock || true
      sudo chmod 660 /var/run/docker.sock || true

      # Grant immediate access in the current shell session (before re-login) via POSIX ACL
      if ! docker info >/dev/null 2>&1; then
        if ! command -v setfacl >/dev/null 2>&1; then
          sudo apt-get update -y >/dev/null 2>&1 && sudo apt-get install -y acl >/dev/null 2>&1 || true
        fi
        if command -v setfacl >/dev/null 2>&1; then
          sudo setfacl -m "u:${USER}:rw" /var/run/docker.sock || true
        fi
      fi
    fi

    if docker info >/dev/null 2>&1; then
      echo "[INFO] 일반 유저('${USER}') 모드로 Docker 실행 권한 확인 완료 (sudo 불필요)."
    else
      echo "[WARN] 현재 SSH 세션에 docker 그룹이 아직 반영되지 않았습니다. 'newgrp docker' 또는 재로그인 후 sudo 없이 사용 가능합니다."
    fi
  fi
}

install_docker_if_needed() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "[1/6] Docker & Docker Compose 이미 설치됨: $(docker --version) / $(docker compose version)"
    sudo systemctl enable --now containerd docker
    configure_docker_non_root
    return
  fi

  echo "[1/6] Docker Engine 및 Docker Compose v2 플러그인 설치 중..."
  sudo apt-get update -y
  sudo apt-get install -y ca-certificates curl gnupg lsb-release acl

  sudo install -m 0755 -d /etc/apt/keyrings
  if [[ ! -f /etc/apt/keyrings/docker.asc ]]; then
    # Detect ubuntu vs debian
    . /etc/os-release
    DISTRO_ID="${ID:-ubuntu}"
    sudo curl -fsSL "https://download.docker.com/linux/${DISTRO_ID}/gpg" -o /etc/apt/keyrings/docker.asc
    sudo chmod a+r /etc/apt/keyrings/docker.asc
    echo \
      "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${DISTRO_ID} \
      $(. /etc/os-release && echo "${VERSION_CODENAME}") stable" | \
      sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
  fi

  sudo apt-get update -y
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  sudo systemctl enable --now containerd docker
  configure_docker_non_root
}

# Wrapper so script works even before re-login after adding user to docker group
run_docker() {
  if docker info >/dev/null 2>&1; then
    docker "$@"
  else
    sudo docker "$@"
  fi
}

install_docker_if_needed

# ----------------------------------------------------------------------
# 2. 호스트 NBD 커널 모듈 영구 로드 (2-Tier 오프라인 디스크 축소용)
# ----------------------------------------------------------------------
echo "[2/6] 호스트 NBD 커널 모듈 설정 중 (modprobe nbd max_part=16)..."
sudo modprobe nbd max_part=16 || echo "[WARN] modprobe nbd 실패 — 호스트 커널에 nbd 모듈이 포함되어 있는지 확인하세요."
echo "nbd" | sudo tee /etc/modules-load.d/nbd.conf >/dev/null
echo "options nbd max_part=16" | sudo tee /etc/modprobe.d/nbd.conf >/dev/null

# ----------------------------------------------------------------------
# 3. 환경 설정(.env) 복원
# ----------------------------------------------------------------------
cd "${PROJECT_DIR}"
if [[ -n "${BACKUP_DIR}" && -f "${BACKUP_DIR}/.env" ]]; then
  echo "[3/6] 백업된 .env 파일 복원 중 (${BACKUP_DIR}/.env -> ${PROJECT_DIR}/.env)..."
  cp "${BACKUP_DIR}/.env" "${PROJECT_DIR}/.env"
else
  echo "[3/6] 기존 ${PROJECT_DIR}/.env 사용 (백업 .env 없음)"
fi

if [[ -f "${PROJECT_DIR}/.env" ]]; then
  # shellcheck disable=SC1091
  set -a; source "${PROJECT_DIR}/.env"; set +a
fi

POSTGRES_USER="${POSTGRES_USER:-p2v_admin}"
POSTGRES_DB="${POSTGRES_DB:-p2v_migration}"

# ----------------------------------------------------------------------
# 4. PostgreSQL / Redis 우선 기동 및 Health 대기
# ----------------------------------------------------------------------
echo "[4/6] PostgreSQL 및 Redis 컨테이너 기동 중..."
run_docker compose up -d p2v-postgres p2v-redis

echo -n "      PostgreSQL 준비 대기 중"
for _i in $(seq 1 60); do
  if run_docker exec p2v-postgres pg_isready -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" >/dev/null 2>&1; then
    echo " -> Ready!"
    break
  fi
  echo -n "."
  sleep 2
done

if ! run_docker exec p2v-postgres pg_isready -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" >/dev/null 2>&1; then
  echo ""
  echo "[ERROR] PostgreSQL이 제한 시간 내에 기동되지 않았습니다." >&2
  exit 1
fi

# ----------------------------------------------------------------------
# 5. 백업 DB 복원 (지정된 경우)
# ----------------------------------------------------------------------
if [[ -n "${SQL_FILE}" ]]; then
  echo "[5/6] 백업 DB 검증 및 복원 중: ${SQL_FILE}"

  if [[ ! -s "${SQL_FILE}" ]]; then
    echo "[ERROR] 백업 SQL 파일이 비어 있습니다 (0 bytes): ${SQL_FILE}" >&2
    echo "        신규 DB로 설치하려면 인자 없이 './scripts/reinstall_and_restore.sh' 를 실행하세요." >&2
    exit 1
  fi

  if [[ "${SQL_FILE}" == *.gz ]]; then
    TABLE_CNT="$(zgrep -cE 'CREATE TABLE' "${SQL_FILE}" || true)"
  else
    TABLE_CNT="$(grep -cE 'CREATE TABLE' "${SQL_FILE}" || true)"
  fi

  if [[ "${TABLE_CNT}" -eq 0 ]]; then
    echo "[ERROR] 백업 SQL 파일에 테이블 정의(CREATE TABLE)가 없습니다: ${SQL_FILE}" >&2
    echo "        파일 크기: $(ls -lh "${SQL_FILE}" | awk '{print $5}')" >&2
    echo "        --- 파일 앞부분 (최대 25줄) ---" >&2
    if [[ "${SQL_FILE}" == *.gz ]]; then
      zcat "${SQL_FILE}" | head -n 25 >&2 || true
    else
      head -n 25 "${SQL_FILE}" >&2 || true
    fi
    echo "        -------------------------------" >&2
    echo "        백업 시점에 PostgreSQL이 비어 있거나 오류가 있었을 가능성이 높습니다." >&2
    echo "        신규 DB로 초기화하여 기동하려면 인자 없이 './scripts/reinstall_and_restore.sh' 를 실행하세요." >&2
    exit 1
  fi

  echo "      백업 SQL 검증 통과 (테이블 정의 ${TABLE_CNT}개 확인)."

  # Stop API/Worker during DB restore so no concurrent connections hold schema locks
  run_docker compose stop p2v-api p2v-worker >/dev/null 2>&1 || true

  # Reset public schema cleanly before importing dump
  run_docker exec -i p2v-postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 <<'SQL'
DROP SCHEMA public CASCADE;
CREATE SCHEMA public;
GRANT ALL ON SCHEMA public TO PUBLIC;
SQL

  if [[ "${SQL_FILE}" == *.gz ]]; then
    gunzip -c "${SQL_FILE}" | run_docker exec -i p2v-postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 >/dev/null
  else
    run_docker exec -i p2v-postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 < "${SQL_FILE}" >/dev/null
  fi

  echo "      DB 복원 결과 요약:"
  HAS_USERS="$(run_docker exec p2v-postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -tAc "SELECT CASE WHEN to_regclass('public.users') IS NOT NULL THEN 'yes' ELSE 'no' END;")"
  if [[ "${HAS_USERS}" == "yes" ]]; then
    run_docker exec p2v-postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -c \
      "SELECT 'users' AS tbl, count(*) FROM users
       UNION ALL SELECT 'source_servers', count(*) FROM source_servers
       UNION ALL SELECT 'migration_plans', count(*) FROM migration_plans
       UNION ALL SELECT 'infinitystack_endpoints', count(*) FROM infinitystack_endpoints
       UNION ALL SELECT 'system_settings', count(*) FROM system_settings
       UNION ALL SELECT 'migration_jobs', count(*) FROM migration_jobs;"
  else
    echo "[WARN] 복원 후 'public.users' 테이블을 찾을 수 없습니다. 현재 생성된 테이블 목록:"
    run_docker exec p2v-postgres psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -c "\dt"
  fi
else
  echo "[5/6] 백업 SQL 미지정 — 신규 DB로 진행합니다."
fi

# ----------------------------------------------------------------------
# 6. 전체 GlideStack 서비스 빌드 및 기동 + 헬스체크
# ----------------------------------------------------------------------
echo "[6/6] GlideStack 전체 컨테이너 빌드 및 기동 중..."
run_docker compose up -d --build

echo ""
echo "============================================================"
echo " GlideStack 재설치 및 복원 완료!"
echo "============================================================"
run_docker compose ps
echo ""
echo "포털 접속: http://$(hostname -I | awk '{print $1}'):5173"
echo "API 문서 : http://$(hostname -I | awk '{print $1}'):8000/docs"
