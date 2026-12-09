# P2V Migration Platform — PRD v1.2

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform |
| 버전 | 1.2 |
| 기준 | PRD v1.1 / Detailed Design v1.0 / ZConverter 기능 비교 |
| 대상 | Infinitystack (Custom SUSE Harvester v1.8.2) |
| 연계 확장 | Barastack (Custom SUSE Rancher v2.14.3) |
| 상태 | 개발 요구사항 초안 — PoC 및 승인 필요 |
| 환경 | 폐쇄망, x86 서버 우선 |

## 1. 목적 및 제품 전략

물리 Linux/Windows 서버의 OS, 애플리케이션, 내부 디스크를 운영 중 초기 복제하고 승인된 중단 시간 내 Infinitystack VM으로 전환한다. Any-to-Infinitystack 전략을 채택하며, 경쟁 제품의 범용 클라우드 지원을 그대로 재현하지 않는다. 표준 RAW/QCOW2, Kubernetes API, 폐쇄망 설치 및 운영 자동화를 차별화 목표로 삼는다. 무중단 전환을 보장하지 않는다.

### 1.1 경쟁 분석과 요구사항 연결

| 영역 | ZConverter 비교에서 도출한 과제 | 자체 제품 대응 |
|---|---|---|
| 이기종 복구 | 하드웨어 독립 이미지 및 드라이버 적응 | FR-101~104 |
| 변경 데이터 동기화 | 전체 및 증분 복제 | FR-105~106 |
| 운영 전환 | 네트워크 이전 및 검증 | FR-107~108 |
| 대상 인프라 | 다양한 하이퍼바이저/클라우드 | FR-109~110, Infinitystack 우선 |
| 대량 운영 | 정책, 스케줄, 작업 관리 | FR-111~113 |
| 레거시 | 구형 OS 호환성 | FR-114 |
| 데이터 보호 | 백업 및 DR 제품군 | FR-116~118, 후속 확장 |

경쟁사 기능은 앞선 공개자료 비교에서 도출한 벤치마크이며 최신 SKU별 지원 여부, 내부 CBT 구현, 가격 및 성능은 미검증이다. 경쟁사와 동일한 기술 구현을 전제하지 않는다.

## 2. 범위와 우선순위

- P0: 상용 P2V 출시 필수. Linux/Windows Discovery, 일관된 초기 캡처, 검증된 증분 복제, Guest Adaptation, QCOW2 변환, VM 자동 생성, 격리 검증, Cutover 및 Rollback.
- P1: 외부 CSI, VMware V2V, 대량 작업, 스케줄, 대역폭 제한, 레거시 호환성 확대.
- P2: Barastack 통합, 압축 및 저장 이미지 암호화, S3 Repository.
- P3: 백업 및 DR 제품군.

MVP 기술 검증은 전체 복제만으로 시작할 수 있으나 P0 상용 출시와 구분한다. 증분 복제 미지원 서버는 명시적으로 전체 재복제 모드로 분류하고 예상 중단 시간을 승인받는다. 전송 TLS 및 Credential 암호화는 P0이며 P2 저장 이미지 암호화와 별개다.

범위 제외: 외부 SAN에 존재하는 원본 데이터의 직접 이전, 무중단 보장, 모든 구형 OS 지원 보장, 역방향 복제, 임의의 클라우드 대상 지원. 외부 CSI는 대상 스토리지로만 P1 검토한다.

## 3. 사용자 및 사용 시나리오

| 역할 | 권한 |
|---|---|
| Administrator | 시스템, 사용자, Credential, 대상 클러스터 관리 |
| Migration Operator | Discovery, Plan, 초기 복제, 검증 |
| Cutover Approver | 중단 시간 및 위험 승인 |
| Cutover Operator | 승인된 전환 실행 및 복구 |
| Viewer | 읽기 전용 조회 |

운영자는 원본 등록 → Discovery → 디스크/대상 선택 → Precheck → 초기 복제 → 증분 동기화 → 격리 검증 → 승인 → 최종 동기화 → 대상 기동 → 서비스 확인을 수행한다. 승인 이후 Plan 변경은 기존 승인을 무효화한다.

