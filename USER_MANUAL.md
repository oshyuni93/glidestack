# GlideStack P2V Migration Platform — 사용자 매뉴얼 (직접 따라하기)

| 항목 | 내용 |
|---|---|
| 문서 버전 | **v1.3** (2026-12-07) |
| 이전 버전 | `USER_MANUAL_v1.2.md` (보관됨) |
| 기준 설계 문서 | `P2V_Migration_Platform_PRD_v1.3.md` / `P2V_Detailed_Design_v1.2.md` |
| 대상 플랫폼 | **Infinitystack v1.8.2 (Custom SUSE Harvester)** |
| 포털 내 접근 경로 | **우측 상단 헤더 → `[사용자 매뉴얼]` 버튼 (사용자 계정 메뉴 옆)** |

### 개정이력 (Revision History)
- **v1.3 (2026-12-07)**: 원본 서버 수정(`수정` 버튼), Infinitystack 동적 리소스(Namespace·StorageClass·Network·SSH KeyPair) 선택, Windows VirtIO 드라이버 이미지 설정(`registry.suse.com/suse/vmdp/vmdp:2.5.5` 기본), Direct 1-Pass / 2-Stage Cutover 전환 방식, **16단계 전 구간 실시간 진척율 게이지**, Windows WinRM 병렬 고속 전송 및 `System Reserved`/EFI 부트 파티션 완전 캡처, Step 16 Staging 자동 정리, 현장 트러블슈팅(`A disk read error occurred`, `curl rc=28`, `WORKER_LEASE_CONFLICT`, `WinRM 15985`, `virtio-win`) 추가.
- **v1.2 (2026-12-05)**: `system_settings` 설정 영속화, `.pem` 파일 업로드/패스워드 전환, Non-LVM `FS_FREEZE` 폴백, Plan 수정·삭제 및 RFC 1123 검증, Job 삭제 및 `RESOURCE_OWNERSHIP_CONFLICT` 원클릭 조치 반영.

---

## 1. 빠른 시작: 9단계 전체 P2V 마이그레이션 따라하기

### STEP 1. 로그인 및 환경 점검 (`Settings`)
1. 브라우저에서 GlideStack 포털(`http://localhost:5173` 또는 `http://localhost:8000`)에 접속해 관리자 계정(`admin`)으로 로그인합니다.
2. 우측 상단에서 테마(블루/오렌지/다크)를 선택하고, 좌측 메뉴의 **`Settings`**로 이동합니다.
3. 실행 모드(`SIMULATION` / `PRODUCTION`), Infinitystack Harvester API URL, API Token, SSL 검증 여부, Staging URL, DNS 서버, Go Agent gRPC 포트(`50052`), Worker 상태(`READY`) 및 `qemu-img` 버전을 확인·저장합니다.
   - 저장된 설정은 PostgreSQL(`system_settings`)에 영속 저장(`harvester_api_token`은 **AES-256-GCM 암호화**)되므로 **서비스 재시작 후에도 유지**되며, Celery Worker(`p2v-worker`)에도 자동 동기화됩니다.
4. **`Infinitystack Preflight 검증`** 버튼을 눌러 클러스터 API 통신 정상 여부를 확인합니다.

### STEP 2. 원본 물리 서버 등록·수정 (`Source Servers`)
1. **`Source Servers`** 우측 상단의 **`+ 원본 서버 등록`** 버튼을 클릭합니다.
2. Hostname, OS Type(`Linux` / `Windows`), IP, 포트(Linux SSH `22`, Windows WinRM `5986` 또는 HTTP/포트포워딩 `5985`/`15985`), 인증 방식 및 접속 계정을 입력합니다.
   - Windows 포트가 `5985` 또는 `*5985`(예: `15985`)인 경우 자동으로 HTTP WinRM으로 연결하며, HTTPS 연결 실패 시에도 HTTP 폴백을 지원합니다.
3. **`*SSH Key / Password`** 항목에서 인증 방식에 따라 두 가지 입력 모드를 전환해 사용합니다. (Credential은 **AES-256-GCM 암호화** 저장)
   - **`PEM 파일 등록 (.pem)`**: **`.pem 파일 선택`** 버튼으로 로컬 `.pem`/`.key` 개인키 파일(최대 64KB)을 업로드하거나 아래 입력창에 직접 붙여넣습니다. Windows에서 저장된 파일의 BOM/CRLF 줄바꿈은 자동 정규화됩니다.
   - **`패스워드 입력`**: 접속 패스워드를 입력하며, **`보기`/`숨기기`** 버튼으로 입력 내용을 확인할 수 있습니다.
