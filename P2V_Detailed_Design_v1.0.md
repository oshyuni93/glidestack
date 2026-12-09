# P2V Migration Platform
# 상세 설계서 (Software Detailed Design)

| 항목 | 내용 |
|---|---|
| 문서 버전 | 1.0 |
| 상위 요구사항 | P2V Migration Platform PRD v1.1 |
| 대상 플랫폼 | Infinitystack (Custom SUSE Harvester v1.8.2) |
| Frontend | Vue.js 3 |
| Backend | Python FastAPI |
| Database | PostgreSQL |
| Task Queue | Celery + Redis |
| Migration Worker | Python |
| Disk Conversion | qemu-img |
| OS Capture | Linux Adapter / Windows Adapter |
| Optional Engine | Rust Replication Engine |
| 배포 환경 | 폐쇄망 |
| 문서 목적 | 개발 및 구현 기준 정의 |

---

# 1. 상세 설계 범위

## 1.1 시스템 목표

본 시스템은 물리 서버의 OS와 내부 디스크를 Infinitystack 기반 VM으로 이전하기 위한 P2V 마이그레이션 관리 플랫폼이다.

상세 설계의 핵심은 다음과 같다.

1. 원본 서버를 등록하고 OS 및 디스크 구성을 자동 수집한다.
2. 원본 서비스 운영 중 Snapshot 기반 초기 디스크 복제를 수행한다.
3. 검증된 변경 블록 추적 방식이 있는 경우 증분 복제를 수행한다.
4. 최종 Cutover 시점에 원본 쓰기를 중지하고 마지막 변경 데이터를 동기화한다.
5. 안정적으로 확보된 디스크 이미지에 qemu-img를 실행해 QCOW2로 변환한다.
6. Infinitystack에 이미지를 등록하고 VM을 생성한다.
7. 부팅 및 서비스 검증 결과를 기록한다.

## 1.2 설계상 제한사항

다음은 구현 전에 반드시 구분해야 한다.

| 항목 | 설계 기준 |
|---|---|
| 온라인 초기 복제 | Snapshot을 이용한 초기 복제 |
| 무중단 Cutover | 보장하지 않음 |
| 증분 복제 | 검증된 CBT 또는 Snapshot Difference 필요 |
| Linux LVM Snapshot | Snapshot 기능이며 CBT 자체가 아님 |
| Windows VSS | 특정 시점 Snapshot 프레임워크 |
| Disk2vhd | Windows 초기 캡처 도구 |
| qemu-img | 디스크 이미지 변환 도구 |
| Rust | 성능 병목 확인 후 선택 도입 |
| 구형 OS | 별도 호환성 검증 필요 |

**중요한 설계 결정:** 증분 복제 기능을 구현하기 전에는 원본 디스크의 변경 사항을 신뢰성 있게 추적할 수 있는 기술을 먼저 선정해야 한다. 단순히 Snapshot을 생성할 수 있다는 이유만으로 증분 복제가 가능하다고 판단하지 않는다.

---

# 2. 전체 시스템 구성

## 2.1 논리 아키텍처

```mermaid
flowchart TB
    USER[Administrator / Operator]

    subgraph UI["Frontend"]
        VUE[Vue.js 3]
    end

    subgraph CONTROL["Control Plane"]
        API[FastAPI]
        AUTH[Authentication / RBAC]
        DB[(PostgreSQL)]
        REDIS[(Redis)]
        AUDIT[Audit Service]
    end

    subgraph EXEC["Execution Plane"]
        WORKER[Python Worker]
        DISCOVERY[Discovery Adapter]
        SNAPSHOT[Snapshot Adapter]
        REPLICATION[Replication Adapter]
        CONVERT[qemu-img]
        HARVESTER[Harvester Adapter]
    end

    subgraph SOURCE["Source Infrastructure"]
        LINUX[Linux Server]
        WINDOWS[Windows Server]
    end

    subgraph DATA["Data Storage"]
        STAGING[Migration Staging Storage]
        IMAGE[Converted QCOW2]
    end

    subgraph TARGET["Infinitystack"]
        VMI[VirtualMachineImage]
        VM[VirtualMachine]
        LH[Longhorn Storage]
    end

    subgraph OPTIONAL["Optional"]
        RUST[Rust Replication Engine]
    end

    USER --> VUE
    VUE --> API
    API --> AUTH
    API --> DB
    API --> AUDIT
    API --> REDIS
    REDIS --> WORKER

    WORKER --> DISCOVERY
    WORKER --> SNAPSHOT
    WORKER --> REPLICATION
    WORKER --> CONVERT
    WORKER --> HARVESTER

    DISCOVERY --> LINUX
    DISCOVERY --> WINDOWS
    SNAPSHOT --> LINUX
    SNAPSHOT --> WINDOWS

    REPLICATION --> STAGING
    CONVERT --> IMAGE
    STAGING --> CONVERT

    WORKER -. optional .-> RUST
    HARVESTER --> VMI
    VMI --> LH
    HARVESTER --> VM
```

## 2.2 서비스별 책임

| 컴포넌트 | 책임 | 구현 기술 |
|---|---|---|
| Frontend | 사용자 화면 및 작업 제어 | Vue.js 3 |
| API Server | 인증, 정책, REST API | FastAPI |
| Database | 사용자 및 마이그레이션 이력 | PostgreSQL |
| Message Broker | 비동기 작업 전달 | Redis |
| Worker | 실제 작업 실행 | Python |
| Discovery Adapter | OS 및 디스크 정보 수집 | Python / PowerShell |
| Snapshot Adapter | 원본 Snapshot 관리 | OS별 Adapter |
| Replication Adapter | 데이터 복제 | Python MVP |
| Conversion Adapter | 디스크 포맷 변환 | qemu-img |
| Harvester Adapter | 이미지 및 VM 관리 | Kubernetes API |
| Rust Engine | 고속 데이터 처리 | Rust / Tokio / gRPC |
| Staging Storage | 임시 이미지 저장 | 전용 파일시스템 또는 공유 스토리지 |

## 2.3 실행 영역 분리

Control Plane과 Execution Plane은 별도로 배포할 수 있어야 한다.

**Control Plane**
- API 요청 처리
- DB 데이터 관리
- 사용자 권한 검증
- Job 생성 및 상태 관리
- Worker 작업 지시

**Execution Plane**
- 원본 서버 연결
- Snapshot 생성
- 디스크 복제
- 이미지 변환
- Harvester 리소스 생성

대용량 데이터가 FastAPI를 통과하지 않도록 한다.

---

# 3. 물리 배포 설계

## 3.1 MVP 배포 구성

초기 배포는 다음과 같이 구성한다.

| 서버/VM | 서비스 | 권장 구성 |
|---|---|---|
| p2v-management | FastAPI, Vue, PostgreSQL, Redis | 4~8 vCPU, RAM 16GB |
| p2v-worker-01 | Python Worker, qemu-img | 8 vCPU 이상, RAM 16GB 이상 |
| p2v-staging | 임시 이미지 저장 | 디스크 용량은 복제 대상 기준 산정 |
| Infinitystack | Harvester API, Longhorn | 기존 플랫폼 |

위 사양은 초기 배포 기준 제안이며 확정된 최소 요구사항은 아니다.

Worker는 CPU보다 디스크 I/O, 네트워크 대역폭, 임시 저장 공간이 병목이 될 수 있다. 실제 동시 작업 수와 원본 디스크 용량을 기준으로 산정해야 한다.

## 3.2 디렉터리 구조

Linux Worker 기준:

```text
/opt/p2v/
├── app/
│   ├── api/
│   ├── worker/
│   ├── adapters/
│   │   ├── linux/
│   │   ├── windows/
│   │   ├── harvester/
│   │   └── replication/
│   ├── models/
│   └── schemas/
├── config/
│   ├── application.yaml
│   └── logging.yaml
├── bin/
│   ├── qemu-img
│   └── agents/
├── data/
│   ├── jobs/
│   ├── staging/
│   ├── converted/
│   └── quarantine/
├── logs/
└── certificates/
```

