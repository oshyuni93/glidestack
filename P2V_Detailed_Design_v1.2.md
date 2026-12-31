# P2V Detailed Design v1.2

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform (GlideStack) |
| 버전 | **1.2** (2026-12-07) |
| 이전 버전 | Detailed Design v1.0 / v1.1 (보관됨) |
| 상위 요구사항 | `P2V_Migration_Platform_PRD_v1.3.md` |
| 대상 | Infinitystack / Custom SUSE Harvester v1.8.2 |
| 확장 | Barastack / Custom SUSE Rancher v2.14.3 |
| 상태 | **구현 완료 및 실클러스터 검증 반영판** |
| 범위 | x86 Linux/Windows 물리·가상 서버 내부 디스크, 폐쇄망 |

## 문서 개정이력 (Revision History)

| 버전 | 일자 | 작성/반영 | 주요 변경 내용 |
|---|---|---|---|
| v1.0 | 2026-11-29 | Architecture Team | 초기 상세 설계 (FastAPI/PostgreSQL/Celery/Worker, Linux/Windows Adapter, Harvester CRD 계약) |
| v1.1 | 2026-12-05 | Platform Team | Guest Adaptation Engine, 4 MiB Hash-Delta, `system_settings` 영속화, Non-LVM `FS_FREEZE`, 소유권 충돌 승인 API |
| **v1.2** | **2026-12-07** | **Platform Team** | **Windows WinRM 병렬 GZip 전송(`os.pwrite`) & Disk2vhd `System Reserved`/EFI 부트 파티션 캡처, 16단계 전 구간 실시간 진척율 리포터(`_make_step_progress_reporter` + `qemu-img -p` + `curl -#`), Harvester 동적 리소스 조회·2시간+ 직접 업로드·`UploadFailed` 자동 복구·`resources.limits`·Windows VirtIO 이미지 설정화, Direct 1-Pass / 2-Stage Cutover, Celery 24h visibility / PID Lease / 40s 하트비트 / `000001.manifest.json` 재개, Step 16 Staging 자동 정리, `PATCH /sources/{id}` 및 전역 JSON 오류 핸들러** |

---

## 1. 설계 결정 및 범위

Any-to-Infinitystack 전략을 적용한다. P0(상용 P2V 핵심 기능) 구현과 실클러스터(Infinitystack v1.8.2) 검증을 기준으로 본 설계서를 최신화한다. 기존 관리 스택(Vue 3 + FastAPI + PostgreSQL + Redis/Celery + Python Worker)을 유지하며, Windows 대용량 VHDX 전송 병목은 `.NET GZipStream (Fastest)` + 8-스레드 병렬 WinRM + POSIX `os.pwrite()`로 해소하였다(실측 27.2× 가속). Rust Engine은 향후 10 Gbps+ 초고속 대량 이전에서 측정된 병목이 확인될 때 선택 도입한다.

## 2. 시스템 아키텍처

```mermaid
flowchart LR
 UI[Vue 3 / Infinitystack UI v3.0] --> API[FastAPI Control Plane]
 API --> DB[(PostgreSQL)]
 DB --> O[Outbox Dispatcher]
 O --> Q[Celery / Redis 24h Visibility]
 Q --> W[Python Worker / PID Lease + 40s Heartbeat]
 W --> C[OS Capture Adapter]
 C --> R[Replication Engine]
 R --> S[(Immutable Generations / Auto GC)]
 S --> G[Guest Adaptation Engine]
 G --> I[qemu-img -p / check / compare -p]
 I --> H[Infinitystack Integration / curl -# Upload]
 H --> T[Harvester v1.8.2 VM / PVC / Network]
 R -. optional gRPC .-> Rust[Rust Engine]
 W --> DB
```

