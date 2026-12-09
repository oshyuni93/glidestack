# P2V Detailed Design v1.1

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform |
| 상위 요구사항 | P2V Migration Platform PRD v1.2 (제공된 Markdown 원본) |
| 대상 | Infinitystack / Custom SUSE Harvester v1.8.2 |
| 확장 | Barastack / Custom SUSE Rancher v2.14.3 |
| 상태 | 구현 설계 초안 / PoC 승인 필요 |
| 범위 | x86 Linux/Windows 물리 서버 내부 디스크, 폐쇄망 |

## 1. 설계 결정 및 범위

Any-to-Infinitystack 전략을 적용한다. P0는 P2V, P1은 VMware V2V·외부 CSI·대량 이전, P2는 Barastack/S3/압축·저장 암호화, P3는 DR이다. 전송 TLS 및 credential 암호화는 P0이다. 온라인 초기 캡처는 필수이나 무중단 Cutover를 보장하지 않는다. ZConverter의 내부 알고리즘을 재현한다고 가정하지 않는다.

기존 관리 스택을 유지한다. Python으로 먼저 구현하고 계측된 병목에 한해 Rust를 도입한다. P0 증분 후보는 안정된 전체 논리 디스크의 고정 크기 블록 해시 비교이다. 이는 native CBT가 아니며 전체 읽기 비용이 발생한다. 일관된 캡처를 제공하지 못하는 원본은 온라인 이전을 거부한다. 아래 코드는 구현 예제이며 실제 클러스터 및 OS별 실행 인증은 수행하지 않았다.

## 2. 시스템 아키텍처

```mermaid
flowchart LR
 UI[Vue 3] --> API[FastAPI]
 API --> DB[(PostgreSQL)]
 DB --> O[Outbox dispatcher]
 O --> Q[Celery Redis]
 Q --> W[Python Worker]
 W --> C[OS Capture Adapter]
 C --> R[Replication Engine]
 R --> S[(Immutable generations)]
 S --> G[Guest Adaptation]
 G --> I[qemu-img]
 I --> H[Infinitystack Integration]
 H --> T[VM PVC Network]
 R -. optional gRPC .-> Rust[Rust engine]
 W --> DB
```

| 서비스 | 책임 | 초기 PoC 자원 제안 |
|---|---|---|
| management | UI/API/dispatcher | 4 vCPU, 8GB |
| PostgreSQL/Redis | 영속 상태/작업 전달 | 4 vCPU, 8GB |
| worker | 캡처, 복제, 변환 | 8 vCPU, 16GB 이상 |
| adaptation sandbox | 신뢰하지 않는 이미지 검사 | 4 vCPU, 8GB, 네트워크 차단 |
| staging | 세대별 RAW, manifest, QCOW2 | 작업별 용량 산정 |
| Windows helper | DISM/BCD 작업 | 별도 Windows VM, 라이선스 검토 |

초기에는 독립 VM에 Compose 또는 내부 Kubernetes로 배포한다. 대상 클러스터 장애가 관리 플랫폼 장애로 이어지지 않도록 관리 서비스를 분리한다. 데이터는 Agent→Worker/Staging으로 전송하며 FastAPI는 제어 요청만 처리한다. Redis는 상태의 권위가 아니다.

## 3. 네트워크와 보안 경계

| 출발 → 목적 | 포트 | 용도 |
|---|---|---|
| 운영자 → API | 443 | HTTPS |
| Worker → Linux | 22 | SSH, host key 고정 |
| Worker → Windows | 5986 | WinRM HTTPS |
| Agent → Worker | 443 또는 별도 승인 포트 | mTLS 데이터 전송 |
| API/Worker → DB | 5432 | TLS |
| API/Worker → Redis | 6379 또는 설정 TLS 포트 | 내부 전용 |
| Worker → Infinitystack | 443 | 관리 API |
| Infinitystack importer → staging HTTPS | 443 | 제한된 이미지 URL |

실제 방화벽은 방향과 대상 주소를 승인받아 구성한다. 내부 CA, 단기 토큰, SSH known_hosts, Windows 인증서 검증을 강제한다. 테스트 VM은 운영 VLAN과 라우팅이 없는 격리망에 배치한다. 원본 서버 제어 및 fencing은 별도 권한과 승인으로 제한한다.

## 4. 저장소 및 소스코드 구조

```text
p2v/
  frontend/src/{views,api,stores,components}/
  backend/app/{api,models,schemas,services,repositories,security}/
  backend/alembic/
  worker/{tasks,orchestrator,capture,replication,adaptation,integration}/
  worker/capture/{linux.py,windows.py,contracts.py}
  worker/replication/{hashmap.py,transfer.py,checkpoint.py}
  worker/adaptation/{inspect.py,linux.py,windows.py,rules/}
  worker/integration/{client.py,discovery.py,images.py,vm.py,network.py}
  proto/p2v/replication/v1/replication.proto
  rust-engine/  # optional
  deploy/{compose,helm,airgap}/
  tests/{unit,integration,e2e,fixtures}/
```

```text
/staging/<job-uuid>/<disk-uuid>/
  generations/000001.raw
  generations/000001.manifest.json
  generations/000002.raw.<pid>.<rand>.partial
  maps/000002.json
  test/boot.qcow2
  final/boot.qcow2
```

세대 확정 후 읽기 전용으로 관리한다. 임시 생성 파일(`.partial`, `.snapshot.tmp`)에는 프로세스 ID(`pid`)와 고유 난수 접미사를 부여하고 `try/finally`에서 정리해 동시·재시도 실행 시 `[Errno 17] File exists` 충돌을 원천 차단한다. 테스트 이미지와 최종 이미지에 동일한 경로를 사용하지 않는다. 파일명은 서버가 생성한 UUID로 제한하고 symlink 및 경로 이탈을 거부한다. 원본 크기 D, 이전 세대 D, 새 세대 D, 적응 작업본 D, 변환본 최대 D를 고려해 동시 작업별 보수적으로 최대 4D 이상과 여유 공간을 예약한다. 실제 sparse/reflink 절감은 검증 후 반영한다.

## 5. 관리 API 및 UI