작업별 데이터는 Job ID로 분리한다.

```text
/opt/p2v/data/jobs/{job_id}/
├── discovery/
├── snapshots/
├── initial-copy/
├── incremental/
├── converted/
├── validation/
└── manifest.json
```

임시 파일은 작업 상태와 보존 정책에 따라 정리한다. 실패한 작업의 Snapshot 및 이미지 파일은 운영자 확인 없이 자동 삭제하지 않는다.

## 3.3 컨테이너 구성

MVP의 컨테이너 구성 예시:

```text
p2v-frontend
p2v-api
p2v-worker
p2v-postgres
p2v-redis
p2v-nginx
```

qemu-img는 Worker 컨테이너에 포함하거나 별도 실행 환경으로 제공한다.

Worker 컨테이너에는 다음 권한을 최소한으로 부여한다.

- 필요한 임시 저장소 접근
- 원본 서버 연결
- Harvester API 연결
- qemu-img 실행
- 작업 로그 기록

Host 전체 Root 권한이나 불필요한 Privileged Container는 사용하지 않는다.

---

# 4. 네트워크 및 통신 설계

## 4.1 네트워크 흐름

```mermaid
flowchart LR
    BROWSER[Administrator Browser]
    API[P2V API]
    DB[(PostgreSQL)]
    REDIS[(Redis)]
    WORKER[P2V Worker]
    LINUX[Linux Source]
    WIN[Windows Source]
    HCI[Infinitystack API]
    STORE[Staging Storage]

    BROWSER -->|HTTPS| API
    API -->|TLS| DB
    API -->|Broker Connection| REDIS
    REDIS --> WORKER
    WORKER -->|SSH or Agent TLS| LINUX
    WORKER -->|WinRM HTTPS or Agent TLS| WIN
    WORKER -->|HTTPS / Kubernetes API| HCI
    WORKER -->|Storage Protocol| STORE
```

## 4.2 포트 정책

아래 포트는 일반적인 기본값이다. 실제 운영에서는 설치된 서비스의 설정을 기준으로 확정한다.

| 출발지 | 목적지 | 포트 | 목적 |
|---|---|---:|---|
| Browser | P2V API | 443 | HTTPS |
| API | PostgreSQL | 5432 | DB |
| API | Redis | 6379 | Broker |
| Worker | Redis | 6379 | Task 수신 |
| Worker | Linux | 22 | SSH |
| Worker | Windows | 5986 | WinRM HTTPS |
| Worker | Infinitystack | 443 | Kubernetes API |
| Worker | Staging | 환경별 | 데이터 저장 |
| Worker | Rust Engine | 환경별 | gRPC |

Redis와 PostgreSQL은 외부 사용자 네트워크에서 접근할 수 없도록 제한한다.

원본 Windows 서버의 WinRM 사용이 어렵다면 서명된 Agent를 설치하는 방식을 별도 검토한다.

## 4.3 데이터 전송 원칙

- 디스크 데이터는 Worker와 Staging Storage 사이에서 전송한다.
- FastAPI는 이미지 파일을 중계하지 않는다.
- 대용량 데이터 전송은 재개 가능한 방식으로 구현한다.
- 네트워크 오류 발생 시 마지막 검증된 Checkpoint를 기준으로 재개한다.
- 모든 데이터 전송은 Job ID와 Source Disk ID를 연결한다.

---

# 5. Frontend 상세 설계

## 5.1 메뉴 구조

```text
Dashboard
├── Overview
├── Source Servers
│   ├── Server List
│   ├── Add Server
│   ├── Discovery
│   └── Disk Inventory
├── Migration Plans
│   ├── Plan List
│   ├── Create Plan
│   └── Precheck Result
├── Migration Jobs
│   ├── Job List
│   ├── Job Detail
│   ├── Progress
│   ├── Logs
│   └── Checkpoints
├── Target Infrastructure
│   ├── Harvester Images
│   ├── Virtual Machines
│   └── VM Validation
├── Cutover
│   ├── Cutover Approval
│   ├── Execution
│   └── Result
└── Administration
    ├── Users
    ├── Roles
    ├── Credentials
    ├── Workers
    └── Settings
```

## 5.2 Dashboard

표시 항목:

- 등록된 원본 서버 수
- OS별 서버 수
- 진행 중인 Migration Job
- 성공 및 실패 Job
- 전체 복제 용량
- 평균 복제 속도
- Worker 상태
- Staging Storage 사용량
- Harvester 이미지 등록 현황
- VM 검증 결과

## 5.3 Source Server 화면

수집 항목:

| 항목 | 설명 |
|---|---|
| Hostname | 원본 서버 이름 |
| IP Address | 관리 IP |
| OS Type | Linux / Windows |
| OS Version | 배포판 또는 Windows 버전 |
| CPU | CPU 정보 |
| Memory | 메모리 |
| Firmware | BIOS / UEFI |
| Disk Count | 디스크 수 |
| Disk Size | 디스크 용량 |
| Partition | 파티션 구성 |
| Filesystem | 파일시스템 |
| Snapshot Support | Snapshot 가능 여부 |
| Replication Support | 증분 복제 가능 여부 |

## 5.4 Migration Wizard

단계별 UI:

1. Source Server 선택
2. Discovery 결과 확인
3. 대상 디스크 선택
4. Snapshot 및 복제 가능성 확인
5. Target VM 설정
6. Disk Bus 및 Boot 설정
7. Precheck 실행
8. Migration Plan 저장
9. Migration 실행

사용자가 선택한 디스크가 부팅에 필요한 EFI/System Reserved/Boot 파티션을 포함하지 않으면 경고한다.

시스템 디스크를 여러 개로 구성한 서버는 디스크 간 일관성 확보 방식을 별도로 확인한다.

## 5.5 Job Detail 화면

표시 항목:

- Job ID
- Source Server
- Target VM
- 현재 단계
- 전체 진행률
- 처리된 데이터 크기
- 전체 데이터 크기
- 평균 전송 속도
- 예상 잔여 시간
- 최근 Checkpoint
- 최근 오류
- Worker ID
- Snapshot 상태

Progress는 Worker가 보고한 값과 DB에 저장된 상태를 기준으로 표시한다. 단순히 경과 시간으로 진행률을 계산하지 않는다.

---

# 6. Backend 상세 설계

## 6.1 FastAPI 모듈 구조

```text
backend/
├── app/
│   ├── main.py
│   ├── core/
│   │   ├── config.py
│   │   ├── security.py
│   │   ├── permissions.py
│   │   └── logging.py
│   ├── api/
│   │   └── v1/
│   │       ├── auth.py
│   │       ├── sources.py
│   │       ├── discovery.py
│   │       ├── migration_plans.py
│   │       ├── jobs.py
│   │       ├── images.py
│   │       ├── virtual_machines.py
│   │       └── cutover.py
│   ├── models/
│   ├── schemas/
│   ├── repositories/
│   ├── services/
│   ├── tasks/
│   ├── adapters/
│   │   ├── linux.py
│   │   ├── windows.py
│   │   ├── harvester.py
│   │   └── replication.py
│   └── db/
│       ├── session.py
│       └── migrations/
└── tests/
```

## 6.2 Layer 구조

| Layer | 책임 |
|---|---|
| API Router | HTTP 요청 및 응답 |
| Schema | Request/Response 검증 |
| Service | 업무 로직 |
| Repository | DB 조회 및 저장 |
| Task | 비동기 작업 실행 |
| Adapter | 외부 시스템 연동 |
| Model | DB Entity |

Router 내부에서 qemu-img나 SSH 명령을 직접 실행하지 않는다.