## 4. 아키텍처

```mermaid
flowchart LR
 UI[Vue 3] --> API[FastAPI Control Plane]
 API --> DB[(PostgreSQL)]
 API --> Q[Celery / Redis]
 Q --> W[Python Worker]
 W --> C[Capture Adapters]
 C --> L[Linux]
 C --> V[Windows]
 C --> R[Replication Engine]
 R --> S[(Staging Storage)]
 S --> G[Guest Adaptation Engine]
 G --> I[qemu-img]
 I --> H[Infinitystack Integration Engine]
 H --> T[Infinitystack API / VM / PVC]
 R -. optional gRPC .-> E[Rust Engine]
```

| 컴포넌트 | 책임 |
|---|---|
| Vue 3 | Wizard, Inventory, Job, Cutover, 보고서 |
| FastAPI | 인증/RBAC, 정책, API, 작업 관리, 감사 |
| PostgreSQL | 작업 상태의 최종 권위, Plan 버전, Lease, Checkpoint 참조 |
| Celery/Redis | 비동기 전달, 재시도 트리거 |
| Python Worker | OS별 Adapter, 복제 오케스트레이션, 변환, 외부 API |
| Rust (선택) | 측정된 병목에 한해 블록 전송/압축/해시 가속 |
| Staging | 원본 캡처 및 변환 이미지, manifest, block map |

대용량 데이터는 FastAPI를 경유하지 않는다. Rust는 독립 배포 가능한 버전 관리 gRPC 인터페이스로만 연결한다. qemu-img는 안정된 이미지에만 실행한다.

## 5. 기능 요구사항

### 5.1 기존 요구사항 유지

| ID | 요구사항 | 인수 기준 |
|---|---|---|
| FR-001 | 원본 등록 및 Credential 관리 | SSH(`.pem` 파일 업로드/붙여넣기 및 패스워드 전환)/WinRM/Agent 연결 검증, AES-256-GCM 암호화, 동일 Hostname/IP:Port 중복 등록 차단(409), 비밀정보 마스킹 |
| FR-002 | 자동 Discovery | OS/버전/아키텍처/BIOS/UEFI/디스크/파티션/파일시스템/부팅 정보 수집 |
| FR-003 | Migration Plan | CPU/RAM/디스크/네트워크/대상 Namespace 매핑, 버전 관리, Plan 수정(자동 재검증)·삭제(활성 Job 보호), 대상 VM명 RFC 1123 실시간 검증 |
| FR-004 | Precheck | Snapshot(LVM/Btrfs/ZFS 및 Non-LVM `FS_FREEZE` 경고 분기), 공간, 권한, 연결, OS 호환성, 부팅 디스크 검사 |
| FR-005 | 온라인 초기 캡처 | 서비스 운영 중 유효한 시점 복제본 확보(LVM/VSS) 및 Non-LVM 서버 대상 `Crash-consistent` 직접 블록 캡처 폴백 |
| FR-006 | 이미지 변환 | RAW/VHD/VHDX/VMDK 입력 형식 확인 및 QCOW2 변환/검증 |
| FR-007 | 작업 관리 | 진행률(자동 폴링), 처리량, 오류, 취소, 재시도, 안전 재개, 활성 Job 중복 실행 차단(409), 비실행 Job 삭제(Harvester/Staging 정리), 소유권 충돌 운영자 승인 조치 |
| FR-008 | 이미지 및 VM 생성 | Job ID 기반 고유 이미지명, 이미지 Ready 확인 후 VM 생성, UID 기록 |
| FR-009 | RBAC 및 감사 | 모든 변경 및 Cutover 승인/실행 이력 보존, 런타임 설정(`system_settings`) DB 영속화(토큰 암호화) 및 API/Worker 동기화 |
| FR-010 | 폐쇄망 설치 | 외부 인터넷 없이 설치 및 운영 검증 |

### 5.2 경쟁력 강화 요구사항

