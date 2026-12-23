# GlideStack P2V Migration Platform — 사용자 매뉴얼 (직접 따라하기)

| 항목 | 내용 |
|---|---|
| 문서 버전 | **v1.4** (2026-12-18, 2026-12-23 최종) |
| 이전 버전 | `USER_MANUAL_v1.2.md`, `USER_MANUAL_v1.3.md` (보관됨) |
| 기준 설계 문서 | `P2V_Migration_Platform_PRD_v1.5.md` / `P2V_Detailed_Design_v1.4.md` |
| 대상 플랫폼 | **Infinitystack v1.8.2 (Custom SUSE Harvester · 다중 클러스터 지원)** |
| 포털 내 접근 경로 | **우측 상단 헤더 → `[사용자 매뉴얼]` 버튼 (사용자 계정 메뉴 옆)** |

### 개정이력 (Revision History)
- **v1.4 (2026-12-18, 2026-12-23 최종)**: 다중 Infinitystack 클러스터 관리(`Settings`), **보호그룹(Protection Groups / Wave) 및 매핑 프로파일 기반 최대 250대 일괄 Plan 생성·모의(Test) VM 원클릭 일괄 정리**, **300 GiB 이상 대용량 디스크 2-Tier 스테이징 오프라인 자동 볼륨 축소·재구성(사용량 + 30%, Windows NTFS `wimlib-imagex` 및 Linux ext4/XFS 지원)**, **독립 이미지 마이그레이션(`VHDX`/`VMDK`/`OVA` → QCOW2 → VM)**, URL Download 우선 등록(3× 가속), 백업 300 GiB / VM 볼륨 500 GiB 가드레일 및 디스크 개별 선택, Retry 시 스테이징 자원 자동 회수, 대규모 서버 검색형 콤보박스(`SearchableSelect`), Windows PowerShell 실행 정책(`SOURCE_POWERSHELL_POLICY_BLOCKED`) 및 Longhorn/UEFI 트러블슈팅 추가. *(2026-12-21~23)* `fail_fast` 축소 검증 게이트(`DISK_SHRINK_FAILED_STRICT`) 및 `PVC 크기 >= 이미지 가상 크기` 불변식, **내부 운영 상수·변수 30종 전체 `Settings` 화면 노출**, **로그인 화면 `Infinitystack(소버린 HCI)` 개편 및 GlideStack 종이비행기 CI 합성**, **Windows VSS Partition Classification(`SYSTEM_RESERVED` 47 MB 분리·Volume GUID 직접 VSS·`VSS_ACCESS_DENIED`/`VSS_INSUFFICIENT_STORAGE` Non-Retryable·Job 단위 정리)** 및 **Disk2vhd 인수 정규화·8대 지표 Multi-Metric Stall Detection·비-원본 물리 디스크 임시 저장소 자동 선택·Job 시작 시각 기준 VSS 이벤트 상관 분석(`REP-001`~`007`)** 반영.
- **v1.3 (2026-12-07)**: 원본 서버 수정, Infinitystack 동적 리소스 선택, Windows VirtIO 이미지 설정, Direct 1-Pass / 2-Stage Cutover, 16단계 실시간 진척율 게이지, WinRM 병렬 고속 전송 및 부트 파티션 캡처, Step 16 Staging 자동 정리.
- **v1.2 (2026-12-05)**: `system_settings` 영속화, `.pem` 파일 업로드/패스워드 전환, Non-LVM `FS_FREEZE` 폴백, Plan 수정·삭제 및 RFC 1123 검증, Job 삭제 및 `RESOURCE_OWNERSHIP_CONFLICT` 원클릭 조치.

---

## 1. 빠른 시작: 9단계 전체 P2V 마이그레이션 따라하기

