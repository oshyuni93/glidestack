# GlideStack P2V Migration Platform (Infinitystack Harvester v1.8.2)

기존 물리·가상 서버(Linux / Windows)의 운영체제와 내부 디스크를 **Infinitystack (Custom SUSE Harvester v1.8.2)** 가상머신으로 온라인 복제·변환·전환(Cutover)하는 웹 기반 마이그레이션 관리 플랫폼입니다.

---

## 0. 문서 버전 관리 (Document Index)

| 문서 종류 | 최신 버전 | 최종 갱신일 | 이전 보관 버전 |
|---|---|---|---|
| **제품 요구사항 정의서 (PRD)** | **[P2V_Migration_Platform_PRD_v1.3.md](./P2V_Migration_Platform_PRD_v1.3.md)** | 2026-12-07 | `P2V_Migration_Platform_PRD_v1.1.md`, `P2V_Migration_Platform_PRD_v1.2.md` |
| **상세 설계서 (Detailed Design)** | **[P2V_Detailed_Design_v1.2.md](./P2V_Detailed_Design_v1.2.md)** | 2026-12-07 | `P2V_Detailed_Design_v1.0.md`, `P2V_Detailed_Design_v1.1.md` |
| **사용자 매뉴얼 (User Manual)** | **[USER_MANUAL.md](./USER_MANUAL.md)** (v1.3) | 2026-12-07 | `USER_MANUAL_v1.2.md` |

---

## 1. 아키텍처 및 프로젝트 구조

PRD v1.3 및 Detailed Design v1.2의 핵심 설계 원칙에 따라 **Control Plane(FastAPI + PostgreSQL + Transactional Outbox)**과 **Execution Plane(Python Worker + OS Capture Adapters + `qemu-img` + Harvester Adapter + Optional Rust gRPC Engine)**을 명확히 분리하여 구현했습니다.

```text
glidestack/
├── proto/
│   └── p2v_replication_v1.proto       # Phase 3 Rust Replication Engine gRPC v1 계약
├── backend/
│   ├── app/
│   │   ├── core/
│   │   │   ├── config.py              # 실행 모드(simulation/production), DB, Redis, Harvester 설정
│   │   │   ├── database.py            # SQLAlchemy 2.0 (PostgreSQL & SQLite 폴백 지원)
│   │   │   └── security.py            # JWT, 5종 RBAC 권한 통제, Credential 암호화, 로그 Secret 마스킹
│   │   ├── models/
│   │   │   └── entities.py            # PRD Section 13.1 전체 20개 테이블 + Idempotency 모델
│   │   ├── schemas/
│   │   │   └── api_schemas.py         # REST API 스키마 및 WorkerTaskMessage v1.0 규격
│   │   ├── services/
│   │   │   ├── audit.py               # 감사 로그 및 PRD Section 16.2 구조화 작업 로그 기록
│   │   │   ├── idempotency.py         # Idempotency-Key 중복 실행 방지
│   │   │   └── outbox.py              # Transactional Outbox 발행 및 Worker 디스패처
│   │   ├── worker/
│   │   │   ├── celery_app.py          # Celery + Redis Task 엔트리포인트
│   │   │   ├── orchestrator.py        # 13단계 Job 파이프라인, Checkpoint/Resume, 14단계 Cutover/Rollback
│   │   │   ├── adapters/
│   │   │   │   ├── base.py            # 공통 CaptureAdapter 추상 계약
│   │   │   │   ├── linux/             # SSH Discovery, LVM/FS Snapshot, COW Overflow 감시, dm-era CBT
│   │   │   │   └── windows/           # WinRM/PowerShell Discovery, VSS Writer 검증, Disk2vhd/CBT 분리
│   │   │   ├── conversion/
│   │   │   │   └── qemu_img.py        # 안정된 Snapshot 전용 변환, .tmp.qcow2 원자적 전환 및 Checksum 검증
│   │   │   ├── engine/
│   │   │   │   └── base.py            # ReplicationEngine 인터페이스 (Python MVP 및 Rust gRPC v1 스텁)
│   │   │   └── harvester/
│   │   │       └── client.py          # Harvester v1.8.2 VirtualMachineImage(URL Import) 및 KubeVirt VM 생성
│   │   ├── api/v1/                    # /api/v1/{sources,migration-plans,jobs,targets,cutover,dashboard}
│   │   ├── seed.py                    # 초기 RBAC 계정 및 Linux/Windows 샘플 시나리오 시드 데이터
│   │   └── main.py                    # FastAPI 애플리케이션 엔트리포인트
│   └── tests/
│       └── test_p2v_platform.py       # 단위 및 통합 테스트 스위트
├── frontend/                          # Vue.js 3 + Vite (PRD Section 3.3.A 전체 12개 화면)
│   ├── src/
│   │   ├── api.js
│   │   ├── App.vue
│   │   ├── main.js
│   │   └── style.css
│   └── package.json
├── docker-compose.yml                 # p2v-postgres, p2v-redis, p2v-api, p2v-worker, p2v-frontend
└── start_local.sh                     # 로컬/폐쇄망 즉시 빌드 및 실행 스크립트
```

---

## 2. 실행 및 테스트 방법

### A. 백엔드 단위/통합 테스트 실행
```bash
cd /home/ubuntu/glidestack/backend
PYTHONPATH=. /home/ubuntu/venv/bin/pytest -v
```

### B. 로컬 즉시 실행 (SQLite + 내장 Worker + Vue 3 프로덕션 번들 통합 서빙)
```bash
bash /home/ubuntu/glidestack/start_local.sh
```
- 실행 후 브라우저에서 `http://localhost:8000` (API 문서: `http://localhost:8000/docs`)로 접속할 수 있습니다.
- 별도로 Vite 개발 서버를 띄우려면 `cd frontend && ./node_modules/.bin/vite --host 0.0.0.0 --port 5173`으로 실행할 수 있습니다.

### C. Docker Compose 배포 (PostgreSQL 16 + Redis 7 + FastAPI + Celery Worker + Nginx/Vue 3)
```bash
docker compose up --build -d
```

