# P2V Detailed Design v1.4

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform (GlideStack) |
| 버전 | **1.4** (2026-12-18, 2026-12-23 최신화) |
| 이전 버전 | Detailed Design v1.0 / v1.1 / v1.2 / v1.3 (보관됨) |
| 상위 요구사항 | `P2V_Migration_Platform_PRD_v1.5.md` |
| 대상 | Infinitystack / Custom SUSE Harvester v1.8.2 (다중 클러스터 지원) |
| 확장 | Barastack / Custom SUSE Rancher v2.14.3 |
| 상태 | **구현 완료 및 실클러스터 검증 반영판** |
| 범위 | x86 Linux/Windows 물리·가상 서버 내부 디스크 및 VHDX/VMDK/OVA 이미지, 폐쇄망 |

## 문서 개정이력 (Revision History)

| 버전 | 일자 | 작성/반영 | 주요 변경 내용 |
|---|---|---|---|
| v1.0 | 2026-11-29 | Architecture Team | 초기 상세 설계 (FastAPI/PostgreSQL/Celery/Worker, Linux/Windows Adapter, Harvester CRD 계약) |
| v1.1 | 2026-12-05 | Platform Team | Guest Adaptation Engine, 4 MiB Hash-Delta, `system_settings` 영속화, Non-LVM `FS_FREEZE`, 소유권 충돌 승인 API |
| v1.2 | 2026-12-07 | Platform Team | Windows WinRM 병렬 GZip 전송(`os.pwrite`) & Disk2vhd 부트 파티션 캡처, 16단계 실시간 진척율 리포터, Harvester 동적 리소스 조회·2시간+ 직접 업로드·`UploadFailed` 자동 복구·`resources.limits`·Windows VirtIO 이미지 설정화, Direct 1-Pass / 2-Stage Cutover, Celery 24h visibility / PID Lease / 40s 하트비트 / `000001.manifest.json` 재개, Step 16 Staging 자동 정리 |
| v1.3 | 2026-12-09 | Platform Team | 다중 Infinitystack 클러스터(`infinitystack_endpoints`), NIC 6종, Windows VSS Writer `is_vss_writer_healthy()`(`[5]/No error`), SMB 직접 스테이징, 스테이징 공간 최적화 3종, 비커스텀 내장 스크립트 자동 업그레이드 |
| **v1.4** | **2026-12-18** *(2026-12-23 최종)* | **Platform Team** | **보호그룹(Protection Group / Wave) 오케스트레이터(`protection_group_runner.py`, `protection_groups.py`) & 매핑 프로파일 일괄 Plan(`mapping_profiles.py`, `MappingProfile`/`ProtectionGroup`/`ProtectionGroupMember`), 대용량 디스크(`>= 300 GiB`) 2-Tier 스테이징 오프라인 자동 볼륨 축소·재구성(`disk_shrink.py`, `wimlib-imagex`/`rsync`, Windows NTFS·Linux XFS 지원), 독립 이미지 마이그레이션(`image_migrations.py`, `worker/image_migration.py`, 8 MiB 청크 업로드 + Nginx 64m), Harvester URL Download 우선 등록(`harvester_image_import_mode`) & Longhorn `validator.longhorn.io` SHA-512 체크섬 호환, 백업 300 GiB / VM 볼륨 500 GiB 가드레일 & Retry 스테이징 자원 자동 회수(`reclaim_job_retry_staging_resources`), Windows 공통 PowerShell Executor(`WindowsPowerShellExecutor`, `strict`/이중 승인 `poc_bypass`/`SOURCE_POWERSHELL_POLICY_BLOCKED`) & Disk2vhd 안정화, UI(`ProtectionGroupsView.vue`, `ImageMigrationView.vue`, `SearchableSelect.vue`, `BrandLogo.vue` 종이비행기 CI, `LoginView.vue` `Infinitystack(소버린 HCI)` 히어로 개편); *(2026-12-21~23)* `DiskPolicySchema` `auto_shrink_*`·`shrink_failure_policy`(`fail_fast` 기본 / `fallback_original`), Precheck `shrink_runtime` 진단, `PVC >= actual virtualSize` 불변식, 내부 운영 상수·변수 30종 `runtime_settings.py`·`Settings` UI 전면 노출, Windows VSS Partition Classification Engine(`classify_windows_partition`)·Volume GUID 직접 VSS 생성·`VSS_ACCESS_DENIED`/`VSS_INSUFFICIENT_STORAGE` Non-Retryable 가드·Job 단위 스냅샷 정리(`vss.py`·`discovery.py`·`orchestrator.py`), Disk2vhd 인수 정규화(`normalize_disk2vhd_arguments`)·8대 지표 Multi-Metric Stall Detection(`evaluate_multi_metric_stall`)·설정 가능 타임아웃(15s/300s/900s/3600s/120s)·비-원본 물리 디스크 임시 저장소 선택(`select_temp_storage_drive`)·Job 시작 시각 기준 VSS 이벤트 상관 분석(`filter_vss_events_for_job`)·Partial VHDX 라이프사이클(`replication.py`·`script_registry.py`)** |