| 서비스 | 책임 | 권장 자원 |
|---|---|---|
| `p2v-frontend` | Nginx + Vue 3 SPA (외부 CDN 없는 폐쇄망 번들) | 1 vCPU, 512MB |
| `p2v-api` | FastAPI 제어 API, RBAC, 동적 Harvester 조회, 전역 JSON 오류 처리 | 2~4 vCPU, 4~8GB |
| `p2v-postgres` / `p2v-redis` | 영속 상태 권위 / 작업 전달 큐 (`visibility_timeout=86400`) | 4 vCPU, 8GB |
| `p2v-worker` | 캡처, 병렬 전송, 적응, `qemu-img`, Harvester 직접 업로드, 실시간 진척율 리포터 | 8 vCPU, 16GB+ |
| `/var/lib/p2v/staging` | 세대별 불변 RAW/VHDX, manifest, 작업본, QCOW2 (완료 시 자동 정리) | 작업별 3D~4D 권장 |
| `/var/lib/p2v/tools` | 폐쇄망용 `disk2vhd64.exe` 로컬 캐시 | 50MB |

## 3. 네트워크와 보안 경계

| 출발 → 목적 | 포트 | 프로토콜 / 용도 |
|---|---|---|
| 운영자 → Frontend / API | 5173 / 8000 / 443 | HTTP / HTTPS (운영 시 내부 CA TLS) |
| Worker → Linux 원본 | 22 | SSH (`.pem` / 패스워드, `cloudinitdisk` 자동 제외) |
| Worker → Windows 원본 | **5986 (HTTPS) 또는 `*5985` (HTTP, 예: 15985)** | WinRM (`*5985` 포트 자동 `http://` 선택 + HTTPS→HTTP 폴백) |
| Go Agent → Worker | 50052 | gRPC 블록 스트리밍 (선택 mTLS) |
| API/Worker → PostgreSQL | 5432 | 내부 DB 연결 |
| API/Worker → Redis | 6379 | 내부 Celery 브로커 |
| Worker → Infinitystack | 443 / 6443 | Kubernetes/Harvester REST API & Steve `?action=upload` 직접 스트리밍 |

## 4. 저장소 및 Staging 디렉터리 구조

```text
/var/lib/p2v/staging/<job-id>/<disk-id>/
  generations/000001.{raw|vhdx}          # 불변 1세대 이미지 (원본 훼손 금지)
  generations/000001.manifest.json       # SHA-256, logical_size, epoch (재개 근거)
  generations/000002.{raw|vhdx}          # Hash-Delta / CBT 증분 세대
  maps/000002.json                       # 4 MiB 블록 해시 맵
  test/work-g000001.{raw|vhdx}           # 격리 테스트 Guest Adaptation 작업본
  final/work-g000003.{raw|vhdx}          # 2-Stage Final Guest Adaptation 작업본
/var/lib/p2v/staging/<job-id>/
  <job-id>-<disk-id>-test-g{n}.qcow2     # 변환·검증 완료 QCOW2
/var/lib/p2v/tools/
  disk2vhd64.exe                         # 폐쇄망 자동 배포용 Disk2vhd 로컬 캐시
```

- **임시 파일 충돌 방지**: `.partial`, `.snapshot.tmp` 임시 파일에 PID 및 난수 접미사를 부여하고 `try/finally`에서 정리한다.
- **Staging 자동 정리(GC)**:
  - Step 16(`COMPLETED`) 완료 시 `cleanup_job_staging_directory(job.id)`를 자동 실행해 해당 Job의 Staging 디렉터리를 회수하고 `STAGING_STORAGE_CLEANED_UP` 감사 로그를 기록한다.
  - 기존 완료 Job 잔여 파일은 `POST /api/v1/staging/cleanup-completed` API로 일괄 회수한다.
  - 대시보드 Staging 사용량은 DB 추정이 아닌 `/var/lib/p2v/staging` 실제 바이트 합계를 반환한다.

## 5. 관리 API 및 UI 상세

### 5.1 REST API 계약 (v1.2 확장 반영)