| ID | 우선순위 | 요구사항 | 인수 기준 |
|---|---|---|---|
| FR-101 | P0 | Guest Adaptation Engine | 원본 불변, 복제본에만 수정, 변경 manifest 및 결과 기록 |
| FR-102 | P0 | Linux 부팅 복구 | 지원 OS별 initramfs/GRUB/fstab/UUID/스토리지 드라이버 검증 및 복구 |
| FR-103 | P0 | Windows Driver Injection | 서명된 호환 드라이버 적용, BCD 및 부팅 서비스 검증 |
| FR-104 | P0 | Firmware 호환성 | BIOS/UEFI 및 GPT/MBR 판별, 호환되지 않으면 차단 |
| FR-105 | P0 | 증분 복제 | 변경 블록 및 삭제/zero 범위 반영, 세대별 검증, 재개 가능 |
| FR-106 | P0 | 최종 동기화 | 원본 쓰기 중지 이후 최종 데이터 검증 및 대상 반영 |
| FR-107 | P0 | 네트워크 매핑 | IP/MAC/VLAN 충돌 방지, 운영자 승인된 설정 적용 |
| FR-108 | P0 | 격리 테스트 부팅 | 운영망 차단, Guest 및 서비스 검증, 테스트 쓰기 폐기 |
| FR-109 | P1 | 외부 CSI | 지원 StorageClass 선택 및 실제 VM 볼륨 Import 검증 |
| FR-110 | P1 | VMware V2V | 별도 Source Adapter, 안정된 Snapshot/VMDK 입력 |
| FR-111 | P1 | 대량 이전 | 그룹, 의존성, 동시성 제한, 실패 격리 |
| FR-112 | P1 | 복제 스케줄 | 시간대/중복 실행/실패 정책 관리 |
| FR-113 | P1 | 대역폭 제어 | Job/Source별 제한 및 실제 처리량 측정 |
| FR-114 | P1 | 레거시 OS 확대 | OS별 인증 매트릭스와 제한사항 제공 |
| FR-115 | P2 | Barastack 연동 | 인증/권한 및 UI 연계 PoC |
| FR-116 | P2 | 압축/저장 이미지 암호화 | 무결성 검증, 키 관리, 성능 측정 |
| FR-117 | P2 | S3 Repository | 내부 S3 호환 저장소 연계 및 재개 검증 |
| FR-118 | P3 | Backup/DR | 별도 RPO/RTO, 보존, 복구 검증 PRD |

## 6. Guest Adaptation Engine

입력: 안정된 원본 이미지, OS inventory, target profile, driver catalog. 출력: 수정된 독립 이미지, 변경 manifest, 검증 보고서. 원본 캡처는 읽기 전용으로 유지하고 작업용 복제본에만 수정한다.

Linux: virt-inspector/libguestfs로 분석하고 지원되는 경우 virt-v2v, guestfish, virt-customize 등을 사용한다. initramfs, GRUB, fstab, UUID, root device, VirtIO, NIC 설정을 검사한다. 구형 OS는 SATA 등 호환 장치를 먼저 검증한다. 파일시스템/부트로더별 지원 범위를 명시한다.

Windows: VSS 기반 캡처 이후 오프라인 이미지에 OS/아키텍처별 서명된 VirtIO 드라이버를 적용한다. DISM/BCD 복구가 필요한 경우 검증된 Windows 실행 환경을 별도로 둔다. Registry 수정은 승인된 규칙으로 제한한다. BitLocker, Dynamic Disk, Secure Boot 및 라이선스 재활성화는 Precheck 항목이다.

BIOS→UEFI 변환은 P0 자동 판정과 구분하며 별도 PoC 없이는 자동 수행하지 않는다. virt-v2v가 모든 P2V 입력과 레거시 OS를 지원한다고 가정하지 않는다.

## 7. Capture 및 Replication Engine

### 7.1 OS별 캡처