### STEP 1. 로그인 및 다중 클러스터·환경 점검 (`Settings`)
1. 브라우저에서 GlideStack 포털(`http://<portal-ip>:5173` 또는 `http://<portal-ip>:8000`)에 접속해 관리자 계정(`admin`)으로 로그인합니다. (`Infinitystack(소버린 HCI)` 로그인 화면에 GlideStack 종이비행기 CI와 `SOVEREIGN HCI CLOUD` 히어로 그래픽이 표시되며, 브라우저 탭에 `GlideStack —` 접두사와 종이비행기 파비콘이 표시됩니다.)
2. 우측 상단에서 테마(블루/오렌지/다크)를 선택하고, 좌측 메뉴의 **`Settings`**로 이동합니다.
3. **다중 Infinitystack 클러스터 등록**: **`Infinitystack API 관리`** 섹션에서 1개 이상의 Harvester 클러스터를 등록·수정하고 기본 클러스터를 지정한 뒤 **`Preflight 검증`**으로 API 통신 정상 여부를 확인합니다.
4. **전송·용량 최적화 및 전체 운영 상수 설정 확인 (`환경 설정 수정`)**:
   - **이미지 등록 방식 (`harvester_image_import_mode`)**: `auto`(권장 — 클러스터에서 Staging URL에 도달 가능하면 URL Download로 3배 이상 빠르게 등록, 불가 시 직접 업로드 자동 폴백).
   - **QCOW2 압축 (`qcow2_compression_enabled`)** 및 **중간 스테이징 자동 정리 (`staging_auto_cleanup_intermediates`)**: 기본 활성화 권장.
   - **용량 가드레일**: 백업 이미지 상한 `300 GiB`, VM 볼륨 상한 `500 GiB`.
   - **대용량 디스크 2-Tier 자동 축소 기본 정책**: 활성화 여부, 기준 크기(`300 GiB`), 여유율(`30%`), 후행 Recovery 정리, 실패 시 정책(`fail_fast` / `fallback_original`).
   - **성능·타임아웃·Windows·운영 TTL 전체 상수**: QCOW2 변환 타임아웃(`3600s`), Staging URL TTL(`14400s`), Linux LVM COW(`16 GiB`), Chunk/Hash-Delta 블록 크기(`4 MiB`), Disk2vhd 경로·캐시·URL·자동 설치·임시 VHDX 정리·**Multi-Metric Stall 감시 타임아웃(폴링 `15s` / 기동 유예 `300s` / 경고 `900s` / 타임아웃 `3600s` / 최종 재확인 `120s` / 실패 시 Partial VHDX 보존)**, Windows 임시 디렉터리(`C:\P2VTemp`), 기본 VirtIO 이미지, PowerShell 실행 정책(`strict` / 이중 승인 `poc_bypass`), Harvester 폴링 타임아웃(`7200s`)·CA 경로, Worker Lease TTL(`120s`), Agent gRPC 포트(`50052`)·하트비트(`90s`), Cutover 승인 TTL(`240m`), JWT 만료(`480m`), 재시도 백오프(`5, 15, 45, 120`초)를 모두 UI에서 직접 변경할 수 있습니다.
   - **Windows SMB 공유 (선택)**: Windows 서버와 Worker 간 445/TCP가 허용되면 UNC SMB 공유를 설정해 WinRM 대신 LAN 속도로 VHDX를 직접 캡처할 수 있습니다.
   - 저장된 설정과 암호화된 토큰/비밀번호는 PostgreSQL에 영속 저장되어 재시작 후에도 유지됩니다.

### STEP 2. 원본 물리·가상 서버 등록·수정 (`Source Servers`)
1. **`Source Servers`** 우측 상단의 **`+ 원본 서버 등록`** 버튼을 클릭합니다.
2. Hostname, OS Type(`Linux` / `Windows`), IP, 포트(Linux SSH `22`, Windows WinRM `5986` 또는 HTTP `5985`/`15985`), 인증 방식 및 계정을 입력합니다.
   - Windows 포트가 `*5985`이면 자동으로 HTTP WinRM을 사용하며, HTTPS 실패 시 HTTP 폴백을 지원합니다.
3. **`*SSH Key / Password`** 항목에서 **`PEM 파일 등록 (.pem)`** 또는 **`패스워드 입력`** 모드를 선택합니다. (AES-256-GCM 암호화 저장)
4. 등록된 서버는 행의 **`수정`** 아이콘으로 변경할 수 있으며, 비밀 입력란을 비워두면 기존 암호화 키/비밀번호가 유지됩니다.
5. **`연결 테스트`** 아이콘으로 `reachable: true`, `privileged_ready: true`를 확인합니다.

