# P2V Migration Platform — PRD v1.4

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform (GlideStack) |
| 버전 | **1.4** (2026-12-09) |
| 이전 버전 | PRD v1.1 / v1.2 / v1.3 (보관됨) |
| 하위 설계 문서 | `P2V_Detailed_Design_v1.3.md` |
| 대상 플랫폼 | Infinitystack (Custom SUSE Harvester v1.8.2 · 다중 클러스터 지원) |
| 연계 확장 | Barastack (Custom SUSE Rancher v2.14.3) |
| 상태 | **운영 검증 반영판 (Production Verified Baseline)** |
| 환경 | 폐쇄망(Air-gapped) 우선, x86 Linux / Windows 물리·가상 서버 |

## 문서 개정이력 (Revision History)

| 버전 | 일자 | 작성/반영 | 주요 변경 내용 |
|---|---|---|---|
| v1.1 | 2026-11-29 | Architecture Team | 초기 P2V 플랫폼 요구사항 정의 (Control/Execution Plane 분리, 13단계 파이프라인, RBAC, Audit) |
| v1.2 | 2026-12-05 | Platform Team | Guest Adaptation Engine 신설, Hash-Delta(4 MiB) 증분, FR-101~118, `system_settings` 영속화, Non-LVM `FS_FREEZE`, 소유권 충돌 UI 조치 |
| v1.3 | 2026-12-07 | Platform Team | 실클러스터 동적 리소스 조회·직접 업로드(2h+)·Windows VirtIO 이미지 설정화, WinRM 병렬 GZip 전송(27×)·Disk2vhd 부트 파티션 캡처, 16단계 실시간 진척율 게이지, Direct 1-Pass / 2-Stage Cutover, Staging 자동 정리, `PATCH /sources/{id}`, 24h Celery visibility / PID Lease / Manifest 재개 |
| **v1.4** | **2026-12-09** | **Platform Team** | **다중 Infinitystack 클러스터 API 관리(`infinitystack_endpoints` CRUD·기본 전환·Plan별 대상 클러스터 지정), VM NIC 모델 6종 확장(`virtio`/`e1000`/`e1000e`/`ne2k_pci`/`pcnet`/`rtl8139`), Windows VSS Writer 건강도 고도화(`[5] Waiting for completion/No error` 정상 허용·전이 상태 3회 재조회·`VSS_WRITER_ERROR` 전용 조치 가이드), Windows SMB 직접 스테이징 캡처(UNC·인증 암호화·Zero-Copy 이동) & 로컬 대용량 NTFS 드라이브 자동 선택 & Win10/11 OEM/WinRE Disk2vhd 자동 폴백(180s stall), 스테이징 공간 최적화 3종(QCOW2 `-c` 압축·중간 아티팩트 즉시 회수·Linux Sparse 쓰기), 내장 자동화 스크립트 자동 업그레이드** |

---

## 1. 목적 및 제품 전략

물리 및 기존 가상 Linux/Windows 서버의 OS, 애플리케이션, 내부 디스크를 운영 중 온라인 초기 복제하고 승인된 중단 시간 내 **1개 이상의 Infinitystack (Custom SUSE Harvester v1.8.2)** 클러스터 VM으로 전환한다. Any-to-Infinitystack 전략을 채택하며 표준 RAW/VHDX/QCOW2, Kubernetes/Harvester API, 폐쇄망 설치 및 운영 자동화, Staging 공간 및 전송 최적화를 차별화 목표로 삼는다. 무중단 전환을 보장하지 않는다.

### 1.1 경쟁 분석과 요구사항 연결

| 영역 | ZConverter 비교에서 도출한 과제 | 자체 제품 대응 |
|---|---|---|
| 이기종 복구 | 하드웨어 독립 이미지 및 드라이버 적응 | FR-101~104 |
| 변경 데이터 동기화 | 전체 및 증분 복제 | FR-105~106 |
| 운영 전환 | 네트워크 이전 및 검증 (단일/2단계 선택) | FR-107~108 |
| 대상 인프라 | 다중 Infinitystack 클러스터 및 이기종 하이퍼바이저 확장 | FR-109~110, Infinitystack 다중 클러스터 우선 |
| 대량 운영 | 정책, 스케줄, 작업 관리 | FR-111~113 |
| 레거시 | 구형 OS 호환성 및 레거시 NIC 6종 지원 | FR-114 |
| 데이터 보호 | 백업 및 DR 제품군 | FR-116~118, 후속 확장 |

## 2. 범위와 우선순위