| 원본 | 초기 캡처 | 제한 |
|---|---|---|
| Linux LVM | 유효한 LV Snapshot | 전체 부팅 디스크 레이아웃 및 비-LVM 파티션 별도 확보 |
| Linux Btrfs/ZFS | 파일시스템 Snapshot | 전체 디스크 이미지 재구성 별도 검증 |
| Linux 일반 파티션 (Non-LVM) | `FS_FREEZE` 직접 블록 캡처 (`sync` + 비루트 `fsfreeze` 플러시) | Precheck `WARNING` 표시, LVM COW 스냅샷 미지원으로 `Crash-consistent` 폴백 허용 또는 유지보수 창(쓰기 최소화) 필요 |
| Windows | VSS/Disk2vhd 또는 검증된 Agent | VSS Writer, 부팅 파티션, BitLocker 확인 |

다중 디스크의 일관된 Snapshot Set을 확보한다. LVM COW 사용량 및 Snapshot 만료를 모니터링한다. Crash-consistent, filesystem-consistent, application-consistent를 별도로 기록한다. VSS 성공만으로 모든 애플리케이션의 일관성을 보장하지 않는다.

### 7.2 증분 복제 선정

| 방식 | 장점 | 제한 |
|---|---|---|
| 전체 재복제 | 단순하고 검증 용이 | 중단 시간 및 전송량 증가 |
| Snapshot 간 블록 해시 비교 | 변경 구간만 전송 가능 | 전체 읽기 비용, 일관된 Snapshot 필요 |
| Native CBT | 변경 구간 탐색 효율 | OS/드라이버별 지원 및 검증 필요 |

MVP PoC는 안정된 두 Snapshot의 블록 해시 비교를 후보로 평가한다. Native CBT는 별도 기술 선정 후 도입한다. LVM Snapshot 및 Disk2vhd 자체는 CBT가 아니다. 블록 해시 방식도 동일한 디스크 식별자, 크기, 세대, zero/discard 처리 및 전체 결과 검증을 만족해야 한다.

### 7.3 Checkpoint 및 재개

Checkpoint에는 job_id, disk_id, snapshot_id, generation, destination_id, block size, verified ranges, checksum, format version을 포함한다. 데이터 쓰기와 내구성 확보 후 Checkpoint를 확정한다. Snapshot이 만료되거나 세대가 달라지면 재개를 거부한다. DB에는 block map 참조 및 해시를 기록한다.

### 7.4 성능 및 Rust 도입

Python 기반 복제의 CPU, 디스크 I/O, 네트워크, 해시 처리량을 측정한다. Python이 실제 병목인 경우에만 Rust를 도입한다. gRPC 서비스 `p2v.replication.v1.ReplicationService`는 Start, Status, Pause, Resume, Cancel, Verify, Checkpoint를 제공하고 요청에 fencing token, generation, deadline을 포함한다.

## 8. Infinitystack Integration Engine

대상 API Adapter는 VirtualMachineImage, VirtualMachine, VirtualMachineInstance, PVC, StorageClass, 네트워크 리소스의 실제 CRD 스키마를 조회한다. 내부 HTTPS URL Import를 우선 후보로 두고 파일 업로드 경로는 실제 제품에서 검증한다. 생성 HTTP 성공과 Import Ready를 구분한다. Namespace, CPU, memory.guest 또는 memory limit, firmware, boot order, disk bus, network를 명시한다.

Longhorn을 P0 대상으로 하고 외부 Unity FC 등 CSI는 P1로 검증한다. CSI 지원만으로 VM Import 또는 Live Migration 가능성을 보장하지 않는다. VM UID, Job label, annotation을 기록하고 신규 이미지 이름에 Job ID 접미사를 포함해 Job 간 리소스명 충돌을 방지한다. 재시도 시 기존 리소스의 소유권과 상태를 검증하며, `RESOURCE_OWNERSHIP_CONFLICT` 발생 시 자동 삭제를 금지하고 UI에서 운영자 명시적 승인 하에 (1) 충돌 리소스 삭제 후 Checkpoint 재개 또는 (2) 고유 이미지명으로 변경 후 재개를 선택할 수 있도록 한다. Job 삭제 시 해당 Job이 생성한 이미지·비운영 테스트 VM에만 정리를 적용한다.

```bash
kubectl api-resources | grep -Ei 'virtualmachine|storageclass|network'
kubectl get crd virtualmachineimages.harvesterhci.io -o yaml
kubectl get sc
kubectl get virtualmachineimages -A
kubectl get vm,vmi -A
```