| Method | Endpoint | 응답 및 동작 |
|---|---|---|
| POST | `/api/v1/sources` | 201, 원본 등록 (`.pem` BOM/CRLF 정규화, AES-256-GCM 저장, 중복 Hostname/IP:Port `409`) |
| **PATCH** | **`/api/v1/sources/{id}`** | **200, 원본 정보(`hostname`, `os_type`, `address`, `port`, `username`, `auth_type`, `secret_payload`) 수정. `secret_payload` 공란 시 기존 암호화 Credential 유지, 중복 `409`, 감사 로그 비밀값 마스킹** |
| POST | `/api/v1/sources/{id}/discovery` | 200, OS·디스크·파티션 탐색 (`cloudinitdisk` 제외, WinRM 오류 `502` 상세 반환) |
| **GET** | **`/api/v1/targets/harvester/namespaces`** | **200, 클러스터 Namespace 목록 (`default` 최상단 정렬)** |
| **GET** | **`/api/v1/targets/harvester/storage-classes`** | **200, 선택 가능 StorageClass 목록 (`harvester-longhorn` 기본 우선, `backingImage`/`longhorn-image-*` 제외)** |
| **GET** | **`/api/v1/targets/harvester/networks`** | **200, NetworkAttachmentDefinition + `management` 목록 (`storagenetwork`/`storage-net` 제외)** |
| **GET** | **`/api/v1/targets/harvester/ssh-keys`** | **200, Harvester `KeyPair` CRD 목록** |
| POST / PATCH / DELETE | `/api/v1/migration-plans` | Plan 생성·수정(`version` 증가, `spec_hash` 재계산, 승인 무효화)·삭제(활성 Job 시 `409`). `target.virtio_container_disk_image` 및 `replication_policy.cutover_mode` (`direct`\|`two_stage`) 지원 |
| POST | `/api/v1/migration-plans/{id}/execute` | 201, Outbox + Celery 비동기 디스패치 (`USE_CELERY_BROKER=true` 시 기본 `sync=false`, 중복 활성 Job `409`) |
| GET | `/api/v1/jobs/{id}` | 상태, 진행률, `metrics.live_transfer` (실시간 `step`, `sub_stage`, `disk_id`, `transferred_bytes`, `total_bytes`, `percent`, `speed_mbps`, `eta_seconds`) |
| POST | `/api/v1/jobs/{id}/{pause,resume,retry,cancel}` | 안전 제어 및 Checkpoint 재개 (실행 중 중복 호출 `409`) |
| POST | `/api/v1/jobs/{id}/resolve-ownership-conflict` | `delete_conflicting` 또는 `rename_and_resume` 승인 해소 후 Checkpoint 재개 |
| DELETE | `/api/v1/jobs/{id}` | 비실행 Job 삭제 (`cleanup_harvester`, `cleanup_staging` 지원; `PRODUCTION_ACTIVE` 보호) |
| **POST** | **`/api/v1/staging/cleanup-completed`** | **200, `COMPLETED` 상태 Job들의 잔여 Staging 디렉터리 일괄 정리 및 회수 바이트 반환** |
| POST | `/api/v1/jobs/{id}/cutover/{prepare,approve,execute}` | Direct 1-Pass 승격 또는 2-Stage Final 교체 전환 실행 |
| GET / PATCH | `/api/v1/settings` | 런타임 설정 조회·영속 저장 (`system_settings` DB + 토큰 암호화 + API/Worker 동기화) |

- **전역 구조화 JSON 오류 처리**: `backend/app/main.py`의 전역 `@app.exception_handler(Exception)`이 미처리 예외를 구조화 JSON(`detail`, `error_code`, `error_type`)으로 반환하고, 프론트엔드 `frontend/src/api.js`가 JSON/평문 오류 메시지를 일관되게 추출해 배너에 표시한다.

### 5.2 UI 설계 보강 (v1.2)
- **최근 시간 내림차순 기본 정렬**: `frontend/src/utils/tableSort.js`의 ISO-8601 `Date.parse()` 기반 비교로 모든 테이블을 최신순 기본 정렬.
- **실시간 경과 시간 및 16단계 진척율**: Job 전체 경과 시간(`formatJobElapsed`), 단계별 소요 시간(`formatStepElapsed`), 상단 실시간 진행률 패널(`.live-transfer-panel`), 16단계 박스 내 미니 진행바(`.step-mini-progress`, `--step-on-color` 테마 토큰 적용).
- **Plan Wizard 개선**: 동적 클러스터 리소스 드롭다운, Cutover 모드 선택, Windows 원본 선택 시 세로 배치(`credential-control`) `Windows VirtIO 이미지` 입력란(기본값 `registry.suse.com/suse/vmdp/vmdp:2.5.5`, 비우면 미장착).

