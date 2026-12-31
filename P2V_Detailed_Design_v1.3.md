# P2V Detailed Design v1.3

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform (GlideStack) |
| 버전 | **1.3** (2026-12-09) |
| 이전 버전 | Detailed Design v1.0 / v1.1 / v1.2 (보관됨) |
| 상위 요구사항 | `P2V_Migration_Platform_PRD_v1.4.md` |
| 대상 | Infinitystack / Custom SUSE Harvester v1.8.2 (다중 클러스터 지원) |
| 확장 | Barastack / Custom SUSE Rancher v2.14.3 |
| 상태 | **구현 완료 및 실클러스터 검증 반영판** |
| 범위 | x86 Linux/Windows 물리·가상 서버 내부 디스크, 폐쇄망 |

## 문서 개정이력 (Revision History)

| 버전 | 일자 | 작성/반영 | 주요 변경 내용 |
|---|---|---|---|
| v1.0 | 2026-11-29 | Architecture Team | 초기 상세 설계 (FastAPI/PostgreSQL/Celery/Worker, Linux/Windows Adapter, Harvester CRD 계약) |
| v1.1 | 2026-12-05 | Platform Team | Guest Adaptation Engine, 4 MiB Hash-Delta, `system_settings` 영속화, Non-LVM `FS_FREEZE`, 소유권 충돌 승인 API |
| v1.2 | 2026-12-07 | Platform Team | Windows WinRM 병렬 GZip 전송(`os.pwrite`) & Disk2vhd 부트 파티션 캡처, 16단계 실시간 진척율 리포터, Harvester 동적 리소스 조회·2시간+ 직접 업로드·`UploadFailed` 자동 복구·`resources.limits`·Windows VirtIO 이미지 설정화, Direct 1-Pass / 2-Stage Cutover, Celery 24h visibility / PID Lease / 40s 하트비트 / `000001.manifest.json` 재개, Step 16 Staging 자동 정리, `PATCH /sources/{id}` 및 전역 JSON 오류 핸들러 |
| **v1.3** | **2026-12-09** | **Platform Team** | **다중 Infinitystack 클러스터(`infinitystack_endpoints` 테이블, CRUD/기본 전환 API, `HarvesterAdapter.for_cluster()`), NIC 모델 6종(`SUPPORTED_NIC_MODELS`), Windows VSS Writer `is_vss_writer_healthy()`(`[5] Waiting for completion/No error` 정상 허용·전이 상태 3회 재조회·`VSS_WRITER_ERROR` 전용 Remediation), Windows SMB 직접 스테이징(`net use` + Zero-Copy `shutil.move`)·로컬 대용량 NTFS 자동 선택·Disk2vhd 180s stall 및 Win10/11 OEM/WinRE 자동 폴백·실사용량 Discovery, 스테이징 공간 최적화 3종(Linux Sparse `SEEK_CUR`, `qemu-img convert -c`, 중간 작업본/Direct 업로드 후 즉시 회수), 비커스텀 내장 스크립트 자동 업그레이드 및 Docker 이미지 빌드 동기화 검증** |

---

## 1. 설계 결정 및 범위

Any-to-Infinitystack 전략을 적용한다. P0(상용 P2V 핵심 기능) 구현과 실클러스터(Infinitystack v1.8.2) 검증을 기준으로 본 설계서를 최신화한다. 기존 관리 스택(Vue 3 + FastAPI + PostgreSQL + Redis/Celery + Python Worker)을 유지하며, 다음 4개 축으로 운영 안정성과 스토리지/전송 효율을 고도화하였다:
1. **다중 Infinitystack 클러스터 아키텍처**: `infinitystack_endpoints` 테이블과 `HarvesterAdapter.for_cluster(db, cluster_id)` 팩토리로 복수의 대상 클러스터를 Plan·Job 단위로 격리 제어한다.
2. **Windows 캡처·전송 이중 경로**: SMB 직접 스테이징(LAN 속도·원본 로컬 공간 무부담·Worker Zero-Copy 이동)과 `.NET GZipStream (Fastest)` + 8-스레드 병렬 WinRM(`os.pwrite`, 실측 27.2× 가속)을 선택 운영한다.
3. **VSS/Disk2vhd 실환경 내성 강화**: `[5] Waiting for completion / No error` 정상 판정, 일시 전이 상태 3회 재조회, Win10/11 OEM/WinRE Recovery 파티션 자동 폴백, 로컬 여유 NTFS 드라이브 자동 선택을 내장한다.
4. **스테이징 공간 최적화**: Linux Sparse 쓰기(`SEEK_CUR`), QCOW2 `-c` 압축(40~50% 절감), 단계 완료 직후 중간 아티팩트 즉시 회수로 Staging 피크 점유율을 최소화한다.

## 2. 시스템 아키텍처

```mermaid
flowchart LR
 UI[Vue 3 / Infinitystack UI v3.0] --> API[FastAPI Control Plane]
 API --> DB[(PostgreSQL)]
 DB --> O[Outbox Dispatcher]
 O --> Q[Celery / Redis 24h Visibility]
 Q --> W[Python Worker / PID Lease + 40s Heartbeat]
 W --> C[OS Capture Adapter]
 C --> R[Replication Engine / Linux Sparse & Windows SMB or WinRM GZip]
 R --> S[(Immutable Generations / Immediate & Auto GC)]
 S --> G[Guest Adaptation Engine / NIC 6 Models]
 G --> I[qemu-img convert -c -p / check / compare -p]
 I --> H[HarvesterAdapter.for_cluster / curl -# Upload]
 H --> T1[Infinitystack Cluster A]
 H --> T2[Infinitystack Cluster B ...]
 R -. optional gRPC .-> Rust[Rust Engine]
 W --> DB
```