- **P0 (상용 P2V 출시 필수 · 구현 및 실클러스터 검증 완료)**: 다중 Infinitystack 클러스터 관리, Linux/Windows Discovery(`cloudinitdisk` 제외, Windows 실사용량 정확 산출), 일관된 초기 캡처(Linux LVM / Non-LVM `FS_FREEZE` Sparse 스트리밍 / Windows VSS Writer `[1]`·`[5]/No error` 검증 + Disk2vhd SMB 직접 캡처·대용량 드라이브 자동 선택·Win10/11 Recovery 자동 폴백), 검증된 증분 복제(4 MiB Hash-Delta / Go Agent CBT gRPC), Guest Adaptation(NIC 6종·VirtIO 설정), QCOW2 압축 변환(`qemu-img convert -c -p` / `check` / `compare -p`), Infinitystack 직접 업로드 및 VM 자동 생성, 전 단계 실시간 진척율 UI, Direct 1-Pass / 2-Stage Cutover 및 Rollback, 단계별 중간 아티팩트 즉시 정리 및 Step 16 Staging 자동 정리.
- **P1**: 외부 CSI(Unity FC 등), VMware V2V, 대량 작업, 스케줄, 대역폭 제한, 레거시 호환성 확대.
- **P2**: Barastack 통합, 저장 이미지 암호화, S3 Repository.
- **P3**: 백업 및 DR 제품군.

범위 제외: 외부 SAN에 존재하는 원본 데이터의 직접 이전, 무중단 보장, 모든 구형 OS 지원 보장, 역방향 복제(운영 전환 전 사전 복제 대체 용도), 임의의 퍼블릭 클라우드 대상 지원.

## 3. 사용자 및 사용 시나리오

| 역할 | 권한 |
|---|---|
| Administrator | 시스템, 사용자, Credential, **다중 Infinitystack 클러스터 엔드포인트**, 런타임 설정(QCOW2 압축·자동 정리·Windows SMB 공유) 및 스크립트 관리 |
| Migration Operator | 원본 등록·수정, Discovery, Plan 생성·수정·삭제(대상 클러스터 및 NIC 6종 선택), 초기 복제, 검증 |
| Cutover Approver | 중단 시간 및 위험 승인 (SoD 활성화 시 실행과 분리) |
| Cutover Operator | 승인된 전환 실행 및 Rollback 복구 |
| Auditor | 감사 로그 및 구조화 작업 로그 조회 |
| Viewer | 읽기 전용 조회 |

운영자는 **다중 Infinitystack 클러스터 등록·검증** → 원본 등록/수정 → Discovery → 대상 클러스터·Namespace·StorageClass·Network·NIC 모델(6종)·SSH Key·Windows VirtIO 이미지 선택 → Precheck → 초기 복제(실시간 진척율 추적, Linux Sparse / Windows SMB 또는 WinRM 병렬 전송) → 증분 동기화 → Guest Adaptation → QCOW2 압축 변환(작업본 즉시 회수) → Infinitystack 이미지 등록(Direct 모드 시 업로드 직후 중간 이미지 회수) → 격리 검증 → 승인 → Direct 1-Pass 승격 또는 2-Stage 최종 동기화/교체 → Staging 자동 정리를 수행한다. 승인 이후 Plan 변경은 기존 승인을 자동 무효화한다.

## 4. 아키텍처

```mermaid
flowchart LR
 UI[Vue 3 / SysMaster UI v3.0] --> API[FastAPI Control Plane]
 API --> DB[(PostgreSQL)]
 API --> Q[Celery / Redis 24h Visibility]
 Q --> W[Python Worker / PID Lease]
 W --> C[Capture Adapters]
 C --> L[Linux SSH Sparse / LVM / FS_FREEZE]
 C --> V[Windows VSS + Disk2vhd SMB Direct or WinRM Parallel GZip]
 C --> R[Replication Engine]
 R --> S[(Staging Storage / Immediate & Auto GC)]
 S --> G[Guest Adaptation Engine]
 G --> I[qemu-img convert -c -p / check / compare -p]
 I --> H[Infinitystack Multi-Cluster Integration Engine]
 H --> T1[Harvester Cluster A]
 H --> T2[Harvester Cluster B ...]
 R -. optional gRPC .-> E[Rust Engine]
```

| 컴포넌트 | 책임 |
|---|---|
| Vue 3 | Dashboard("Infinitystack 리소스"), Inventory, **다중 클러스터 관리(`Settings`)**, Plan Wizard(클러스터·NIC 6종·VirtIO 선택), 16단계 실시간 진척율 모니터, Adaptation Report, Cutover, 매뉴얼 |
| FastAPI | 인증/RBAC(6종), 정책, REST API, **다중 Infinitystack API CRUD 및 클러스터별 동적 리소스 조회**, 작업 관리, 전역 구조화 JSON 오류 처리(전체 토큰·SMB 비밀번호 마스킹), 감사 |
| PostgreSQL | 작업 상태 최종 권위, Plan 버전, PID 기반 Lease, Checkpoint 참조, `system_settings`, **`infinitystack_endpoints`**, `automation_scripts`(비커스텀 내장 스크립트 자동 업그레이드) |
| Celery/Redis | 비동기 전달(`task_acks_late=False`, `visibility_timeout=86400`), 재시도 트리거 |
| Python Worker | OS별 Adapter(Linux Sparse 쓰기, Windows VSS `[5]/No error` 허용·SMB 직접 캡처·WinRM 8-스레드 병렬 전송), 실시간 진척율 리포터, `qemu-img -c`, 클러스터별 Harvester 직접 업로드 |
| Rust (선택) | 측정된 병목에 한해 블록 전송/압축/해시 가속 |
| Staging | 원본 캡처(세대별 불변 manifest) 및 변환 QCOW2, **중간 아티팩트 즉시 회수 + Step 16 완료 시 자동 회수 + 수동 일괄 정리 API** |