### STEP 3. Go Native Agent 배포 및 다중 CBT 활성화 (`Agents & CBT`, 선택)
1. Agentless(SSH/WinRM)만으로도 바로 마이그레이션할 수 있습니다.
2. 고빈도 변경 서버에 고속 증분(CBT)이 필요할 때 **`Agents & CBT`**에서 서버를 검색(100~200대 이상 지원 검색형 콤보박스)한 뒤 **`+ 원격 Agent 배포`** 또는 **`등록 토큰 발급`**으로 설치합니다.
   - **Linux**: `dm-era` → `lvm_thin_delta` → `blksnap` / **Windows**: `windows_cbt_filter` → `vss_block_hash_diff`

### STEP 4. OS·하드웨어·디스크 Discovery (`Discovery`)
1. **`Discovery`** 화면에서 대상 서버를 선택하고 **`Discovery 실행`**을 클릭합니다.
2. BIOS/UEFI, MBR/GPT, Support Grade, 내부 디스크(`is_internal=true`), **실제 사용량(`used_bytes`)** 및 자동 제외된 외부 SAN/iSCSI LUN·`cloudinitdisk`를 확인합니다.
3. Windows 서버는 `System Reserved`(BIOS/MBR) 또는 `EFI System Partition`(UEFI/GPT) 존재 여부와 BitLocker 해제 상태를 확인합니다.

### STEP 5. 호환성 사전 검증 (`Precheck`)
1. **`Precheck`** 화면에서 `PASSED` / `WARNING` / `BLOCKED` 항목을 점검합니다.
2. **`>= 300 GiB` 디스크 자동 축소 안내**: 물리 용량이 300 GiB 이상인 디스크는 Precheck 결과에 **`원본 1,823 GiB → 예상 169 GiB (실제 사용량 130 GiB + 30% 여유)`** 형태로 자동 축소 예상 크기가 표시됩니다.
3. **용량 가드레일**: 단일 디스크 실사용량이 `300 GiB`를 초과하면 데이터 정리 또는 Plan의 디스크 개별 선택을 권장합니다.
4. **Non-LVM Linux (`FS_FREEZE` 경고)**: Plan에서 **`Crash-consistent 폴백 허용`**을 활성화해 유지보수 창에서 진행할 수 있습니다.

### STEP 6. 마이그레이션 계획 생성·실행 (`Migration Wizard`)
1. **`Migration Wizard`**에서 **`+ Migration Plan 등록`**을 클릭합니다.
2. **원본 서버 선택**: 검색형 콤보박스로 호스트명·IP·OS를 즉시 검색해 선택합니다.
3. **대상 Infinitystack 클러스터 및 동적 리소스 선택**: 클러스터(`cluster_id`)를 선택하면 해당 클러스터의 Namespace, StorageClass, Network, SSH KeyPair가 자동 조회됩니다. NIC 모델 6종(`virtio`/`e1000`/`e1000e`/`ne2k_pci`/`pcnet`/`rtl8139`)과 Windows VirtIO 이미지(`registry.suse.com/suse/vmdp/vmdp:2.5.5` 기본, 공란 시 미장착)를 지정합니다.
4. **대상 디스크 선택 및 대용량 디스크 자동 볼륨 축소**:
   - 체크박스로 마이그레이션할 디스크를 개별 선택하고, **`저용량 Staging 모드`**(디스크별 개별 백업·등록 및 즉시 정리)를 활성화할 수 있습니다.
   - **`대용량 디스크 자동 볼륨 축소`**(기본 활성화): 물리 크기가 기준(`300 GiB`) 이상인 디스크를 원본 서버에 전혀 영향을 주지 않고 스테이징 단계에서 **`실제 사용량 + 여유율(기본 30%)`** 크기로 **2-Tier 오프라인 축소(Tier 1 In-place → Tier 2 신규 타겟 QCOW2 재구성, Windows NTFS `wimlib-imagex` 및 Linux ext4/XFS 지원)**합니다. 기준(GiB)·여유율(%)·**실패 시 정책(`즉시 중단 fail_fast` 권장 / `원본 크기 폴백`)**을 Plan별로 지정할 수 있습니다.
5. **전환 방식 (`Cutover Mode`)**: **`Direct 1-Pass (권장 · 기본)`** 또는 **`2-Stage`** 선택 후 저장·실행(`▶`)합니다.