| 서비스 | 책임 | 권장 자원 |
|---|---|---|
| `p2v-frontend` | Nginx + Vue 3 SPA (외부 CDN 없는 폐쇄망 번들) | 1 vCPU, 512MB |
| `p2v-api` | FastAPI 제어 API, RBAC, 다중 클러스터 관리·동적 조회, 전역 JSON 오류 처리 및 토큰/비밀번호 마스킹 | 2~4 vCPU, 4~8GB |
| `p2v-postgres` / `p2v-redis` | 영속 상태 권위(`infinitystack_endpoints`, `system_settings`) / 작업 전달 큐 (`visibility_timeout=86400`) | 4 vCPU, 8GB |
| `p2v-worker` | 캡처, Sparse/SMB/병렬 WinRM 전송, 적응, `qemu-img -c`, 클러스터별 Harvester 직접 업로드, 실시간 진척율 리포터 | 8 vCPU, 16GB+ |
| `/var/lib/p2v/staging` | 세대별 불변 RAW/VHDX, manifest, 작업본, 압축 QCOW2 (중간 아티팩트 즉시 회수 + 완료 시 자동 정리) | 작업별 2D~3D 권장 (최적화 활성 시) |
| `/var/lib/p2v/tools` | 폐쇄망용 `disk2vhd64.exe` 로컬 캐시 | 50MB |

## 3. 네트워크와 보안 경계

| 출발 → 목적 | 포트 | 프로토콜 / 용도 |
|---|---|---|
| 운영자 → Frontend / API | 5173 / 8000 / 443 | HTTP / HTTPS (운영 시 내부 CA TLS) |
| Worker → Linux 원본 | 22 | SSH (`.pem` / 패스워드, `cloudinitdisk` 자동 제외, Sparse 스트리밍) |
| Worker → Windows 원본 | 5986 (HTTPS) 또는 `*5985` (HTTP, 예: 15985) | WinRM (`*5985` 포트 자동 `http://` 선택 + HTTPS→HTTP 폴백) |
| Windows 원본 → Staging SMB 공유 (선택) | **445** | **SMB/CIFS (UNC 공유로 Disk2vhd 직접 VHDX 생성, `net use` 세션 종료 시 자동 해제)** |
| Go Agent → Worker | 50052 | gRPC 블록 스트리밍 (선택 mTLS) |
| API/Worker → PostgreSQL | 5432 | 내부 DB 연결 |
| API/Worker → Redis | 6379 | 내부 Celery 브로커 |
| Worker → Infinitystack 다중 클러스터 | 443 / 6443 | Kubernetes/Harvester REST API & Steve `?action=upload` 직접 스트리밍 |

## 4. 저장소 및 Staging 디렉터리 구조

```text
/var/lib/p2v/staging/<job-id>/<disk-id>/
  generations/000001.{raw|vhdx}          # 불변 1세대 이미지 (Linux Sparse / Windows VHDX)
  generations/000001.manifest.json       # SHA-256, logical_size, epoch (재개 근거)
  generations/000002.{raw|vhdx}          # Hash-Delta / CBT 증분 세대
  maps/000002.json                       # 4 MiB 블록 해시 맵
  test/work-g000001.{raw|vhdx}           # 격리 테스트 Guest Adaptation 작업본 (Step 7 통과 시 즉시 회수)
  final/work-g000003.{raw|vhdx}          # 2-Stage Final 작업본 (Step 14 변환 직후 즉시 회수)
/var/lib/p2v/staging/<job-id>/
  <job-id>-<disk-id>-test-g{n}.qcow2     # 압축 변환·검증 완료 QCOW2 (Direct 모드 Step 8 ACTIVE 시 즉시 회수)
/var/lib/p2v/staging/smb/                # (선택) Worker 컨테이너 마운트 Windows SMB 공유 로컬 경로
/var/lib/p2v/tools/
  disk2vhd64.exe                         # 폐쇄망 자동 배포용 Disk2vhd 로컬 캐시
```

- **임시 파일 충돌 방지**: `.partial`, `.snapshot.tmp` 임시 파일에 PID 및 난수 접미사를 부여하고 `try/finally`에서 정리한다.
- **단계별 즉시 회수 + 완료 시 전체 정리 (`staging_auto_cleanup_intermediates`, 기본 `true`)**:
  1. **Step 7 (`CONVERSION`) / Step 14 (`FINAL_IMPORT`)**: `qemu-img convert -c` + `check` 통과 즉시 `test/` 또는 `final/` 작업본(`work-g*`)을 삭제하고 회수된 GiB를 작업 로그(`QCOW2_CONVERT_AND_CHECK_PASSED`)에 기록한다.
  2. **Step 8 (`IMAGE_REGISTRATION`)**: `Direct 1-Pass` 모드(`cutover_mode != "two_stage"`)에서 Harvester 이미지 상태가 `ACTIVE`가 되면 Staging의 QCOW2와 원본 세대 파일(`staged_raw_paths`)을 즉시 삭제하고 회수 용량을 `HARVESTER_IMAGE_IMPORTED` 로그에 기록한다.
  3. **Step 16 (`COMPLETED`)**: `cleanup_job_staging_directory(job.id)`를 자동 실행해 해당 Job 디렉터리 전체를 정리하고 `STAGING_STORAGE_CLEANED_UP` 감사 로그를 기록한다.
  4. **수동 일괄 정리**: `POST /api/v1/staging/cleanup-completed` API로 기존 완료 Job 잔여 디렉터리를 일괄 회수한다.