4. **등록된 서버 수정 (`수정(연필)` 버튼)**: 등록 이후 IP/포트/OS/계정/비밀번호·키를 변경해야 할 때 행의 **`수정`** 아이콘을 클릭해 수정할 수 있습니다. Credential 입력란을 비워두면 기존에 암호화 저장된 키/비밀번호가 그대로 유지됩니다.
5. 등록/수정 후 **`연결 테스트`** 아이콘을 클릭해 `reachable: true`, `privileged_ready: true`를 확인합니다.

### STEP 3. Go Native Agent 배포 및 다중 CBT 활성화 (`Agents & CBT`, 선택)
1. Agentless(SSH/WinRM) 방식만으로 바로 마이그레이션할 수 있으며, 고빈도 변경 서버에 고속 증분(CBT)이 필요할 때 **`Agents & CBT`**에서 **`+ 원격 Agent 배포`**를 실행합니다.
2. SSH/WinRM 원격 배포가 어려운 폐쇄망 서버는 **`등록 토큰 발급`**을 클릭해 1회용 토큰(`gsa_...`)과 Linux/Windows 수동 설치 명령어를 복사해 원본 서버에서 실행합니다.
3. Agent 행의 **`상세 보기`** 또는 **`CBT 재탐지`** 아이콘을 눌러 다중 백엔드 감지 결과를 확인합니다.
   - **Linux**: `dm-era` → `lvm_thin_delta` → `blksnap`
   - **Windows**: `windows_cbt_filter` → `vss_block_hash_diff`

### STEP 4. OS·하드웨어·디스크 Discovery (`Discovery`)
1. **`Discovery`** 화면에서 대상 서버를 선택하고 **`Discovery 실행`**을 클릭합니다.
2. BIOS/UEFI, MBR/GPT, Support Grade, 내부 디스크(`is_internal=true`) 및 자동 제외된 외부 SAN/iSCSI LUN과 임시 1 MiB `cloudinitdisk`를 확인합니다.
3. Windows 서버의 경우 부팅에 필수적인 **`System Reserved`(BIOS/MBR)** 또는 **`EFI System Partition`(UEFI/GPT)**이 Disk 0에 포함되어 있는지 확인합니다. (복제 시 Disk2vhd가 자동으로 포함 캡처합니다.)

### STEP 5. 호환성 사전 검증 (`Precheck`)
1. **`Precheck`** 화면에서 `PASSED` / `WARNING` / `BLOCKED` 항목을 점검합니다.
2. `BLOCKED`(예: Windows BitLocker, Dynamic Disk)가 있으면 원본 서버에서 먼저 해소한 뒤 Discovery를 재실행합니다.
3. **Non-LVM Linux 서버 (`FS_FREEZE` 경고)**: 일반 파티션(`ext4`/`xfs`) 또는 LVM VG 여유 공간이 없는 Linux 서버는 `SNAPSHOT_CAPABILITY`가 **`WARNING` (`FS_FREEZE`)**으로 표시됩니다. 유지보수 창(쓰기 최소화)에서 Plan의 **`Crash-consistent 폴백 허용`**을 활성화해 직접 블록 복제로 진행할 수 있습니다.
4. **Windows Disk2vhd 준비 확인**: Worker 로컬 캐시(`/var/lib/p2v/tools/disk2vhd64.exe`, 폐쇄망 지원) 또는 원본 서버의 `C:\Tools\disk2vhd64.exe` 존재 여부와 임시 캡처 여유 공간(`C:\P2VTemp`)을 확인합니다.

### STEP 6. 마이그레이션 계획 생성·수정·삭제 및 실행 (`Migration Wizard`)
1. **`Migration Wizard`**에서 **`+ Migration Plan 등록`**을 클릭합니다.
2. **Infinitystack 클러스터 동적 리소스 선택**:
   - **Namespace**: 클러스터 실제 Namespace 목록에서 선택 (`default` 기본 우선).
   - **StorageClass**: 클러스터 기본 StorageClass(`harvester-longhorn`) 우선 표시 (이미지 백킹 SC 자동 제외).
   - **네트워크**: 클러스터 실제 VLAN/Overlay 및 `management` 네트워크 선택 (스토리지 네트워크 자동 제외).
   - **SSH KeyPair**: 필요 시 클러스터에 등록된 SSH Key 선택.
3. **Windows 전용 옵션 (`Windows VirtIO 이미지`)**:
   - Windows 원본 서버를 선택하면 **`Windows VirtIO 이미지`** 입력란이 표시됩니다 (기본값: `registry.suse.com/suse/vmdp/vmdp:2.5.5`).
   - 폐쇄망 사설 레지스트리 주소로 수정하거나, 이미 드라이버가 설치되어 CD-ROM이 필요 없는 경우 **비워두면 CD-ROM을 장착하지 않습니다**.