실제 Infinitystack v1.8.2에서 API 계약과 권한을 검증한 뒤 Adapter를 확정한다.

## 9. 작업 상태 및 Cutover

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

각 단계에는 FAILED 및 안전한 재시도 전이를 정의한다. PAUSED는 안전한 Checkpoint에서만 허용한다. 취소 시 Snapshot 및 임시 이미지 정리 여부를 정책으로 결정한다.

테스트 VM은 초기 복제본의 독립 복사본으로 생성하며 운영 네트워크와 분리한다. 테스트 중 발생한 쓰기는 최종 운영 이미지에 반영하지 않는다. 최종 동기화는 원본 기준의 staging 복제본에 반영한 뒤 Guest Adaptation을 다시 적용한다. 최종 이미지 Import 및 VM 디스크 연결 완료를 검증한 후 원본을 격리하고 대상을 기동한다. 직접 대상 볼륨 갱신 최적화는 별도 PoC 이후 허용한다.

Cutover 중단 시간에는 쓰기 정지, 변경 탐색, 최종 복제, 변환, Import, 부팅 및 서비스 검증이 모두 포함된다. 증분 전송량만으로 중단 시간을 산정하지 않는다.

Rollback: 대상 운영 쓰기 전에는 대상 정지 및 원본 복구가 가능하도록 한다. 대상에 운영 쓰기가 발생한 이후에는 데이터 분기 위험을 분석하고 별도 승인 없이 원본을 자동 재가동하지 않는다. Split-brain 방지를 위해 원본/대상 운영망 동시 활성화를 금지한다.

## 10. API 및 데이터 요구사항

| Method | Endpoint | 목적 |
|---|---|---|
| POST | /api/v1/sources | 원본 등록 (`.pem`/패스워드 암호화, 중복 Hostname/IP:Port 409 차단) |
| POST | /api/v1/sources/{id}/discovery | Discovery |
| POST | /api/v1/migration-plans | Plan 생성 |
| PATCH | /api/v1/migration-plans/{id} | Plan 수정 (버전 증가, `spec_hash` 재계산, 기존 Cutover 승인 무효화) |
| DELETE | /api/v1/migration-plans/{id} | Plan 삭제 (활성 Job 존재 시 409 차단) |
| POST | /api/v1/migration-plans/{id}/precheck | 사전 검증 |
| POST | /api/v1/migration-plans/{id}/execute | 비동기 Job 생성 (Celery 디스패치, 활성 Job 중복 실행 409 차단) |
| GET | /api/v1/jobs/{id} | 상태 및 진행률 |
| GET | /api/v1/jobs/{id}/events | 이벤트 |
| POST | /api/v1/jobs/{id}/resume | 안전 재개 (실행 중 Job 중복 호출 409 차단) |
| POST | /api/v1/jobs/{id}/retry | 단계 재시도 (실행 중 Job 중복 호출 409 차단) |
| POST | /api/v1/jobs/{id}/resolve-ownership-conflict | `RESOURCE_OWNERSHIP_CONFLICT` 운영자 승인 조치 후 Checkpoint 재개 |
| DELETE | /api/v1/jobs/{id} | 비실행 Job 삭제 (해당 Job 소유 Harvester 리소스·Staging 디렉터리 선택 정리) |
| POST | /api/v1/jobs/{id}/cutover/approve | 승인 |
| POST | /api/v1/jobs/{id}/cutover/execute | 최종 전환 (Celery 비동기 지원) |
| GET / PATCH | /api/v1/settings | 런타임 설정 조회·수정 (`system_settings` DB 영속화 및 Worker 동기화) |

실행 API는 Celery 브로커 활성화 시 즉시 비동기 디스패치하여 API 타임아웃(504)을 방지하며, 동일 Plan의 미완료 Job 또는 동일 원본 서버의 활성 실행 Job이 있으면 `409 Conflict`를 반환한다. Idempotency-Key, correlation ID, 구조화된 error code를 사용한다. Plan 버전 및 요청 해시로 중복을 판별한다.