| Method | Endpoint | 응답/동작 |
|---|---|---|
| POST | /api/v1/sources | 201, 원본 ID (`.pem` BOM/CRLF 정규화·AES-256-GCM 저장, 동일 Hostname 또는 IP:Port 중복 시 409) |
| POST | /api/v1/sources/{id}/discovery | 200/202, OS·디스크·LVM/Non-LVM 스냅샷 능력 탐색 |
| POST | /api/v1/migration-plans | 201, plan/version (`spec_hash` 계산) |
| PATCH | /api/v1/migration-plans/{id} | 200, Plan 수정(버전 증가, `spec_hash` 재계산, `BLOCKED`/`VALIDATED`→`DRAFT` 리셋, 기존 Cutover 승인 무효화) |
| DELETE | /api/v1/migration-plans/{id} | 200, Plan 삭제 (활성 Job 존재 시 409 차단) |
| POST | /api/v1/migration-plans/{id}/precheck | 200, Plan 사전 검증 (RFC 1123 VM명, Non-LVM `FS_FREEZE` 경고 등) |
| POST | /api/v1/migration-plans/{id}/execute | 201, Outbox 생성 및 Celery 비동기 디스패치(`USE_CELERY_BROKER=true` 시 기본 `sync=false`, 동일 Plan 미완료 Job 또는 동일 원본 활성 Job 존재 시 409 차단) |
| GET | /api/v1/jobs/{id} | 상태, phase, verified_bytes |
| GET | /api/v1/jobs/{id}/events | cursor 기반 이벤트 |
| POST | /api/v1/jobs/{id}/pause | 안전 지점 요청 |
| POST | /api/v1/jobs/{id}/resume | 세대 확인 후 재개 (이미 실행 중인 Job이면 409 차단, Celery 비동기 지원) |
| POST | /api/v1/jobs/{id}/retry | 실패 단계 재실행 (이미 실행 중인 Job이면 409 차단, Celery 비동기 지원) |
| POST | /api/v1/jobs/{id}/cancel | 정책 기반 취소 |
| POST | /api/v1/jobs/{id}/resolve-ownership-conflict | `RESOURCE_OWNERSHIP_CONFLICT` 운영자 승인 해소(`delete_conflicting` 또는 `rename_and_resume`) 후 Checkpoint 재개 |
| DELETE | /api/v1/jobs/{id} | 비실행 Job 삭제 (`cleanup_harvester`, `cleanup_staging` 옵션 지원; 실행 중 Job 및 `PRODUCTION_ACTIVE` VM 연결 시 409 차단) |
| POST | /api/v1/jobs/{id}/cutover/approve | plan hash 승인 |
| POST | /api/v1/jobs/{id}/cutover/execute | 200/202, 승인 검증 및 Celery 비동기 전환 |
| GET / PATCH | /api/v1/settings | 런타임 설정 조회·저장 (`system_settings` DB 영속화, 민감 토큰 AES-256-GCM 암호화, API/Worker 자동 동기화) |

실행 요청은 Idempotency-Key를 요구한다. tenant/endpoint/key와 요청 해시를 유일하게 저장하며 같은 키의 다른 요청은 409를 반환한다. `execute`, `resume`, `retry`, `cutover/execute`의 `sync` 쿼리 파라미터는 미지정 시 `not settings.use_celery_broker`를 적용해 운영 Docker 환경에서는 즉시 비동기 응답하여 Nginx 504 타임아웃을 방지하고, 단위 테스트/로컬 SQLite 환경에서는 결정론적 동기 실행을 유지한다. API 트랜잭션 안에서 job 및 outbox를 동시에 생성한다. dispatcher는 at-least-once 전달하며 worker는 DB 상태를 확인한다.

```json
{
  "source_id": "<uuid>", "disks": ["<disk-uuid>"],
  "target": {"cluster_id":"<uuid>","namespace":"default","storage_class":"harvester-longhorn","network":"management","cpu":4,"memory_mib":8192},
  "consistency":"filesystem", "allow_crash_consistent":false, "replication_mode":"hash_delta",
  "max_downtime_seconds":3600, "firmware":"preserve"
}
```

UI는 Inventory → Discovery → Plan Wizard → Precheck → Job Monitor → Adaptation Report → Isolated Validation → Cutover Approval 순으로 구성한다. 원본 서버 등록 모달은 `PEM 파일 등록 (.pem)`(로컬 파일 선택/검증/붙여넣기)과 `패스워드 입력`(보기/숨기기) 토글 및 중복 제출 잠금을 제공한다. Plan Wizard는 수정·삭제, 대상 VM명 RFC 1123 실시간 검증·원클릭 변환, Non-LVM(`FS_FREEZE`) 서버 선택 시 `Crash-consistent` 폴백 자동 설정을 지원한다. Job Monitor는 활성 Job 존재 시 Plan 실행 버튼을 비활성화하고 4초 자동 폴링을 수행하며, 비실행 Job 삭제 모달과 `RESOURCE_OWNERSHIP_CONFLICT` 오류 카드 내 운영자 승인 조치 버튼 2종을 제공한다. 오류에는 code, phase, retryable, correlation_id, remediation을 표시한다. 진행률은 확정된 바이트 기준이며 단계별 ETA를 분리한다. 승인 후 plan 변경은 승인 무효화한다.

## 6. PostgreSQL 데이터 설계

```mermaid
erDiagram
 SOURCE_SERVERS ||--o{ SOURCE_DISKS : contains
 SOURCE_SERVERS ||--o{ MIGRATION_PLANS : maps
 MIGRATION_PLANS ||--o{ MIGRATION_JOBS : executes
 MIGRATION_JOBS ||--o{ SNAPSHOTS : captures
 MIGRATION_JOBS ||--o{ REPLICATION_SESSIONS : replicates
 REPLICATION_SESSIONS ||--o{ CHECKPOINTS : tracks
 MIGRATION_JOBS ||--o{ DISK_IMAGES : produces
 MIGRATION_JOBS ||--o{ TARGET_VMS : creates
 MIGRATION_JOBS ||--o{ CUTOVER_APPROVALS : authorizes
```