---

## 1. 설계 결정 및 범위

Any-to-Infinitystack 전략을 적용한다. P0(상용 P2V + 대량 Wave 전환 + 독립 이미지 Import + 오프라인 볼륨 축소) 구현과 실클러스터(Infinitystack v1.8.2) 검증을 기준으로 본 설계서를 최신화한다. 기존 관리 스택(Vue 3 + FastAPI + PostgreSQL + Redis/Celery + Python Worker)을 유지하며 다음 6개 축으로 확장하였다:
1. **다중 Infinitystack 클러스터 & 고속 등록**: `infinitystack_endpoints` + `HarvesterAdapter.for_cluster()` + URL Download 우선(`sourceType=download`, 3× 가속, 미도달 시 `upload` 폴백) + Longhorn SHA-512 웹훅 호환.
2. **보호그룹(Wave) & 매핑 프로파일 대량 전환**: `MappingProfile` CIDR 서브넷 자동 매핑, 최대 250대 일괄 Plan, `ProtectionGroup` Tier 순차·동시성 제한(`max_concurrency` 1~5, 기본 2)·장애 정책(`PAUSE_ON_FAILURE`/`CONTINUE_OTHERS`), 운영 VM 보호 모의 VM 일괄 정리.
3. **대용량 디스크 스테이징 오프라인 자동 볼륨 축소**: `>= 300 GiB` 디스크 대상, 원본 서버 무영향, 스테이징 QCOW2에서 `ceil(사용량 × 1.30)` 크기로 NTFS/ext4 파일시스템 → 파티션 → `qemu-img resize --shrink` → `sgdisk -e` GPT 백업 헤더 재작성.
4. **독립 이미지 마이그레이션**: `VHDX`/`VMDK`/`OVA` 8 MiB 청크 업로드 → QCOW2 변환 → Infinitystack 이미지 등록 → VM 자동 생성.
5. **Windows PowerShell 보안 강화 & Disk2vhd 내성**: 공통 `WindowsPowerShellExecutor`(`strict` 기본 / 이중 승인 `poc_bypass` / `SOURCE_POWERSHELL_POLICY_BLOCKED`), `-accepteula` 제거, `HKCU`/`HKU\.DEFAULT` EULA, `-c` 직접 복사 폴백, 순수 `.NET DriveInfo`, `PSModulePath` 복원, `mountvol.exe` EFI/System Reserved 마운트, UTF-8 예외/FQID/라인 진단.
6. **스테이징 공간 전 생애주기 회수**: Linux Sparse + QCOW2 `-c` 압축 + 단계별 중간 작업본 회수 + **Retry 시 `quarantine`/임시/구세대 자동 회수** + Step 16 정리 + 모의 VM 일괄 정리.

## 2. 시스템 아키텍처

```mermaid
flowchart LR
 UI[Vue 3 / GlideStack UI v3.0] --> API[FastAPI Control Plane]
 API --> DB[(PostgreSQL)]
 DB --> O[Outbox Dispatcher]
 O --> Q[Celery / Redis 24h Visibility]
 Q --> W[Python Worker / PID Lease + 40s Heartbeat]
 W --> PG[ProtectionGroupRunner / Tier & Concurrency]
 W --> C[OS Capture Adapter & Common PS Executor]
 W --> IM[ImageMigrationWorker / VHDX·VMDK·OVA]
 C --> R[Replication Engine / Linux Sparse & Windows SMB or WinRM GZip]
 R --> S[(Immutable Generations / Retry & Auto GC)]
 S --> G[Guest Adaptation Engine / NIC 6 Models]
 G --> I[qemu-img convert -c -p / check / compare + Offline Disk Shrink]
 I --> H[HarvesterAdapter.for_cluster / URL Download or curl -# Upload]
 H --> T1[Infinitystack Cluster A]
 H --> T2[Infinitystack Cluster B ...]
 W --> DB
```