## 6.3 작업 실행 구조

```mermaid
sequenceDiagram
    participant UI as Vue UI
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Q as Redis Queue
    participant W as Python Worker
    participant S as Source Server

    UI->>API: POST /migration-plans/{id}/execute
    API->>DB: Job 생성
    API->>Q: Task 등록
    API-->>UI: 202 Accepted + Job ID
    Q->>W: Task 전달
    W->>DB: Job 상태 갱신
    W->>S: Snapshot / Copy 요청
    S-->>W: 결과
    W->>DB: Progress / Checkpoint 저장
    UI->>API: GET /jobs/{id}
    API-->>UI: Job 상태
```

## 6.4 Task 처리 원칙

- Task는 Job ID를 입력으로 받는다.
- Task가 실행될 때 DB에서 현재 Job 상태를 재확인한다.
- 같은 Job의 동일 단계가 중복 실행되지 않도록 DB Lock 또는 Lease를 사용한다.
- 장시간 작업의 상태는 PostgreSQL에 저장한다.
- Redis 메시지는 작업 전달 수단으로만 취급한다.
- Worker가 재시작되어도 DB를 기준으로 복구한다.

## 6.5 Worker 동시 실행 제어

각 Job에 실행 Lease를 둔다.

예시 필드:

```text
job_id
worker_id
lease_token
lease_expires_at
heartbeat_at
```

Worker는 주기적으로 Heartbeat를 갱신한다.

Lease가 만료된 경우 다른 Worker가 Job을 인수할 수 있지만, 기존 Worker가 실제로 종료되었는지 확인해야 한다. 특히 원본 Snapshot 생성이나 대상 디스크 쓰기 작업은 중복 실행되지 않도록 fencing 또는 단계별 멱등성 검증을 적용한다.

---

# 7. 데이터베이스 상세 설계

## 7.1 Entity 관계

```mermaid
erDiagram
    USERS ||--o{ AUDIT_LOGS : creates
    USERS ||--o{ USER_ROLES : has
    ROLES ||--o{ USER_ROLES : assigned
    SOURCE_SERVERS ||--o{ SOURCE_DISKS : contains
    SOURCE_SERVERS ||--o{ MIGRATION_PLANS : used_by
    MIGRATION_PLANS ||--o{ MIGRATION_JOBS : creates
    MIGRATION_JOBS ||--o{ SNAPSHOTS : creates
    MIGRATION_JOBS ||--o{ REPLICATION_SESSIONS : owns
    MIGRATION_JOBS ||--o{ CHECKPOINTS : stores
    MIGRATION_JOBS ||--o{ DISK_IMAGES : produces
    MIGRATION_JOBS ||--o{ TARGET_VMS : provisions
    MIGRATION_JOBS ||--o{ JOB_EVENTS : records
    MIGRATION_JOBS ||--o{ VALIDATION_RESULTS : validates
```

## 7.2 주요 테이블

### source_servers

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| name | VARCHAR(128) | 서버 이름 |
| hostname | VARCHAR(255) | Hostname |
| address | INET 또는 VARCHAR | IP |
| os_type | VARCHAR(32) | Linux/Windows |
| os_version | VARCHAR(128) | OS Version |
| architecture | VARCHAR(32) | x86_64 등 |
| firmware_type | VARCHAR(16) | BIOS/UEFI |
| status | VARCHAR(32) | 상태 |
| credential_ref | UUID | Credential 참조 |
| created_at | TIMESTAMPTZ | 생성 시각 |

### source_disks

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| source_id | UUID | Source FK |
| device_name | VARCHAR(128) | 장치명 |
| serial_number | VARCHAR(128) | Serial |
| size_bytes | BIGINT | 용량 |
| sector_size | INTEGER | Sector Size |
| partition_table | VARCHAR(16) | GPT/MBR |
| boot_disk | BOOLEAN | 부팅 디스크 |
| bus_type | VARCHAR(32) | SATA/SCSI/NVMe |
| metadata | JSONB | 추가 정보 |

### migration_plans

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| source_id | UUID | Source FK |
| name | VARCHAR(255) | Plan 이름 |
| target_namespace | VARCHAR(128) | 대상 Namespace |
| target_vm_name | VARCHAR(128) | 대상 VM |
| target_cpu | INTEGER | vCPU |
| target_memory_mib | BIGINT | 메모리 |
| consistency_policy | JSONB | 일관성 정책 |
| disk_mapping | JSONB | 디스크 매핑 |
| status | VARCHAR(32) | 상태 |
| created_by | UUID | 생성 사용자 |

### migration_jobs

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| plan_id | UUID | Plan FK |
| state | VARCHAR(32) | Job 상태 |
| current_stage | VARCHAR(32) | 현재 단계 |
| progress_percent | NUMERIC(5,2) | 진행률 |
| bytes_total | BIGINT | 전체 크기 |
| bytes_completed | BIGINT | 완료 크기 |
| worker_id | VARCHAR(128) | Worker |
| retry_count | INTEGER | 재시도 횟수 |
| idempotency_key | VARCHAR(128) | 중복 방지 키 |
| error_code | VARCHAR(64) | 오류 코드 |
| error_message | TEXT | 오류 메시지 |
| created_at | TIMESTAMPTZ | 생성 |
| started_at | TIMESTAMPTZ | 시작 |
| completed_at | TIMESTAMPTZ | 완료 |

### snapshots

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| job_id | UUID | Job FK |
| source_disk_id | UUID | Source Disk |
| snapshot_provider | VARCHAR(64) | LVM/VSS/기타 |
| snapshot_ref | TEXT | 원본 Snapshot ID |
| consistency_level | VARCHAR(32) | Crash/Filesystem/Application |
| status | VARCHAR(32) | 상태 |
| created_at | TIMESTAMPTZ | 생성 |
| expires_at | TIMESTAMPTZ | 만료 예정 |

### checkpoints

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| job_id | UUID | Job FK |
| disk_id | UUID | Disk FK |
| generation | BIGINT | 복제 세대 |
| snapshot_ref | TEXT | Snapshot ID |
| completed_offset | BIGINT | 완료 Offset |
| block_map_ref | TEXT | Block Map 위치 |
| checksum_algorithm | VARCHAR(32) | SHA-256 등 |
| checksum | VARCHAR(128) | 검증값 |
| verified | BOOLEAN | 검증 여부 |
| created_at | TIMESTAMPTZ | 생성 |

### disk_images

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| job_id | UUID | Job FK |
| source_disk_id | UUID | 원본 디스크 |
| format | VARCHAR(16) | qcow2 |
| storage_path | TEXT | 파일 경로 |
| virtual_size_bytes | BIGINT | 가상 크기 |
| actual_size_bytes | BIGINT | 실제 크기 |
| checksum | VARCHAR(128) | SHA-256 |
| conversion_status | VARCHAR(32) | 상태 |

### target_vms

| 컬럼 | 타입 | 설명 |
|---|---|---|
| id | UUID | PK |
| job_id | UUID | Job FK |
| namespace | VARCHAR(128) | Namespace |
| vm_name | VARCHAR(128) | VM 이름 |
| vm_uid | VARCHAR(128) | Kubernetes UID |
| image_ref | VARCHAR(255) | Image 참조 |
| vm_state | VARCHAR(32) | VM 상태 |
| boot_validation | VARCHAR(32) | 검증 상태 |

## 7.3 DB 설계 원칙

- 모든 주요 테이블은 UUID 기반 식별자를 사용한다.
- Job 상태 변경은 별도 Job Event로 기록한다.
- 작업 로그와 감사 로그는 분리한다.
- JSONB는 OS별 Discovery 결과 등 구조가 유동적인 정보에 사용한다.
- 중요한 상태값과 참조 관계는 일반 컬럼 및 FK로 관리한다.
- DB Schema 변경은 Alembic Migration으로 관리한다.
- DB 백업과 복구 절차를 별도 운영 문서로 제공한다.