| 테이블 | 핵심 필드 |
|---|---|
| users/roles/credentials | tenant, role, encrypted_secret, key_id |
| source_servers/source_disks | UUID, OS, architecture, firmware, serial, size, sector size |
| discovery_results | inventory JSONB, collected_at, fingerprint |
| migration_plans | version, immutable spec JSONB, spec_hash |
| migration_jobs | state, phase, attempt, lease_epoch, heartbeat, error |
| snapshots | provider, source_disk, snapshot_set_id, expiry, consistency |
| replication_sessions/checkpoints | generation, destination, block size, map URI/hash |
| disk_images/adaptation_results | format, digest, generation, ruleset, manifest |
| target_vms/validation_results | cluster, namespace, name, UID, test/final, evidence |
| cutover_approvals | plan_hash, approver, expires_at, used_at |
| job_events/audit_logs | actor, action, timestamp, correlation_id |
| worker_leases/outbox_events | epoch, expires_at, delivery attempts |
| system_settings | key(PK), value_json, encrypted_value, is_secret, updated_by, updated_at (런타임 설정 영속화 및 `system.bootstrap_seed_completed` / `system.agent_seed_completed` 시드 완료 마커) |

예제 DDL (핵심 일부; Alembic으로 전체 FK 및 tenant 정책 추가):

```sql
CREATE TABLE migration_jobs (
 id uuid PRIMARY KEY, plan_id uuid NOT NULL, plan_version integer NOT NULL,
 state text NOT NULL, lease_epoch bigint NOT NULL DEFAULT 0,
 lease_owner text, lease_until timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(), error jsonb
);
CREATE TABLE checkpoints (
 job_id uuid REFERENCES migration_jobs(id), disk_id uuid NOT NULL,
 generation bigint NOT NULL, snapshot_id text NOT NULL,
 destination_id text NOT NULL, block_size integer NOT NULL CHECK(block_size > 0),
 map_uri text NOT NULL, map_sha256 text NOT NULL, epoch bigint NOT NULL,
 PRIMARY KEY(job_id,disk_id,generation)
);
CREATE TABLE outbox_events (
 id uuid PRIMARY KEY, job_id uuid REFERENCES migration_jobs(id),
 payload jsonb NOT NULL, published_at timestamptz
);
```

Lease 획득은 조건부 UPDATE/RETURNING으로 epoch를 증가시킨다. DB lease만으로 오래된 worker의 파일 쓰기를 막을 수 없으므로 attempt별 독립 파일과 단일 writer 잠금 또는 저장소 fencing을 적용한다. 확정 manifest는 현재 epoch의 CAS 트랜잭션으로만 공개한다. 외부 API 호출은 deterministic name 및 UID 검증으로 중복을 방지한다.

## 7. Capture Adapter 상세 설계

```python
from typing import Protocol
from dataclasses import dataclass
@dataclass(frozen=True)
class DiskView:
    disk_id: str
    snapshot_id: str
    size: int
    sector_size: int
    consistency: str
class CaptureAdapter(Protocol):
    def discover(self, source_id: str) -> dict: ...
    def precheck(self, plan: dict) -> dict: ...
    def create_snapshot_set(self, plan: dict) -> list[DiskView]: ...
    def read_at(self, view: DiskView, offset: int, length: int) -> bytes: ...
    def assert_valid(self, view: DiskView) -> None: ...
    def release(self, snapshot_id: str) -> None: ...
```

### 7.1 Linux Discovery

```bash
uname -m; cat /etc/os-release
lsblk -J -b -o NAME,PATH,SIZE,TYPE,FSTYPE,UUID,PARTUUID,PKNAME,LOG-SEC,PHY-SEC
findmnt -J; blkid
pvs --reportformat json; vgs --reportformat json; lvs --reportformat json
ls -ld /sys/firmware/efi; efibootmgr -v
```

구형 OS에서 JSON 옵션 미지원 시 버전별 파서를 사용한다. WWN/serial/partition fingerprint로 디스크를 식별하고 이름 변경에 대비한다. 외부 SAN, multipath, 원격 mount는 제외한다. LVM, mdraid, LUKS, Btrfs/ZFS, GPT/MBR, EFI, 별도 /boot를 식별한다.

### 7.2 Linux 캡처와 전체 디스크 재구성

LVM 예제(테스트 환경에서 승인된 LV에만 실행):

```bash
sudo lvcreate --snapshot --size 20G --name p2v_snap /dev/vg_data/lv_data
sudo lvs -o lv_name,lv_attr,data_percent,origin vg_data
```

LV snapshot은 물리 디스크 이미지가 아니다. 부트 파티션과 partition table, EFI, LVM metadata를 함께 확보해야 한다. P0에서는 검증된 whole-disk snapshot provider 또는 재구성 provider를 인증한다. 재구성 provider는 (1) 디스크 geometry/partition table 보존, (2) 새 RAW에 동일한 partition offset/size 생성, (3) 파일시스템 또는 LV 데이터 복원, (4) LVM/UUID/부트로더 검증, (5) 전체 논리 디스크 manifest 생성 순서로 구현한다. 재구성 결과의 바이트 배치가 세대마다 달라지는 경우 hash delta 대상에서 제외하거나 동일 layout을 보장하는 별도 계약을 사용한다.

일반 파티션(Non-LVM, 예: 클라우드 이미지의 표준 `ext4`/`xfs`) 또는 LVM VG 여유 공간이 0인 Linux 서버의 경우 Discovery는 `snapshot_mechanism="FS_FREEZE"`(Non-LVM Direct Block Capture)로 분류하고 Precheck는 `BLOCKED` 대신 **`WARNING`**으로 안내한다. 운영자가 Plan에서 `Crash-consistent` 또는 `allow_crash_consistent=true`(유지보수 창 권장)를 허용하면 `create_linux_snapshot`은 원격 블록 디바이스(`test -b`) 확인 후 `sync`(및 비루트 마운트 `fsfreeze` 플러시)를 수행하고 원시 블록 디바이스를 직접 SSH 스트리밍 복제한다. 이때 `verify_linux_snapshot_health`와 `delete_linux_snapshot`은 Non-LVM 원시 디스크에 대해 `lvs`/`lvremove`를 실행하지 않도록 방어 가드를 적용한다.

다중 LV snapshot은 애플리케이션 quiesce hook과 짧은 freeze 구간을 조정하고 finally에서 해제한다. Snapshot COW overflow/만료를 주기적으로 확인하고 무효 세대는 폐기한다. 실제 freeze와 snapshot 명령은 파일시스템별 PoC 후 확정한다.

