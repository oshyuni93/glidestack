# GlideStack P2V Migration Platform — 사용자 매뉴얼 (직접 따라하기)

> 대상 플랫폼: **Infinitystack v1.8.2**  
> 지원 단계: **PRD v1.2 / Detailed Design v1.1 (Agentless SSH/WinRM + Phase 2 Go Native Agent CBT/gRPC)**  
> 포털 내 접근 경로: **우측 상단 헤더 → `[사용자 매뉴얼]` 버튼 (사용자 계정 메뉴 옆)**

---

## 1. 빠른 시작: 9단계 전체 P2V 마이그레이션 따라하기

### STEP 1. 로그인 및 환경 점검 (`Settings`)
1. 브라우저에서 GlideStack 포털(`http://localhost:5173` 또는 `http://localhost:8000`)에 접속해 관리자 계정(`admin`)으로 로그인합니다.
2. 우측 상단에서 테마(블루/오렌지/다크)를 선택하고, 좌측 메뉴의 **`Settings`**로 이동합니다.
3. 실행 모드(`SIMULATION` / `PRODUCTION`), Infinitystack Harvester API URL, API Token, SSL 검증 여부, Staging URL, DNS 서버, Go Agent gRPC 포트(`50052`), Worker 상태(`READY`) 및 `qemu-img` 버전을 확인·저장합니다.
   - 저장된 설정은 PostgreSQL(`system_settings`)에 영속 저장(`harvester_api_token`은 **AES-256-GCM 암호화**)되므로 **서비스 재시작 후에도 유지**되며, Celery Worker(`p2v-worker`)에도 자동 동기화됩니다.
4. **`Infinitystack Preflight 검증`** 버튼을 눌러 클러스터 API 통신 정상 여부를 확인합니다.

### STEP 2. 원본 물리 서버 등록 (`Source Servers`)
1. **`Source Servers`** 우측 상단의 **`+ 원본 서버 등록`** 버튼을 클릭합니다.
2. Hostname, OS Type(`Linux` / `Windows`), IP, 포트(`22` / `5986`), 인증 방식 및 접속 계정을 입력합니다.
3. **`*SSH Key / Password`** 항목에서 인증 방식에 따라 두 가지 입력 모드를 전환해 사용합니다. (Credential은 **AES-256-GCM 암호화** 저장)
   - **`PEM 파일 등록 (.pem)`**: **`.pem 파일 선택`** 버튼으로 로컬 `.pem`/`.key` 개인키 파일(최대 64KB)을 업로드하거나 아래 입력창에 직접 붙여넣습니다. Windows에서 저장된 파일의 BOM/CRLF 줄바꿈은 자동 정규화됩니다.
   - **`패스워드 입력`**: 접속 패스워드를 입력하며, **`보기`/`숨기기`** 버튼으로 입력 내용을 확인할 수 있습니다.
4. **`원본 서버 등록`**을 클릭하면 중복 제출이 자동 잠금되고 서버 등록 후 자동 Discovery가 수행됩니다. 동일한 `Hostname` 또는 `IP:Port`는 `409 Conflict`로 중복 등록이 차단됩니다.
5. 등록된 행의 **`연결 테스트`** 아이콘을 클릭해 `reachable: true`, `privileged_ready: true`를 확인합니다.

### STEP 3. Go Native Agent 배포 및 다중 CBT 활성화 (`Agents & CBT`)
1. **`Agents & CBT`** 화면에서 **`+ 원격 Agent 배포`**를 클릭합니다.
2. 대상 원본 서버와 선호 CBT 백엔드(`auto` 권장)를 선택하고 원격 배포를 실행합니다.
   - SSH/WinRM 원격 배포가 어려운 폐쇄망 서버는 **`등록 토큰 발급`**을 클릭해 1회용 토큰(`gsa_...`)과 Linux/Windows 수동 설치 명령어를 복사해 원본 서버에서 실행합니다.
3. Agent 행의 **`상세 보기`** 또는 **`CBT 재탐지`** 아이콘을 눌러 다중 백엔드 감지 결과를 확인합니다.
   - **Linux**: `dm-era` → `lvm_thin_delta` → `blksnap`
   - **Windows**: `windows_cbt_filter` → `vss_block_hash_diff`

### STEP 4. OS·하드웨어·디스크 Discovery (`Discovery`)
1. **`Discovery`** 화면에서 대상 서버를 선택하고 **`Discovery 실행`**을 클릭합니다.
2. BIOS/UEFI, MBR/GPT, Support Grade, 내부 디스크(`is_internal=true`) 및 자동 제외된 외부 SAN/iSCSI LUN을 확인합니다.