---

# 8. REST API 상세 계약

## 8.1 공통 규칙

Base URL:

```text
/api/v1
```

공통 헤더:

```http
Authorization: Bearer <access_token>
Content-Type: application/json
X-Request-ID: <uuid>
```

Job 생성 요청:

```http
Idempotency-Key: <unique-key>
```

응답은 JSON 형식으로 통일한다.

오류 응답 예시:

```json
{
  "error": {
    "code": "SOURCE_CONNECTION_FAILED",
    "message": "Unable to connect to source server",
    "request_id": "request-uuid",
    "retryable": true
  }
}
```

## 8.2 Source API

| Method | Endpoint | 설명 |
|---|---|---|
| POST | /sources | 서버 등록 |
| GET | /sources | 서버 목록 |
| GET | /sources/{id} | 서버 상세 |
| PATCH | /sources/{id} | 서버 수정 |
| DELETE | /sources/{id} | 서버 삭제 |
| POST | /sources/{id}/discovery | Discovery 실행 |
| GET | /sources/{id}/discovery/latest | 최근 결과 |
| GET | /sources/{id}/disks | 디스크 목록 |

서버 등록 예시:

```json
{
  "name": "legacy-linux-01",
  "address": "192.168.10.21",
  "os_type": "linux",
  "connection": {
    "method": "ssh",
    "port": 22,
    "credential_ref": "credential-uuid"
  }
}
```

## 8.3 Migration Plan API

| Method | Endpoint | 설명 |
|---|---|---|
| POST | /migration-plans | Plan 생성 |
| GET | /migration-plans | Plan 목록 |
| GET | /migration-plans/{id} | Plan 상세 |
| PATCH | /migration-plans/{id} | Plan 변경 |
| POST | /migration-plans/{id}/precheck | 사전 검증 |
| POST | /migration-plans/{id}/execute | Job 생성 |

## 8.4 Job API

| Method | Endpoint | 설명 |
|---|---|---|
| GET | /jobs | Job 목록 |
| GET | /jobs/{id} | Job 상세 |
| GET | /jobs/{id}/events | 상태 이력 |
| GET | /jobs/{id}/logs | 로그 |
| GET | /jobs/{id}/checkpoints | Checkpoint |
| POST | /jobs/{id}/pause | 일시 중지 |
| POST | /jobs/{id}/resume | 재개 |
| POST | /jobs/{id}/cancel | 취소 |
| POST | /jobs/{id}/retry | 재시도 |

## 8.5 Cutover API

| Method | Endpoint | 설명 |
|---|---|---|
| POST | /jobs/{id}/cutover/prepare | 사전 검증 |
| POST | /jobs/{id}/cutover/approve | 승인 |
| POST | /jobs/{id}/cutover/execute | 실행 |
| GET | /jobs/{id}/cutover/status | 상태 |
| POST | /jobs/{id}/cutover/abort | 중단 |

Cutover 실행은 별도 권한을 요구하고, 승인 사용자와 실행 사용자를 기록한다.

## 8.6 Job 생성 예시

요청:

```http
POST /api/v1/migration-plans/{plan_id}/execute
Idempotency-Key: 2b7f...
```

응답:

```http
HTTP/1.1 202 Accepted
```

```json
{
  "job_id": "9a2b6f0e-xxxx",
  "state": "CREATED",
  "status_url": "/api/v1/jobs/9a2b6f0e-xxxx"
}
```

## 8.7 Job 조회 예시

```json
{
  "job_id": "9a2b6f0e-xxxx",
  "state": "INITIAL_COPY",
  "current_stage": "DISK_COPY",
  "progress": {
    "bytes_total": 107374182400,
    "bytes_completed": 42949672960,
    "percent": 40.0,
    "throughput_bytes_per_sec": 104857600
  },
  "checkpoint": {
    "checkpoint_id": "checkpoint-001",
    "verified": true
  },
  "worker": {
    "id": "p2v-worker-01",
    "heartbeat": "2026-11-11T10:00:00+09:00"
  }
}
```

---

# 9. OS별 상세 캡처 설계

# 9.1 Linux Adapter

## 9.1.1 Discovery

수집 항목:

- Distribution
- Version
- Kernel
- Architecture
- CPU
- Memory
- BIOS/UEFI
- Disk Device
- Disk Serial
- Partition Table
- Filesystem
- LVM
- Mount Point
- Bootloader
- Swap
- Network Interface

주요 명령:

```bash
uname -a
cat /etc/os-release
lsblk -J -O
blkid
findmnt
pvs
vgs
lvs
fdisk -l
efibootmgr -v
```

명령 결과는 JSON 또는 정규화된 내부 Schema로 변환한다.

OS에 따라 명령이 존재하지 않을 수 있으므로 명령 실패를 전체 Discovery 실패로 처리하지 않는다. 필수 정보와 선택 정보를 구분한다.

## 9.1.2 Linux Snapshot

Snapshot 방식은 원본 서버의 디스크 구성에 따라 선택한다.

| 환경 | 캡처 방식 | 비고 |
|---|---|---|
| LVM | LVM Snapshot | Snapshot COW 공간 관리 |
| Btrfs | Subvolume Snapshot | 파일시스템 단위 |
| ZFS | ZFS Snapshot | Dataset 단위 |
| 일반 파티션 | 별도 Agent 또는 백업 도구 | Snapshot 기능 확인 필요 |
| RAID | 구성에 따라 결정 | Controller 지원 확인 |

LVM 예시:

```bash
lvcreate \
  --snapshot \
  --name p2v_snapshot \
  --size 20G \
  /dev/vg_data/lv_data
```

위 명령은 예시일 뿐이다. 실제 Snapshot 크기는 원본 데이터의 변경률과 복제 소요 시간을 기준으로 산정한다.

Snapshot 사용 중 변경 데이터가 Snapshot 공간을 초과하면 Snapshot이 무효화될 수 있다. Worker는 Snapshot 사용량을 주기적으로 확인해야 한다.

다중 파일시스템 또는 다중 LV가 하나의 애플리케이션 데이터를 구성하는 경우 개별 Snapshot을 순차 생성하는 것만으로 동일 시점의 일관성이 보장되지 않는다. 애플리케이션 정지, Freeze 또는 스토리지의 일관된 Snapshot Set 기능을 검토해야 한다.

## 9.1.3 Linux 데이터 복제

초기 복제:

1. Snapshot 생성
2. Snapshot 유효성 확인
3. 디스크 또는 볼륨 읽기
4. Staging Storage로 전송
5. Checksum 생성
6. Checkpoint 저장
7. 원본 Snapshot 유지

증분 복제:

1. 변경 블록 추적 메커니즘 확인
2. 변경 블록 목록 생성
3. 변경 블록 읽기
4. 대상 복제본에 반영
5. Checksum 확인
6. Checkpoint 저장

LVM Snapshot 자체를 CBT로 간주하지 않는다.

변경 블록 추적 방식이 준비되지 않은 Linux 서버는 증분 복제 지원 상태로 표시하지 않는다.

---

# 9.2 Windows Adapter

## 9.2.1 Discovery

수집 정보:

- Windows Edition
- Windows Version
- Build Number
- Architecture
- CPU
- Memory
- BIOS/UEFI
- Disk
- Partition
- GPT/MBR
- EFI System Partition
- System Reserved Partition
- Volume
- Dynamic Disk
- BitLocker
- VSS Writer 상태

PowerShell 예시:

```powershell
Get-ComputerInfo
Get-Disk
Get-Partition
Get-Volume
Get-CimInstance Win32_OperatingSystem
vssadmin list writers
vssadmin list providers
```

## 9.2.2 VSS Snapshot