## 5. 관리 API 및 UI 상세

### 5.1 REST API 계약 (v1.3 확장 반영)

| Method | Endpoint | 응답 및 동작 |
|---|---|---|
| **GET** | **`/api/v1/settings/infinitystack-apis`** | **200, 등록된 전체 Infinitystack 클러스터 목록 반환 (`token_configured` 불리언만 노출)** |
| **POST** | **`/api/v1/settings/infinitystack-apis`** | **201 (`ROLE_ADMIN`), 클러스터 신규 등록. 이름 대소문자 무시 중복 `409`, URL 스킴 검증, 토큰 AES-256-GCM 암호화, 기본 지정 시 기존 기본 해제 및 레거시 설정 동기화** |
| **PATCH** | **`/api/v1/settings/infinitystack-apis/{id}`** | **200 (`ROLE_ADMIN`), 클러스터 수정 (`clear_api_token` 지원, 유일 클러스터 기본 해제 `400` 차단)** |
| **POST** | **`/api/v1/settings/infinitystack-apis/{id}/set-default`** | **200 (`ROLE_ADMIN`), 기본 Infinitystack 클러스터 전환 및 `system_settings` 동기화** |
| **DELETE** | **`/api/v1/settings/infinitystack-apis/{id}`** | **200 (`ROLE_ADMIN`), 클러스터 삭제 (마지막 1개 삭제 `400` 차단, 기본 삭제 시 최선임 엔드포인트 자동 승격)** |
| POST / PATCH | `/api/v1/sources`, `/api/v1/sources/{id}` | 원본 등록·수정 (`.pem` BOM/CRLF 정규화, AES-256-GCM 저장, 중복 `409`, 공란 시 기존 비밀 유지) |
| POST | `/api/v1/sources/{id}/discovery` | 200, OS·디스크·파티션 탐색 (`cloudinitdisk` 제외, Windows 볼륨 실사용량 및 `c_free_bytes`/`disk2vhd_present` 수집) |
| GET | `/api/v1/targets/harvester/{preflight,capabilities,namespaces,storage-classes,networks,ssh-keys}?cluster_id=<id>` | **200, `cluster_id` 지정 클러스터 기준 Preflight 및 동적 리소스 조회 (미지정 시 기본 클러스터)** |
| POST / PATCH / DELETE | `/api/v1/migration-plans` | Plan 생성·수정(`version` 증가, `spec_hash` 재계산, 승인 무효화)·삭제. `target.cluster_id`, `target.nic_model`(6종), `target.virtio_container_disk_image`, `replication_policy.cutover_mode` 지원 |
| POST | `/api/v1/migration-plans/{id}/execute` | 201, Outbox + Celery 비동기 디스패치 (`USE_CELERY_BROKER=true` 시 기본 `sync=false`, 중복 활성 Job `409`) |
| GET | `/api/v1/jobs/{id}` | 상태, 진행률, `metrics.live_transfer`, `error_remediation`(`VSS_WRITER_ERROR` 등 전용 가이드) |
| POST | `/api/v1/jobs/{id}/{pause,resume,retry,cancel}` | 안전 제어 및 Checkpoint 재개 (실행 중 중복 호출 `409`) |
| POST | `/api/v1/jobs/{id}/resolve-ownership-conflict` | `delete_conflicting` 또는 `rename_and_resume` 승인 해소 후 Checkpoint 재개 (해당 Job 클러스터 라우팅) |
| DELETE | `/api/v1/jobs/{id}` | 비실행 Job 삭제 (`cleanup_harvester` 시 해당 Job 클러스터로 라우팅, `PRODUCTION_ACTIVE` 보호) |
| POST | `/api/v1/staging/cleanup-completed` | 200, `COMPLETED` 상태 Job들의 잔여 Staging 디렉터리 일괄 정리 및 회수 바이트 반환 |
| POST | `/api/v1/jobs/{id}/cutover/{prepare,approve,execute}` | Direct 1-Pass 승격 또는 2-Stage Final 교체 전환 실행 |
| GET / PATCH | `/api/v1/settings` | 런타임 설정 조회·영속 저장 (`qcow2_compression_enabled`, `staging_auto_cleanup_intermediates`, `windows_staging_smb_share/local_path/username/password`, `clear_windows_smb_password` 포함, 비밀값 AES-256-GCM 암호화 및 API/Worker 동기화) |

- **전역 구조화 JSON 오류 처리 및 비밀 마스킹 (`backend/app/main.py`)**: 전역 `@app.exception_handler(Exception)`이 미처리 예외를 구조화 JSON(`detail`, `error_code`, `error_type`)으로 반환하기 전, `get_all_configured_harvester_tokens()`로 캐시된 **모든 등록 클러스터의 Bearer 토큰**과 `settings.windows_staging_smb_password`를 `***MASKED***`로 일괄 치환한다.