### 7.3 Windows 캡처

```powershell
Get-ComputerInfo
Get-Disk | ConvertTo-Json -Depth 4
Get-Partition | ConvertTo-Json -Depth 4
Get-Volume | ConvertTo-Json -Depth 4
Get-CimInstance Win32_OperatingSystem
vssadmin list writers
manage-bde -status
```

VSS requester/provider/writer 상태를 확인하고 부팅 필수 볼륨을 포함한 snapshot set을 생성한다. Disk2vhd는 초기 캡처 후보이며 CBT가 아니다. VHDX container byte offset이 아닌 변환된 논리 디스크를 비교한다. Windows helper는 VSS snapshot lifetime, writer 실패, EFI/System Reserved/Recovery 파티션 포함 여부를 기록한다. BitLocker 및 Dynamic Disk는 인증되지 않은 경우 차단한다. Application consistency는 해당 writer와 애플리케이션 검증 성공 시에만 표시한다.

## 8. Replication Engine 상세 설계

### 8.1 세대 및 프로토콜

```mermaid
sequenceDiagram
 participant A as Capture Agent
 participant W as Worker
 participant S as Staging
 participant D as PostgreSQL
 W->>A: Open stable snapshot set
 A-->>W: Disk identity and generation
 loop 4 MiB logical blocks
 W->>A: Read/hash range
 A-->>W: Hash or changed bytes
 W->>S: Write attempt-specific generation
 W->>S: fsync and verify
 W->>D: Commit checkpoint with epoch
 end
 W->>A: Validate snapshot still valid
 W->>S: Verify full logical digest
 W->>D: Publish generation CAS
```

4 MiB는 초기 제안이며 1/4/16 MiB를 벤치마크한다. 마지막 블록은 실제 길이로 처리한다. base와 next는 동일한 disk ID/size/sector geometry를 요구한다. zero 블록도 명시적으로 덮어쓴다. 디스크 크기 변경은 새 full generation으로 처리한다. Agent가 hash를 계산하면 네트워크는 절감되나 원본 전체 읽기는 남는다. Worker가 원본 전체를 읽어 해시하면 네트워크 절감이 없으므로 실제 Agent 프로토콜로 해시와 changed-range read를 분리한다.

### 8.2 Python 로컬 PoC (안정된 RAW 두 세대)

다음 예제는 논리 블록 비교와 zero 반영 및 결과 검증을 시험한다. 로컬 파일 전용이며 실제 네트워크 전송/재개/lease 구현은 아니다. 기존 base는 수정하지 않는다.

```python
import hashlib, os, shutil
from pathlib import Path
BLOCK = 4 * 1024 * 1024

def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(BLOCK), b''):
            h.update(b)
    return h.hexdigest()

def delta(base: Path, snapshot: Path, output: Path):
    if base.stat().st_size != snapshot.stat().st_size:
        raise ValueError('FULL_COPY_REQUIRED')
    if output.exists():
        raise FileExistsError(output)
    partial = output.with_name(f"{output.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.partial")
    changed = 0
    with open(base, 'rb') as src, open(partial, 'xb') as dst:
        shutil.copyfileobj(src, dst)
    with open(base, 'rb') as old, open(snapshot, 'rb') as new, open(partial, 'r+b') as dst:
        offset = 0
        while True:
            b = new.read(BLOCK)
            if not b: break
            a = old.read(len(b))
            if len(a) != len(b): raise IOError('SHORT_READ')
            if hashlib.sha256(a).digest() != hashlib.sha256(b).digest():
                dst.seek(offset)
                dst.write(b)  # includes all-zero blocks
                changed += len(b)
            offset += len(b)
        dst.flush(); os.fsync(dst.fileno())
    if digest(partial) != digest(snapshot):
        raise IOError('DIGEST_MISMATCH')
    os.link(partial, output)  # atomic no-overwrite publication on same filesystem
    partial.unlink()
    fd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)
    return changed
```

### 8.3 Checkpoint 계약

```json
{"schema_version":1,"job_id":"uuid","disk_id":"uuid","snapshot_id":"provider-id","generation":2,"base_generation":1,"destination_id":"attempt-uuid","epoch":7,"block_size":4194304,"logical_size":107374182400,"verified_ranges":[[0,4194304]],"map_sha256":"<sha256>"}
```

범위는 [start,end)로 정의한다. write → flush/fsync → readback/hash → checkpoint commit 순서를 지킨다. 재개 시 snapshot ID, 유효기간, disk geometry, generation, destination, epoch, map digest를 확인한다. 새 worker는 이전 파일을 그대로 쓰지 않고 검증된 범위를 새 attempt로 복제하거나 저장소 수준 fencing을 확보한다. 최종 전체 digest 불일치 시 공개 금지. 다중 디스크는 모두 동일 snapshot set에 속하고 모두 검증된 후 하나의 세대 manifest로 확정한다.

### 8.4 선택적 Rust gRPC 인터페이스

```proto
syntax = "proto3";
package p2v.replication.v1;
message Request { string job_id=1; string disk_id=2; uint64 generation=3; uint64 epoch=4; string session_id=5; }
message Status { string state=1; uint64 verified_bytes=2; string error_code=3; }
message StartRequest { Request context=1; string snapshot_ref=2; string destination_ref=3; uint32 block_size=4; }
message Checkpoint { string map_ref=1; string sha256=2; uint32 schema_version=3; }
service ReplicationService {
 rpc Start(StartRequest) returns (Status);
 rpc GetStatus(Request) returns (Status);
 rpc Pause(Request) returns (Status);
 rpc Resume(Request) returns (Status);
 rpc Cancel(Request) returns (Status);
 rpc Verify(Request) returns (Status);
 rpc GetCheckpoint(Request) returns (Checkpoint);
}
```

mTLS, deadline, request idempotency, epoch 검증을 강제한다. Rust는 블록 전송/해시만 담당하며 DB 상태를 직접 변경하지 않는다. Python 대비 CPU/throughput 개선이 실측되고 운영 복잡성이 정당화될 때 도입한다.

## 9. Guest Adaptation Engine 상세 설계

### 9.1 파이프라인