VSS는 다음 요소로 구성된다.

- Requester
- Writer
- Provider
- VSS Service

애플리케이션이 VSS Writer를 제공하면 Snapshot 전에 애플리케이션 데이터 Flush 및 트랜잭션 정리 등의 작업을 수행할 수 있다.

시스템은 VSS Snapshot 결과를 다음과 같이 분류한다.

| 상태 | 처리 |
|---|---|
| Writer 정상 | 정책에 따라 Application-consistent 판정 |
| Writer 일부 실패 | 영향 범위 확인 및 경고 |
| Writer 오류 | 정책에 따라 중단 또는 Crash-consistent |
| Snapshot 실패 | 작업 실패 |
| Snapshot 성공 | Snapshot ID와 시점 기록 |

VSS Snapshot이 성공했다고 모든 애플리케이션이 Application-consistent하다고 단정하지 않는다.

## 9.2.3 Disk2vhd 초기 캡처

Disk2vhd는 온라인 상태의 Windows 시스템에서 VSS 기반 시점 Snapshot을 활용해 VHD를 생성할 수 있다.

처리 순서:

1. Windows Discovery
2. VSS Writer 상태 확인
3. 캡처 대상 Volume 선정
4. Disk2vhd 실행
5. 생성된 VHD 확인
6. 파일 크기 및 체크섬 확인
7. Worker Staging Storage로 전송
8. qemu-img 변환

예시:

```powershell
disk2vhd.exe * D:\P2V\initial.vhd
```

실제 실행 인수와 저장 경로는 캡처 대상 및 설치된 Disk2vhd 버전으로 검증한다.

Disk2vhd는 초기 캡처 도구로 사용한다. 지속적인 CBT나 증분 복제를 제공하는 것으로 간주하지 않는다.

Microsoft 문서상 BitLocker가 활성화된 볼륨은 Disk2vhd 변환 대상에서 제한되므로 별도 사전 검증이 필요하다.

## 9.2.4 Windows 증분 복제

Windows 증분 복제는 다음 중 검증된 방식을 선정한다.

- 지원되는 CBT 드라이버
- 백업/복제 솔루션의 변경 블록 API
- VSS Snapshot Difference를 이용하는 검증된 구현
- 별도 블록 추적 Agent

단순 파일 변경 시간이나 파일 목록 비교는 시스템 디스크의 증분 복제 수단으로 사용하지 않는다.

---

# 10. 이미지 변환 설계

## 10.1 변환 입력

qemu-img의 입력은 다음 조건을 만족해야 한다.

- Snapshot 또는 독립된 이미지
- 쓰기 작업이 진행 중이지 않은 파일
- 원본 이미지 형식이 확인된 파일
- 디스크 크기 및 파티션 정보 확인 완료
- 입력 파일의 체크섬 확보

qemu-img는 실행 중인 VM이나 다른 프로세스가 사용 중인 이미지를 수정하지 않도록 해야 한다.

## 10.2 변환 명령

VHDX → QCOW2:

```bash
qemu-img convert \
  -p \
  -f vhdx \
  -O qcow2 \
  source.vhdx \
  target.qcow2
```

VMDK → QCOW2:

```bash
qemu-img convert \
  -p \
  -f vmdk \
  -O qcow2 \
  source.vmdk \
  target.qcow2
```

RAW → QCOW2:

```bash
qemu-img convert \
  -p \
  -f raw \
  -O qcow2 \
  source.raw \
  target.qcow2
```

입력 형식은 확장자만으로 결정하지 않고 Discovery 및 `qemu-img info` 결과로 확인한다.

## 10.3 변환 후 검증

```bash
qemu-img info --output=json target.qcow2
qemu-img check target.qcow2
sha256sum target.qcow2
```

검증 항목:

- 변환 종료 코드
- Virtual Size
- Actual Size
- QCOW2 Format
- Image Check 결과
- SHA-256
- 원본 디스크 크기와의 일치
- 파티션 구조

`qemu-img check`는 QCOW2 구조의 일관성을 확인하는 수단이지, Guest OS가 정상 부팅하거나 애플리케이션 데이터가 정상이라는 것을 보장하지 않는다.

## 10.4 변환 작업 실행 정책

- 변환은 Worker에서 실행한다.
- Process Timeout을 설정한다.
- 작업별 CPU 및 I/O 제한을 적용할 수 있도록 한다.
- 변환 실패 시 stderr를 Job Log에 저장한다.
- 변환 중 Worker가 종료되면 불완전한 출력 파일을 격리한다.
- 재실행 시 기존 파일을 덮어쓰지 않고 새 작업 디렉터리를 사용한다.
- 변환 완료 후 검증에 성공한 파일만 다음 단계로 전달한다.

---

# 11. Harvester 연동 상세 설계

## 11.1 연동 방식

Infinitystack v1.8.2와의 연동은 Kubernetes API 및 Harvester API를 이용한다.

주요 리소스:

- `VirtualMachineImage`
- `VirtualMachine`
- `VirtualMachineInstance`
- `PersistentVolumeClaim`
- 필요한 경우 `DataVolume`

구체적인 API 버전과 스키마는 실제 Infinitystack 클러스터에서 확인한다.

## 11.2 이미지 등록 흐름

```mermaid
sequenceDiagram
    participant W as P2V Worker
    participant S as Staging Storage
    participant H as Harvester API
    participant V as VirtualMachineImage

    W->>S: QCOW2 업로드 또는 배치
    W->>W: Checksum 확인
    W->>H: VirtualMachineImage 생성 요청
    H->>V: Image Resource 생성
    H-->>W: API 응답
    W->>H: Image 상태 조회
    H-->>W: Image Ready 상태
    W->>W: Job 상태 갱신
```

이미지 등록은 리소스 생성 요청 성공과 이미지 Import 완료를 구분한다.

이미지 Ready 상태가 확인되기 전에는 대상 VM을 생성하지 않는다.

## 11.3 폐쇄망 이미지 전달

폐쇄망에서는 다음 방식을 우선 검토한다.

**방식 A: Cluster 접근 가능한 내부 HTTP/HTTPS 저장소**

1. Worker에서 QCOW2 생성
2. 내부 Staging Storage에 업로드
3. Infinitystack 클러스터에서 접근 가능한 URL 제공
4. VirtualMachineImage 생성 시 URL 참조
5. 이미지 Import 상태 확인

**방식 B: Harvester가 지원하는 파일 업로드 경로**

Harvester UI/API가 제공하는 로컬 파일 업로드 절차를 확인하고 동일한 동작을 자동화할 수 있는지 검증한다.

내부 파일 업로드 경로를 임의로 구현하지 않는다.

Harvester v1.8 API 문서에는 VirtualMachineImage 생성 API가 정의되어 있다. 다만 이미지 바이너리 전달은 별도 업로드/Import 절차와 연결되므로 실제 설치 버전에서 검증해야 한다.

## 11.4 VM 생성

대상 VM 생성에 필요한 정보:

- Namespace
- VM Name
- CPU
- Memory
- Disk Image
- Disk Bus
- Boot Order
- Firmware
- Network
- Cloud-init 또는 Guest 초기 설정

Windows VM은 VirtIO Driver 준비 여부를 확인한다.

초기 부팅 성공률을 높이기 위해 원본 OS가 구형이거나 VirtIO 드라이버가 없는 경우 SATA 등 호환성이 높은 장치 구성을 우선 시험한다. 이후 Guest Driver 설치 및 검증을 거쳐 VirtIO 전환을 검토한다.

## 11.5 VM 검증

검증 단계:

1. VirtualMachine 리소스 생성 확인
2. VirtualMachineInstance 실행 확인
3. VM 콘솔 또는 Guest Agent 확인
4. OS 부팅 확인
5. Root/System Disk 확인
6. 네트워크 연결 확인
7. 서비스 상태 확인
8. 운영자 승인