대용량 데이터는 FastAPI를 경유하지 않는다. `qemu-img`는 안정된 스냅샷/세대 이미지에만 실행한다.

## 5. 기능 요구사항

### 5.1 핵심 기능 요구사항 (FR-001 ~ FR-011)

| ID | 요구사항 | 인수 기준 (v1.4 업데이트 반영) |
|---|---|---|
| FR-001 | 원본 등록·수정 및 Credential 관리 | SSH(`.pem` 업로드/붙여넣기 및 패스워드 전환)/WinRM(`*5985` HTTP 자동 전환 및 HTTPS→HTTP 폴백)/Agent 연결 검증, `PATCH /api/v1/sources/{id}`로 호스트·OS·포트·인증정보 수정(비밀값 공란 시 기존 유지), AES-256-GCM 암호화, 중복 Hostname/IP:Port `409` 차단, 비밀정보 마스킹 |
| FR-002 | 자동 Discovery | OS/버전/아키텍처/BIOS/UEFI/디스크/파티션/파일시스템/부팅 정보 수집, 임시 1 MiB `cloudinitdisk` 자동 제외, Windows `RAW`→`DynamicDisk` 오탐 방지, **Windows 볼륨 실사용량(`Size - SizeRemaining`) 기반 `used_bytes` 및 `C:` 여유 공간·`disk2vhd_present` 정확 산출** |
| FR-003 | Migration Plan | **등록된 다중 Infinitystack 클러스터 중 대상 `cluster_id` 선택 및 해당 클러스터의 Namespace·StorageClass·Network·SSH KeyPair 실시간 동적 조회**, **VM NIC 모델 6종(`virtio`, `e1000`, `e1000e`, `ne2k_pci`, `pcnet`, `rtl8139`) 선택**, Windows VirtIO 이미지(`containerDisk`) 계획별 지정/미장착 선택, Cutover 모드(`direct`/`two_stage`), 버전 관리, Plan 수정(자동 재검증)·삭제(활성 Job 보호), 대상 VM명 RFC 1123 실시간 검증 |
| FR-004 | Precheck | Snapshot(Linux LVM/Btrfs/ZFS 및 Non-LVM `FS_FREEZE` 경고 분기, **Windows `VSS_WRITERS_STATUS`에 `[1] Stable` 및 `[5] Waiting for completion / No error` 정상 판정 통일**), 공간, 권한, 연결, OS 호환성, Disk2vhd 준비 상태 및 원격 임시 공간, 부팅 디스크 검사 |
| FR-005 | 온라인 초기 캡처 | Linux(LVM Snapshot / Non-LVM `FS_FREEZE` + **all-zero 블록 Sparse 쓰기 최적화**), **Windows(VSS Writer `[5]/No error` 정상 허용 + 일시 전이 상태 3회 재조회, 폐쇄망 Disk2vhd 자동 배치, UNC SMB 공유 직접 캡처 및 Worker 로컬 Zero-Copy 이동 또는 로컬 여유 NTFS 드라이브 자동 선택 + 8-스레드 병렬 GZip WinRM 전송, 단일 디스크 `*` 실패 시 OEM/WinRE 제외 명시 볼륨+부트 파티션 자동 폴백, 180초 stall 감시 및 VSS 이벤트 진단 수집)** |
| FR-006 | 이미지 변환 | RAW/VHD/VHDX/VMDK 입력 형식 확인 및 **`qemu-img convert -c -p`(압축 기본 활성화, 설정 ON/OFF 가능)** → `check` → `compare -p` → SHA-256 검증(실시간 `%`·`MB/s` 리포트), **검증 통과 즉시 Guest Adaptation 중간 작업본 자동 삭제 옵션(`staging_auto_cleanup_intermediates`)** |
| FR-007 | 작업 관리 및 실시간 관측 | 16단계 파이프라인 전 구간 실시간 진척율(Step 4~9, 12~14: `%`, 처리량, `MB/s`, ETA, 세부 단계명), 전체/단계별 경과 시간, 4초 자동 폴링, 최근 시간 내림차순 기본 정렬, 활성 Job 중복 차단(`409`), 비실행 Job 삭제(해당 Job 대상 클러스터 Harvester/Staging 정리), 소유권 충돌 승인 조치, `000001.manifest.json` 재개, **`VSS_WRITER_ERROR` 전용 Remediation 가이드 출력** |
| FR-008 | 이미지 및 VM 생성 | **Plan에 지정된 대상 클러스터(`cluster_id`)로 `HarvesterAdapter.for_cluster()` 라우팅**, Harvester `sourceType=upload` 직접 스트리밍 업로드(`curl -#`, 2시간+ 동적 타임아웃, 5분 무응답 감지, `UploadFailed` 자동 정리·재생성), **Direct 1-Pass 모드 업로드 `ACTIVE` 직후 Staging QCOW2·원본 세대 파일 즉시 회수**, `resources.limits` 명시 및 PVC `max(1, ceil(GiB))` 산정, Windows VirtIO 이미지(`registry.suse.com/suse/vmdp/vmdp:2.5.5` 기본, `IfNotPresent`) 및 NIC 모델 6종 반영 |
| FR-009 | RBAC 및 감사 | 6종 RBAC, 모든 변경(다중 클러스터 CRUD·설정 변경 포함) 및 Cutover 승인/실행 이력 보존, `system_settings` 및 `infinitystack_endpoints` DB 영속화(API 토큰·SMB 비밀번호 AES-256-GCM 암호화), 전역 구조화 JSON 오류 응답 내 전체 클러스터 토큰 및 SMB 비밀번호 일괄 마스킹 |
| FR-010 | 폐쇄망 설치 및 운영 | 외부 인터넷 없이 오프라인 Docker 레이어 빌드·설치, `/var/lib/p2v/tools/disk2vhd64.exe` 로컬 캐시 배포, 사설 레지스트리 VirtIO 이미지 설정, **업그레이드 시 비커스텀 내장 스크립트 자동 갱신(`script_registry`)** 및 다중 환경 배포 시 이미지 재빌드 검증 |
| **FR-011** | **다중 Infinitystack 클러스터 엔드포인트 관리** | **1개 이상의 Infinitystack(Harvester) API 엔드포인트 등록·수정·삭제·기본 클러스터 지정(`GET/POST/PATCH/DELETE /api/v1/settings/infinitystack-apis`, `POST .../set-default`), 최소 1개 및 단일 기본 클러스터 불변식 보장, 엔드포인트별 독립 API 토큰(AES-256-GCM)·SSL 검증·CA 경로·기본 Namespace 관리, 클러스터별 Preflight 검증** |