| 서비스 | 책임 | 권장 자원 |
|---|---|---|
| `p2v-frontend` | Nginx(`client_max_body_size 64m`) + Vue 3 SPA (외부 CDN 없는 폐쇄망 번들) | 1 vCPU, 512MB |
| `p2v-api` | FastAPI 제어 API, RBAC, 다중 클러스터·매핑 프로파일·보호그룹·이미지 마이그레이션 API, 전역 JSON 오류 처리 및 비밀 마스킹 | 2~4 vCPU, 4~8GB |
| `p2v-postgres` / `p2v-redis` | 영속 상태 권위(`infinitystack_endpoints`, `mapping_profiles`, `protection_groups`, `protection_group_members`, `image_migrations`, `system_settings`) / Celery 큐(`visibility_timeout=86400`) | 4 vCPU, 8GB |
| `p2v-worker` | 캡처, 전송, 적응, `qemu-img -c`, **오프라인 디스크 축소(`privileged: true`, `/dev:/dev`, `/lib/modules:/lib/modules:ro`, `kmod`/`kpartx`, `nbd` 자동 로드)**, 보호그룹 자동 진행, 클러스터별 Harvester 연동 | 8 vCPU, 16GB+ |
| `/var/lib/p2v/staging` | 세대별 불변 RAW/VHDX, manifest, 작업본, 압축 QCOW2, 독립 이미지 업로드 청크(단계별·Retry·완료 자동 회수) | 작업별 2D 권장 (동시성 2 기준) |
| `/var/lib/p2v/tools` | 폐쇄망용 `disk2vhd64.exe` 로컬 캐시 | 50MB |

## 3. 데이터 모델 확장 (`backend/app/models/entities.py`)

### 3.1 보호그룹 및 매핑 프로파일 테이블
- **`mapping_profiles`**:
  - `id`, `name` (unique), `description`, `cluster_id`, `namespace`, `storage_class`, `network_name`, `subnet_network_map` (JSON: `[{"cidr": "192.168.10.0/24", "network": "vlan10"}]`), `nic_model`, `disk_bus`, `virtio_container_disk_image`, `ssh_key_names` (JSON), `cutover_mode`, `incremental_copy`, `replication_mode`, `per_disk_streaming`, `max_vm_volume_gib`, `vm_name_prefix`, `vm_name_suffix`.
- **`protection_groups`**:
  - `id`, `name` (unique), `description`, `cluster_id`, `status` (`DRAFT` / `READY` / `RUNNING` / `PAUSED` / `TEST_READY` / `COMPLETED` / `FAILED`), `max_concurrency` (`1..5`, 기본 `2`), `on_failure_policy` (`PAUSE_ON_FAILURE` 기본 / `CONTINUE_OTHERS`), `mapping_profile_id`, `created_by`, `last_error`.
- **`protection_group_members`**:
  - `id`, `group_id` (FK), `plan_id` (FK), `source_id` (FK), `boot_order` (Tier, 기본 `1`), `current_job_id`, `member_state` (`PENDING` / `RUNNING` / `TEST_READY` / `COMPLETED` / `FAILED` / `SKIPPED`), `last_error`.
- **`image_migrations`**:
  - `id`, `name`, `source_filename`, `source_format` (`vhdx`/`vmdk`/`ova`), `cluster_id`, `namespace`, `storage_class`, `network_name`, `vm_name`, `cpu`, `memory_gib`, `disk_bus`, `nic_model`, `firmware`, `os_type`, `status`, `progress`, `upload_bytes_received`, `total_bytes`, `staging_source_path`, `staging_qcow2_path`, `harvester_image_name`, `target_vm_name`.

## 4. 보호그룹 Wave 실행기 (`backend/app/services/protection_group_runner.py`)

1. **상태 동기화 (`sync_protection_group_state`)**: 각 멤버의 `current_job_id`를 `MigrationJob.state`와 동기화(`CUTOVER_PENDING` → `TEST_READY`, `COMPLETED` → `COMPLETED`, `FAILED`/`NEEDS_ATTENTION` → `FAILED`, 그 외 활성 상태 → `RUNNING`).
2. **Tier 순차 및 동시성 슬롯 제어 (`advance_protection_group`)**:
   - `group.status == "PAUSED"`이면 신규 Job 기동 금지.
   - `on_failure_policy == "PAUSE_ON_FAILURE"` 상태에서 `FAILED` 멤버가 감지되면 그룹을 즉시 `PAUSED`로 전환하고 `last_error` 기록.
   - 미완료(`PENDING`/`RUNNING`) 멤버가 남아 있는 **가장 낮은 `boot_order` (현재 활성 Tier)**를 결정.
   - 현재 `RUNNING` 수 `< max_concurrency`이면 같은 활성 Tier 내 `PENDING` 멤버부터 신규 `MigrationJob`을 생성하고 Outbox/Celery로 디스패치.
   - 모든 멤버가 `TEST_READY` 이상이면 그룹 상태를 `TEST_READY`, 모두 `COMPLETED`이면 `COMPLETED`로 갱신.