DB 엔티티: users, roles, credentials, source_servers, source_disks, discovery_results, migration_plans, migration_jobs, job_events, snapshots, replication_sessions, checkpoints, disk_images, adaptation_results, target_vms, validation_results, cutover_approvals, audit_logs, worker_leases, outbox_events, **system_settings**(런타임 설정 영속화 및 최초 시드 완료 마커). UUID, FK, UTC timestamp, schema migration(Alembic)을 적용한다. DB와 Queue 사이의 누락을 방지하기 위해 transactional outbox를 사용한다. Worker Lease와 fencing token으로 중복 쓰기를 차단한다.

## 11. UI 요구사항

Dashboard, Source Inventory, Migration Wizard, Target Mapping, Job Monitor, Adaptation Report, Compatibility Matrix, Cutover Approval, Worker/Storage Health, Audit, Settings 메뉴를 제공한다. 원본 서버 등록 화면은 `.pem` 파일 업로드/붙여넣기와 패스워드 입력 전환 및 중복 제출 잠금을 지원한다. Migration Plan 화면은 수정(저장 후 자동 재검증)·삭제, 대상 VM명 RFC 1123 실시간 검증·원클릭 변환, Non-LVM `Crash-consistent` 폴백 허용 옵션을 제공한다. Job Monitor는 활성 Job 존재 시 Plan 실행 버튼을 비활성화하고, 4초 자동 폴링으로 진행률을 갱신하며, 비실행 Job 삭제 및 `RESOURCE_OWNERSHIP_CONFLICT` 운영자 조치 버튼을 제공한다. 진행률은 검증된 바이트와 단계 상태로 표시하고 ETA에는 불확실성을 명시한다. 증분 미지원, Snapshot 공간 부족, 부팅 위험, IP 충돌, 최종 전환 예상 중단 시간을 실행 전에 표시한다.

## 12. 보안 및 폐쇄망

내부 CA를 신뢰하도록 구성하고 TLS 검증을 기본 활성화한다. SSH host key 및 WinRM 인증서를 검증한다. Credential은 암호화하여 저장하고 키는 DB와 분리한다. 최소 권한 Kubernetes ServiceAccount를 사용하며 관리자 kubeconfig 공유를 금지한다. 원본 Agent는 서명 및 무결성을 검증한다. 이미지 분석은 격리된 Worker에서 수행하며 신뢰하지 않는 Guest 이미지의 실행을 금지한다.

폐쇄망 배포 패키지는 컨테이너 이미지, Python wheel, npm 빌드 산출물, OS 패키지, qemu-img/libguestfs, 드라이버, Helm/Compose 설정, SBOM, 체크섬, 라이선스 목록을 포함한다. 내부 Harbor 2.16.0 및 Nexus 3.98.1 사용은 해당 환경에 설치 및 검증된 경우에 적용한다. 외부 DNS/Registry 연결을 차단한 상태로 설치 시험을 수행한다. Disk2vhd, VirtIO 드라이버 등 재배포 조건을 검토한다.

## 13. 비기능 요구사항

| ID | 요구사항 | 검증 |
|---|---|---|
| NFR-01 | 데이터 무결성 | 전체 논리 디스크 및 변경 범위 검증, 불일치 시 전환 차단 |
| NFR-02 | 장애 복구 | Worker 종료/네트워크 단절 후 유효 Checkpoint 재개 |
| NFR-03 | 확장성 | Worker 추가 및 Job별 동시성 제한 |
| NFR-04 | 보안 | TLS, RBAC, Secret 암호화, 감사 로그 |
| NFR-05 | 관측성 | 처리량, 지연, Snapshot 공간, 단계별 시간, 오류율 |
| NFR-06 | 호환성 | OS별 인증 매트릭스와 부팅/서비스 시험 결과 |
| NFR-07 | 운영성 | 폐쇄망 설치, 업그레이드, DB 복구, 로그 보존 |
| NFR-08 | 성능 | 100GB/500GB/1TB, 동시 1/2/4 작업 Benchmark |