### STEP 7. 16단계 실시간 진척율 추적, Retry 자원 회수 및 충돌 해소 (`Migration Jobs`)
1. **`Migration Jobs`**에서 16단계 파이프라인의 실시간 진행률(`%` · `GiB` · `MB/s` · ETA · 세부 작업명, 오프라인 축소 `shrinking_disk` 포함)을 4초 폴링으로 확인합니다.
2. **실패 시 `재시도 (Retry)`**: 기존 실패에서 남은 `quarantine`·임시 파일·구세대(gen1) 스테이징 파일이 **자동 회수**된 뒤 검증된 Checkpoint(`000001.manifest.json` / `.vhdx`)부터 재개됩니다.
3. **`RESOURCE_OWNERSHIP_CONFLICT`**: 오류 카드의 원클릭 버튼으로 충돌 리소스를 정리하거나 이름을 변경해 즉시 재개합니다.
4. Step 1~11 완료 후 Job은 **`CUTOVER_PENDING`** 상태에서 운영자 승인을 대기합니다.

### STEP 8. QCOW2 이미지 및 격리 VM 부팅 검증 (`Disk Images` · `Target VMs` · `Validation`)
- **`Disk Images`**에서 `qemu-img check` / `compare` / 오프라인 축소 결과(`virtual-size`) 및 Harvester `ACTIVE` 상태를 확인하고, **`Target VMs`** / **`Validation`**에서 격리 테스트 VM 부팅과 서비스를 검증합니다.

### STEP 9. 최종 Cutover 승인·전환, Staging 자동 정리 및 Rollback (`Cutover & Rollback`)
1. **`Cutover Approver`** 승인 후 **`Cutover Operator`**가 최종 Cutover를 실행합니다.
2. 완료(`Step 16: COMPLETED`) 시 해당 Job의 Staging 디렉터리가 자동 정리됩니다.

---

## 2. 대량 전환: 보호그룹(Protection Groups / Wave) & 일괄 Plan 따라하기

100~200대 이상의 서버를 서비스(업무) 단위로 묶어 안전하게 전환할 때 **`Protection Groups`** 메뉴를 사용합니다.

1. **매핑 프로파일 생성 (`+ 매핑 프로파일`)**:
   - 대상 클러스터, Namespace, StorageClass, 기본 네트워크, NIC 모델, Disk Bus, VM 이름 접두/접미사를 지정합니다.
   - **서브넷 자동 매핑 (`subnet_network_map`)**: 예) `192.168.10.0/24 → vlan10`, `192.168.20.0/24 → vlan20` 규칙을 넣으면 원본 서버 IP에 맞는 네트워크가 자동 매핑됩니다.
2. **일괄 Plan 생성 (`+ 일괄 Plan 생성`)**:
   - 매핑 프로파일을 선택하고 대상 서버를 최대 **250대**까지 다중 선택합니다.
   - 기존 보호그룹에 편입하거나 새 보호그룹을 동시에 생성할 수 있으며, 생성 즉시 자동 Precheck와 300 GiB 이상 자동 볼륨 축소 규칙이 적용됩니다.
3. **보호그룹 실행 (`실행`)**:
   - 멤버별 **Tier (`boot_order`, 예: Tier 1 DB → Tier 2 WAS → Tier 3 WEB)** 순서대로 실행됩니다.
   - **동시성 제한 (`max_concurrency`, 기본 `2`, 1~5 설정 가능)**: 동시에 실행되는 Job 수를 제한해 Worker 스테이징 저장소 폭주를 방지합니다.
   - **장애 정책**: `PAUSE_ON_FAILURE`(권장·기본 — 1대 실패 시 그룹 자동 일시중지) 또는 `CONTINUE_OTHERS`(실패 멤버만 격리하고 나머지 계속 진행).
4. **모의(Test) VM 원클릭 일괄 정리 (`모의 VM 일괄 정리`)**:
   - 모의 전환 테스트가 끝난 뒤 버튼 한 번으로 운영 전환 완료(`PRODUCTION_ACTIVE`) VM은 안전하게 보호하면서 모의 테스트 VM·테스트 이미지·Staging을 일괄 정리합니다.