## 6. PostgreSQL 데이터 설계

핵심 테이블 구조는 v1.1을 유지하며 다음 메타데이터 활용이 확장되었다:
- `migration_plans.target_config` (JSONB): `namespace`, `storage_class`, `network_name`, `ssh_key_names`, **`virtio_container_disk_image`** (`None`=기본값, `""`=미장착, 문자열=지정 이미지).
- `migration_plans.replication_policy` (JSONB): `cutover_mode` (`"direct"` 기본 | `"two_stage"`).
- `migration_jobs.metrics` (JSONB): `throughput_mbps`, `live_transfer` (진행 중 단계의 실시간 텔레메트리; 단계 완료·실패 시 자동 제거).
- `worker_leases`: `worker_id`를 `{settings.worker_id}-pid{os.getpid()}` 형식으로 기록해 동일 호스트 내 다중 프로세스 간에도 배타성을 보장한다.
- `automation_scripts`: `windows_disk2vhd_capture` 등 운영 스크립트를 DB에 보관하며 코드 기본 템플릿과 동기화한다.

## 7. Capture Adapter 상세 설계

### 7.1 Linux Discovery & 캡처 (`backend/app/worker/adapters/linux/`)
- `lsblk` 수집 시 `cloudinitdisk`, `iso9660`, `cidata`, 1 MiB 임시 seed 디스크를 자동 제외한다.
- LVM 서버는 LV Snapshot 생성 및 COW 감시, Non-LVM 서버(`FS_FREEZE`)는 `sync` + 비루트 `fsfreeze` 후 원시 블록 SSH 스트리밍 복제(`lvs`/`lvremove` 안전 우회)를 수행한다.

### 7.2 Windows WinRM 클라이언트 (`backend/app/worker/adapters/windows/winrm_client.py`)
- **자동 스킴 판별**: 포트가 `5985`이거나 `5985`로 끝나는 포트 포워딩(예: `15985`)이면 `http://`를 우선 선택하고, HTTPS 연결 실패 시 HTTP 폴백을 지원한다.
- **8,191자 `-EncodedCommand` 한계 극복**: 스크립트 길이가 임계치를 초과하면 인메모리 GZip+Base64 압축 래퍼(`IO.Compression.GZipStream`)로 전송하고, 극대형 스크립트는 청크 임시 `.ps1` 폴백으로 실행한다.

### 7.3 Windows Discovery & Disk2vhd 부트 안전 캡처 (`backend/app/worker/adapters/windows/replication.py`)
- **Discovery 정확도**: `cloudinitdisk` / 1 MiB 이하 RAW seed 디스크를 제외하고, `PartitionStyle == 'RAW'`를 `DynamicDisk`로 오탐하지 않도록 수정했다.
- **Disk2vhd 자동 배치(`ensure_remote_disk2vhd`)**:
  1. 원본에 `C:\Tools\disk2vhd64.exe`가 이미 있으면 즉시 재사용.
  2. 없으면 Worker 로컬 캐시(`/var/lib/p2v/tools/disk2vhd64.exe`)에서 36 KiB Base64 청크로 업로드 후 SHA-256 검증(폐쇄망 완전 지원).
  3. 로컬 캐시도 없을 때만 온라인 다운로드(`Disk2vhd.zip`) 폴백.