Kubernetes 리소스가 Running이라는 사실만으로 Guest OS 및 애플리케이션이 정상이라고 판단하지 않는다.

---

# 12. Rust Replication Engine 상세 설계

## 12.1 도입 기준

Rust Engine은 MVP 필수 구성요소가 아니다.

Python Worker로 다음 성능을 측정한다.

- 블록 읽기 속도
- 블록 전송 속도
- Checksum 처리 속도
- 압축 처리 속도
- Worker CPU 사용률
- Worker Memory 사용량
- 동시 복제 작업 수

성능 목표에 미달하고 Python 구현이 병목으로 확인될 때 Rust Engine을 도입한다.

## 12.2 구성

```text
FastAPI
  |
  +-- PostgreSQL
  |
  +-- Redis / Celery
          |
          +-- Python Worker
                  |
                  +-- Replication Adapter
                          |
                          +-- Python Implementation (MVP)
                          |
                          +-- Rust gRPC Client (Optional)
                                  |
                                  +-- Rust Replication Engine
```

## 12.3 Interface

서비스 이름:

```text
p2v.replication.v1.ReplicationService
```

RPC:

| RPC | 설명 |
|---|---|
| StartReplication | 복제 시작 |
| GetStatus | 상태 조회 |
| Pause | 일시 중지 |
| Resume | 재개 |
| Cancel | 취소 |
| GetCheckpoint | Checkpoint 조회 |
| Verify | 결과 검증 |

## 12.4 인터페이스 필수 필드

모든 복제 요청은 다음 정보를 포함한다.

- API Version
- Job ID
- Source ID
- Source Disk ID
- Source Snapshot ID
- Replication Generation
- Destination ID
- Disk Size
- Block Size
- Checksum Algorithm
- Retry Policy
- Deadline

복제 결과는 다음을 포함한다.

- Engine Task ID
- Engine Version
- State
- Bytes Completed
- Bytes Total
- Checkpoint ID
- Checksum
- Error Code

## 12.5 버전 호환성

- API Version과 Engine Version을 분리한다.
- Worker는 Engine의 지원 API Version을 확인한다.
- 지원하지 않는 버전이면 작업을 시작하지 않는다.
- Engine 교체 시 기존 Checkpoint의 호환성을 확인한다.
- Checkpoint 포맷은 별도 버전 필드를 가진다.

---

# 13. Job State Machine

## 13.1 상태 전이

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> VALIDATING
    VALIDATING --> READY
    VALIDATING --> FAILED
    READY --> SNAPSHOTTING
    SNAPSHOTTING --> INITIAL_COPY
    SNAPSHOTTING --> FAILED
    INITIAL_COPY --> INCREMENTAL_SYNC
    INITIAL_COPY --> CONVERTING
    INCREMENTAL_SYNC --> CONVERTING
    CONVERTING --> REGISTERING_IMAGE
    REGISTERING_IMAGE --> PROVISIONING_VM
    PROVISIONING_VM --> VALIDATING_VM
    VALIDATING_VM --> CUTOVER_PENDING
    CUTOVER_PENDING --> CUTOVER_RUNNING
    CUTOVER_RUNNING --> COMPLETED
    CUTOVER_RUNNING --> FAILED
    INITIAL_COPY --> PAUSED
    INCREMENTAL_SYNC --> PAUSED
    CONVERTING --> PAUSED
    PAUSED --> INITIAL_COPY
    PAUSED --> INCREMENTAL_SYNC
    PAUSED --> CONVERTING
    FAILED --> RETRYING
    RETRYING --> VALIDATING
    FAILED --> CANCELLED
```

실제 구현에서는 각 상태에서 허용되는 전이를 코드로 정의하고 DB Transaction으로 검증한다.

## 13.2 상태 전이 정책

| 현재 상태 | 다음 상태 | 조건 |
|---|---|---|
| CREATED | VALIDATING | 실행 요청 |
| VALIDATING | READY | Precheck 통과 |
| READY | SNAPSHOTTING | Snapshot 실행 |
| SNAPSHOTTING | INITIAL_COPY | Snapshot 확인 |
| INITIAL_COPY | INCREMENTAL_SYNC | 증분 지원 확인 |
| INITIAL_COPY | CONVERTING | 증분 생략 정책 |
| INCREMENTAL_SYNC | CONVERTING | 복제 종료 승인 |
| CONVERTING | REGISTERING_IMAGE | 변환 검증 통과 |
| REGISTERING_IMAGE | PROVISIONING_VM | Image Ready |
| PROVISIONING_VM | VALIDATING_VM | VM 생성 확인 |
| VALIDATING_VM | CUTOVER_PENDING | 사전 검증 통과 |
| CUTOVER_PENDING | CUTOVER_RUNNING | 승인 |
| CUTOVER_RUNNING | COMPLETED | 최종 검증 통과 |

## 13.3 오류 코드

| 코드 | 설명 | 재시도 |
|---|---|---|
| SOURCE_CONNECTION_FAILED | 원본 연결 실패 | 가능 |
| DISCOVERY_FAILED | Discovery 실패 | 조건부 |
| SNAPSHOT_CREATE_FAILED | Snapshot 생성 실패 | 조건부 |
| SNAPSHOT_OVERFLOW | Snapshot 공간 부족 | 불가/운영자 조치 |
| REPLICATION_FAILED | 복제 실패 | 조건부 |
| CHECKPOINT_INVALID | Checkpoint 무효 | 불가 |
| CHECKSUM_MISMATCH | 체크섬 불일치 | 재복제 필요 |
| CONVERSION_FAILED | 이미지 변환 실패 | 조건부 |
| IMAGE_IMPORT_FAILED | 이미지 등록 실패 | 조건부 |
| VM_CREATE_FAILED | VM 생성 실패 | 조건부 |
| VM_BOOT_FAILED | Guest 부팅 실패 | 원인 분석 |
| CUTOVER_FAILED | Cutover 실패 | 운영자 승인 |

---

# 14. Checkpoint 및 재개 설계

## 14.1 Checkpoint 구조

Checkpoint는 단순한 바이트 Offset이 아니다.

필수 항목:

```json
{
  "checkpoint_version": 1,
  "job_id": "job-uuid",
  "source_disk_id": "disk-uuid",
  "snapshot_id": "snapshot-ref",
  "generation": 12,
  "block_size": 1048576,
  "completed_ranges": [
    {
      "start": 0,
      "length": 1073741824,
      "checksum": "sha256-value"
    }
  ],
  "destination_id": "destination-ref",
  "verified": true
}
```

실제 대용량 디스크에서는 모든 Block Range를 PostgreSQL JSONB에 저장하지 않고 별도 Block Map 파일 또는 Object Storage에 저장한다. DB에는 해당 파일의 위치와 Checksum을 기록한다.

## 14.2 Resume 조건

재개 전 다음을 검증한다.

- Source Disk가 동일한지
- Snapshot이 여전히 유효한지
- Replication Generation이 일치하는지
- Destination Image가 동일한지
- Block Map이 손상되지 않았는지
- Checkpoint Checksum이 일치하는지
- Engine Version이 호환되는지

조건을 만족하지 못하면 기존 Checkpoint를 사용하지 않는다.

## 14.3 데이터 쓰기 방식

복제 대상에 블록을 쓰는 경우 다음 원칙을 적용한다.

1. 블록 데이터 수신
2. 대상 블록 쓰기
3. 쓰기 완료 확인
4. Checksum 검증
5. Checkpoint 영속화

Checkpoint는 실제 데이터 쓰기가 완료되기 전에 완료 처리하지 않는다.

---

# 15. Cutover 및 Rollback 상세 설계

## 15.1 Cutover 사전 조건

- 초기 복제 완료
- 증분 복제 가능 여부 확인
- 마지막 복제 상태 정상
- Snapshot 유효성 확인
- 대상 VM 생성 완료
- 대상 VM 부팅 사전 검증 완료
- 원본 서비스 중지 계획 확정
- 네트워크 전환 계획 확정
- Rollback 절차 확정
- 운영자 승인

## 15.2 Cutover 절차

```mermaid
sequenceDiagram
    participant OP as Operator
    participant API as FastAPI
    participant W as Worker
    participant SRC as Source Server
    participant VM as Target VM

    OP->>API: Cutover Prepare
    API->>W: Precheck
    W->>SRC: Check Source State
    W->>VM: Check Target State
    W-->>API: Precheck Result
    API-->>OP: Approval Required

    OP->>API: Approve Cutover
    API->>W: Execute Cutover
    W->>SRC: Stop Writes / Quiesce
    W->>SRC: Final Snapshot
    W->>W: Final Incremental Sync
    W->>W: Checksum Verify
    W->>SRC: Stop or Isolate Source
    W->>VM: Boot Target VM
    W->>VM: Validate Guest
    W-->>API: Cutover Result
    API-->>OP: Completed / Failed