### 5.2 경쟁력 강화 요구사항 (FR-101 ~ FR-118)

| ID | 우선순위 | 요구사항 | 인수 기준 |
|---|---|---|---|
| FR-101 | P0 | Guest Adaptation Engine | 원본 불변, 8 MiB 청크 작업본 복제(실시간 진척율 표시) 후 독립 수정, 변경 manifest 및 SHA-256 불변 검증 기록 |
| FR-102 | P0 | Linux 부팅 복구 | 지원 OS별 initramfs/GRUB/fstab/UUID/스토리지 드라이버 검증 및 복구 |
| FR-103 | P0 | Windows Driver & Boot 호환 | 서명된 호환 VirtIO 스토리지(`viostor`/`vioscsi`) 및 **NIC 6종(`NetKVM`/`e1000`/`e1000e`/`ne2k_pci`/`pcnet`/`rtl8139`)** 매핑, `containerDisk` 선택 장착, `System Reserved`/EFI 부트 파티션 완전 보존 및 BCD 검증 |
| FR-104 | P0 | Firmware 호환성 | BIOS/UEFI 및 GPT/MBR 판별, 호환되지 않으면 차단 |
| FR-105 | P0 | 증분 복제 | 변경 블록 및 삭제/zero 범위 반영(4 MiB Hash-Delta / Go Agent CBT gRPC), 세대별 검증, 재개 가능 |
| FR-106 | P0 | 최종 동기화 및 전환 모드 | `direct`(1-Pass 승격, 기본) 또는 `two_stage`(쓰기 중지 후 최종 동기화·재적응·Final VM 교체·Test 이미지 정리) 지원 |
| FR-107 | P0 | 네트워크 매핑 | 대상 클러스터별 실제 `NetworkAttachmentDefinition` 조회(스토리지망 제외), 6종 NIC 모델 및 운영자 승인된 설정 적용 |
| FR-108 | P0 | 격리 테스트 부팅 | 운영망 차단, Guest 및 서비스 검증, 2-Stage 시 테스트 쓰기 폐기 |
| FR-109 | P1 | 외부 CSI | 지원 StorageClass 선택 및 실제 VM 볼륨 Import 검증 |
| FR-110 | P1 | VMware V2V | 별도 Source Adapter, 안정된 Snapshot/VMDK 입력 |
| FR-111 | P1 | 대량 이전 | 그룹, 의존성, 동시성 제한, 실패 격리 |
| FR-112 | P1 | 복제 스케줄 | 시간대/중복 실행/실패 정책 관리 |
| FR-113 | P1 | 대역폭 제어 | Job/Source별 제한 및 실제 처리량 측정 |
| FR-114 | P1 | 레거시 OS 확대 | OS별 인증 매트릭스와 제한사항 제공 |
| FR-115 | P2 | Barastack 연동 | 인증/권한 및 UI 연계 PoC |
| FR-116 | P2 | 압축/저장 이미지 암호화 | QCOW2 `-c` 압축(P0 반영) + 저장 암호화, 키 관리, 성능 측정 |
| FR-117 | P2 | S3 Repository | 내부 S3 호환 저장소 연계 및 재개 검증 |
| FR-118 | P3 | Backup/DR | 별도 RPO/RTO, 보존, 복구 검증 PRD |