4. **전환 방식 (`Cutover Mode`) 선택**:
   - **`단일 전환 — Direct 1-Pass (권장 · 기본)`**: Step 12~14 중복 변환·업로드를 생략하고 Step 8~9에서 검증된 이미지와 VM을 그대로 운영 전환(시간·스토리지 약 50% 절감).
   - **`2단계 검증 전환 — Test + Final`**: Cutover 시 최종 증분 동기화·재적응·Final 이미지 업로드를 수행하고 Test VM을 Final VM으로 교체한 뒤 Test 이미지를 자동 정리.
5. **대상 VM 이름 실시간 검증**: Kubernetes/Harvester RFC 1123 규칙(소문자·숫자·하이픈, 최대 63자)에 어긋나면 **`권장 이름으로 변환`** 버튼으로 즉시 교정할 수 있습니다.
6. 검증된 계획(`VALIDATED`) 행의 **`실행(▶)`** 아이콘을 클릭해 비동기 Migration Job을 시작합니다.

### STEP 7. 16단계 실시간 진척율 추적, 제어 및 충돌 해소 (`Migration Jobs`)
1. **`Migration Jobs`**에서 **16단계 파이프라인**의 전체 경과 시간, 단계별 소요 시간, 실시간 진행률 게이지 및 구조화 로그를 확인합니다 (4초 자동 폴링, 최신순 기본 정렬).
2. **전 단계 실시간 진척율 게이지**: 아래 장시간 단계가 실행될 때 상단 실시간 진행률 패널과 해당 단계 박스 내 미니 진행바에 **`%` · 처리량(`GiB`) · 속도(`MB/s`) · 예상 잔여 시간(ETA) · 세부 작업명**이 실시간 표시됩니다.
   - **4. `INITIAL_COPY`**: Disk2vhd 자동 배치 → VHDX 캡처 → 8-스레드 병렬 GZip 전송 → SHA-256 검증
   - **5. `INCREMENTAL_SYNC`**: 4 MiB Hash-Delta 또는 Go Agent gRPC 증분 블록 동기화
   - **6. `TEST_ADAPTATION` / 13. `FINAL_ADAPTATION`**: 원본 SHA-256 → 8 MiB 청크 격리 작업본 복제 → Guest 어댑테이션 → 무결성 검증
   - **7. `CONVERSION`**: `qemu-img convert -p` → `check` → `compare -p` → 최종 QCOW2 SHA-256
   - **8. `IMAGE_REGISTRATION` / 14. `FINAL_IMPORT`**: Infinitystack QCOW2 직접 스트리밍 업로드(`curl -#`, 2시간+ 타임아웃) → Harvester `status.progress` 폴링
   - **9. `VM_PROVISIONING`** & **12. `FINAL_SYNC`**: VM 생성 및 최종 세대 복제
3. 필요 시 **`일시 중지 (Pause)`** → **`Checkpoint 재개 (Resume)`** 또는 실패 시 **`재시도 (Retry)`**로 검증된 Checkpoint(`000001.manifest.json` 포함)부터 재전송 없이 안전하게 이어서 실행합니다.
4. **비실행 Job 삭제 (`작업 삭제 (Delete)`)**: 실패·취소·완료 Job은 Harvester의 해당 Job 소유 이미지/테스트 VM 및 Staging 디렉터리와 함께 선택 삭제할 수 있습니다.
5. **`RESOURCE_OWNERSHIP_CONFLICT` 원클릭 조치**: 오류 카드의 **`충돌 Harvester 리소스 삭제 후 재개`** 또는 **`고유 이미지 이름으로 변경 후 재개`** 버튼으로 1~7단계 재복사 없이 즉시 재개합니다.
6. Step 1~11 완료 후 Job은 **`CUTOVER_PENDING`** 상태에서 운영자 승인을 대기합니다.

### STEP 8. QCOW2 이미지 및 격리 VM 부팅 검증 (`Disk Images` · `Target VMs` · `Validation`)
1. **`Disk Images`**에서 `qemu-img check` / `compare` 통과 및 Harvester `VirtualMachineImage`의 `ACTIVE` 상태를 확인합니다.
2. **`Target VMs`**에서 대상 VM의 스펙(CPU/Memory Limits 포함) 및 KubeVirt Manifest를 확인합니다.
3. **`Validation`**에서 Checksum, Partition Table, Filesystem, VirtIO Driver, OS Boot 검증 결과를 확인합니다.

### STEP 9. 최종 Cutover 승인·전환, Staging 자동 정리 및 Rollback (`Cutover & Rollback`)
1. **`Cutover Approver`**가 **`2. Cutover 승인(Approve)`**을 수행하고, **`Cutover Operator`** 또는 **`Administrator`**가 **`1. 사전 검증(Prepare)`** 및 **`3. 최종 Cutover 실행(Execute)`**을 진행합니다.
2. 전환 완료(`Step 16: COMPLETED`) 시 해당 Job의 **Staging 임시 파일 디렉터리가 자동으로 정리**되어 디스크 공간이 즉시 회수됩니다. (기존 완료 Job의 잔여 파일은 `POST /api/v1/staging/cleanup-completed`로 일괄 회수 가능)
3. 전환 실패 시 **`Rollback 준비/실행`**에서 대상 VM 신규 쓰기 발생 여부에 맞는 복귀 정책(`READ_ONLY_UNTIL_VALIDATED` / `REVERSE_SYNC` / `OPERATOR_ACKNOWLEDGED_DIVERGENCE`)을 선택해 복구합니다.