3. **Orchestrator 훅 (`advance_protection_groups_for_job`)**: `orchestrator.py`에서 Job이 `CUTOVER_PENDING`, `COMPLETED`, `FAILED`, `NEEDS_ATTENTION`에 도달할 때마다 소속 보호그룹의 다음 슬롯/Tier를 자동 진행.
4. **모의(Test) VM 원클릭 일괄 정리 (`POST /api/v1/protection-groups/{id}/test-cleanup`)**:
   - 그룹 멤버 중 `PRODUCTION_ACTIVE` 상태가 아닌 테스트 VM만 대상으로 지정 클러스터의 Harvester VM·테스트 `VirtualMachineImage`·Staging 디렉터리를 일괄 정리(운영 전환 완료 VM은 절대 삭제 금지).

## 5. 대용량 디스크 스테이징 오프라인 자동 축소 (`backend/app/worker/conversion/disk_shrink.py`)

### 5.1 목표 용량 산정 (`compute_disk_shrink_plan`)
- 적용 기준: `auto_shrink_enabled=True` AND `physical_gib >= auto_shrink_threshold_gib` (기본 `300 GiB`) AND `used_bytes > 0`.
- 목표 크기: `target_gib = clamp(ceil(used_gib * (1 + headroom_pct / 100)), 20, min(physical_gib, max_vm_volume_gib))` (기본 `headroom_pct=30`, `max_vm_volume_gib=500`).
  - 예: 물리 2 TB(1,823 GiB) / 사용 130 GiB → `ceil(130 × 1.30) = 169 GiB` (약 1,654 GiB 절감).
- 수동 `target_volume_sizes_gib[disk_id]` 지정 시 해당 값 우선(500 GiB 상한). 절감 폭이 `5 GiB` 미만이면 축소 생략.

### 5.2 안전한 2-Tier 오프라인 축소·재구성 파이프라인 (`shrink_qcow2_image_offline`)
`convert_image_to_qcow2()` 내부에서 `qemu-img check + compare` 무손실 검증 직후 **Tier 1(고속 In-place 축소) → Tier 2(신규 타겟 QCOW2 재구성)** 순으로 수행한다(원본 서버 및 불변 세대 파일 무영향):
1. **런타임 검사 및 Precheck 진단 (`check_shrink_runtime_available`, `get_shrink_runtime_diagnostics`)**: `qemu-nbd`, `qemu-img`, `parted`, `blkid` 및 `/dev/nbd*` 존재 확인. `/dev/nbd*`가 없고 `modprobe`가 있으면 `modprobe nbd max_part=16`을 자동 시도한다. `migration_plans.py` Precheck 응답에 `shrink_runtime` 진단 결과를 포함한다.
2. **Tier 1 — 고속 In-place 축소 (`_shrink_qcow2_tier1_inplace`)**:
   - `qemu-nbd --connect=/dev/nbdX` → `partprobe` + `partx -u` (`max_part=0` 호스트는 `kpartx -av` `/dev/mapper/nbdXpN` 자동 폴백).
   - **NTFS**: `ntfsresize --info --force --no-action` 실패 시 스테이징 사본에 `ntfsfix -d` 실행 후 `--force --force` 재시도. 최소 크기가 목표 크기를 초과하면 `_preclean_ntfs_staging_partition()`으로 `pagefile.sys`/`hiberfil.sys`/`swapfile.sys`를 스테이징 사본에서 사전 삭제 후 재산정.
   - **ext2/3/4**: `e2fsck -f -p` → `resize2fs -P` × `dumpe2fs -h` 블록 크기.
   - **안전 순서**: 파일시스템 우선 축소 → `kpartx -d` 점유 해제 → `sgdisk -e` GPT 정합 → 후행 Recovery/OEM 정리(`parted rm`) → `parted resizepart` → `qemu-nbd --disconnect` → `qemu-img resize --shrink` → GPT 백업 헤더 `sgdisk -e`.
