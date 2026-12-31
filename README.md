# GlideStack P2V Migration Platform (Infinitystack Harvester v1.8.2)

기존 물리·가상 서버(Linux / Windows)의 운영체제와 내부 디스크 또는 백업 이미지(`VHDX`/`VMDK`/`OVA`)를 **Infinitystack (Custom SUSE Harvester v1.8.2 · 다중 클러스터)** 가상머신으로 온라인 복제·오프라인 볼륨 최적화·변환·전환(Cutover)하는 웹 기반 마이그레이션 관리 플랫폼입니다.

---

## 0. 문서 버전 관리 (Document Index)

| 문서 종류 | 최신 버전 | 최종 갱신일 | 이전 보관 버전 |
|---|---|---|---|
| **제품 요구사항 정의서 (PRD)** | **[P2V_Migration_Platform_PRD_v1.5.md](./P2V_Migration_Platform_PRD_v1.5.md)** | 2026-12-18 | `PRD_v1.1.md`, `v1.2.md`, `v1.3.md`, `v1.4.md` |
| **상세 설계서 (Detailed Design)** | **[P2V_Detailed_Design_v1.4.md](./P2V_Detailed_Design_v1.4.md)** | 2026-12-18 | `Detailed_Design_v1.0.md`, `v1.1.md`, `v1.2.md`, `v1.3.md` |
| **사용자 매뉴얼 (User Manual)** | **[USER_MANUAL.md](./USER_MANUAL.md)** (v1.4) / **[USER_MANUAL_v1.4.md](./USER_MANUAL_v1.4.md)** | 2026-12-18 | `USER_MANUAL_v1.2.md`, `USER_MANUAL_v1.3.md` |

---

## 1. 핵심 기능 하이라이트 (v1.5 / Design v1.4)

- **다중 Infinitystack 클러스터 관리**: 복수의 Harvester API 엔드포인트 등록·기본 전환·클러스터별 동적 리소스 조회·URL Download 우선 등록(3× 가속) 및 Longhorn SHA-512 웹훅 호환.
- **보호그룹(Wave) & 매핑 프로파일 일괄 Plan**: CIDR 서브넷 자동 네트워크 매핑, 최대 250대 서버 일괄 Plan 생성, Tier 순차·동시성 제한(`max_concurrency` 1~5, 기본 2)·장애 정책(`PAUSE_ON_FAILURE`/`CONTINUE_OTHERS`), 운영 VM 보호 모의(Test) VM 원클릭 일괄 정리.
- **대용량 디스크 스테이징 오프라인 자동 볼륨 축소**: `>= 300 GiB` 디스크를 원본 서버 무영향으로 스테이징에서 `ceil(사용량 × 1.30)` 크기로 NTFS/ext4 오프라인 축소(`qemu-nbd`/`ntfsresize`/`resize2fs`/`parted`/`sgdisk -e`, XFS/미지원 시 안전 폴백).
- **독립 이미지 마이그레이션**: `VHDX`/`VMDK`/`OVA` 8 MiB 청크 업로드 → QCOW2 변환 → Infinitystack 이미지 등록 → VM 자동 생성.
- **Windows 보안 & 캡처 견고화**: 공통 `WindowsPowerShellExecutor`(`strict` 기본 / 이중 승인 `poc_bypass` / `SOURCE_POWERSHELL_POLICY_BLOCKED`), Disk2vhd `-c` 폴백·순수 `.NET DriveInfo`·`PSModulePath` 복원·`mountvol.exe` 부트 파티션 보존·SMB 직접 스테이징·WinRM 8-스레드 병렬 GZip 전송.
- **스테이징 공간 전 생애주기 회수**: Linux Sparse + QCOW2 `-c` 압축 + 중간 작업본 즉시 회수 + Retry 시 `quarantine`/임시/구세대 자동 회수 + Step 16 완료 정리.

---

## 2. 아키텍처 및 프로젝트 구조

```text
glidestack/
├── proto/
│   └── p2v_replication_v1.proto                # Rust Replication Engine gRPC v1 계약
├── backend/
│   ├── Dockerfile                              # Python 3.12 + qemu-utils + ntfs-3g + e2fsprogs + parted + gdisk
│   ├── app/
│   │   ├── core/                               # config.py, database.py, security.py (6종 RBAC, AES-256-GCM)
│   │   ├── models/entities.py                  # 전체 영속 테이블 (endpoints, mapping_profiles, protection_groups, image_migrations 등)
│   │   ├── schemas/api_schemas.py              # REST API 스키마
│   │   ├── services/                           # audit, idempotency, outbox, runtime_settings, worker_lease, protection_group_runner
│   │   ├── worker/
│   │   │   ├── celery_app.py                   # Celery + Redis (24h visibility)
│   │   │   ├── orchestrator.py                 # 16단계 Job 파이프라인, Direct 1-Pass / 2-Stage Cutover, 보호그룹 연동
│   │   │   ├── image_migration.py              # VHDX/VMDK/OVA 독립 이미지 마이그레이션 워커
│   │   │   ├── adapters/{linux,windows}/       # SSH Sparse/LVM/FS_FREEZE, WindowsPowerShellExecutor/VSS/Disk2vhd
│   │   │   ├── conversion/
│   │   │   │   ├── qemu_img.py                 # QCOW2 압축 변환, check, compare, 오프라인 축소 연동
│   │   │   │   └── disk_shrink.py              # >=300 GiB NTFS/ext4 스테이징 오프라인 자동 축소 (used + 30%)
│   │   │   └── harvester/client.py             # 다중 클러스터 라우팅, URL Download 우선/직접 업로드, Longhorn SHA-512 호환
│   │   └── api/v1/                             # sources, migration_plans, mapping_profiles, protection_groups, image_migrations, jobs, targets, cutover, settings
│   └── tests/                                  # pytest 단위/통합 테스트 스위트
├── frontend/                                   # Vue.js 3 + Vite (Infinitystack UI v3.0 & KRDS ERRORS: 0)
│   ├── src/
│   │   ├── App.vue
│   │   └── components/                         # ProtectionGroupsView, ImageMigrationView, SearchableSelect, BrandLogo 등
│   └── dist/                                   # 폐쇄망 프로덕션 번들
├── docker-compose.yml                          # p2v-postgres, p2v-redis, p2v-api, p2v-worker (NBD), p2v-frontend
└── start_local.sh                              # 로컬/폐쇄망 즉시 빌드 및 실행 스크립트
```

---

## 3. 실행 및 테스트 방법

### A. 백엔드 단위/통합 테스트 실행
```bash
cd /home/ubuntu/p2v-migration/glidestack/backend
PYTHONPATH=. /home/ubuntu/venv/bin/pytest -q tests/test_disk_shrink.py tests/test_protection_groups_and_bulk_plans.py tests/test_windows_powershell_executor.py tests/test_windows_async_capture.py
```

### B. KRDS 접근성 감사 및 프론트엔드 빌드
```bash
python3 .agents/skills/krds-a11y-audit/scripts/check_krds.py frontend
cd frontend && npm run build
```

### C. Docker Compose 배포 (PostgreSQL 16 + Redis 7 + FastAPI + Celery Worker + Nginx/Vue 3)
```bash
# 1) 오프라인 디스크 축소용 호스트 NBD 커널 모듈 로드 (최초 1회)
sudo modprobe nbd max_part=16
echo "nbd" | sudo tee /etc/modules-load.d/nbd.conf
echo "options nbd max_part=16" | sudo tee /etc/modprobe.d/nbd.conf

# 2) 컨테이너 빌드 및 기동
docker compose up --build -d
```