---

## 3. 독립 이미지 마이그레이션 (`Image Migration`: `VHDX` / `VMDK` / `OVA`)

기존 백업 도구(`Disk2vhd`, VMware Export 등)로 이미 확보한 디스크 이미지를 직접 Infinitystack VM으로 올릴 때 **`Image Migration`** 메뉴를 사용합니다.

1. **`+ 새 이미지 마이그레이션`** 클릭 → 대상 클러스터, Namespace, StorageClass, Network, VM 이름, CPU/메모리, OS/Firmware/Disk Bus/NIC 입력.
2. 로컬의 `.vhdx`, `.vmdk`, `.ova` 파일을 선택하면 **8 MiB 청크 스트리밍 업로드**로 안정적으로 전송됩니다.
3. 업로드 완료 후 **`변환 및 VM 생성 시작`**을 클릭하면 `qemu-img` QCOW2 변환 → Infinitystack 이미지 등록 → 대상 VM 자동 생성까지 자동으로 완료됩니다.

---

## 4. RBAC 6종 역할 권한 요약

| 역할 (Role) | 샘플 계정 | 원본·Agent·프로파일·보호그룹 | 계획·Job·이미지 마이그레이션 | Cutover 승인 | Cutover·Rollback 실행 | 감사 로그 | 설정·계정 관리 |
|---|---|---|---|---|---|---|---|
| Administrator | `admin` | 허용 | 허용 | 허용 | 허용 | 조회 가능 | 전체 관리 |
| Migration Operator | `operator` | 허용 | 허용 | 불가 | 불가 | 불가 | 불가 |
| Cutover Approver | `cutover_approver` | 조회만 | 불가 | 허용 | 불가 | 불가 | 불가 |
| Cutover Operator | `cutover_lead` | 조회만 | 불가 | 불가 | 허용 | 불가 | 불가 |
| Auditor | `auditor` | 조회만 | 불가 | 불가 | 불가 | 조회 가능 | 불가 |
| Viewer | `viewer` | 조회만 | 불가 | 불가 | 불가 | 불가 | 불가 |

---

## 5. 주요 오류 코드 및 현장 트러블슈팅