### 5.2 UI 설계 보강 (v1.3)
- **Settings — 다중 Infinitystack API 관리 & 스토리지 최적화**:
  - 등록된 다중 Infinitystack 엔드포인트 목록(기본 배지, SSL 검증 여부, 토큰 구성 상태, 클러스터별 Preflight, 기본 지정, 수정/삭제) 관리 UI.
  - 런타임 설정 카드에 `스테이징 용량 최적화`(`QCOW2 압축 (-c)` / `중간 파일 자동 정리` 배지) 및 `Windows SMB 스테이징 공유`(`SMB 직접 캡처` / `WinRM 병렬 전송` 배지) 상태 표시 및 편집 모달 항목 추가.
- **Plan Wizard 확장**:
  - 대상 Infinitystack 클러스터 드롭다운 추가(선택 변경 시 해당 `cluster_id`로 Namespace/StorageClass/Network/SSH KeyPair 자동 재조회).
  - 네트워크 인터페이스(NIC) 모델 6종(`virtio`, `e1000`, `e1000e`, `ne2k_pci`, `pcnet`, `rtl8139`) 선택 드롭다운 추가(VirtIO 미설치 Windows 초기 부팅 시 `e1000`/`e1000e` 권장 안내).

## 6. PostgreSQL 데이터 설계

v1.2 스키마에 다음 테이블 및 설정 키가 추가되었다:
- **`infinitystack_endpoints` (신규 테이블, `backend/app/models/entities.py`)**:
  - 컬럼: `id` (PK, `istack-<hex8>` 또는 `infinitystack-local`), `name` (Unique, Indexed), `api_url`, `namespace`, `encrypted_api_token` (AES-256-GCM), `verify_ssl`, `ca_cert_path`, `is_default` (Indexed), `description`, `created_by`, `updated_by`, `created_at`, `updated_at`.
  - 불변식: `ensure_default_infinitystack_endpoint()`가 최소 1개 엔드포인트와 정확히 1개의 `is_default=True`를 보장하며, 기본 엔드포인트 변경 시 레거시 `system_settings`(`harvester_api_url`/`namespace`/`api_token`/`verify_ssl`)와 자동 동기화한다.
- **`system_settings` 확장 (`PERSISTED_SETTING_KEYS` / `SECRET_SETTING_KEYS`)**:
  - 신규 영속 키: `qcow2_compression_enabled`, `staging_auto_cleanup_intermediates`, `windows_staging_smb_share`, `windows_staging_smb_local_path`, `windows_staging_smb_username`, `windows_staging_smb_password`(비밀 키로 AES-256-GCM 암호화).
- **`migration_plans.target_config` (JSONB)**: **`cluster_id`**(대상 `InfinitystackEndpoint.id`, 미지정 시 기본 클러스터 자동 지정), `namespace`, `storage_class`, `network_name`, **`nic_model`**(`SUPPORTED_NIC_MODELS` 6종), `ssh_key_names`, `virtio_container_disk_image`.
- **`automation_scripts` 자동 업그레이드 (`backend/app/services/script_registry.py`)**:
  - 기동 시 `is_builtin=True` 스크립트의 `default_content`가 코드와 달라지면 `default_content`를 갱신하고, 운영자가 직접 수정하지 않은(`is_customized=False`) 스크립트는 `content`까지 최신 버전으로 자동 업그레이드(`version += 1`)한다.

## 7. Capture Adapter 상세 설계

### 7.1 Linux Discovery & Sparse 스트리밍 캡처 (`backend/app/worker/adapters/linux/replication.py`)
- `lsblk` 수집 시 `cloudinitdisk`, `iso9660`, `cidata`, 1 MiB 임시 seed 디스크를 자동 제외한다.
- LVM 서버는 LV Snapshot 생성 및 COW 감시, Non-LVM 서버(`FS_FREEZE`)는 `sync` + 비루트 `fsfreeze` 후 원시 블록 SSH 스트리밍 복제를 수행한다.
- **Sparse 블록 최적화 (v1.3 신설)**: SSH 스트림 수신 루프에서 `if any(chunk): out_f.write(chunk)` / `else: out_f.seek(len(chunk), os.SEEK_CUR)`를 수행하고 전송 완료 시 `out_f.truncate(bytes_written)`로 논리 크기를 맞춘다. SHA-256은 논리 전체 바이트 기준으로 계산해 무결성을 유지하면서 Staging 물리 디스크 점유를 크게 절감한다.