### STEP 5. 호환성 사전 검증 (`Precheck`)
1. **`Precheck`** 화면에서 `PASSED` / `WARNING` / `BLOCKED` 항목을 점검합니다.
2. `BLOCKED`(예: Windows BitLocker, Dynamic Disk)가 있으면 원본 서버에서 먼저 해소한 뒤 Discovery를 재실행합니다.
3. **Non-LVM Linux 서버 (`FS_FREEZE` 경고)**: 일반 파티션(`ext4`/`xfs`) 또는 LVM VG 여유 공간이 없는 Linux 서버는 `SNAPSHOT_CAPABILITY`가 **`WARNING` (`FS_FREEZE`)**으로 표시됩니다. 유지보수 창(쓰기 최소화)에서 Plan의 **`Crash-consistent 폴백 허용`**을 활성화해 직접 블록 복제로 진행할 수 있습니다.
4. DB 워크로드 경고 시 Quiesce 명령을 준비하고, 구형 OS 경고 시 Disk Bus를 `sata`로 계획합니다.

### STEP 6. 마이그레이션 계획 생성·수정·삭제 및 실행 (`Migration Wizard`)
1. **`Migration Wizard`**에서 **`+ 새 마이그레이션 계획`**을 클릭합니다.
2. 대상 Harvester VM 이름, Namespace, StorageClass, vCPU/RAM, Disk Bus, 일관성 수준(`Crash-consistent 폴백 허용` 포함), 증분 복제 정책(`optional`/`disabled`/`required`), Rollback 정책을 설정 후 저장합니다.
   - **대상 VM 이름 실시간 검증**: Kubernetes/Harvester RFC 1123 규칙(영문 소문자 `a-z`, 숫자 `0-9`, 하이픈 `-`, 최대 63자, 마침표 `.` 불가)에 어긋나면 즉시 안내와 함께 **`권장 이름으로 변환`** 버튼이 표시됩니다.
   - **Non-LVM(`FS_FREEZE`) 서버 선택 시**: 일관성 수준이 자동으로 `Crash-consistent` 및 폴백 허용으로 설정됩니다.
3. **Precheck `FAILED` 또는 설정 변경 시**: 목록 행의 **`수정(연필)`** 아이콘을 눌러 값을 고친 뒤 **`수정 저장 및 사전검증`**을 누르면 버전(`v2`, `v3`...)과 `spec_hash`가 갱신되고 Precheck가 자동 재실행됩니다. 불필요한 Plan은 활성 Job이 없을 때 **`삭제(휴지통)`** 아이콘으로 삭제할 수 있습니다.
4. 검증된 계획(`VALIDATED`) 행의 **`실행(▶)`** 아이콘을 클릭해 Migration Job을 시작합니다.
   - 실행 요청은 백그라운드 Celery Worker(`p2v-worker`)로 즉시 비동기 전달되어 장시간 복제 시에도 API 타임아웃(`504`)이 발생하지 않습니다.
   - **중복 실행 방지**: 해당 Plan에 이미 진행 중인 Job이 있거나 동일 원본 서버에서 활성 복제가 진행 중이면 **`실행(▶)` 버튼이 자동 비활성화**되며 백엔드에서도 `409 Conflict`로 차단됩니다.

### STEP 7. Job 실행 추적, 삭제 및 충돌 해소 (`Migration Jobs`)
1. **`Migration Jobs`**에서 **16단계 파이프라인** 진행률과 구조화 로그를 확인합니다. 진행 중인 Job(`QUEUED`/`RUNNING`)은 **4초마다 자동 갱신**됩니다.
2. `INCREMENTAL_SYNC` 단계에서 Hash-Delta(4 MiB 블록 해시 비교) 또는 Go Agent gRPC 스트리밍 및 Checkpoint SHA-256 검증 결과를 확인합니다.
3. 필요 시 **`일시 중지 (Pause)`** → **`Checkpoint 재개 (Resume)`**으로 검증된 Checkpoint부터 안전하게 재개할 수 있습니다.
4. **중복·실패 Job 삭제 (`작업 삭제 (Delete)`)**: 실행 중이 아닌(`FAILED`, `NEEDS_ATTENTION`, `CANCELLED`, `PAUSED`, `COMPLETED`) Job은 우측 상단의 **`작업 삭제 (Delete)`** 버튼으로 정리할 수 있습니다. 삭제 확인 창에서 아래 정리를 함께 선택할 수 있습니다.
   - **Harvester의 해당 Job 소유 이미지/테스트 VM 함께 삭제** (운영 전환된 `PRODUCTION_ACTIVE` VM 및 다른 Job 소유 리소스는 보호)
   - **Staging 임시 파일 디렉터리 함께 삭제** (디스크 공간 즉시 회수)