성능 수치와 RTO는 실측 후 고객별 승인한다. 제안 시험 기준으로 1TB, 변경량 10GB, 100MB/s 전송 시 순수 증분 전송 약 100초이나 전체 Cutover 목표로 사용하지 않는다.

## 14. OS 지원 목표

| 우선순위 | 후보 OS |
|---|---|
| P0 | Rocky 8/9, RHEL 7/8/9, Ubuntu 22.04/24.04, CentOS 7, Windows Server 2019/2022 |
| P1 | SLES 12/15, CentOS 6, Windows Server 2012 R2/2016 |
| P2 | CentOS 4/5 및 32bit, Windows Server 2003 R2/2008 R2 |

이는 인증 완료 목록이 아니다. OS별 Capture, Snapshot, Driver, BIOS/UEFI, 부팅, 서비스, 증분 복제의 지원 상태를 각각 관리한다. EOL OS는 보안 위험 및 격리 정책을 표시한다. 초기 OS 버전이 알려지지 않은 서버는 Discovery 후 지원 여부를 결정한다.

## 15. 시험 및 출시 기준

| 시험 ID | 시나리오 | 합격 기준 |
|---|---|---|
| T01 | Linux/Windows 온라인 초기 캡처 | 원본 서비스 운영 유지, 일관성 등급 기록 |
| T02 | BIOS/UEFI 및 다중 디스크 | 부팅 필수 파티션과 디스크 순서 보존 |
| T03 | Guest Adaptation | 원본 불변, 대상 정상 부팅, 변경 이력 확인 |
| T04 | 증분 복제 | 변경/삭제/zero 범위 반영 후 논리 데이터 일치 |
| T05 | Worker/네트워크 장애 | 검증된 Checkpoint 재개, 중복 쓰기 없음 |
| T06 | Snapshot Overflow | 오류 탐지 및 안전 중단 |
| T07 | 격리 부팅 | 운영 IP 충돌 없음, 테스트 쓰기 미반영 |
| T08 | Cutover | 최종 쓰기 중지 이후 데이터 일치, 원본 격리, 서비스 정상 |
| T09 | Rollback | 대상 쓰기 전 원본 복구, 쓰기 후 자동 복귀 차단 |
| T10 | Harvester API 오류 | 중복 VM/PVC 생성 없음 |
| T11 | 폐쇄망 | 외부 연결 없이 설치/복제/변환/VM 생성 성공 |
| T12 | 권한 및 보안 | 무권한 Cutover 거부, 로그에 비밀정보 없음 |
| T13 | 경쟁사 PoC | 동일 원본/대상/대역폭에서 성공률, 중단 시간, 작업량 비교 |

P0 출시 조건: 인증 대상 OS별 필수 시험 통과, 증분 복제 방식 검증, 데이터 손실 및 Split-brain 결함 없음, 운영 매뉴얼과 복구 절차 승인. 경쟁사 성능 우위는 동일 조건 PoC 전에는 주장하지 않는다.

## 16. 개발 로드맵

| 단계 | 산출물 | 종료 조건 |
|---|---|---|
| 0 | 기술 PoC | Snapshot/전체 디스크 재구성/증분/Harvester Import 검증 |
| 1 | 관리 플랫폼 및 Discovery | API, DB, UI, Worker, RBAC 동작 |
| 2 | 초기 캡처 및 Guest Adaptation | 인증 후보 OS의 격리 부팅 성공 |
| 3 | Replication 및 Cutover | 증분/재개/최종 동기화/복구 시험 통과 |
| 4 | 상용 P2V 출시 | P0 인수 기준 및 폐쇄망 설치 통과 |
| 5 | V2V/CSI/대량 작업 | P1 별도 인증 |
| 6 | Barastack 및 데이터 보호 | P2/P3 별도 제품 요구사항 승인 |

일정 및 인력은 Phase 0 결과 후 산정한다. Rust 도입은 일정의 필수 전제조건이 아니다.

## 17. 위험 및 미결 결정