## 6. Guest Adaptation Engine

입력: 안정된 원본 세대 이미지, OS inventory, target profile, driver catalog. 출력: 수정된 독립 작업본, 변경 manifest, 검증 보고서. 원본 캡처는 읽기 전용으로 유지하고 8 MiB 청크 복사(실시간 진행률·`MB/s` 보고)로 생성한 작업본에만 수정하며, 전후 SHA-256 비교로 원본 불변성을 검증한다.

- **Linux**: initramfs, GRUB, fstab, UUID, root device, VirtIO, NIC 설정 검사. 구형 OS는 SATA 호환 버스 권장.
- **Windows**: `System Reserved`(BIOS/MBR) 및 `EFI System Partition`(UEFI/GPT) 보존을 전제로 BitLocker/Dynamic Disk/Secure Boot 점검, 계획의 **NIC 모델 6종(`virtio`→`NetKVM`, `e1000`, `e1000e`, `ne2k_pci`, `pcnet`, `rtl8139`)**과 스토리지 드라이버(`viostor`/`vioscsi`/`storahci`) 매핑 및 VirtIO `containerDisk` 이미지(기본 `registry.suse.com/suse/vmdp/vmdp:2.5.5`, 사설 레지스트리 변경 또는 공란 미장착 가능)를 VM 매니페스트에 반영.
- BIOS↔UEFI 자동 변환은 P0 범위에서 차단한다.

## 7. Capture 및 Replication Engine

### 7.1 OS별 캡처

| 원본 | 초기 캡처 | 제한 및 보강 사항 (v1.4) |
|---|---|---|
| Linux LVM | 유효한 LV Snapshot + **Sparse SSH 스트리밍** | COW 사용률 감시, all-zero 블록 `SEEK_CUR` 스킵으로 Staging 물리 용량 절감 |
| Linux Btrfs/ZFS | 파일시스템 Snapshot | 전체 디스크 이미지 재구성 별도 검증 |
| Linux 일반 파티션 (Non-LVM) | `FS_FREEZE` 직접 블록 캡처 (`sync` + 비루트 `fsfreeze` + **Sparse 쓰기**) | Precheck `WARNING`, `Crash-consistent` 폴백 허용 필요 |
| Windows | **VSS 건강도 검증(`[1]` 및 `[5]/No error` 허용, 전이 상태 3회 재조회)** + Disk2vhd (`-accepteula`) + **SMB 직접 스테이징 또는 8-스레드 병렬 GZip WinRM 전송** | **UNC SMB 공유 직접 캡처(`net use` 자동 마운트/해제 + Worker Zero-Copy 이동)**, 로컬 캡처 시 **여유 공간 최대 NTFS 드라이브 자동 선택**, 단일 디스크 `*` 실패 시 **OEM/WinRE 제외 명시 볼륨+`System Reserved`/EFI 자동 폴백**, 180초 stall 감시 및 Windows Application VSS 이벤트 자동 수집, 완료 후 원격 임시 VHDX 자동 삭제 |

### 7.2 증분 복제 및 고속 전송

| 방식 | 장점 | 제한 |
|---|---|---|
| 전체 재복제 | 단순하고 검증 용이 | 중단 시간 및 전송량 증가 |
| 4 MiB Hash-Delta | Agentless 환경에서 변경 블록·zero 범위 검증 가능 | 전체 읽기 비용, 안정된 스냅샷 필요 |
| Go Native Agent CBT (gRPC) | `dm-era` / `lvm_thin_delta` / `blksnap` / Windows CBT 고속 증분 | Agent 배포 및 커널/드라이버 사전 요건 필요 |

### 7.3 Checkpoint, Lease 및 스테이징 공간 최적화 (v1.4 확장)

- **Celery 장시간 작업 보호**: `task_acks_late=False`, Redis `visibility_timeout=86400`(24시간)으로 장시간 복제 작업의 중복 재전송을 방지한다.
- **PID 단위 배타적 Lease & Heartbeat**: `{worker_id}-pid{pid}` 단위로 Lease를 획득하고 40초 주기의 백그라운드 하트비트 스레드로 갱신한다.
- **Manifest 기반 재개**: `generations/000001.manifest.json` 및 검증된 파일이 이미 Staging에 존재하면 Step 4 재개 시 원본 재전송을 생략하고 즉시 Checkpoint 확정으로 이어간다.
- **스테이징 공간 최적화 3종 (v1.4 신설)**:
  1. **Linux Sparse 스트리밍**: all-zero 청크를 건너뛰어 실제 사용 블록만 Staging 물리 공간을 점유.
  2. **QCOW2 압축 변환(`qcow2_compression_enabled`, 기본 `true`)**: `qemu-img convert -c`로 Staging QCOW2 및 Harvester 업로드 크기를 약 40~50% 절감.
  3. **중간 아티팩트 즉시 회수(`staging_auto_cleanup_intermediates`, 기본 `true`)**: Step 7/14 QCOW2 검증 직후 Guest Adaptation 작업본을 즉시 삭제하고, Direct 1-Pass 모드에서는 Step 8 Harvester 이미지 `ACTIVE` 직후 Staging QCOW2 및 원본 세대 파일을 즉시 삭제. Step 16(`COMPLETED`) 시 디렉터리 전체 자동 정리 및 `POST /api/v1/staging/cleanup-completed` 일괄 정리 병행.