### 7.2 Windows WinRM 공통 PowerShell Executor (`backend/app/worker/adapters/windows/winrm_client.py`)
- **포트·전송·계정 호환**: 포트 `5985` / `*5985`(예: `15985`) 자동 `http://` 선택 + NTLM `message_encryption="auto"` 적용, `5986` HTTPS + HTTPS→HTTP 폴백, `LocalAccount`/`Domain`/`MicrosoftAccount` 지원, UTF-8 + CP949 디코딩으로 한글 호스트명/오류 메시지 보존.
- **공통 실행기 (`WindowsPowerShellExecutor`)**: Connection Test, Discovery, Precheck, VSS Snapshot, Disk Inventory, Replication(`replication.py` 비동기 러너 포함), Agent 배포 및 Cleanup 전 구간이 공통 Executor(`run_powershell`, `build_powershell_file_command`)를 사용한다.
- **실행 정책 준수 및 임시 PS1 안전 실행**:
  - 대형 스크립트는 기존 Base64 청크 전송 및 임시 `.b64`/`.ps1`(한글 호환 UTF-8 BOM 포함) 생성 방식을 유지하되, 기존 `& $s` 직접 호출을 **`& powershell.exe -NoLogo -NoProfile -NonInteractive [-ExecutionPolicy Bypass] -File $s`**로 교체하였다.
  - 운영 기본 모드(`WINDOWS_POWERSHELL_POLICY_MODE=strict`, `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=false`)에서는 조직의 Execution Policy(`Restricted`/`RemoteSigned`/`AllSigned`/`MachinePolicy`/`UserPolicy`)와 서명된 스크립트를 그대로 준수한다.
  - 명시적으로 승인된 PoC 모드(`strict`가 아닌 `poc_bypass` **AND** `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=true`)에서만 프로세스 범위 `-ExecutionPolicy Bypass`를 적용하며, `LocalMachine`/`CurrentUser` 정책 변경(`Set-ExecutionPolicy`)이나 `MachinePolicy`/`UserPolicy`/`AppLocker`/`WDAC` 해제는 일체 수행하지 않는다.
  - `$LASTEXITCODE`를 정확히 캡처해 `exit $exitCode`로 반환하고, `finally` 블록(및 청크 업로드 예외 핸들러)에서 성공/실패와 무관하게 임시 `.b64`/`.ps1` 파일을 반드시 삭제한다.
  - `PSSecurityException` / `UnauthorizedAccess` / `AppLocker` / `WDAC` / `ConstrainedLanguage` 발생 시 **`SOURCE_POWERSHELL_POLICY_BLOCKED` (Non-Retryable)**로 분류한다.

### 7.3 Windows VSS Writer 건강도 판정 고도화 (`backend/app/worker/adapters/windows/vss.py`)
- **`is_vss_writer_healthy(writer)` 신설**:
  - `_HEALTHY_LAST_ERRORS = {"no error", "none", "", "오류 없음"}` 이외의 `last_error`는 즉시 비정상(`False`) 판정.
  - 상태가 `[1] Stable` (`stable`, `[1]`, `안정`) 뿐만 아니라, 이전 WMI `Win32_ShadowCopy.Create` / `Disk2vhd` 실행 시 `BackupComplete` 미호출로 자연스럽게 남는 **`[5] Waiting for completion` (`waiting for completion`, `[5]`, `완료 대기`) + `No error`도 정상(`True`)으로 판정**한다.
  - 실제 실패 상태(`[7]~[12] Failed`) 또는 `Retryable error` 등 비정상 `last_error`는 엄격 차단한다.
  - `WindowsCaptureAdapter.run_precheck()`의 `VSS_WRITERS_STATUS`도 동일한 `is_vss_writer_healthy()` 함수를 사용해 Precheck와 Snapshot 단계의 판정 기준을 통일하였다.
- **일시 전이 상태 자동 재조회 (`_is_vss_writer_transient`)**:
  - `create_windows_vss_snapshot()`에서 Writer가 `[2]`, `[3]`, `[4]`, `[6]` (`Waiting for freeze`, `Waiting for thaw`, `Waiting for post snapshot`, `Initializing`)이며 `last_error`가 정상인 경우 **3초 간격 최대 3회 재조회** 후 최종 평가한다.
- **전용 오류 조치 가이드 (`orchestrator.py`)**:
  - `ERROR_REMEDIATION_MAP["VSS_WRITER_ERROR"]`를 등록해 실제 Writer 오류 발생 시 `vssadmin list writers` 확인, `VSS`/`CryptSvc`/`Winmgmt`/`WSearch` 재시작 또는 Plan의 `Crash-consistent` 폴백 허용을 안내한다.

### 7.4 Windows Discovery & Disk2vhd SMB/로컬 캡처 (`windows/discovery.py`, `windows/replication.py`)
- **Discovery 실사용량 정확도 개선**: 디스크별 `used_bytes`를 단순 `AllocatedSize`가 아닌 각 파티션 볼륨의 `Size - SizeRemaining` 합산으로 산출하고, `c_total_bytes`, `c_free_bytes`, `c_used_bytes`, `disk2vhd_present`를 함께 반환한다.
- **Windows SMB 공유 직접 스테이징 (v1.3 신설)**:
  - `windows_staging_smb_share`(UNC 경로)가 설정되면 원격 Windows에서 `net.exe use '<share>' '<pass>' '/user:<user>' /persistent:no`로 자동 마운트(오류 시 비밀번호 `***MASKED***` 치환) 후 Disk2vhd가 원본 로컬 디스크 대신 SMB 공유로 직접 VHDX를 기록한다.
  - Worker 컨테이너의 `windows_staging_smb_local_path`에 파일이 생성되면 `shutil.move()`로 동일 파일시스템 내 **Zero-Copy 이동**을 수행해 WinRM 전송을 완전 생략한다.
  - `finally` 블록에서 `net.exe use '<share>' /delete /y`로 SMB 세션을 안전하게 정리한다.