```

## 15.3 Rollback

Rollback은 원본 서버를 다시 켜는 작업만으로 정의하지 않는다.

다음 상황을 구분한다.

**대상 VM에 쓰기가 발생하기 전**

- 대상 VM 중지
- 원본 서버 재가동
- 원본 네트워크 복구
- 서비스 확인

**대상 VM에 쓰기가 발생한 이후**

- 원본과 대상의 데이터 차이 분석
- 역방향 복제 가능 여부 확인
- 역방향 복제가 불가능하면 데이터 분기 위험 평가
- 운영자 승인 후 복귀

대상 VM에서 운영 데이터가 변경된 뒤에는 자동 Rollback을 수행하지 않는다.

---

# 16. 보안 상세 설계

## 16.1 사용자 인증

MVP:

- Local Account
- Password Hash
- Access Token
- Role Based Access Control

확장:

- Keycloak OIDC
- 중앙 계정 관리
- 그룹 및 역할 Mapping

## 16.2 권한 설계

| 역할 | Discovery | Plan | Execute | Cutover | Admin |
|---|---:|---:|---:|---:|---:|
| Administrator | O | O | O | O | O |
| Migration Operator | O | O | O | X | X |
| Cutover Operator | O | O | O | O | X |
| Viewer | O | X | X | X | X |

Cutover는 별도 권한을 요구한다.

## 16.3 Credential 저장

Credential은 DB에 평문으로 저장하지 않는다.

권장 구조:

```text
credentials
├── id
├── credential_type
├── encrypted_payload
├── encryption_key_ref
├── created_at
└── updated_at
```

암호화 키는 DB와 분리해 관리한다.

가능하면 외부 Secret Manager를 사용한다. 폐쇄망에서 외부 Secret Manager를 사용할 수 없다면 별도 VM 또는 제한된 파일시스템의 Key 관리 방식을 검토한다.

## 16.4 감사 로그

기록 대상:

- 로그인
- 서버 등록 및 삭제
- Credential 변경
- Migration Plan 생성 및 변경
- Job 실행 및 취소
- Cutover 승인 및 실행
- VM 생성 및 삭제
- 이미지 등록 및 삭제
- 시스템 설정 변경

감사 로그에는 비밀번호, Private Key, Token을 기록하지 않는다.

---

# 17. 모니터링 및 운영 설계

## 17.1 Worker Health

Worker는 다음 정보를 주기적으로 API 또는 DB에 보고한다.

```json
{
  "worker_id": "p2v-worker-01",
  "status": "READY",
  "cpu_percent": 45.2,
  "memory_used_bytes": 8589934592,
  "staging_free_bytes": 1099511627776,
  "active_jobs": 2,
  "qemu_img_version": "detected-version",
  "last_heartbeat": "2026-11-11T10:00:00+09:00"
}
```

## 17.2 Job Metrics

- Bytes Total
- Bytes Completed
- Throughput
- IOPS
- Read Latency
- Write Latency
- Network Throughput
- CPU Usage
- Memory Usage
- Snapshot Usage
- Checksum Duration
- Conversion Duration

## 17.3 로그 레벨

| Level | 용도 |
|---|---|
| DEBUG | 상세 디버깅 |
| INFO | 정상 작업 |
| WARNING | 잠재적 문제 |
| ERROR | 작업 실패 |
| CRITICAL | 시스템 장애 |

모든 로그는 Job ID와 Correlation ID를 포함한다.

---

# 18. 장애 처리 및 복구 설계

| 장애 | 탐지 | 처리 |
|---|---|---|
| Source 연결 끊김 | SSH/WinRM 오류 | Retry |
| Snapshot 생성 실패 | Snapshot 결과 | Job 중단 |
| Snapshot Overflow | Snapshot 상태 | 복제 중지 |
| Worker 종료 | Heartbeat 만료 | Lease 확인 후 인수 |
| Redis 장애 | Broker Health | Queue 복구 |
| PostgreSQL 장애 | DB Connection | 서비스 중지 및 복구 |
| Staging 공간 부족 | Disk Monitor | 새 작업 차단 |
| Checksum 오류 | 검증 단계 | 해당 구간 재복제 |
| qemu-img 오류 | Exit Code | 출력 파일 격리 |
| Harvester API 오류 | API 응답 | 상태 재조회 후 Retry |
| VM 부팅 실패 | VM/Guest 검증 | 실패 보고 |
| Cutover 실패 | 단계별 상태 | Rollback 절차 실행 |

## 18.1 Worker 재시작

Worker가 재시작되면 다음 순서로 복구한다.

1. DB에서 실행 중 Job 조회
2. 기존 Worker Lease 확인
3. 마지막 Checkpoint 조회
4. Snapshot 유효성 확인
5. Destination 상태 확인
6. 재개 가능 여부 판정
7. 재개 가능한 Job만 실행

## 18.2 Redis와 DB의 역할

Redis는 작업 메시지 전달에 사용한다.

PostgreSQL은 Job의 최종 상태 저장소다.

Redis에 작업 메시지가 남아 있다는 이유만으로 작업을 재실행하지 않는다. Worker는 반드시 DB의 Job 상태와 Lease를 확인한다.

---

# 19. 테스트 상세 설계

## 19.1 Unit Test

| 모듈 | 테스트 |
|---|---|
| Source Service | 서버 등록 및 수정 |
| Discovery | 결과 정규화 |
| Snapshot Adapter | Snapshot 상태 판정 |
| Replication Adapter | Checkpoint 계산 |
| Conversion Adapter | qemu-img 명령 생성 |
| Harvester Adapter | API 요청 및 응답 처리 |
| Job Service | 상태 전이 검증 |
| Security | 권한 검증 |

## 19.2 Integration Test

- FastAPI ↔ PostgreSQL
- FastAPI ↔ Redis
- Redis ↔ Celery Worker
- Worker ↔ Linux
- Worker ↔ Windows
- Worker ↔ Staging Storage
- Worker ↔ Harvester API
- Worker ↔ qemu-img

## 19.3 P2V 시나리오 테스트

| 시나리오 | 검증 |
|---|---|
| Linux LVM | Snapshot 및 초기 복제 |
| Linux 일반 파티션 | 캡처 방식 검증 |
| Windows VSS | Writer 상태 및 Snapshot |
| Windows Disk2vhd | 초기 VHD 생성 |
| VHDX 변환 | QCOW2 변환 |
| 다중 디스크 | Disk Mapping |
| BIOS/MBR | 부팅 |
| UEFI/GPT | 부팅 |
| 네트워크 단절 | 재시도 |
| Worker 재시작 | Checkpoint 재개 |
| Snapshot Overflow | 안전 중단 |
| Cutover | 최종 동기화 |
| Rollback | 원본 복구 |

## 19.4 성능 시험

최소 시험 항목:

- 100GB 디스크
- 500GB 디스크
- 1TB 디스크
- 동시 작업 1개
- 동시 작업 2개
- 동시 작업 4개
- 변경률 1%
- 변경률 10%
- 변경률 30%

시험 결과:

- Initial Copy Throughput
- Incremental Throughput
- Conversion Throughput
- IOPS
- Latency
- CPU
- Memory
- Staging Storage 사용량

실제 운영 목표는 Infinitystack Worker 사양과 네트워크 대역폭을 측정한 뒤 확정한다.

---

# 20. 구현 단계 및 개발 순서

## Phase 1: 기반 플랫폼

- Vue.js 3 프로젝트 구성
- FastAPI 프로젝트 구성
- PostgreSQL Schema
- 인증 및 RBAC
- Redis/Celery
- Worker Health
- Job 상태 관리
- Audit Log

완료 조건: 사용자가 로그인하고 서버를 등록하며 비동기 Job을 실행하고 상태를 조회할 수 있어야 한다.

## Phase 2: Discovery

- Linux Discovery Adapter
- Windows Discovery Adapter
- Disk Inventory
- Partition Mapping
- BIOS/UEFI 판별
- Snapshot Precheck
- OS Compatibility Report

완료 조건: 원본 서버의 마이그레이션 가능성을 판단할 수 있어야 한다.

## Phase 3: Initial Capture 및 Conversion

- Linux Snapshot Adapter
- Windows VSS/Disk2vhd Adapter
- Initial Copy
- Staging Storage
- qemu-img Conversion
- Checksum
- QCOW2 Validation

완료 조건: Snapshot 기반 초기 이미지 생성 및 검증이 가능해야 한다.

## Phase 4: Harvester Integration

- VirtualMachineImage 등록
- Image 상태 조회
- VM 생성
- Disk Bus 설정
- VM 상태 조회
- Boot Validation

완료 조건: 생성된 QCOW2 이미지로 Infinitystack VM을 생성할 수 있어야 한다.

## Phase 5: Incremental 및 Cutover

- CBT/Snapshot Difference 기술 선정
- 변경 블록 추적
- Incremental Sync
- Checkpoint
- Resume
- Final Quiesce
- Final Sync
- Cutover
- Rollback

완료 조건: 검증된 변경 블록 추적 방식으로 최종 데이터 동기화 및 전환이 가능해야 한다.

## Phase 6: 성능 최적화

- Python Worker Benchmark
- 병목 분석
- Rust Engine 구현 여부 결정
- gRPC Interface
- 고속 데이터 처리

완료 조건: Rust 도입으로 실제 성능 개선이 확인되어야 한다.

---

# 21. 개발 착수 전 필수 결정사항

아래 사항은 상세 설계 이후에도 구현 착수 전에 결정해야 한다.

| 우선순위 | 결정 항목 | 필요한 결정 |
|---|---|---|
| P0 | 증분 복제 기술 | CBT 또는 Snapshot Difference |
| P0 | Linux 지원 범위 | LVM, Btrfs, ZFS, 일반 파티션 |
| P0 | Windows 지원 범위 | Windows 버전 및 VSS 지원 |
| P0 | Staging Storage | Worker Local 또는 공유 스토리지 |
| P0 | Harvester 이미지 전달 | 내부 URL 또는 검증된 Upload 방식 |
| P0 | Cutover 중단 시간 | 서비스별 허용 시간 |
| P0 | Rollback | 대상 VM 쓰기 이후 정책 |
| P1 | Agent 설치 방식 | SSH/WinRM 또는 설치형 Agent |
| P1 | 인증 | Local 또는 Keycloak |
| P1 | 동시 작업 수 | Worker 수 및 제한 |
| P1 | 로그 보존 | 기간 및 용량 |
| P2 | Rust Engine | Benchmark 후 결정 |

---

# 22. 상세 설계 최종 결정사항

| 영역 | 결정 |
|---|---|
| Frontend | Vue.js 3 |
| API | FastAPI |
| Database | PostgreSQL |
| Task Queue | Celery + Redis |
| Worker | Python |
| Linux 캡처 | Linux Adapter |
| Windows 캡처 | VSS/Disk2vhd Adapter |
| 이미지 변환 | qemu-img |
| 이미지 포맷 | QCOW2 |
| 임시 데이터 | Staging Storage |
| Target Platform | Infinitystack v1.8.2 |
| VM 관리 | Harvester/Kubernetes API |
| 증분 복제 | 검증된 CBT/Snapshot Difference |
| Checkpoint | PostgreSQL + 별도 Block Map |
| Optional Engine | Rust + gRPC |
| 배포 | Docker 기반 분리 배포 |
| 인증 확장 | Keycloak OIDC |

## 최종 설계 결론

P2V 시스템의 핵심은 디스크 포맷 변환이 아니라 **원본 디스크의 일관성 확보, 변경 데이터 추적, 최종 동기화 및 부팅 가능한 VM 생성**이다.

따라서 구현 순서는 다음과 같이 진행한다.

1. FastAPI와 PostgreSQL 기반 관리 플랫폼을 구축한다.
2. Linux 및 Windows Discovery를 구현한다.
3. OS별 Snapshot 기반 초기 캡처를 구현한다.
4. qemu-img로 QCOW2를 생성하고 검증한다.
5. Infinitystack 이미지 등록 및 VM 생성 기능을 구현한다.
6. CBT 또는 검증된 Snapshot Difference 기술을 선정해 증분 복제를 구현한다.
7. 최종 Cutover 및 Rollback을 구현한다.
8. 성능 병목이 확인된 경우에만 Rust Engine을 도입한다.

이 순서로 개발하면 초기부터 복잡한 Rust 기반 복제 엔진을 구현하지 않아도 실제 P2V 기능을 단계적으로 검증할 수 있다.

**문서 끝 — P2V Detailed Design v1.0**

## 구현 착수 시 우선순위

상세 설계는 작성했지만, 아직 구현 방식이 확정되지 않은 핵심 결정이 있습니다. 특히 다음 세 가지가 먼저 확정되어야 합니다.

1. **증분 복제 기술:** Linux와 Windows에서 변경 블록을 어떻게 추적할 것인가?
2. **Staging Storage:** 변환 전후의 대용량 이미지를 어느 서버에 저장할 것인가?
3. **Harvester 이미지 업로드:** Worker가 내부 URL을 제공해 Import할 것인가, 검증된 업로드 경로를 사용할 것인가?

Harvester v1.8 문서에는 `VirtualMachineImage` 생성 API가 명시되어 있고, VM 생성은 Kubernetes API로 수행할 수 있습니다. 다만 실제 이미지 파일 전달 방식은 별도로 검증해야 합니다. 

[Harvester](https://docs.harvesterhci.io/v1.8/api/create-namespaced-virtual-machine-image/?utm_source=chatgpt.com) · [Harvester](https://docs.harvesterhci.io/v1.8/vm/virtual-machines/?utm_source=chatgpt.com)

또한 qemu-img는 사용 중인 이미지에 대한 수정을 금지하도록 안내하고 있으며, Windows VSS는 Requester·Writer·Provider의 협력으로 Snapshot을 생성합니다. Disk2vhd는 VSS 기반 초기 캡처 도구이지 지속적인 증분 복제 엔진은 아닙니다. 

[QEMU documentation](https://www.qemu.org/docs/master/tools/qemu-img.html?utm_source=chatgpt.com) · [Microsoft Learn](https://learn.microsoft.com/en-us/windows-server/storage/file-server/volume-shadow-copy-service?utm_source=chatgpt.com) · [Microsoft Learn](https://learn.microsoft.com/ko-kr/sysinternals/downloads/disk2vhd?utm_source=chatgpt.com)