## 8. Infinitystack 다중 클러스터 Integration Engine

- **다중 클러스터 관리 (`infinitystack_endpoints`)**: 관리자가 여러 Infinitystack(Harvester) 클러스터를 등록·수정·삭제·기본 지정할 수 있으며, 각 Migration Plan은 `target.cluster_id`로 대상 클러스터를 지정한다. 미지정 시 기본 클러스터가 자동 바인딩된다.
- **클러스터별 동적 리소스 조회**: `cluster_id` 파라미터 기반으로 해당 클러스터의 Namespace(`default` 우선), StorageClass(`harvester-longhorn` 기본 우선, `backingImage`/`longhorn-image-*` 제외), Network(`storagenetwork`/`storage-net` 제외), SSH KeyPair 및 Preflight를 실시간 조회한다.
- **직접 업로드(`sourceType=upload`) 우선 적용**: Harvester Steve API의 `?action=upload` 엔드포인트로 `curl -#` 스트리밍 업로드를 수행하며, 대용량 이미지에 맞춰 타임아웃을 최소 2시간(`HARVESTER_IMAGE_POLL_TIMEOUT_SECONDS=7200`) 이상 동적 산정하고 5분 무응답 시 안전 실패 처리한다.
- **부분 실패 이미지 자동 복구**: 재시도 시 `UploadFailed` 또는 `failed > 0` 상태인 동일 Job 소유 미완료 업로드 이미지를 자동 삭제하고 완전 삭제(404) 확인 후 재생성한다.
- **VM Spec 정합성**: `resources.limits`(`cpu`, `memory`) 명시, PVC 크기 `max(1, ceil(size_bytes / 1GiB))` 산정, NIC 모델 6종(`virtio`/`e1000`/`e1000e`/`ne2k_pci`/`pcnet`/`rtl8139`) 및 Windows VirtIO `containerDisk` 이미지 설정화(`IfNotPresent`).
- **소유권 충돌 안전 제어**: `RESOURCE_OWNERSHIP_CONFLICT` 시 자동 삭제를 금지하고 UI 운영자 승인(`delete_conflicting` / `rename_and_resume`)으로 해소한다.

## 9. 작업 상태 및 Cutover

```mermaid
stateDiagram-v2
 [*] --> CREATED
 CREATED --> PRECHECK
 PRECHECK --> INITIAL_CAPTURE
 INITIAL_CAPTURE --> INITIAL_COPY
 INITIAL_COPY --> DELTA_SYNC
 DELTA_SYNC --> TEST_ADAPTATION
 TEST_ADAPTATION --> CONVERSION
 CONVERSION --> IMAGE_REGISTRATION
 IMAGE_REGISTRATION --> VM_PROVISIONING
 VM_PROVISIONING --> VM_VALIDATION
 VM_VALIDATION --> CUTOVER_PENDING
 CUTOVER_PENDING --> CUTOVER_DIRECT: Direct 1-Pass (Default, Skip 12-14)
 CUTOVER_PENDING --> FINAL_SYNC: 2-Stage Cutover
 FINAL_SYNC --> FINAL_ADAPTATION
 FINAL_ADAPTATION --> FINAL_IMPORT
 FINAL_IMPORT --> CUTOVER_2STAGE
 CUTOVER_DIRECT --> COMPLETED
 CUTOVER_2STAGE --> COMPLETED
```

- **Direct 1-Pass 모드(기본)**: Step 12~14를 `SKIPPED` 처리하고 Step 8~9에서 검증된 이미지·VM을 `PATCH`(`stage=final`)로 운영 승격하여 전환 시간과 스토리지를 약 50% 절감한다.
- **2-Stage 모드(선택)**: 쓰기 중지 후 최종 증분 동기화 → 최종 Guest Adaptation → 최종 QCOW2 변환·Import를 수행하고 Test VM을 Final VM(`-final-pvc`)으로 교체한 뒤 기존 Test 이미지를 자동 정리한다.
- **Rollback**: 대상 운영 쓰기 전에는 대상 정지 및 원본 복구, 대상 운영 쓰기 이후에는 Split-brain 및 데이터 분기 위험 분석·명시적 승인 없이 자동 원복을 금지한다.

## 10. API 및 데이터 요구사항