- **로컬 캡처 시 여유 NTFS 드라이브 자동 선택**:
  - SMB 미사용 시 기본 대상 드라이브(`C:`)의 여유 공간이 `max(20 GiB, 디스크 실사용량 × 1.15)` 미만이면, 고정 NTFS 볼륨 중 여유 공간이 가장 큰 드라이브(`<BestDrive>:\P2VTemp`)를 자동 선택한다.
  - 실제 생성 경로(`actual_remote_target`)를 JSON으로 반환받아 WinRM 병렬 수신 및 완료 후 원격 임시 VHDX 삭제에 일관 사용한다.
- **Disk2vhd 실행 견고화 및 Win10/11 OEM/WinRE 자동 폴백**:
  - 캡처 전 기존 잔여 `disk2vhd64`/`disk2vhd` 프로세스를 선종료하고 잔여 `*.vhdx`를 정리한다.
  - Stall 감지 타임아웃을 **180초**로 확대하고 `Find-Disk2vhdOutput`으로 `-0.vhdx` 등 접미사 생성 파일을 자동 정규화한다.
  - 단일 디스크 와일드카드 `*` 캡처가 Windows 10/11 숨김 OEM/WinRE Recovery 파티션 문제로 stall 또는 실패하면, **드라이브 문자가 있는 볼륨 + 임시 마운트된 `System Reserved`/EFI(Recovery 제외) 조합으로 자동 2차 재시도**한다(`finally`에서 임시 드라이브 문자 무조건 원복).
  - 실패 시 드라이브별 잔여 용량(`Drives=[...]`), 임시 디렉터리 파일 목록(`TempFiles=[...]`), 창 제목(`Window='...'`), 최근 Windows Application 로그의 `VSS` 오류 이벤트 최대 3건(`VSS Events: ...`)을 자동 수집해 예외 메시지에 포함한다.
- **병렬 WinRM VHDX 수신 (`pull_windows_vhdx_parallel`)**: SMB 미사용 시 4 MiB 청크 `.NET GZipStream(Fastest)` + 8-스레드 병렬 수신 + `os.pwrite()`(27.2× 가속)로 수신 후 SHA-256 검증 및 원격 임시 VHDX 자동 삭제.

## 8. 다단계 실시간 진척율 아키텍처