```mermaid
flowchart TD
 A[Immutable source generation] --> B[Independent work copy]
 B --> C[Read-only OS inspection]
 C --> D{Certified ruleset?}
 D -- No --> X[Block / manual review]
 D -- Yes --> E[Driver and boot adaptation]
 E --> F[Offline validation]
 F --> G[Change manifest]
 G --> H[Convert and isolated boot]
```

입력은 generation manifest, OS inventory, target firmware/bus/network profile, 서명된 driver catalog이다. 출력은 독립 이미지, 변경 전후 해시, 규칙 ID, 검증 보고서이다. 원본 캡처는 절대 수정하지 않는다. 규칙은 OS/version/arch/firmware별 allowlist이며 불명확하면 자동 적용을 거부한다. 복수 디스크는 동일 순서로 연결해 검사한다.

### 9.2 Linux 구현 예제

```bash
# 읽기 전용 검사: 격리된 worker에서 수행
virt-inspector --format raw -a /staging/job/work.raw > inspection.xml
# 지원되는 단일 디스크 OS에 한한 예시
virt-customize --format raw -a /staging/job/work.raw \
  --run-command 'dracut --force'
```

위 dracut 예시는 인증된 RHEL 계열에 한한다. Ubuntu는 update-initramfs, 구형 OS는 mkinitrd 등 버전별 규칙을 사용한다. 커널 모듈이 실제 존재하는지 먼저 검사한다. virt-customize는 신뢰하지 않는 guest 코드를 실행할 수 있으므로 별도 disposable sandbox에서 외부망과 호스트 비밀정보 없이 실행한다. GRUB 복구는 BIOS/UEFI와 부팅 디스크를 식별한 후 OS별 검증된 rescue 환경에서 수행한다. 무조건 grub-install을 실행하지 않는다.

| 검사 | 조치 |
|---|---|
| root/fstab UUID | 실제 파티션과 비교, 필요한 항목만 변경 |
| initramfs | virtio_blk/virtio_scsi 등 대상 bus에 필요한 모듈 확인 |
| GRUB | root device, kernel args, EFI loader 검증 |
| NIC | MAC 종속 설정/이름 변경 검사, 승인된 네트워크 정책 적용 |
| legacy OS | SATA/호환 NIC 후보 검증, 미지원 시 차단 |

virt-v2v는 지원 입력/OS에만 사용하고 P2V 모든 이미지의 자동 변환기로 가정하지 않는다.

### 9.3 Windows 구현 예제

Windows helper에서 복제본을 offline mount하고 실제 Windows 볼륨을 W:, EFI 시스템 파티션을 S:로 확인한 경우의 예제이다. 원본 디스크에는 실행하지 않는다.

```powershell
# 서명과 OS/architecture가 확인된 드라이버 디렉터리만 사용
DISM /Image:W:\ /Add-Driver /Driver:D:\drivers\approved\viostor /Recurse
DISM /Image:W:\ /Get-Drivers
# UEFI 복구가 필요하고 EFI 파티션을 확인한 경우에만
bcdboot W:\Windows /s S: /f UEFI
```

virtio-scsi는 vioscsi, virtio-blk는 viostor 등 대상 bus와 일치시킨다. NIC 드라이버도 별도 검증한다. DISM 적용만으로 boot-critical driver 활성화를 보장하지 않으므로 offline registry 및 부팅 시험으로 확인한다. BIOS/MBR 복구는 별도 규칙으로 처리한다. Secure Boot 서명, BitLocker, Windows 라이선스 재활성화, 도메인 연결, 고정 IP를 점검한다. BIOS→UEFI 자동 변환은 P0 범위가 아니다.

### 9.4 이미지 변환 및 manifest

```bash
qemu-img info --output=json -f raw work.raw
qemu-img convert -p -f raw -O qcow2 work.raw final.partial.qcow2
qemu-img check -f qcow2 final.partial.qcow2
qemu-img compare -f raw -F qcow2 work.raw final.partial.qcow2
sha256sum final.partial.qcow2
```

명령은 종료 코드 검증 후에만 다음 단계로 이동한다. 외부 backing file 및 예상하지 않은 이미지 형식은 거부한다. qemu-img check는 파일 형식 무결성 검사이며 OS 부팅 보장이 아니다. final 파일 공개는 fsync 및 atomic no-overwrite 정책을 적용한다.

```json
{"generation":2,"ruleset":"linux-rocky9-v1","source_sha256":"...","output_sha256":"...","firmware":"bios","disk_bus":"virtio","changes":[{"rule":"initramfs","result":"verified"}],"boot_validation":"pending"}
```

## 10. Infinitystack Integration Engine 상세 설계

### 10.1 API 계약 검증

실제 커스텀 v1.8.2의 CRD 및 API는 설치 환경에서 확인해야 한다. 다음 명령으로 capability profile을 생성한다.

```bash
kubectl api-resources | grep -Ei 'virtualmachine|network|storageclass|datavolume'
kubectl get crd virtualmachineimages.harvesterhci.io -o yaml
kubectl explain virtualmachineimage.spec --api-version=harvesterhci.io/v1beta1
kubectl explain virtualmachine.spec.template.spec --api-version=kubevirt.io/v1
kubectl get sc
kubectl get virtualmachineimages -A -o yaml
kubectl get vm -A -o yaml
kubectl get network-attachment-definitions -A
```

API adapter는 지원 GVK, image readiness 조건, image-to-PVC 계약, 네트워크 유형, StorageClass 및 import 지원 여부를 버전별로 저장한다. 존재하지 않는 golden PVC나 CDI를 가정하지 않는다. 실제 API가 다르면 실행 차단한다.

### 10.2 이미지 등록 예제

아래는 Harvester 계열 URL import 후보 manifest이며 실제 CRD와 server-side dry-run 검증이 필요하다. 내부 HTTPS 서버는 제한된 수명의 URL과 CA trust를 제공한다. URL 로그에는 비밀 토큰을 남기지 않는다.

```yaml
apiVersion: harvesterhci.io/v1beta1
kind: VirtualMachineImage
metadata:
  name: p2v-job123-final-g2
  namespace: default
  labels:
    migration.infinitystack.io/job: job123
spec:
  displayName: p2v-job123-final-g2
  sourceType: download
  url: https://staging.infinitystack.internal/images/job123-final-g2.qcow2
```