| Method | Endpoint | 목적 |
|---|---|---|
| **GET / POST** | **`/api/v1/settings/infinitystack-apis`** | **다중 Infinitystack 클러스터 목록 조회 및 신규 등록 (이름 중복 `409`, 토큰 암호화)** |
| **PATCH / DELETE** | **`/api/v1/settings/infinitystack-apis/{id}`** | **클러스터 수정(`clear_api_token` 포함) 및 삭제(마지막 1개 삭제 `400` 차단, 기본 삭제 시 자동 승격)** |
| **POST** | **`/api/v1/settings/infinitystack-apis/{id}/set-default`** | **기본 Infinitystack 클러스터 전환 및 레거시 설정 동기화** |
| POST / PATCH | `/api/v1/sources`, `/api/v1/sources/{id}` | 원본 등록·수정 (`.pem`/패스워드 AES-256-GCM 암호화, 중복 `409`, 공란 시 기존 비밀 유지) |
| POST | `/api/v1/sources/{id}/discovery` | Discovery (`cloudinitdisk` 제외, Windows 실사용량 정확 산출) |
| GET | `/api/v1/targets/harvester/{preflight,capabilities,namespaces,storage-classes,networks,ssh-keys}?cluster_id=...` | **대상 클러스터(`cluster_id`)별 Preflight 및 동적 리소스 조회** |
| POST / PATCH / DELETE | `/api/v1/migration-plans` | Plan 생성·수정(대상 `cluster_id`, NIC 6종, VirtIO 이미지, Cutover 모드, 승인 무효화)·삭제 |
| POST | `/api/v1/migration-plans/{id}/precheck` | 사전 검증 (Windows VSS `[1]`·`[5]/No error` 기준 통일) |
| POST | `/api/v1/migration-plans/{id}/execute` | 비동기 Job 생성 (Celery 디스패치, 활성 Job 중복 실행 `409` 차단) |
| GET | `/api/v1/jobs/{id}` | 상태, 진행률, `metrics.live_transfer`, `error_remediation`(`VSS_WRITER_ERROR` 포함) |
| POST | `/api/v1/jobs/{id}/{pause,resume,retry,cancel}` | 안전 제어 및 Checkpoint 재개 |
| POST | `/api/v1/jobs/{id}/resolve-ownership-conflict` | `RESOURCE_OWNERSHIP_CONFLICT` 운영자 승인 해소 |
| DELETE | `/api/v1/jobs/{id}` | 비실행 Job 삭제 (해당 Job 대상 클러스터 Harvester/Staging 선택 정리) |
| POST | `/api/v1/staging/cleanup-completed` | 완료된 Job의 잔여 Staging 디렉터리 일괄 정리 |
| POST | `/api/v1/jobs/{id}/cutover/{prepare,approve,execute}` | Cutover 승인 및 Direct/2-Stage 실행 |
| GET / PATCH | `/api/v1/settings` | 런타임 설정 조회·수정 (`qcow2_compression_enabled`, `staging_auto_cleanup_intermediates`, `windows_staging_smb_*` 포함, DB 영속화 및 Worker 동기화) |

## 11. UI 요구사항

- **SysMaster SaaS Center UI Standard v3.0 & KRDS/KWCAG 2.2 (`ERRORS: 0`)** 준수(외부 CDN 미사용 폐쇄망 번들).
- **Settings 화면 확장**:
  - **다중 Infinitystack API 관리 섹션**: 클러스터 추가·수정·삭제·기본 지정·클러스터별 Preflight 검증 UI.
  - **스테이징 용량 최적화 및 Windows SMB 공유 설정**: QCOW2 압축(`-c`), 중간 스테이징 자동 정리, Windows SMB UNC 경로·Worker 로컬 마운트 경로·SMB 계정/비밀번호(초기화 체크박스 포함) 상태 배지 및 편집 모달 제공.
- **Migration Plan Wizard 확장**: 대상 Infinitystack 클러스터 선택(변경 시 해당 클러스터의 Namespace·StorageClass·Network·SSH KeyPair 자동 재조회), **NIC 모델 6종 선택**, 전환 방식(`Direct 1-Pass` / `2-Stage`), Windows VirtIO 이미지 입력란 제공.
- Dashboard 카드 제목 `"Infinitystack 리소스"` 통일 및 실제 `/var/lib/p2v/staging` 사용량 표시, 전체 테이블 최근 시간 내림차순 기본 정렬, 16단계 전 구간 실시간 진척율 게이지(`.live-transfer-panel`) 및 미니 진행바(`.step-mini-progress`) 제공.

## 12. 보안 및 폐쇄망

- 내부 CA 신뢰, TLS 검증, AES-256-GCM Credential/API Token/SMB Password 암호화, 전역 오류 응답 및 감사 로그의 전체 클러스터 토큰·SMB 비밀번호·SSH 키 일괄 마스킹.
- 폐쇄망 환경에서 로컬 Docker 베이스 이미지 기반 오프라인 재빌드, `/var/lib/p2v/tools/disk2vhd64.exe` 로컬 캐시 배포, 사설 레지스트리 VirtIO 이미지 지정, 비커스텀 내장 스크립트 자동 업그레이드 지원.

## 13. 비기능 요구사항 (NFR-01 ~ NFR-08)