---

## 2. RBAC 6종 역할 권한 요약

| 역할 (Role) | 샘플 계정 | 원본·Agent 관리 | 계획·Job 실행 | Cutover 승인 | Cutover·Rollback 실행 | 감사 로그 | 설정·계정 관리 |
|---|---|---|---|---|---|---|---|
| Administrator | `admin` | 허용 | 허용 | 허용 | 허용 | 조회 가능 | 전체 관리 |
| Migration Operator | `operator` | 허용 | 허용 | 불가 | 불가 | 불가 | 불가 |
| Cutover Approver | `cutover_approver` | 조회만 | 불가 | 허용 | 불가 | 불가 | 불가 |
| Cutover Operator | `cutover_lead` | 조회만 | 불가 | 불가 | 허용 | 불가 | 불가 |
| Auditor | `auditor` | 조회만 | 불가 | 불가 | 불가 | 조회 가능 | 불가 |
| Viewer | `viewer` | 조회만 | 불가 | 불가 | 불가 | 불가 | 불가 |

---

## 3. 주요 오류 코드 및 현장 트러블슈팅

| 오류 코드 / 증상 | 자동 재시도 | 원인 및 조치 방법 |
|---|---|---|
| `IMAGE_IMPORT_FAILED (rc=28)` | 가능 | 대용량 QCOW2 업로드 타임아웃. v1.3에서 기본 타임아웃이 **2시간(`7200s`) 이상**으로 상향되었으며, **`Retry` 클릭 시 1~7단계를 건너뛰고 미완료 업로드 이미지를 자동 정리·재생성한 뒤 Step 8부터 재개**됩니다. |
| Windows VM 부팅 시 `A disk read error occurred` | 재실행 필요 | 구 버전에서 `C:`만 캡처해 `System Reserved`/EFI 부트 파티션이 누락된 경우. v1.3에서는 단일 디스크 `*` / 멀티 디스크 임시 마운트로 부트 파티션을 자동 포함하므로 새 Job으로 재실행하세요. |
| Windows VM Pod `ImagePullBackOff` (`virtio-win`) | 설정 수정 | 사설 폐쇄망에서 외부 VirtIO 이미지를 받을 수 없는 경우. Plan 수정에서 **`Windows VirtIO 이미지`**를 사설 레지스트리 주소로 변경하거나 **비워서(미장착)** 저장하세요. |
| `WORKER_LEASE_CONFLICT` | 가능 | 장시간 실행 Job의 중복 실행 방어. v1.3에서 24시간 Celery `visibility_timeout` 및 PID 단위 Lease로 해결되었으며, `000001.manifest.json`이 남아 있으면 `Retry` 시 재전송 없이 즉시 다음 단계로 이어집니다. |
| `RESOURCE_OWNERSHIP_CONFLICT` | 불가 | `Migration Jobs` 오류 카드에서 **`충돌 Harvester 리소스 삭제 후 재개`** 또는 **`고유 이미지 이름으로 변경 후 재개`** 클릭. |
| `SNAPSHOT_CAPABILITY: WARNING (FS_FREEZE)` | 해당 없음 | Non-LVM 일반 파티션 Linux 서버. Plan에서 **`Crash-consistent 폴백 허용`**을 체크하고 유지보수 창에서 복제 진행. |
| `BITLOCKER_VOLUME_BLOCKED` | 불가 | Windows BitLocker 해제 또는 일시 중단 후 Discovery 재실행. |
| `CBT_NOT_SUPPORTED` / `CBT_CONTINUITY_LOST` | 불가 | Go Native Agent 배포·`ProbeCBT` 재실행 또는 Plan 증분 정책을 `optional`/`hash_delta`로 변경. |
| `SNAPSHOT_OVERFLOW` | 불가 | VG 여유 공간 확보 및 COW 할당 크기 상향 후 비피크 시간대 재실행. |
| `SOURCE_CONNECTION_FAILED` | 가능 | SSH(`22`) / WinRM(`5986`, `5985`/`15985`) / gRPC(`50052`) 방화벽 및 인증정보(`Source Servers → 수정`) 확인 후 `Retry` 실행. |
| `SOURCE_FENCE_UNKNOWN` | 불가 | 원본 서버 전원 차단 또는 NIC 격리 확인 후 `source_fencing_verified=true`로 Cutover 재실행. |