3. **Tier 2 — 신규 타겟 QCOW2 재구성 (`rebuild_qcow2_to_target_size`, 자동 전환)**:
   - Tier 1이 **NTFS 비이동 메타데이터 끝단 고정**, **Linux XFS**, **비-복구 후행 파티션**, **`ntfsresize` 실패** 등으로 목표 크기를 달성하지 못하면 자동 실행된다.
   - 처음부터 목표 크기(`target_gib`)의 신규 QCOW2(`qemu-img create -f qcow2 <rebuild.qcow2> <target_bytes>`)를 생성하고 원본(`--read-only`)과 타겟을 2개의 NBD 디바이스에 동시 연결한다.
   - GPT Disk GUID(`sgdisk -U`) 및 파티션 Type/Unique GUID(`sgdisk -t/-u`)를 보존하며 EFI/MSR/System Reserved 등 선행 부트 파티션을 섹터 1:1 복제(`dd`)한다.
   - 메인 OS/데이터 파티션 이식:
     - **Windows NTFS**: `mkntfs -f -Q` 포맷 후 `wimlib-imagex capture` → `apply`로 Windows NTFS ACL·재분석 지점·하드링크·ADS 100% 보존 이식(미설치 시 `ntfs-3g` + `rsync` 폴백).
     - **Linux ext2/3/4 & XFS**: 원본 UUID/Label 보존 포맷(`mkfs.ext4 -U` / `mkfs.xfs -m uuid=`) 후 `rsync -aHAX --numeric-ids` 이식.
   - `qemu-img check --output=json` 검증 후 원본 스테이징 QCOW2를 원자적으로 교체(`os.replace`).
4. **검증 게이트 & 실패 정책 (`shrink_failure_policy`) 및 PVC 불변식**:
   - `DiskPolicySchema`에 `auto_shrink_*` 및 `shrink_failure_policy`(`fail_fast` 기본 / `fallback_original`)를 정식 선언해 Plan 저장 시 유실되지 않도록 보장한다.
   - **`fail_fast` (권장 기본값)**: Tier 1·Tier 2 모두 실패해 목표 크기 QCOW2를 생성하지 못하면 2 TB 이미지를 Harvester에 등록하지 않고 `DISK_SHRINK_FAILED_STRICT` 오류와 원인을 즉시 반환한다.
   - **`fallback_original`**: 명시적 허용 시 원본 가상 크기 그대로 등록하며, `orchestrator.py`의 `_compute_target_vm_disk_size_gib()`(`max(target_gib, actual_gib)`) 및 `image_migration.py`(`vol_gib >= vsize_gib`)가 `PVC >= actual virtualSize` 불변식을 유지해 `Unbound PVC / Unschedulable` 오류를 원천 차단한다.

## 6. Windows 공통 PowerShell Executor & Disk2vhd 안정화 (`worker/adapters/windows/`)

### 6.1 공통 `WindowsPowerShellExecutor` (`winrm_client.py`)
- 모든 Windows 원격 실행(Connection Test, Discovery, Precheck, VSS Snapshot, Disk Inventory, Replication, Cleanup)이 단일 Executor를 경유.
- **정책 모드**:
  - `strict` (기본): `-ExecutionPolicy Bypass`를 절대 주입하지 않고 조직 정책 및 서명 스크립트를 준수.
  - `poc_bypass`: `WINDOWS_POWERSHELL_POLICY_MODE=poc_bypass` **AND** `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=true` 이중 충족 시에만 프로세스 범위 `-ExecutionPolicy Bypass` 적용.
- 실행 형식: `powershell.exe -NoLogo -NoProfile -NonInteractive [-ExecutionPolicy Bypass] -File $s` (기존 `& $s` 제거, Base64 전송 + 임시 `.b64`/`.ps1` `finally` 무조건 삭제, 정확한 `$LASTEXITCODE` 반환, UTF-8 BOM + CP949 디코딩).
- `PSSecurityException` / `UnauthorizedAccess` 감지 시 Non-Retryable **`SOURCE_POWERSHELL_POLICY_BLOCKED`**로 분류.