```bash
kubectl apply --dry-run=server -f image.yaml
kubectl create -f image.yaml
kubectl get virtualmachineimage p2v-job123-final-g2 -n default -o yaml
```

HTTP 201은 import 성공이 아니다. 인증된 readiness predicate와 실패 조건을 확인한다. timeout 시 무조건 재생성하지 않고 기존 UID 및 상태를 조회한다. 이미지에서 VM용 PVC를 생성하는 방법은 실제 UI가 만든 정상 VM/PVC의 spec 및 공식 API 계약을 기반으로 adapter에 구현한다. image annotation, backing image, accessMode, volumeMode, storageClass를 임의 추정하지 않는다.

### 10.3 VM 생성 예제

다음은 이미 정상적으로 import된 전용 Block PVC `p2v-job123-final-disk0`가 존재한다는 전제의 KubeVirt 예시이다. management network의 실제 매핑은 클러스터 capability profile로 확인한다. 아래 pod/masquerade는 KubeVirt 예시이며 Infinitystack UI의 management network와 동일하다고 단정하지 않는다. 격리 검증 시 별도 격리망을 사용한다.

```yaml
apiVersion: kubevirt.io/v1
kind: VirtualMachine
metadata:
  name: p2v-job123-final
  namespace: default
  labels:
    migration.infinitystack.io/job: job123
spec:
  runStrategy: Halted
  template:
    metadata:
      labels:
        migration.infinitystack.io/job: job123
    spec:
      domain:
        cpu:
          cores: 4
        memory:
          guest: 8Gi
        resources:
          requests:
            memory: 8Gi
        devices:
          disks:
          - name: rootdisk
            disk:
              bus: virtio
            bootOrder: 1
          interfaces:
          - name: default
            masquerade: {}
      networks:
      - name: default
        pod: {}
      volumes:
      - name: rootdisk
        persistentVolumeClaim:
          claimName: p2v-job123-final-disk0
```

UEFI 원본은 인증된 firmware.bootloader.efi 설정을 추가하고 Secure Boot 요구사항을 검사한다. 다중 디스크는 inventory 순서 및 bootOrder를 유지한다. VM은 Halted로 생성하고 최종 PVC/UID/세대 검증과 fencing 이후에만 기동한다.

```bash
kubectl apply --dry-run=server -f vm.yaml
kubectl create -f vm.yaml
kubectl get pvc,vm,vmi -n default
# 승인 및 fencing 완료 후에만 실행
# virtctl start p2v-job123-final -n default
```

### 10.4 Python API client 예제

```python
import httpx
class TargetClient:
    def __init__(self, base_url, token, ca_path):
        self.http = httpx.Client(base_url=base_url, verify=ca_path,
            headers={'Authorization': f'Bearer {token}'}, timeout=30)
    def create_or_get(self, collection, manifest):
        name = manifest['metadata']['name']
        r = self.http.post(collection, json=manifest)
        if r.status_code == 409:
            r = self.http.get(f'{collection}/{name}')
            r.raise_for_status()
            obj = r.json()
            expected = manifest['metadata']['labels']['migration.infinitystack.io/job']
            if obj['metadata'].get('labels', {}).get('migration.infinitystack.io/job') != expected:
                raise RuntimeError('RESOURCE_OWNERSHIP_CONFLICT')
            # production: compare persisted UID, immutable spec fingerprint and generation
            return obj
        r.raise_for_status()
        return r.json()
```

TLS 검증은 기본 활성화하되 폐쇄망 자체 서명 클러스터를 위해 관리 설정(`harvester_verify_ssl`, `system_settings` DB 영속화)으로 제어한다. 신규 Harvester `VirtualMachineImage` 이름은 `p2v-{hostname[:20]}-{job_id[-4:]}-test-g{gen}-{disk[-6:]}`처럼 Job ID 접미사를 포함해 Job 간 리소스명 충돌을 예방한다. `RESOURCE_OWNERSHIP_CONFLICT` 발생 시 자동 삭제를 금지하며, 운영자 승인 API(`POST /api/v1/jobs/{id}/resolve-ownership-conflict`)를 통해 `delete_conflicting`(충돌 리소스 명시 삭제 후 Checkpoint 재개) 또는 `rename_and_resume`(고유 이름 부여 후 재개)으로 조치한다. `DELETE /api/v1/jobs/{id}`는 `expected_job_id` 소유권 라벨을 확인한 뒤 해당 Job이 생성한 이미지·비운영 테스트 VM만 정리하며 `PRODUCTION_ACTIVE` VM 삭제는 차단한다. 실제 구현은 namespace별 최소 권한, URL allowlist, 429/5xx backoff, watch resourceVersion 만료 재조회, timeout 후 reconciliation을 추가한다. 외부 Unity FC CSI는 P1이며 실제 import, access mode, snapshot, live migration을 각각 검증한다.

## 11. 오케스트레이션 및 Cutover

```mermaid
stateDiagram-v2
 [*] --> CREATED
 CREATED --> PRECHECK
 PRECHECK --> INITIAL_CAPTURE
 INITIAL_CAPTURE --> INITIAL_COPY
 INITIAL_COPY --> DELTA_SYNC
 DELTA_SYNC --> TEST_ADAPTATION
 TEST_ADAPTATION --> ISOLATED_BOOT
 ISOLATED_BOOT --> CUTOVER_PENDING
 CUTOVER_PENDING --> QUIESCE
 QUIESCE --> FINAL_SYNC
 FINAL_SYNC --> FINAL_ADAPTATION
 FINAL_ADAPTATION --> FINAL_IMPORT
 FINAL_IMPORT --> SOURCE_FENCED
 SOURCE_FENCED --> TARGET_BOOT
 TARGET_BOOT --> SERVICE_VALIDATION
 SERVICE_VALIDATION --> COMPLETED
```

모든 단계는 FAILED로 전이 가능하며 실패한 phase를 기록한다. PAUSED는 안전 checkpoint에서만 허용한다. QUIESCE 이후 자동 pause 금지, 승인된 timeout/rollback 정책으로 처리한다.