- **Session 0 무인 실행 및 Stall 감시**: `HKCU:\Software\Sysinternals\Disk2vhd\EulaAccepted = 1` 설정, `-accepteula -h` 옵션, PowerShell `$null = $proc.Handle` 선조회 후 `$proc.WaitForExit()`로 `ExitCode` 유실 방지, 90초간 출력 파일 미생성 시 강제 종료 및 오류 반환.
- **부트 파티션(`System Reserved` / `EFI`) 누락 방지 (v1.2 핵심 수정)**:
  - **원인**: Disk2vhd에 `C:`만 전달하면 드라이브 문자가 없는 활성 부트 파티션(`System Reserved`, MBR Partition 1 또는 `EFI System Partition`, GPT)이 빈 섹터로 남아 부팅 시 `A disk read error occurred`가 발생한다.
  - **단일 내부 디스크 부트 캡처**: `is_boot_disk=True` & `internal_disk_count <= 1`이면 공식 와일드카드 `*` (`-accepteula -h *`)를 전달해 `System Reserved`·`EFI`·`C:`·`Recovery`를 원본 그대로 한 번에 캡처한다. (Disk2vhd가 `-0.vhdx` 접미사로 생성할 경우 자동 감지·정규화)
  - **멀티 디스크 부트 캡처**: 대상 `DiskNumber`의 미할당 `IsActive` / `IsSystem` / EFI GUID(`{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}`) 파티션에 `Add-PartitionAccessPath`로 임시 드라이브 문자를 부여해 함께 캡처하고 `finally` 블록에서 `Remove-PartitionAccessPath`로 즉시 원복한다.
- **고속 병렬 WinRM VHDX 수신 (`pull_windows_vhdx_parallel`)**:
  - 원격에서 4 MiB 청크 단위로 `.NET GZipStream(CompressionLevel.Fastest)` 압축 → Base64 인코딩 전송.
  - Worker에서 8-스레드 병렬 수신 후 사전 크기 할당(`os.ftruncate`)된 파일에 POSIX `os.pwrite()`로 동시 기록(실측 27.2× 가속: `0.18 → 4.90 MiB/s`).
  - 로컬 SHA-256 검증 완료 후 `cleanup_remote_temp_vhdx()`로 원본의 임시 VHDX를 자동 삭제한다.

## 8. 다단계 실시간 진척율 아키텍처 (v1.2 신설)