5. **`RESOURCE_OWNERSHIP_CONFLICT` UI 원클릭 조치**: 8단계(`IMAGE_REGISTRATION`) 등에서 대상 클러스터에 다른 Job 소유 리소스가 충돌한 경우, 오류 카드 안의 운영자 승인 버튼 2종 중 하나를 선택해 1~7단계 재복사 없이 바로 재개할 수 있습니다.
   - **`충돌 Harvester 리소스 삭제 후 재개 (운영자 승인)`**: 충돌 이미지를 명시적으로 삭제한 뒤 Checkpoint(8단계)부터 재개
   - **`고유 이미지 이름으로 변경 후 재개 (기존 리소스 보존)`**: 클러스터의 기존 리소스를 유지하고 현재 Job 이미지에 고유 접미사를 붙여 재개
6. Step 1~11 완료 후 Job은 자동으로 **`CUTOVER_PENDING`** 상태에서 운영자 승인을 대기합니다.

### STEP 8. QCOW2 이미지 및 격리 VM 부팅 검증 (`Disk Images` · `Target VMs` · `Validation`)
1. **`Disk Images`**에서 `qemu-img check` / `compare` 통과 및 Harvester `VirtualMachineImage`의 `ACTIVE` 상태를 확인합니다.
2. **`Target VMs`**에서 격리 검증 VLAN(`Isolated Validation VLAN`)에 기동된 대상 VM과 KubeVirt Manifest를 확인합니다.
3. **`Validation`**에서 Checksum, Partition Table, Filesystem, VirtIO Driver, OS Boot 검증 결과를 확인합니다.

### STEP 9. 최종 Cutover 승인·전환 및 Rollback (`Cutover & Rollback`)
1. **`Cutover Approver`**가 **`2. Cutover 승인(Approve)`**을 수행하고, **`Cutover Operator`** 또는 **`Administrator`**가 **`1. 사전 검증(Prepare)`** 및 **`3. 최종 Cutover 실행(Execute)`**을 진행합니다.
2. 14단계 체크리스트가 모두 `COMPLETED`되고 대상 VM이 `PRODUCTION_ACTIVE`, 원본 서버가 `FENCED` 상태가 되었는지 확인합니다.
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

## 3. 주요 오류 코드별 현장 조치

| 오류 코드 / 상태 | 자동 재시도 | 조치 방법 |
|---|---|---|
| `RESOURCE_OWNERSHIP_CONFLICT` | 불가 | `Migration Jobs` 오류 카드에서 **`충돌 Harvester 리소스 삭제 후 재개`** 또는 **`고유 이미지 이름으로 변경 후 재개`** 클릭 (이전 실패 Job은 **`작업 삭제 (Delete)`**로 정리) |
| `SNAPSHOT_CAPABILITY: WARNING (FS_FREEZE)` | 해당 없음 | Non-LVM 일반 파티션 Linux 서버. Plan에서 **`Crash-consistent 폴백 허용`**을 체크하고 유지보수 창에서 복제 진행 |
| `BITLOCKER_VOLUME_BLOCKED` | 불가 | Windows BitLocker 해제 또는 일시 중단 후 Discovery 재실행 |
| `CBT_NOT_SUPPORTED` | 불가 | Go Native Agent 배포·활성화 또는 Plan 증분 정책을 `optional`/`disabled`로 변경 |
| `CBT_CONTINUITY_LOST` | 불가 | `Agents & CBT`에서 `ProbeCBT` 재실행 후 신규 Baseline부터 재복제 |
| `SNAPSHOT_OVERFLOW` | 불가 | VG 여유 공간 확보 및 COW 할당 크기 상향 후 비피크 시간대 재실행 |
| `CHECKSUM_MISMATCH` | 불가 | Staging 스토리지·네트워크 점검 후 해당 복제 구간 재실행 |
| `SOURCE_CONNECTION_FAILED` | 가능 | SSH(22) / WinRM(5986) / gRPC(50052) 방화벽 및 `.pem` 키·패스워드 확인 후 `Retry` 실행 |
| `SOURCE_FENCE_UNKNOWN` | 불가 | 원본 서버 전원 차단 또는 NIC 격리 확인 후 `source_fencing_verified=true`로 Cutover 재실행 |