| 단계 | 실행 및 종료 조건 |
|---|---|
| Precheck | OS/캡처/공간/API/다운타임/네트워크 승인 |
| Initial | 안정 snapshot set 및 전체 digest 확정 |
| Delta | 원본 기준 RAW 세대 업데이트, 변경/zero 검증 |
| Test | 독립 적응본을 격리망에서 기동, 서비스 시험, 테스트 쓰기 폐기 |
| Approve | plan hash, 예상 중단, 복구 담당자, 만료 확인 |
| Quiesce | 앱 쓰기 및 자동 재시작 차단, 최종 snapshot 확보 |
| Final sync | 최종 세대 전체 검증, source write fence 유지 |
| Final adaptation/import | 최종 세대에 규칙 재적용, 새 이미지/PVC import 및 Halted VM 연결 검증 |
| Fence | 원본 운영망/서비스 격리 확인, 대상 운영망 연결 허용 |
| Boot/validate | VM 부팅, IP, 서비스, 데이터 검증 후 완료 |

원본의 최종 snapshot 이후 쓰기가 재개되면 기존 final generation은 무효화한다. 운영 데이터 쓰기가 대상에서 시작되는 시점을 기록한다. 대상 쓰기 전 rollback은 대상 정지·격리 확인 후 원본 쓰기 재개이다. 대상 쓰기 후에는 자동 원복 금지, 데이터 분기 분석 및 별도 승인 필요. fencing 상태가 불명확하면 양쪽을 동시에 기동하지 않는다.

## 12. Worker 구현 및 장애 처리

```python
# orchestration skeleton: repository/engine implementations are required
from celery import Celery
app = Celery('p2v')
@app.task(acks_late=True, reject_on_worker_lost=True)
def execute_phase(job_id):
    with repository.acquire_fenced_lease(job_id) as lease:
        job = repository.load(job_id)
        if job.is_terminal: return
        engine = engines[job.phase]
        result = engine.reconcile_or_execute(job, lease.epoch)
        repository.commit_phase_and_outbox(job, lease.epoch, result)
```

Celery 메시지 중복을 정상 상황으로 간주한다. Worker 프로세스 초기화(`worker_process_init`) 및 각 Task 실행 시 `sync_runtime_settings_from_db()`를 호출해 `system_settings` DB에 저장된 최신 Harvester/실행 모드 설정을 동기화한다. phase 완료와 다음 outbox 이벤트를 동일 DB 트랜잭션에 기록한다. 장시간 작업은 heartbeat 및 lease 갱신을 수행하고 상실 시 신규 쓰기 중단. 외부 리소스 생성 후 DB 기록 전 장애는 deterministic name으로 reconcile한다.

| 오류 코드 | 처리 |
|---|---|
| SNAPSHOT_INVALID | 세대 폐기, 새 캡처 |
| UNSUPPORTED_OS | 자동 재시도 금지, 호환성 검토 |
| SHORT_READ / DIGEST_MISMATCH | 재검증, 불일치 지속 시 차단 |
| STAGING_FULL | 공간 확보 후 안전 checkpoint 재개 |
| LEASE_LOST | attempt 중단, 새 epoch만 확정 가능 |
| IMPORT_TIMEOUT | 기존 image/PVC 상태 조회 |
| RESOURCE_OWNERSHIP_CONFLICT | 자동 삭제 금지, UI에서 운영자 승인(`delete_conflicting` 또는 `rename_and_resume`)으로 해소 후 Checkpoint 재개 |
| SOURCE_FENCE_UNKNOWN | 대상 기동 금지 |
| TARGET_BOOT_FAILED | 운영 쓰기 여부에 따라 rollback 승인 |

## 13. 보안, 폐쇄망 배포 및 운영

RBAC: Administrator, Migration Operator, Cutover Approver, Cutover Operator, Viewer. 승인과 실행 분리를 정책으로 강제한다. credential envelope encryption, 키 분리, 회전, 감사 로그, tenant별 namespace/스토리지 권한을 적용한다. 이미지 검사 sandbox에는 호스트 socket, kubeconfig, 외부망을 제공하지 않는다. Agent 패키지 및 드라이버 서명, SBOM, 라이선스를 검토한다.

폐쇄망 반입 목록: UI/API/Worker/DB/Redis 이미지, Python wheels, npm 빌드 산출물, qemu-img/libguestfs OS 패키지, Windows helper 도구 및 승인 드라이버, CA, Helm/Compose, checksum manifest. Harbor 2.16.0/Nexus 3.98.1은 실제 설치된 경우 사용한다. 버전은 PoC 후 digest로 고정한다.

```bash
# 반입 예시: 승인된 manifest 및 이미지 archive를 준비한 경우
sha256sum -c SHA256SUMS
docker load -i p2v-worker.tar
# 내부 CA 신뢰 설정 후 승인된 registry로 push
# docker tag <verified-image> harbor.infinitystack.internal/p2v/worker:<version>
```

운영 지표: verified_bytes, transfer_bytes, read/hash/write throughput, snapshot_age, COW usage, staging_free_bytes, phase_duration, lease_expiry, import_latency, boot_success. 로그는 job_id/phase/epoch/correlation_id를 포함하고 secret/IP 등 민감 데이터는 정책에 따라 마스킹한다. DB 백업 복구와 staging manifest 일치 여부를 정기 시험한다.

## 14. 성능 모델 및 용량

1TB/100MB/s의 순수 full 전송은 약 10,000초, 변경 10GB는 약 100초(십진 단위)이다. 해시 비교는 1TB 전체 읽기가 필요할 수 있다. Cutover = quiesce + snapshot + scan/hash + transfer + verify + adaptation + conversion + import + fence + boot + service validation. 모든 항목을 측정하고 승인된 중단 시간보다 길면 실행을 차단한다. 파이프라인 병렬화는 실제 의존성을 확인한 후 적용한다.

100GB/500GB/1TB, 변경률 1/10/30%, 동시 작업 1/2/4, 블록 크기 1/4/16MiB를 시험한다. 원본 서비스 latency와 CPU/IO 부하도 함께 측정한다. native CBT와 Rust는 실측 개선이 확인될 때 채택한다.

## 15. 시험 및 인증 매트릭스