[orchestrator.py](file:///wsl.localhost/ubuntu24/home/ubuntu/p2v-migration/glidestack/backend/app/worker/orchestrator.py)의 `_make_step_progress_reporter()`가 모든 장시간 단계의 공통 진행률 콜백(`progress_callback(transferred_bytes, total_bytes, speed_mbps, sub_stage)`)을 제공한다.
- **DB 경합 방지**: 2.5초 스로틀링(단계 전환·100% 완료 시 즉시 반영) + 독립 단기 `SessionLocal()` 세션 + 단계 시작 전 `db.commit()`으로 SQLite/PostgreSQL 트랜잭션 락 경합을 차단한다.
- **단계별 매핑**:

| 단계 | Job 진행률 구간 | 세부 `sub_stage` 및 계측 원천 |
|---|---|---|
| 4. `INITIAL_COPY` | `28% → 42%` | `preparing_disk2vhd`, `capturing_vhdx`, `transferring` (8-스레드 WinRM/SSH 누적 바이트), `verifying_sha256` |
| 5. `INCREMENTAL_SYNC` | `42% → 52%` | `syncing_delta` (8 MiB 청크 복제 및 Hash-Delta/gRPC 진행) |
| 6. `TEST_ADAPTATION` | `52% → 60%` | `hashing_source`(0→15%), `copying_work_image`(15→65%, 8 MiB 청크), `adapting_guest`(65→70%), `verifying_adaptation_hash`(70→100%) |
| 7. `CONVERSION` | `60% → 68%` | `converting_qcow2`(`qemu-img convert -p`, 0→65%), `checking_qcow2`(65→72%), `comparing_qcow2`(`qemu-img compare -p`, 72→92%), `hashing_qcow2`(92→100%) |
| 8. `IMAGE_REGISTRATION` | `68% → 76%` | `preparing_harvester_image`, `uploading_image`(`curl -#` stderr 파싱, 0→80%), `polling_harvester_import`(Harvester `status.progress`, 80→100%) |
| 9. `VM_PROVISIONING` | `76% → 84%` | `creating_vm` |
| 12~14. Cutover (2-Stage) | `90% → 96%` | `FINAL_SYNC`(`syncing_final_generation`), `FINAL_ADAPTATION`, `FINAL_IMPORT`(변환 0→50% + 업로드/폴링 50→100%) |

## 9. Guest Adaptation & 이미지 변환 (`adaptation/engine.py`, `conversion/qemu_img.py`)

- `GuestAdaptationEngine.adapt_disk_image(..., progress_callback=...)`: 원본 세대 파일은 절대 수정하지 않으며, 8 MiB 청크 복제와 전후 SHA-256 검증 과정 전체에서 실시간 진행률과 `MB/s`를 보고한다.
- `convert_image_to_qcow2(..., progress_callback=...)`: `subprocess.Popen` + `select.select`로 `qemu-img convert -p` 및 `qemu-img compare -p`의 `(XX.XX/100%)` 출력을 실시간 파싱하고 타임아웃을 엄격히 적용한다.

## 10. Infinitystack Integration Engine 상세 (`worker/harvester/client.py`)

### 10.1 직접 QCOW2 업로드 및 대용량 안정성 (`_stream_upload_qcow2`)
- `sourceType: "upload"`로 `VirtualMachineImage` CRD 생성 → Steve API `/v1/harvester/harvesterhci.io.virtualmachineimages/{ns}/{name}`에서 `?action=upload` URL 획득 → `curl -# --fail-with-body --speed-limit 1024 --speed-time 300 --max-time <eff_timeout> -F chunk=@<qcow2>`로 스트리밍 전송.
- `eff_timeout = max(3600, settings.harvester_image_poll_timeout_seconds, int((file_size / 1MiB) * 2))` (기본 `HARVESTER_IMAGE_POLL_TIMEOUT_SECONDS=7200`초 = 2시간).
- `stdout`은 `tempfile.TemporaryFile()`로 분리해 파이프 데드락을 원천 차단하고, `stderr`는 줄 버퍼로 파싱해 진행바(`#`, `%`) 문자를 제외한 실제 오류 메시지만 수집하며 Bearer 토큰을 `***MASKED***`로 치환한다.
- `_evaluate_image_status()`는 `RetryLimitExceeded=True`, `reason=UploadFailed`, `failed > 0`, `context canceled` / `unexpected eof`를 실패로 판정한다. 재시도 시 동일 Job 소유 실패/미완료 업로드 이미지를 자동 삭제하고 `GET == 404`까지 대기(최대 45초)한 뒤 재생성한다.

### 10.2 VM Manifest 및 Windows VirtIO 드라이버 이미지
- `resources.limits` (`cpu`, `memory`) 및 `resources.requests`를 모두 명시해 Infinitystack UI에서 할당 메모리가 정상 표시되도록 한다.
- PVC 크기: `max(1, math.ceil(size_bytes / 1024**3))` GiB.
- **Windows VirtIO 드라이버 CD-ROM**:
  - `settings.windows_virtio_container_disk_image` 기본값: `registry.suse.com/suse/vmdp/vmdp:2.5.5`.
  - Plan의 `target.virtio_container_disk_image`가 `None`이면 서버 기본값 사용, `""`(빈 문자열)이면 CD-ROM 미장착, 사용자 지정 문자열이면 해당 이미지(`imagePullPolicy: IfNotPresent`)를 장착한다.

## 11. 오케스트레이션 및 Cutover 모드 (`worker/orchestrator.py`)

| 모드 | 기본 여부 | Step 12~14 동작 | Step 15 Cutover 동작 | 장점 |
|---|---|---|---|---|
| **`direct` (Direct 1-Pass)** | **기본값** | `FINAL_SYNC`, `FINAL_ADAPTATION`, `FINAL_IMPORT` → **`SKIPPED`** | Step 8~9 검증 VM에 `PATCH` (`stage=final`)로 직접 운영 승격 | 전환 시간·스토리지 약 50% 절감 |
| **`two_stage` (2단계 검증)** | 선택 | 최종 증분 동기화 → 최종 적응 → 최종 QCOW2 변환·Import 수행 | 기존 Test VM 삭제 후 Final 이미지(`-final-pvc`) 기반 VM 생성 + 기존 Test 이미지 자동 정리 | 격리 테스트 쓰기 완전 분리 |

## 12. Worker 안정성, Lease 및 장애 처리 (`worker/celery_app.py`, `worker/orchestrator.py`)

- **Celery 장시간 작업 설정**: `task_acks_late=False`, `broker_transport_options={"visibility_timeout": 86400}` (24시간)으로 1시간을 초과하는 대용량 Windows 캡처/업로드 중 Redis가 태스크를 중복 재전송하는 현상을 차단한다.
- **PID 단위 배타적 Lease + 40초 하트비트**:
  - 획득자 ID: `f"{settings.worker_id}-pid{os.getpid()}"` (Step 4 완료 시 갱신 호출에도 동일 `worker_id=lease_holder_id` 전달).
  - 백그라운드 스레드가 40초마다 Lease TTL(120초)을 자동 연장한다.
  - `WORKER_LEASE_CONFLICT` 발생 시 실행 중인 Job을 `FAILED`로 덮어쓰지 않고 안전하게 종료한다.
- **Manifest 기반 재개**: Step 4 시작 시 `generations/000001.manifest.json`과 해당 파일이 유효하면 원본 캡처·전송을 생략하고 즉시 Checkpoint 커밋으로 이어간다.

| 오류 코드 | 원인 및 처리 |
|---|---|
| `WORKER_LEASE_CONFLICT` | PID 단위 Lease 보호. 중복 태스크 안전 스킵 (실행 중 Job 보호) |
| `IMAGE_IMPORT_FAILED (rc=28)` | 대용량 업로드 타임아웃(기본 2시간+ 동적 확장). 재시도 시 `UploadFailed` 이미지 자동 삭제·재생성 후 Step 8부터 재개 |
| `RESOURCE_OWNERSHIP_CONFLICT` | 자동 삭제 금지, UI에서 `delete_conflicting` 또는 `rename_and_resume` 승인 해소 |
| `SNAPSHOT_OVERFLOW` / `BITLOCKER_VOLUME_BLOCKED` | 비재시도(`retryable=False`), 원인 해소 후 재실행 |
| `SOURCE_FENCE_UNKNOWN` | Split-brain 방지 위해 대상 운영 기동 차단 |

## 13. 폐쇄망 오프라인 빌드·배포 절차

외부 Docker Hub 접근이 차단된 폐쇄망 환경에서는 로컬 캐시 이미지를 베이스로 오프라인 증분 빌드를 수행한다:

```bash
# 1. 프론트엔드 빌드 및 이미지 갱신
cd frontend && npm run build
printf 'FROM glidestack-p2v-frontend:latest\nRUN rm -rf /usr/share/nginx/html/*\nCOPY . /usr/share/nginx/html\n' \
  | DOCKER_BUILDKIT=0 docker build -t glidestack-p2v-frontend:latest -f - ./frontend/dist

# 2. 백엔드 API / Worker 이미지 갱신
printf 'FROM glidestack-p2v-api:latest\nCOPY . /app\n' \
  | DOCKER_BUILDKIT=0 docker build -t glidestack-p2v-api:latest -f - ./backend
printf 'FROM glidestack-p2v-worker:latest\nCOPY . /app\n' \
  | DOCKER_BUILDKIT=0 docker build -t glidestack-p2v-worker:latest -f - ./backend

# 3. 무중단 주의: 실행 중인 Job이 없을 때 API/Worker 재기동 (Frontend는 상시 안전 재기동 가능)
docker compose up -d --no-build --force-recreate --no-deps p2v-frontend p2v-api p2v-worker
```

## 14. 검증 및 품질 게이트

- **단위/통합 테스트**: `backend/tests/` 30+ 테스트 케이스(AES-256-GCM 암호화, Non-LVM `FS_FREEZE`, Windows Disk2vhd 자동 배포·병렬 GZip 전송·단일/멀티 디스크 부트 파티션 캡처, 다단계 실시간 진척율 콜백, Windows VirtIO 이미지 기본값/비활성/오버라이드, Direct 1-Pass / 2-Stage Cutover, `PATCH /sources/{id}`, 소유권 충돌 해소 등).
- **접근성 및 UI 표준 감사**: `python3 .agents/skills/krds-a11y-audit/scripts/check_krds.py frontend` → `ERRORS: 0`, Infinitystack UI Standard v3.0 준수.

---
문서 끝 — P2V Detailed Design v1.2