### 6.2 Windows VSS Partition Classification & Volume GUID 엔진 (`discovery.py`, `vss.py`, `orchestrator.py`)
- **Partition Classification Engine (`classify_windows_partition`)**: `Win32_Volume` 조인을 통해 `EFI`, `MSR`, `SYSTEM_RESERVED`(`SystemVolume=True, BootVolume=False` 예: 47.03 MB), `RECOVERY`, `OS`, `DATA`, `NETWORK_OR_NON_FIXED`(`DriveType != 3`) 7종으로 분류하고 `disk_metadata`에 `volume_guids`·`classified_partitions`·`drive_letters`(`C:` 최우선)를 저장.
- **전용 시스템 예약 파티션 분리 및 부팅 정보 보존**: `SYSTEM_RESERVED`/`EFI`/`MSR`/`RECOVERY`/네트워크 드라이브는 `Win32_ShadowCopy.Create` 대상에서 제외(`strategy=SYSTEM_PARTITION_COPY`)해 `ReturnValue=6`을 원천 차단하며, 복제 단계에서는 부트 파티션(MBR/GPT, Active, Boot Manager, BCD)을 누락 없이 보존.
- **Volume GUID 직접 VSS 생성 & 상세 진단**: OS/Data 고정 NTFS 볼륨은 임시 드라이브 문자(`Z:`) 없이 **`Volume GUID` (`\\?\Volume{...}\`)**로 `Invoke-CimMethod Win32_ShadowCopy.Create`를 호출하며, 실패 시 `VolumeGUID`, `DriveLetter`, `PartitionType`, `Context`, `ReturnValue`, `HRESULT`, `ExecUser`(`whoami`), `CorrelationID`(`job.trace_id`)를 모두 기록.
- **Non-Retryable 가드 & Job 단위 정리**: `VSS_ACCESS_DENIED`(`ReturnValue=1`/`0x80070005`) 및 `VSS_INSUFFICIENT_STORAGE`(`ReturnValue=6`)는 `NON_RETRYABLE_ERROR_CODES`에 등록해 자동 재시도를 차단(일시 경합 `7/9/10/12`만 재시도). 다중 디스크 스냅샷 중 실패 시 해당 Job이 생성한 `shadow_id`만 `/Shadow='{shadow_id}'`로 정리하며 기존 백업 스냅샷·원본 파티션/ACL/UAC는 일절 변경하지 않음.

### 6.3 Disk2vhd 분리 실행기 & Multi-Metric Stall Detection (`replication.py`, `script_registry.py`)
- **인수 정규화 (`REP-001`, `normalize_disk2vhd_arguments`)**: 드라이브 경로 정규화(`c:\` → `C:`), 플래그(`-c`/`-h`) 선두 배치, 대소문자 무시 중복 제거(`Z: Z: C:` 행 원천 차단), `.vhdx` 출력 경로 검증.
- **8대 지표 Multi-Metric Stall Detection (`REP-002`, `evaluate_multi_metric_stall`)**: `VHDX Length`, `LastWriteTimeUtc`, `ReadTransferCount`, `WriteTransferCount`, `ReadOperationCount`, `WriteOperationCount`, `TotalProcessorTime`, `HasExited`를 종합 감시. 모든 지표가 정체된 경우에만 무진행 타이머를 누적하고 경고(`900s`) → 타임아웃(`3600s`) → 최종 재확인(`120s`) 후 종료하며, 전체 상한(`28800s`)으로 CPU 단독 무한 루프 방지.
- **비-원본 물리 디스크 임시 저장소 선택 (`REP-004`, `select_temp_storage_drive`)**: 로컬 캡처 시 현재 복제 대상이 아닌 다른 물리 디스크의 고정 NTFS 드라이브를 최우선 선택(`C:` 캡처 시 `D:\P2VTemp`, `D:` 캡처 시 `C:\P2VTemp`)해 `-c` 자기 캡처 정체 방지.
- **Job 시작 시각 기준 VSS 이벤트 상관 분석 (`REP-005`, `filter_vss_events_for_job`)**: `StartTime = $jobStartedLocal` 필터로 현재 Job 시작 이후 VSS 이벤트(`EventID`, `ProviderName`, `HRESULT`)만 수집해 과거 VSS 오류 오판 차단.
- **Partial VHDX 라이프사이클 (`REP-006`)**: 정상 종료(`ExitCode=0`) 및 SHA-256 검증 전 완료/업로드 금지, 매 시도 전 미검증 `.partial.vhdx` 초기화, 실패 시 `finally`에서 해당 Job 소유 `.partial.vhdx`·임시 마운트만 자동 정리(`disk2vhd_preserve_partial_on_failure=true` 시 관리자 진단용 보존).
- **기존 내성 기능 유지**: `-accepteula` 제거, `HKCU`/`HKU\.DEFAULT` EULA, `PSModulePath` 복원, `mountvol.exe` EFI/System Reserved 마운트, 20초 Usage 팝업 감지 시 `-c` 폴백, VHDX 재개 경로 복원.

## 7. 독립 이미지 마이그레이션 & Harvester 고속 연동 (`image_migrations.py`, `harvester/client.py`)

- **독립 이미지 마이그레이션 (`FR-014`)**:
  - `POST /api/v1/image-migrations` → `POST .../{id}/upload-chunk` (8 MiB 청크 스트리밍, Nginx `client_max_body_size 64m`) → `POST .../{id}/start` → Celery 워커(`worker/image_migration.py`)에서 `VHDX`/`VMDK`/`OVA`(내부 VMDK 추출) → QCOW2 변환 → Harvester 이미지 등록 → VM 자동 생성.
- **Harvester URL Download 우선 등록 (`harvester_image_import_mode = auto | download | upload`)**:
  - `_is_cluster_reachable_staging_url(staging_url)`로 클러스터 도달 가능 여부 판별(`localhost`, `127.0.0.1`, `p2v-api` 등 내부 호스트 제외) 후 도달 가능 시 `sourceType=download` 우선 사용(업로드 대비 3배+ 가속), 불가 시 `sourceType=upload` 자동 폴백.
- **Longhorn 체크섬 Admission 호환 (`validator.longhorn.io`)**:
  - `VirtualMachineImage.spec.checksum`에는 128-hex SHA-512만 기록하고 64-hex SHA-256은 `metadata.annotations["p2v.migration/sha256"]`에 저장.
- **Retry 스테이징 자원 자동 회수 (`worker_lease.py`)**:
  - `reclaim_job_retry_staging_resources(job_id)`가 Retry 시 `quarantine/<job_id>`, 미완료 `.tmp`/`.partial` 파일, 최신 검증 세대보다 오래된 gen1 파일을 자동 삭제.

## 8. 환경변수 및 Docker 배포 (`docker-compose.yml`, `backend/Dockerfile`)

### 8.1 신규 환경변수 (v1.4 추가분)
| 변수명 | 기본값 | 설명 |
|---|---|---|
| `HARVESTER_IMAGE_IMPORT_MODE` | `auto` | `auto`(도달 가능 시 URL Download 우선) / `download` / `upload` |
| `MAX_BACKUP_IMAGE_GIB` | `300` | 단일 디스크 백업 이미지 실사용량 상한 가드레일 (GiB) |
| `MAX_VM_VOLUME_GIB` | `500` | 대상 Harvester VM 볼륨 크기 상한 가드레일 (GiB) |
| `DISK_AUTO_SHRINK_ENABLED` | `true` | 스테이징 오프라인 디스크 자동 축소 활성화 여부 |
| `DISK_AUTO_SHRINK_THRESHOLD_GIB` | `300` | 자동 축소 적용 물리 디스크 크기 기준 (GiB) |
| `DISK_AUTO_SHRINK_HEADROOM_PCT` | `30` | 실제 사용량 대비 여유율 (`%`, 10~100) |
| `DISK_AUTO_SHRINK_DROP_TRAILING_RECOVERY` | `true` | 축소를 가로막는 뒤쪽 Windows Recovery/OEM 파티션 스테이징 복사본 정리 허용 |
| `DISK_AUTO_SHRINK_FAILURE_POLICY` | `fail_fast` | 축소 실패 시 기본 정책 (`fail_fast`: 2 TB 등록 차단 중단 / `fallback_original`: 원본 크기 폴백) |
| `DISK2VHD_POLL_INTERVAL_SECONDS` | `15` | Disk2vhd Multi-Metric Stall 감시 폴링 간격 (초) |
| `DISK2VHD_STARTUP_GRACE_SECONDS` | `300` | Disk2vhd 초기 VHDX 파일 생성 대기 유예 시간 (초) |
| `DISK2VHD_STALL_WARNING_SECONDS` | `900` | Multi-Metric 무진행 경고 임계치 (초) |
| `DISK2VHD_STALL_TIMEOUT_SECONDS` | `3600` | Multi-Metric 무진행 타임아웃 임계치 (초) |
| `DISK2VHD_FINAL_RECHECK_SECONDS` | `120` | Stall 확정 전 최종 재확인 대기 시간 (초) |
| `DISK2VHD_PRESERVE_PARTIAL_ON_FAILURE` | `false` | 실패 시 미검증 `.partial.vhdx` 관리자 진단 보존 여부 |

> **전 설정 항목 UI 노출 (`runtime_settings.py`, `dashboard.py`, `App.vue`)**: 위 변수를 포함해 `config.py`의 모든 운영 상수·변수(총 30종 추가: 자동 축소 기본 5종, Disk2vhd 타임아웃·Partial 보존 6종, QCOW2/Staging TTL/LVM COW/Chunk/Hash-Delta 5종, Windows Disk2vhd/VirtIO/PowerShell 7종, Harvester Poll/CA/Worker Lease/Agent 포트·하트비트/Cutover TTL/JWT TTL/Backoff 7종)가 PostgreSQL `system_settings`에 영속 저장되며 `Settings` 화면에서 직접 조회·수정할 수 있다.

### 8.2 호스트 NBD 준비 및 Docker 재빌드 절차
`backend/Dockerfile`에 `ntfs-3g`, `e2fsprogs`, `parted`, `gdisk`, `util-linux`, `kmod`, `kpartx`, `wimtools`, `xfsprogs`, `xfsdump`, `dosfstools`, `rsync`가 포함되며 `p2v-worker`는 `/dev:/dev`, `/lib/modules:/lib/modules:ro` 및 `privileged: true`로 실행된다(컨테이너 내부에서 `/dev/nbd*` 미존재 시 `modprobe nbd max_part=16` 자동 시도).

```bash
# 1) 호스트 커널 NBD 모듈 로드 (최초 1회)
sudo modprobe nbd max_part=16
echo "nbd" | sudo tee /etc/modules-load.d/nbd.conf
echo "options nbd max_part=16" | sudo tee /etc/modprobe.d/nbd.conf

# 2) 최신 코드 반영 및 재빌드
cd ~/glidestack
git pull origin main
docker compose up -d --build

# 3) 워커 오프라인 축소 도구 및 NBD 확인
docker exec p2v-worker ls -l /dev/nbd0
docker exec p2v-worker which ntfsresize resize2fs parted sgdisk
```

## 9. 검증 및 품질 게이트

- **Backend 단위/통합 테스트 (`backend/tests/`)**:
  - `test_disk_shrink.py` (14건): 300 GiB 임계치, 2 TB(130 GiB 사용) → 169 GiB 산정, 수동 오버라이드/500 GiB 상한, `parted`/`ntfsresize`/`resize2fs` 파서, XFS 안전 폴백, NTFS + Recovery 정리 모의 축소, Orchestrator PVC 크기 일치 및 축소 스킵 시 실제 가상 크기 폴백(방안 A), `modprobe nbd max_part=16` 자동 로드, dirty NTFS(`ntfsfix -d` + `--force --force`) 및 `kpartx` 파티션 매핑 폴백, **Tier 2 Windows NTFS 2 TB → 169 GiB `wimlib-imagex` 재구성**, **Tier 2 Linux XFS 2 TB → 169 GiB `mkfs.xfs + rsync` 재구성**, `get_shrink_runtime_diagnostics()` 런타임 진단.
  - `test_protection_groups_and_bulk_plans.py`: `MappingProfile` CIDR 서브넷 자동 매핑, 일괄 Plan 생성, `ProtectionGroup` Tier 순차/동시성 2 제한/`PAUSE_ON_FAILURE`/`CONTINUE_OTHERS`, 모의 VM 정리(운영 VM 보호).
  - `test_windows_powershell_executor.py`: `strict`/이중 승인 `poc_bypass`, `SOURCE_POWERSHELL_POLICY_BLOCKED`, 임시 파일 `finally` 삭제, 한글 CP949/UTF-8 BOM, VSS 회귀.
  - `test_windows_vss_classification.py` (6건): 47.03 MB 시스템 예약 파티션(`SystemVolume=True, BootVolume=False`) `SYSTEM_PARTITION_COPY` 분리, `EFI`/`MSR`/`SYSTEM_RESERVED`/`RECOVERY`/`OS`/`DATA`/네트워크 7종 분류, `C:` 우선 및 스테일 `Z:` 배제, `VSS_ACCESS_DENIED`·`VSS_INSUFFICIENT_STORAGE` Non-Retryable 및 `CorrelationID`/Volume GUID 진단, `ReturnValue=9` 자동 재시도.
  - `test_windows_replication_engine.py` (5건): `REP-001` 중복 `Z: Z: C:` 인수 정규화, `REP-002` 파일 크기 불변+I/O 진행 시 오탐 방지·900s 경고·3600s 타임아웃·28800s 상한, `REP-004` 비-원본 물리 디스크(`D:`) 임시 저장소 자동 선택, `REP-005` Job 시작 시각 이후 VSS 이벤트 상관 필터링.
  - `test_windows_async_capture.py` (10건): Disk2vhd `-c`/`mountvol.exe`/`.NET DriveInfo`, URL Download 우선, Longhorn SHA-512 체크섬, 500 GiB 상한.
- **프론트엔드 감사 및 빌드**:
  - `python3 .agents/skills/krds-a11y-audit/scripts/check_krds.py frontend` → `ERRORS: 0`
  - `cd frontend && npm run build` → 프로덕션 번들 무오류 생성

---
문서 끝 — P2V Detailed Design v1.4