| ID | 시험 | 합격 기준 |
|---|---|---|
| T01 | Linux/Windows 온라인 캡처 | 서비스 유지 및 일관성 등급 기록 |
| T02 | GPT/MBR, EFI, 다중 디스크 | 전체 부팅 레이아웃 보존 |
| T03 | Guest adaptation | 원본 digest 불변, 대상 부팅 성공 |
| T04 | delta, zero, 마지막 블록 | 전체 논리 digest 일치 |
| T05 | Worker kill, 네트워크 단절 | 안전 재개, 중복 공개 없음 |
| T06 | snapshot overflow | 무효 세대 차단 |
| T07 | 격리 테스트 | 운영망 충돌 없음, 테스트 쓰기 폐기 |
| T08 | final sync/cutover | 최종 세대 연결, 원본 격리, 서비스 정상 |
| T09 | rollback 전후 | 대상 쓰기 이후 자동 원복 차단 |
| T10 | API 409/timeout | 중복 VM/PVC 없음, UID 검증 |
| T11 | 폐쇄망 | 외부 연결 없이 전 과정 성공 |
| T12 | 보안 | 권한 없는 승인/실행 거부, secret 미노출 |
| T13 | ZConverter 비교 | 동일 원본/대상/대역폭에서 성공률·중단·운영 작업량 비교 |

| 우선순위 | OS 후보 | 인증 상태 |
|---|---|---|
| P0 | Rocky 8/9, RHEL 7/8/9, Ubuntu 22.04/24.04, CentOS 7 | 미시험 |
| P0 | Windows Server 2019/2022 | 미시험 |
| P1 | SLES 12/15, CentOS 6, Windows Server 2012 R2/2016 | 미시험 |
| P2 | CentOS 4/5 32bit, Windows Server 2003 R2/2008 R2 | 미시험 |

OS별 capture, snapshot, delta, driver, firmware, boot, application, rollback을 개별 인증한다. EOL OS는 격리 및 보안 위험을 명시한다. ZConverter 최신 SKU/가격/내부 CBT/성능은 검증하지 않았으며 경쟁 우위는 PoC 전 주장하지 않는다.

## 16. PRD 추적성 매트릭스

| 요구사항 | 구현 위치 | 시험 |
|---|---|---|
| FR-001~004 | API/Discovery/Plan/Precheck | T01,T02,T12 |
| FR-005~007 | Capture/Replication/Conversion/Worker | T01,T04,T05,T06 |
| FR-008~010 | Integration/RBAC/Airgap | T10,T11,T12 |
| FR-101~104 | Guest Adaptation | T02,T03 |
| FR-105~106 | Replication/Cutover | T04,T05,T08 |
| FR-107~108 | Network mapping/Isolated validation | T07,T08 |
| FR-109~114 | P1 CSI/V2V/Batch/Schedule/Bandwidth/Legacy | 후속 인증 |
| FR-115~117 | P2 Barastack/Compression/Encryption/S3 | 후속 설계 |
| FR-118 | P3 Backup/DR | 별도 PRD |
| NFR-01~08 | 무결성/복구/확장/보안/관측/호환/운영/성능 | T01~T13 및 benchmark |

## 17. 구현 순서 및 출시 게이트

1. Phase 0: Linux whole-disk 캡처, Windows VSS 캡처, 논리 디스크 hash delta, 실제 Harvester import/PVC 계약 PoC. 실패한 OS/provider는 지원 목록에서 제외.
2. Phase 1: FastAPI/DB/Alembic/outbox/Worker/RBAC/UI 및 Discovery 구현.
3. Phase 2: 초기 복제, Guest Adaptation, 이미지 변환, 격리 VM 생성.
4. Phase 3: 증분, checkpoint, fencing, 최종 import, rollback 및 장애 주입 시험.
5. Phase 4: P0 OS 인증, 폐쇄망 설치 및 운영 매뉴얼, 보안/라이선스 승인.
6. Phase 5+: 외부 CSI, VMware V2V, 대량 이전, Barastack 및 DR 확장.

P0 출시 필수 조건은 PRD의 T01~T12 통과, 증분 복제 검증, 데이터 손실/split-brain 결함 없음, 운영 매뉴얼 승인이다. T13은 경쟁력 검증에 사용한다. 일정 및 인력은 Phase 0 결과로 산정한다.

## 18. 미결 결정 및 검증 한계

| 결정 | 상태/승인 필요 |
|---|---|
| Linux whole-disk snapshot/reconstruction provider | P0 blocker, 실제 OS별 PoC |
| Windows VSS 전체 부팅 디스크 캡처 | P0 blocker, helper/라이선스 검증 |
| Native CBT | 미선정, hash delta 우선 후보 |
| Staging backend 및 fencing | 파일시스템/공유 스토리지별 내구성 검증 |
| Infinitystack image→PVC import 계약 | 실제 v1.8.2 CRD/API 확인 필수 |
| 최종 import downtime | 실측 후 승인, direct PVC 갱신은 후속 최적화 |
| OS 인증 및 driver catalog | 미시험 |
| Rust 도입 | benchmark 기반 선택 |

본 설계는 제공된 PRD v1.2 원본을 기반으로 작성하였다. 기존 Detailed Design v1.0 전체 원본과의 문장 단위 대조는 수행하지 않았다. 4MiB 블록, attempt별 독립 파일, Longhorn 우선, 별도 Windows helper 및 격리 sandbox는 설계 제안이다. 코드와 YAML은 구현 시작점이며 전체 실행 가능한 제품 또는 실제 Infinitystack 인증 결과가 아니다.

## 19. 참고 기술 문서

- Harvester: https://docs.harvesterhci.io/
- KubeVirt: https://kubevirt.io/user-guide/
- QEMU: https://www.qemu.org/docs/master/tools/qemu-img.html
- libguestfs: https://libguestfs.org/
- virt-v2v: https://libguestfs.org/virt-v2v.1.html
- Disk2vhd: https://learn.microsoft.com/en-us/sysinternals/downloads/disk2vhd
- VSS: https://learn.microsoft.com/en-us/windows-server/storage/file-server/volume-shadow-copy-service
- ZConverter: https://zconverter.co.kr/

참고 링크는 검증 경로이며 이번 작성에서 최신 페이지를 재조회하지 않았다.

---
문서 끝 — P2V Detailed Design v1.1