| 위험/결정 | 대응 | 우선순위 |
|---|---|---|
| CBT 미선정 | Linux/Windows 별 PoC, 전체 재복제 fallback | P0 |
| LV Snapshot만으로 부팅 디스크 재구성 불가 | 파티션/EFI/부트로더 포함 캡처 설계 | P0 |
| 최종 Import가 중단 시간 증가 | 단계별 실측 및 최적화 PoC | P0 |
| 레거시 OS 부팅 실패 | 호환 장치 및 지원 매트릭스 | P0 |
| Snapshot 만료/Overflow | 공간 및 변경률 감시 | P0 |
| Staging 용량 부족 | 원본+작업본+변환본+여유 공간 산정 | P0 |
| Harvester 커스텀 API 차이 | 실제 클러스터 CRD 및 업로드 계약 검증 | P0 |
| 데이터 분기 | Fencing, 승인된 Rollback 정책 | P0 |
| 도구 재배포 라이선스 | 법무 및 배포 검토 | P0 |
| 경쟁사 최신 기능 불명 | 공급사 확인 및 동일 조건 PoC | P1 |

## 18. v1.1 → v1.2 변경 요약

기존 관리 아키텍처, OS 혼합 지원, 내부 디스크 범위, 온라인 초기 복제, qemu-img 및 선택적 Rust를 유지한다. Guest Adaptation을 독립 엔진으로 신설하고 Replication 및 Infinitystack Integration을 강화한다. 격리 테스트 이미지와 최종 운영 이미지를 분리하며 최종 동기화 이후 재적응/Import를 명시한다. FR-101~118, OS 인증 매트릭스, 경쟁사 PoC, 폐쇄망 보안 및 출시 게이트를 추가한다. V2V/DR은 후속 범위로 제한한다.

### 18.1 운영 반영 개정 (2026-12)
- **설정 영속화 및 시드 보호**: `system_settings` DB 테이블 신설로 런타임 설정(`Settings`)의 재시작 영속화·토큰 암호화·API/Worker 동기화 및 최초 시드 완료 마커 적용.
- **원본 등록 UX/보안 보강**: SSH `.pem` 파일 업로드/붙여넣기 및 패스워드 입력 모드 전환, BOM/CRLF 정규화, 중복 제출 방지 및 서버 중복 등록(`409`) 차단.
- **Non-LVM Linux 지원**: 일반 파티션 Linux 서버에 대한 `FS_FREEZE` 직접 블록 캡처(`WARNING` 판정, `Crash-consistent` 폴백 허용, `lvs`/`lvremove` 안전 우회) 추가.
- **Plan/Job 운영 제어 완성**: Plan 수정·삭제 및 RFC 1123 VM명 실시간 검증, 활성 Job 중복 실행 차단(`409`), Celery 비동기 디스패치(`504` 해소), 비실행 Job 삭제(Harvester/Staging 정리), `RESOURCE_OWNERSHIP_CONFLICT` UI 운영자 승인 조치 및 임시 파일 고유화.

## 19. 참고 자료 및 검증 상태

아래 링크는 기술 검증을 위한 참고 경로이며 이번 개정에서 최신 페이지 및 SKU를 별도로 재조회하지 않았다.

- ZConverter: https://zconverter.co.kr/
- Harvester: https://docs.harvesterhci.io/
- QEMU qemu-img: https://www.qemu.org/docs/master/tools/qemu-img.html
- Microsoft Disk2vhd: https://learn.microsoft.com/en-us/sysinternals/downloads/disk2vhd
- Microsoft VSS: https://learn.microsoft.com/en-us/windows-server/storage/file-server/volume-shadow-copy-service
- libguestfs: https://libguestfs.org/
- virt-v2v: https://libguestfs.org/virt-v2v.1.html
- KubeVirt: https://kubevirt.io/user-guide/

본 문서는 요구사항 초안이며 실제 구현 및 인증 완료를 의미하지 않는다. 기존 대화의 설계 및 경쟁 비교를 기반으로 재구성했으며 PRD v1.1 원본 파일과의 문장 단위 대조는 수행하지 않았다. P0/P1 우선순위, Longhorn 우선, 블록 해시 PoC, transactional outbox는 본 개정에서 제안한 설계 결정으로 승인 대상이다.

---
문서 끝 — P2V Migration Platform PRD v1.2