[orchestrator.py](file:///wsl.localhost/ubuntu24/home/ubuntu/p2v-migration/glidestack/backend/app/worker/orchestrator.py)의 `_make_step_progress_reporter()`가 모든 장시간 단계의 공통 진행률 콜백을 제공한다(2.5초 스로틀링 + 독립 단기 `SessionLocal()` 세션).

| 단계 | Job 진행률 구간 | 세부 `sub_stage` 및 계측 원천 |
|---|---|---|
| 4. `INITIAL_COPY` | `28% → 42%` | `preparing_disk2vhd`, `capturing_vhdx` (SMB 또는 로컬 Disk2vhd), `transferring` (SMB Zero-Copy 또는 8-스레드 WinRM/SSH Sparse), `verifying_sha256` |
| 5. `INCREMENTAL_SYNC` | `42% → 52%` | `syncing_delta` (8 MiB 청크 복제 및 Hash-Delta/gRPC 진행) |
| 6. `TEST_ADAPTATION` | `52% → 60%` | `hashing_source`(0→15%), `copying_work_image`(15→65%), `adapting_guest`(65→70%), `verifying_adaptation_hash`(70→100%) |
| 7. `CONVERSION` | `60% → 68%` | `converting_qcow2`(`qemu-img convert -c -p`, 0→65%), `checking_qcow2`(65→72%), `comparing_qcow2`(`qemu-img compare -p`, 72→92%), `hashing_qcow2`(92→100%) → **작업본 즉시 회수** |
| 8. `IMAGE_REGISTRATION` | `68% → 76%` | `preparing_harvester_image`, `uploading_image`(`curl -#` stderr 파싱, 0→80%), `polling_harvester_import`(Harvester `status.progress`, 80→100%) → **Direct 모드 시 Staging 파일 즉시 회수** |
| 9. `VM_PROVISIONING` | `76% → 84%` | `creating_vm` |
| 12~14. Cutover (2-Stage) | `90% → 96%` | `FINAL_SYNC`, `FINAL_ADAPTATION`, `FINAL_IMPORT`(압축 변환 0→50% + 작업본 즉시 회수 + 업로드/폴링 50→100%) |

## 9. Guest Adaptation & 압축 QCOW2 변환 (`adaptation/engine.py`, `conversion/qemu_img.py`)

- **Guest Adaptation (`GuestAdaptationEngine`)**:
  - 원본 불변성 검증(`source_sha256_before == source_sha256_after`) 및 8 MiB 청크 작업본 생성.
  - Windows NIC 모델 6종 매핑: `virtio`→`NetKVM`, `e1000`, `e1000e`, `ne2k_pci`, `pcnet`, `rtl8139`. 스토리지 버스(`virtio`→`viostor`, `scsi`→`vioscsi`, `sata`→`storahci`)에 맞는 DISM 드라이버 및 `Start=0` 오프라인 레지스트리 활성화 프로파일 생성.
- **압축 QCOW2 변환 (`convert_image_to_qcow2`)**:
  - `compress: Optional[bool] = None` 파라미터 추가(기본 `settings.qcow2_compression_enabled`, 기본값 `True`).
  - `use_compression=True` 시 `qemu-img convert -p -c -f <fmt> -O qcow2 <src> <dst>`를 실행하고 반환 메타데이터에 `"compressed": use_compression`을 기록한다.
  - `subprocess.Popen` + `select.select` 기반 실시간 진행률 파싱 및 타임아웃 엄격 적용.

## 10. Infinitystack 다중 클러스터 Integration Engine (`worker/harvester/client.py`)

### 10.1 클러스터 라우팅 팩토리 (`HarvesterAdapter.for_cluster`)
- `HarvesterAdapter.for_cluster(db, cluster_id=...)`가 `infinitystack_endpoints`에서 대상 클러스터를 조회해 해당 `api_url`, 복호화된 `api_token`, `verify_ssl`, `ca_cert_path`, `default_namespace`로 독립 어댑터 인스턴스를 생성한다.
- Plan 조회(`targets.py`), Job 파이프라인(`orchestrator.py`), 소유권 충돌 해소/Job 삭제(`jobs.py`), Cutover 실행(`orchestrator.py`) 전 구간이 Plan의 `target_config.cluster_id`를 통해 일관 라우팅된다.

### 10.2 직접 QCOW2 업로드 및 VM Manifest
- `sourceType: "upload"` + Steve `?action=upload` + `curl -# --fail-with-body --speed-limit 1024 --speed-time 300 --max-time <eff_timeout>` (최소 2시간, 대용량 동적 확장).
- `UploadFailed` / `RetryLimitExceeded` / `failed > 0` 감지 및 재시도 시 동일 Job 소유 실패 이미지 자동 삭제·404 확인·재생성.
- `resources.limits`(`cpu`, `memory`) 명시, PVC 크기 `max(1, math.ceil(size_bytes / 1024**3))` GiB, NIC 모델 6종 반영, Windows VirtIO `containerDisk` 이미지 설정화(`registry.suse.com/suse/vmdp/vmdp:2.5.5` 기본, `""` 시 미장착).

## 11. 오케스트레이션 및 Cutover 모드 (`worker/orchestrator.py`)

| 모드 | 기본 여부 | Step 12~14 동작 | Step 15 Cutover 동작 | Staging 정리 시점 |
|---|---|---|---|---|
| **`direct` (Direct 1-Pass)** | **기본값** | `FINAL_SYNC`, `FINAL_ADAPTATION`, `FINAL_IMPORT` → **`SKIPPED`** | Step 8~9 검증 VM에 `PATCH` (`stage=final`)로 직접 운영 승격 | Step 7 작업본 회수 → **Step 8 업로드 `ACTIVE` 직후 QCOW2·원본 세대 회수** → Step 16 디렉터리 정리 |
| **`two_stage` (2단계 검증)** | 선택 | 최종 증분 동기화 → 최종 적응 → 최종 압축 QCOW2 변환·Import 수행 | 기존 Test VM 삭제 후 Final 이미지(`-final-pvc`) 기반 VM 생성 + 기존 Test 이미지 자동 정리 | Step 7/14 작업본 회수 → Step 16 디렉터리 전체 정리 |

## 12. Worker 안정성, Lease 및 오류 처리 (`worker/celery_app.py`, `worker/orchestrator.py`)

- **Celery 장시간 작업 설정**: `task_acks_late=False`, `broker_transport_options={"visibility_timeout": 86400}` (24시간).
- **PID 단위 배타적 Lease + 40초 하트비트**: `{settings.worker_id}-pid{os.getpid()}` 단위 획득·연장, `WORKER_LEASE_CONFLICT` 시 실행 중 Job 보호.
- **Manifest 기반 재개**: `generations/000001.manifest.json` 유효 시 Step 4 원본 캡처·전송 생략.

| 오류 코드 | 원인 및 처리 |
|---|---|
| `VSS_WRITER_ERROR` | `[1] Stable` 및 `[5] Waiting for completion / No error`는 정상 허용. 실제 실패(`[7]~[12]` 또는 비정상 `last_error`) 시 `ERROR_REMEDIATION_MAP` 전용 가이드 출력(`vssadmin list writers` 확인, `VSS`/`CryptSvc`/`Winmgmt`/`WSearch` 재시작 또는 Plan `Crash-consistent` 폴백 허용) |
| `WORKER_LEASE_CONFLICT` | PID 단위 Lease 보호. 중복 태스크 안전 스킵 (실행 중 Job 보호) |
| `IMAGE_IMPORT_FAILED (rc=28)` | 대용량 업로드 타임아웃(기본 2시간+ 동적 확장). 재시도 시 `UploadFailed` 이미지 자동 삭제·재생성 후 Step 8부터 재개 |
| `RESOURCE_OWNERSHIP_CONFLICT` | 자동 삭제 금지, UI에서 `delete_conflicting` 또는 `rename_and_resume` 승인 해소 |
| `SNAPSHOT_OVERFLOW` / `BITLOCKER_VOLUME_BLOCKED` | 비재시도(`retryable=False`), 원인 해소 후 재실행 |
| `SOURCE_POWERSHELL_POLICY_BLOCKED` | 비재시도(`retryable=False`). 원본 Windows 실행 정책(`Restricted`/`AllSigned`/GPO/AppLocker/WDAC)에 의한 차단. 운영 환경은 서명된 스크립트 적용, 승인된 PoC 환경은 `WINDOWS_POWERSHELL_POLICY_MODE=poc_bypass` + `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=true` 설정 |
| `SOURCE_FENCE_UNKNOWN` | Split-brain 방지 위해 대상 운영 기동 차단 |

## 13. 폐쇄망 / 다중 환경 Docker 빌드·배포 절차

[docker-compose.yml](file:///wsl.localhost/ubuntu24/home/ubuntu/p2v-migration/glidestack/docker-compose.yml)의 `p2v-api`와 `p2v-worker`는 호스트 소스를 볼륨 마운트하지 않고 [Dockerfile](file:///wsl.localhost/ubuntu24/home/ubuntu/p2v-migration/glidestack/backend/Dockerfile) 빌드 시 `COPY . .`로 이미지에 포함한다. **다른 PC나 운영 서버에 소스를 갱신·배포할 때는 반드시 이미지를 재빌드하고 컨테이너 내부 코드가 최신인지 검증해야 한다.**

### 13.1 표준 배포 (Git 기반 / 온라인 또는 사내 레지스트리)
```bash
git pull origin main
docker compose build --no-cache p2v-api p2v-worker p2v-frontend
docker compose up -d --force-recreate

# 워커 컨테이너 내부 최신 코드 반영 검증
docker exec p2v-worker grep -n "is_vss_writer_healthy" /app/app/worker/adapters/windows/vss.py
```

### 13.2 완전 폐쇄망 오프라인 증분 빌드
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

# 3. 실행 중인 Job이 없을 때 재기동
docker compose up -d --no-build --force-recreate --no-deps p2v-frontend p2v-api p2v-worker
```

### 13.3 신규 환경변수 (`docker-compose.yml` / `.env`)
| 변수명 | 기본값 | 설명 |
|---|---|---|
| `QCOW2_COMPRESSION_ENABLED` | `true` | `qemu-img convert -c` 압축 변환 활성화 여부 |
| `STAGING_AUTO_CLEANUP_INTERMEDIATES` | `true` | 변환 직후 작업본 및 Direct 업로드 완료 직후 Staging 이미지 즉시 회수 여부 |
| `WINDOWS_STAGING_SMB_SHARE` | `""` | Windows Disk2vhd 직접 캡처 대상 SMB UNC 경로 (예: `\\172.21.73.106\p2v-staging`) |
| `WINDOWS_STAGING_SMB_LOCAL_PATH` | `""` | Worker 컨테이너 내 SMB 공유 마운트 경로 (예: `/var/lib/p2v/staging/smb`) |
| `WINDOWS_STAGING_SMB_USERNAME` | `""` | SMB 공유 접속 계정 (선택) |
| `WINDOWS_STAGING_SMB_PASSWORD` | `""` | SMB 공유 접속 비밀번호 (DB 저장 시 AES-256-GCM 암호화) |
| `WINDOWS_POWERSHELL_POLICY_MODE` | `strict` | Windows PowerShell 실행 정책 모드 (`strict`: 조직 정책/서명 스크립트 준수, `poc_bypass`: 승인된 PoC 프로세스 범위 Bypass) |
| `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED` | `false` | `poc_bypass` 모드 명시적 승인 플래그 (`true`와 `poc_bypass` 동시 충족 시에만 `-ExecutionPolicy Bypass` 적용) |

## 14. 검증 및 품질 게이트

- **단위/통합 테스트 (`backend/tests/`)**:
  - `test_agentless_mvp.py`: Windows VSS `[5] Waiting for completion / No error` 정상 통과 및 비정상 `last_error` 차단 검증, Disk2vhd 자동 배포·SMB/병렬 GZip 전송·부트 파티션 캡처, Linux Sparse 스트리밍, `qemu-img convert -c` 압축 검증, 다단계 실시간 진척율 콜백, Direct 1-Pass / 2-Stage Cutover, `PATCH /sources/{id}` 등.
  - `test_runtime_settings_persistence.py`: 다중 `InfinitystackEndpoint` CRUD·기본 승격·삭제 보호, `qcow2_compression_enabled`/`staging_auto_cleanup_intermediates`/`windows_staging_smb_*` DB 영속화 및 SMB 비밀번호 AES-256-GCM 암호화·초기화 검증.
  - `test_windows_powershell_executor.py`: `WindowsPowerShellExecutor`의 `strict` vs 승인된 `poc_bypass` 정책, `Restricted`/`AllSigned`/GPO/AppLocker/WDAC `SOURCE_POWERSHELL_POLICY_BLOCKED` Non-Retryable 분류, `& $s` 제거 및 `-NoLogo -NoProfile -NonInteractive -File $s` 실행, 성공/실패 임시 `.b64`/`.ps1` 삭제, 종료 코드 전달, 한글 CP949/UTF-8 BOM, HTTP 5985 NTLM 암호화/HTTPS 5986, MicrosoftAccount/LocalAccount, VSS 회귀 테스트 검증.
  - `test_prd_v12_design_v11.py`, `test_p2v_platform.py`: RBAC, Idempotency, Outbox, Guest Adaptation(NIC 6종 포함), 소유권 충돌 해소 등.
- **접근성 및 UI 표준 감사**: `python3 .agents/skills/krds-a11y-audit/scripts/check_krds.py frontend` → `ERRORS: 0`, Infinitystack UI Standard v3.0 준수.

---
문서 끝 — P2V Detailed Design v1.3