| 오류 코드 / 증상 | 자동 재시도 | 원인 및 조치 방법 |
|---|---|---|
| `SOURCE_POWERSHELL_POLICY_BLOCKED` | **불가** | 원본 Windows의 PowerShell ExecutionPolicy(`Restricted`/`AllSigned`/GPO/AppLocker/WDAC)에 의해 차단됨. 운영 환경은 서명된 스크립트를 적용하고, 승인된 PoC 환경에 한해 `docker-compose.yml`/`.env`에 `WINDOWS_POWERSHELL_POLICY_MODE=poc_bypass` 및 `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=true`를 설정 후 재기동하세요. |
| `DISK_SHRINK_FAILED_STRICT` | 불가 | Plan의 축소 실패 정책이 `fail_fast`(기본)일 때 Tier 1(In-place)과 Tier 2(신규 타겟 QCOW2 재구성) 모두 목표 크기를 달성하지 못해 2 TB 이미지 등록을 안전 차단한 상태입니다. 오류 메시지의 사유(예: 호스트 `modprobe nbd max_part=16` 미로드, 워커 미재빌드)를 조치한 뒤 재실행하거나, 원본 크기 그대로 등록하려면 Plan의 실패 시 정책을 `원본 크기 폴백(fallback_original)`으로 변경하세요. |
| `DISK_SHRINK_SKIPPED` (경고 로그) | 자동 폴백 | 축소 실패 정책이 `fallback_original`일 때 오프라인 축소가 건너뛰어지고 원본 가상 크기 그대로 등록됨(이때 VM PVC도 이미지 가상 크기 이상으로 자동 폴백되어 `Unbound PVC`를 방지함). `Migration Jobs` 로그의 `disk-shrink` 메시지를 확인하고 `docker compose up -d --build p2v-worker` 재빌드 및 호스트 `sudo modprobe nbd max_part=16` 로드 상태를 점검하세요. |
| VM `Unschedulable` (`pod has unbound immediate PersistentVolumeClaims`) | 최신 버전 자동 방지 | 이미지의 **가상 크기(`virtualSize`, 예: 1.82 Ti)**보다 작은 PVC(예: 182 Gi)가 요청된 경우 Harvester/Longhorn이 볼륨 바인딩을 거부합니다. *(참고: Infinitystack 이미지 목록의 `크기`는 압축된 QCOW2 실제 파일 크기이고 `가상 크기`가 논리 디스크 크기입니다.)* 최신 코드 반영(`docker compose up -d --build p2v-worker p2v-api`) 후 재실행하면 축소 성공 시 이미지 가상 크기와 PVC가 함께 축소되고, 축소 불가 시에도 PVC가 실제 이미지 가상 크기 이상으로 생성되어 바인딩 오류를 방지합니다. |
| `VSS_ACCESS_DENIED` / `VSS_INSUFFICIENT_STORAGE` | **불가** | Windows VSS 스냅샷 권한 거부(`0x80070005` / `ReturnValue=1`) 또는 미지원·공간 부족(`ReturnValue=6`). 오류 메시지의 `VolumeGUID`·`DriveLetter`·`PartitionType`·`HRESULT`·`ExecUser`·`CorrelationID`를 확인하세요. 47 MB 등 전용 시스템 예약 파티션(`SystemVolume=True, BootVolume=False`)은 Discovery 재실행 시 자동 분리(`SYSTEM_PARTITION_COPY`)되며, OS/Data 볼륨은 Volume GUID로 직접 VSS 생성됩니다. |
| `VSS_WRITER_ERROR` | 불가 | Windows VSS Writer 실제 오류 상태. 원본 Windows에서 `vssadmin list writers` 확인 후 `VSS`/`CryptSvc`/`Winmgmt`/`WSearch` 서비스 재시작, 또는 Plan의 `Crash-consistent` 폴백 허용. (`[5] Waiting for completion / No error`는 정상 자동 허용) |
| `IMAGE_IMPORT_FAILED` (`invalid checksum` / `validator.longhorn.io`) | 자동 해결 | Longhorn 웹훅은 `spec.checksum`에 128자리 SHA-512만 허용함. v1.4에서 SHA-256은 어노테이션(`p2v.migration/sha256`)으로 자동 분리 저장되도록 수정되었습니다. |
| `IMAGE_IMPORT_FAILED (rc=28)` | 가능 | 대용량 업로드 타임아웃. `Settings`에서 `harvester_image_import_mode=auto`(URL Download 우선)를 사용하면 3배 이상 빠르게 등록되며, `Retry` 시 미완료 이미지를 자동 정리 후 Step 8부터 재개합니다. |
| Windows UEFI VM 부팅 시 EFI Shell / 부팅 실패 | 수동/재실행 | BitLocker가 켜진 상태로 캡처되었거나 EFI 파티션(260 MB)이 `RAW`인 경우. 원본 BitLocker를 완전 해제 후 재수집하거나, WinPE 복구 콘솔에서 `diskpart`로 EFI 파티션 `format quick fs=fat32` → `bcdboot C:\Windows /s S: /f UEFI`로 즉시 복구할 수 있습니다. |
| `WORKER_LEASE_CONFLICT` | 가능 | 장시간 실행 Job의 중복 실행 방어. `000001.manifest.json` / `.vhdx`가 남아 있으면 `Retry` 시 재전송 없이 이어서 실행되며, 구세대·임시·quarantine 파일이 자동 회수됩니다. |
| `RESOURCE_OWNERSHIP_CONFLICT` | 불가 | `Migration Jobs` 오류 카드에서 **`충돌 Harvester 리소스 삭제 후 재개`** 또는 **`고유 이미지 이름으로 변경 후 재개`** 클릭. |
| `BITLOCKER_VOLUME_BLOCKED` | 불가 | Windows BitLocker 해제 또는 일시 중단 후 Discovery 재실행. |
| `CBT_NOT_SUPPORTED` | 불가 | Go Native Agent 배포·`ProbeCBT` 재실행 또는 Plan 증분 정책을 `optional`/`hash_delta`로 변경. |
| `SOURCE_FENCE_UNKNOWN` | 불가 | 원본 서버 전원 차단 또는 NIC 격리 확인 후 `source_fencing_verified=true`로 Cutover 재실행. |