| ID | 요구사항 | 검증 |
|---|---|---|
| NFR-01 | 데이터 무결성 | 전체 논리 디스크/VHDX/QCOW2 SHA-256 및 `qemu-img check/compare` 검증 |
| NFR-02 | 장애 복구 | Worker 재시작·네트워크 단절 후 Checkpoint / `000001.manifest.json` 재개, 24h Celery visibility, **Windows VSS 전이 상태 3회 재조회 및 Disk2vhd WinRE 자동 폴백** |
| NFR-03 | 확장성 | **다중 Infinitystack 클러스터 독립 라우팅**, PID 단위 배타적 Lease + 40초 하트비트, 병렬 8-스레드 WinRM 또는 **LAN 속도 SMB 직접 스테이징** |
| NFR-04 | 보안 | TLS, 6종 RBAC, Credential/다중 클러스터 Token/SMB 비밀번호 AES-256-GCM 암호화 및 전역 마스킹 |
| NFR-05 | 관측성 | 16단계 실시간 진척율(`%`·`GiB`·`MB/s`·ETA), 단계별 소요 시간, 회수된 Staging 용량 로그, Disk2vhd 실패 시 VSS Application 이벤트 진단 수집 |
| NFR-06 | 호환성 | Linux(LVM/Non-LVM)·Windows(BIOS/UEFI, Win10/11 OEM/WinRE, VSS `[5]/No error`, NIC 6종) 실클러스터 검증 |
| NFR-07 | 운영성 | 폐쇄망 설치, DB 설정/클러스터 영속화, **중간 아티팩트 즉시 회수 + Step 16 자동 정리**, 내장 스크립트 자동 업그레이드 |
| NFR-08 | 성능 | WinRM 병렬 GZip 27.2× 가속 / **SMB Zero-Copy LAN 직접 캡처**, **QCOW2 `-c` 압축(용량·업로드 40~50% 절감)**, **Linux Sparse 쓰기**, Direct 1-Pass 전환 시간 ~50% 절감 |

## 14. OS 지원 목표 및 시험 기준

- **P0**: Rocky 8/9, RHEL 7/8/9, Ubuntu 22.04/24.04 (실클러스터 검증 완료), CentOS 7, Windows Server 2019/2022 및 Windows 10/11 (실클러스터 VSS `[5]/No error`·Disk2vhd Recovery 폴백·SMB/WinRM·변환·업로드·부트 파티션 검증).
- **P1**: SLES 12/15, CentOS 6, Windows Server 2012 R2/2016.
- **P2**: CentOS 4/5 32bit, Windows Server 2003 R2/2008 R2.
- **자동화 테스트 스위트**: 백엔드 단위/통합 테스트(`test_agentless_mvp.py` — VSS `[5]/No error` 정상/오류 판정·SMB/WinRM·Sparse·QCOW2 압축 포함, `test_runtime_settings_persistence.py` — 다중 클러스터·SMB 비밀번호 암호화·압축/자동 정리 영속화 포함, `test_prd_v12_design_v11.py`, `test_p2v_platform.py`) 및 KRDS/KWCAG 2.2 자동 감사(`check_krds.py`, `ERRORS: 0`).

## 15. v1.3 → v1.4 변경 요약 (2026-12-09)

1. **다중 Infinitystack 클러스터 관리 (`FR-011`)**: `infinitystack_endpoints` 테이블 및 CRUD/기본 지정 API 신설, Plan별 `cluster_id` 지정 및 `HarvesterAdapter.for_cluster()` 전 구간 라우팅, 클러스터별 동적 리소스 조회·Preflight 지원.
2. **Windows VSS & Disk2vhd 운영 견고화**: VSS `[5] Waiting for completion / No error` 정상 판정(한/영 로케일) 및 전이 상태 3회 재조회, `VSS_WRITER_ERROR` 전용 Remediation 문구 추가, UNC SMB 직접 스테이징(`net use` 자동 마운트·해제 + Zero-Copy 이동), 로컬 캡처 시 여유 NTFS 드라이브 자동 선택, Win10/11 OEM/WinRE Recovery 파티션 자동 폴백(180초 stall + VSS Application 이벤트 진단), Windows 디스크 실사용량(`Size - SizeRemaining`) 정확 산출.
3. **스테이징 저장 공간 최적화 3종**: `qemu-img convert -c` 압축 기본 활성화(용량·업로드 ~40~50% 절감), `staging_auto_cleanup_intermediates`로 변환 직후 작업본 및 Direct 모드 업로드 완료 직후 Staging 파일 즉시 회수, Linux SSH 스트리밍 all-zero 블록 Sparse 쓰기 적용.
4. **네트워크 호환성 및 운영 자동화**: VM NIC 모델 6종(`virtio`/`e1000`/`e1000e`/`ne2k_pci`/`pcnet`/`rtl8139`) 확장, 비커스텀 내장 자동화 스크립트 업그레이드 시 자동 갱신(`script_registry`).

---
문서 끝 — P2V Migration Platform PRD v1.4
