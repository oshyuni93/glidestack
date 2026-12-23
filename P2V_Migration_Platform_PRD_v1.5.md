# P2V Migration Platform — PRD v1.5

| 항목 | 내용 |
|---|---|
| 제품 | Infinitystack Migration Platform (GlideStack) |
| 버전 | **1.5** (2026-12-18) |
| 이전 버전 | PRD v1.1 / v1.2 / v1.3 / v1.4 (보관됨) |
| 하위 설계 문서 | `P2V_Detailed_Design_v1.4.md` |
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
| v1.4 | 2026-12-09 | Platform Team | 다중 Infinitystack 클러스터 API 관리(`infinitystack_endpoints`), VM NIC 모델 6종 확장, Windows VSS Writer `[5]/No error` 허용·3회 재조회, Windows SMB 직접 스테이징 캡처, 스테이징 공간 최적화 3종(QCOW2 `-c`·중간 아티팩트 즉시 회수·Linux Sparse 쓰기), 내장 스크립트 자동 업그레이드 |
| **v1.5** | **2026-12-18** *(2026-12-23 최종)* | **Platform Team** | **보호그룹(Protection Group / Wave) Tier 순차·동시성 제한 실행 & 매핑 프로파일 기반 최대 250대 일괄 Plan 생성 & 모의(Test) VM 원클릭 일괄 정리(`FR-012`), 300 GiB 이상 대용량 디스크 2-Tier 스테이징 오프라인 자동 볼륨 축소·재구성(`사용량 + 30%`, 원본 무영향, `FR-013`), 독립 이미지 마이그레이션(`VHDX`/`VMDK`/`OVA` → QCOW2 → VM, 8 MiB 청크 업로드, `FR-014`), Harvester URL Download 우선 등록(3× 가속) 및 Longhorn SHA-512 체크섬 호환성 보강, 백업 300 GiB / VM 볼륨 500 GiB 용량 가드레일 & 디스크 개별 선택/저용량 Staging 모드, Retry 시 스테이징 자원 자동 회수, Windows 공통 PowerShell Executor 보안 강화(`strict` 기본 / 이중 승인 `poc_bypass` / `SOURCE_POWERSHELL_POLICY_BLOCKED`, `FR-015`), Disk2vhd `-c` 폴백·순수 `.NET DriveInfo`·`mountvol.exe` 부트 파티션 보존·UTF-8 진단, GlideStack 종이비행기 CI/파비콘·다크모드 대비 개선·대규모 서버 검색형 콤보박스(`SearchableSelect`); *(2026-12-21~23)* 2-Tier 오프라인 축소·재구성 엔진(`wimlib-imagex`/`rsync`, Windows NTFS·Linux XFS 지원), `shrink_failure_policy`(`fail_fast` 기본 / `fallback_original`) 및 `PVC 크기 >= 이미지 virtualSize` 불변식, 내부 운영 상수·변수 30종 전체 설정 화면(`Settings`) 노출, 로그인 화면 `Infinitystack(소버린 HCI)` 개편 및 GlideStack 종이비행기 CI 합성, Windows VSS Partition Classification Engine(`EFI`/`MSR`/`SYSTEM_RESERVED`/`RECOVERY`/`OS`/`DATA`/네트워크 제외)·Volume GUID 직접 VSS 생성·`VSS_ACCESS_DENIED`/`VSS_INSUFFICIENT_STORAGE` Non-Retryable 가드·Job 단위 스냅샷 정리(`VSS-001`~`010`), Disk2vhd 인수 정규화·8대 지표 Multi-Metric Stall Detection·설정 가능 타임아웃(15s/300s/900s/3600s/120s)·비-원본 물리 디스크 임시 저장소 자동 선택·Job 시작 시각 기준 VSS 이벤트 상관 분석·Partial VHDX 라이프사이클(`REP-001`~`007`)** |

---

## 1. 목적 및 제품 전략

물리 및 기존 가상 Linux/Windows 서버의 OS, 애플리케이션, 내부 디스크를 운영 중 온라인 초기 복제하거나 외부 가상 디스크 이미지(`VHDX`/`VMDK`/`OVA`)를 직접 가져와 승인된 중단 시간 내 **1개 이상의 Infinitystack (Custom SUSE Harvester v1.8.2)** 클러스터 VM으로 전환한다. Any-to-Infinitystack 전략을 채택하며 표준 RAW/VHDX/VMDK/OVA/QCOW2, Kubernetes/Harvester API, 폐쇄망 설치 및 운영 자동화, Staging 공간 최적화(오프라인 볼륨 축소·압축·자동 회수), 보호그룹 기반 대량 전환을 차별화 목표로 삼는다. 무중단 전환을 보장하지 않는다.

### 1.1 경쟁 분석과 요구사항 연결

| 영역 | 경쟁 제품(ZConverter / CONTRABASS-Legato 등) 비교 과제 | 자체 제품(GlideStack) 대응 |
|---|---|---|
| 이기종 복구 | 하드웨어 독립 이미지 및 드라이버 적응 | FR-101~104 |
| 변경 데이터 동기화 | 전체 및 증분 복제 (Agentless / Native Agent) | FR-105~106 |
| 운영 전환 | 네트워크 이전 및 검증 (Direct 1-Pass / 2-Stage 선택) | FR-107~108 |
| 대상 인프라 | 다중 Infinitystack 클러스터 및 이기종 이미지 직접 Import | FR-011, FR-014, FR-109~110 |
| 대량 운영·보호그룹 | 보호그룹(Wave) Tier 순차/동시성 제한 실행, 매핑 프로파일 일괄 Plan, 모의 VM 일괄 정리 | **FR-012 (v1.5 P0 완료)**, FR-111~113 |
| 스토리지 최적화 | 대용량 디스크 실사용량 기반 자동 축소(300 GiB 이상 → 사용량 + 30%) | **FR-013 (v1.5 P0 완료)** |
| 보안·컴플라이언스 | Windows PowerShell ExecutionPolicy 준수 및 감사 | **FR-015 (v1.5 P0 완료)** |
| 레거시 | 구형 OS 호환성 및 레거시 NIC 6종 지원 | FR-114 |
| 데이터 보호 | 백업 및 DR 제품군 | FR-116~118, 후속 확장 |

## 2. 범위와 우선순위

- **P0 (상용 P2V 출시 필수 · 구현 및 실클러스터 검증 완료)**:
  - 다중 Infinitystack 클러스터 관리(`FR-011`) 및 URL Download 우선 등록(도달 불가 시 직접 업로드 자동 폴백) + Longhorn SHA-512 체크섬 검증 호환
  - Linux/Windows Discovery(`cloudinitdisk` 제외, Windows 실사용량 정확 산출), 공통 `WindowsPowerShellExecutor`(`strict` 기본 / 이중 승인 `poc_bypass` / `SOURCE_POWERSHELL_POLICY_BLOCKED`)
  - 일관된 초기 캡처(Linux LVM / Non-LVM `FS_FREEZE` Sparse 스트리밍 / Windows VSS `[1]`·`[5]/No error` 검증 + Disk2vhd SMB 직접 캡처·순수 `.NET DriveInfo` 대용량 NTFS 자동 선택·`-c` 직접 복사 폴백·`mountvol.exe` EFI/System Reserved 부트 파티션 보존)
  - 검증된 증분 복제(4 MiB Hash-Delta / Go Agent CBT gRPC), Guest Adaptation(NIC 6종·VirtIO 설정)
  - **대용량 디스크(`>= 300 GiB`) 스테이징 오프라인 자동 볼륨 축소(`사용량 + 30%`, NTFS/ext4, 원본 무영향, `FR-013`)** 및 백업 `<= 300 GiB` / VM 볼륨 `<= 500 GiB` 용량 가드레일
  - QCOW2 압축 변환(`qemu-img convert -c -p` / `check` / `compare -p`), **독립 이미지 마이그레이션(`VHDX`/`VMDK`/`OVA` → QCOW2 → VM, `FR-014`)**
  - **보호그룹(Protection Group / Wave) Tier 순차·동시성 제한(`max_concurrency` 1~5, 기본 2) 실행, 매핑 프로파일 기반 최대 250대 일괄 Plan 생성, 모의(Test) VM 원클릭 일괄 정리(`FR-012`)**
  - 전 단계 실시간 진척율 UI, Direct 1-Pass / 2-Stage Cutover 및 Rollback, 단계별·Retry 시·Step 16 Staging 자동 회수
- **P1**: 외부 CSI(Unity FC 등), VMware V2V, 복제 스케줄, 대역폭 제한, 레거시 호환성 확대.
- **P2**: Barastack 통합, 저장 이미지 암호화, S3 Repository.
- **P3**: 백업 및 DR 제품군.

범위 제외: 외부 SAN에 존재하는 원본 데이터의 직접 이전, 무중단 보장, 모든 구형 OS 지원 보장, 역방향 복제(운영 전환 전 사전 복제 대체 용도), XFS 제자리(in-place) 파일시스템 축소(커널/도구 구조상 불가 — 안전 폴백), 임의의 퍼블릭 클라우드 대상 지원.

## 3. 사용자 및 사용 시나리오

| 역할 | 권한 |
|---|---|
| Administrator | 시스템, 사용자, Credential, 다중 Infinitystack 클러스터 엔드포인트, 런타임 설정(QCOW2 압축·자동 정리·URL Download 우선·디스크 자동 축소·Windows SMB 공유·PowerShell 정책 모드) 및 스크립트 관리 |
| Migration Operator | 원본 등록·수정, Discovery, 매핑 프로파일 및 보호그룹(Wave) 관리, 단일/일괄 Plan 생성·수정·삭제, 독립 이미지 마이그레이션, 초기 복제, 검증 및 모의 VM 정리 |
| Cutover Approver | 중단 시간 및 위험 승인 (SoD 활성화 시 실행과 분리) |
| Cutover Operator | 승인된 전환 실행 및 Rollback 복구 |
| Auditor | 감사 로그 및 구조화 작업 로그 조회 |
| Viewer | 읽기 전용 조회 |

운영자는 **다중 Infinitystack 클러스터 등록·검증** → 원본 등록/수정 → Discovery → **(단일 Plan 또는 매핑 프로파일 기반 최대 250대 일괄 Plan + 보호그룹 편성)** → Precheck(자동 볼륨 축소 예상 용량 및 용량 가드레일 포함) → 보호그룹 Wave/개별 실행(초기 복제 → 증분 동기화 → Guest Adaptation → QCOW2 변환 및 `>= 300 GiB` 오프라인 자동 볼륨 축소 → URL Download 우선/직접 업로드 등록 → 격리 테스트 VM 검증) → 승인 → Direct 1-Pass 승격 또는 2-Stage 최종 전환 → Staging 자동 정리(또는 모의 VM 일괄 정리)를 수행한다. 별도로 기존 백업 이미지(`VHDX`/`VMDK`/`OVA`)는 **Image Migration** 메뉴에서 직접 업로드·변환·VM 자동 생성할 수 있다.

## 4. 아키텍처

```mermaid
flowchart LR
 UI[Vue 3 / GlideStack UI v3.0] --> API[FastAPI Control Plane]
 API --> DB[(PostgreSQL)]
 API --> Q[Celery / Redis 24h Visibility]
 Q --> W[Python Worker / PID Lease]
 W --> PG[Protection Group Wave Runner]
 W --> C[Capture Adapters]
 C --> L[Linux SSH Sparse / LVM / FS_FREEZE]
 C --> V[Windows Common PS Executor + VSS + Disk2vhd]
 C --> IM[Image Migration: VHDX / VMDK / OVA]
 C --> R[Replication Engine]
 R --> S[(Staging Storage / Retry & Auto GC)]
 S --> G[Guest Adaptation Engine]
 G --> I[qemu-img + Offline Disk Shrink NTFS/ext4]
 I --> H[Infinitystack Multi-Cluster Engine: URL Download / Upload]
 H --> T1[Harvester Cluster A]
 H --> T2[Harvester Cluster B ...]
 R -. optional gRPC .-> E[Rust Engine]
```

| 컴포넌트 | 책임 |
|---|---|
| Vue 3 | Dashboard("Infinitystack 리소스"), Inventory(검색형 콤보박스 `SearchableSelect`), 다중 클러스터 관리(`Settings`), **Protection Groups(Wave·매핑 프로파일·일괄 Plan·모의 VM 정리)**, **Image Migration(8 MiB 청크 업로드)**, Plan Wizard(디스크 개별 선택·자동 축소 옵션·NIC 6종·VirtIO 선택), 16단계 실시간 진척율 모니터, GlideStack 종이비행기 CI/파비콘 & 라이트/다크 테마 |
| FastAPI | 인증/RBAC(6종), 정책, REST API, 다중 Infinitystack API CRUD 및 동적 리소스 조회, **Mapping Profile / Bulk Plan / Protection Group API**, **Image Migration API**, 작업 관리, 전역 구조화 JSON 오류 처리(토큰·SMB 비밀번호 마스킹), 감사 |
| PostgreSQL | 작업 상태 최종 권위, Plan 버전, PID 기반 Lease, Checkpoint 참조, `system_settings`, `infinitystack_endpoints`, **`mapping_profiles`**, **`protection_groups`**, **`protection_group_members`**, **`image_migrations`**, `automation_scripts` |
| Celery/Redis | 비동기 전달(`task_acks_late=False`, `visibility_timeout=86400`), 재시도 트리거 |
| Python Worker | OS별 Adapter(Linux Sparse, Windows 공통 PowerShell Executor·VSS `[5]/No error`·SMB 직접/WinRM 병렬·Disk2vhd `-c`/`mountvol.exe` 폴백), **Offline Disk Shrink(`qemu-nbd`/`ntfsresize`/`resize2fs`/`parted`/`sgdisk`)**, **Protection Group Runner(Tier 순차/동시성 제한)**, Retry 스테이징 자원 회수, URL Download 우선/직접 업로드 Harvester 연동 |
| Staging | 원본 캡처(세대별 불변 manifest) 및 변환 QCOW2, **중간 아티팩트 즉시 회수 + Retry 시 quarantine/임시/구세대 자동 회수 + Step 16 자동 회수 + 모의 VM 일괄 정리** |

대용량 데이터는 일반 REST JSON 경로를 경유하지 않으며(독립 이미지 업로드는 8 MiB 스트리밍 청크 전용 엔드포인트 사용), `qemu-img` 및 오프라인 축소는 안정된 스냅샷/세대 작업본에만 실행한다.

## 5. 기능 요구사항

### 5.1 핵심 기능 요구사항 (FR-001 ~ FR-015)

| ID | 요구사항 | 인수 기준 (v1.5 업데이트 반영) |
|---|---|---|
| FR-001 | 원본 등록·수정 및 Credential 관리 | SSH(`.pem`/패스워드)/WinRM(`*5985` HTTP 자동 전환 및 HTTPS→HTTP 폴백)/Agent 연결 검증, `PATCH /api/v1/sources/{id}`, AES-256-GCM 암호화, 중복 `409` 차단, 비밀정보 마스킹 |
| FR-002 | 자동 Discovery | OS/버전/아키텍처/BIOS/UEFI/디스크/파티션/파일시스템/부팅 정보 수집, `cloudinitdisk` 제외, Windows `RAW`→`DynamicDisk` 오탐 방지, Windows 볼륨 실사용량 정확 산출, `manage-bde` 미설치 환경 안전 처리 |
| FR-003 | Migration Plan | 다중 클러스터 `cluster_id` 선택 및 동적 리소스 조회, NIC 6종, Windows VirtIO `containerDisk` 지정/미장착, **대상 디스크 개별 선택(`selected_disk_ids`)·디스크별 목표 볼륨 크기(`target_volume_sizes_gib`)·저용량 Staging 모드(`per_disk_streaming`)·자동 볼륨 축소(`auto_shrink_enabled`, 기준 `300 GiB`, 여유율 `30%`)**, Cutover 모드(`direct`/`two_stage`), RFC 1123 검증 |
| FR-004 | Precheck | Snapshot(Linux LVM/Btrfs/ZFS/Non-LVM, Windows VSS `[1]`·`[5]/No error`), **백업 이미지 상한(`<= 300 GiB`) 및 VM 볼륨 상한(`<= 500 GiB`) 가드레일**, **`>= 300 GiB` 디스크 자동 축소 예상 용량(`원본 X GiB → 예상 Y GiB`) 계산 및 안내(`disk_shrink_plans`)**, 권한·연결·OS·Disk2vhd·부팅 디스크 검사 |
| FR-005 | 온라인 초기 캡처 | Linux(LVM Snapshot / Non-LVM `FS_FREEZE` + Sparse 쓰기), **Windows(공통 PowerShell Executor 경유, Partition Classification Engine(`EFI`/`MSR`/`SYSTEM_RESERVED`/`RECOVERY`/`OS`/`DATA`/네트워크 제외)으로 47 MB 등 전용 시스템 예약 파티션을 VSS 대상에서 분리(`SYSTEM_PARTITION_COPY`)하되 부트 정보 완전 보존, Volume GUID(`\\?\Volume{...}\`) 직접 `Invoke-CimMethod Win32_ShadowCopy.Create` 호출, 실패 시 `VolumeGUID`/`DriveLetter`/`PartitionType`/`Context`/`ReturnValue`/`HRESULT`/`ExecUser`/`CorrelationID` 기록, `VSS_ACCESS_DENIED`/`VSS_INSUFFICIENT_STORAGE` Non-Retryable 가드 및 Job 단위 스냅샷 롤백 정리, Disk2vhd 인수 정규화·중복 볼륨 제거(`Z: Z:` 차단)·8대 지표 Multi-Metric Stall Detection·설정 가능 타임아웃(15s/300s/900s/3600s/120s)·비-원본 물리 디스크 임시 저장소 자동 선택·Job 시작 시각 이후 VSS 이벤트 상관 분석·Partial VHDX 라이프사이클 관리·UNC SMB 직접 캡처·8-스레드 병렬 GZip WinRM 전송)** |
| FR-006 | 이미지 변환 및 오프라인 축소 | RAW/VHD/VHDX/VMDK 입력 형식 확인, `qemu-img convert -c -p` → `check` → `compare -p` → **`>= 300 GiB` 대상 오프라인 디스크 축소(`FR-013`) 및 `qemu-img check` 재검증** → SHA-256 검증, 검증 통과 즉시 Guest Adaptation 중간 작업본 자동 삭제 |
| FR-007 | 작업 관리 및 실시간 관측 | 16단계 전 구간 실시간 진척율(`shrinking_disk` 포함), 4초 자동 폴링, 최근 시간 내림차순 정렬, 활성 Job 중복 차단(`409`), 비실행 Job 삭제, 소유권 충돌 승인 조치, `000001.manifest.json` 및 Windows VHDX 경로 자동 재개, **Retry 시 `quarantine`/임시/구세대 스테이징 파일 자동 회수**, `VSS_WRITER_ERROR` 및 `SOURCE_POWERSHELL_POLICY_BLOCKED` 전용 Remediation 가이드 |
| FR-008 | 이미지 및 VM 생성 | `HarvesterAdapter.for_cluster()` 클러스터 라우팅, **URL Download 우선 등록(`harvester_image_import_mode=auto`, 클러스터 도달 가능 시 URL Download로 3배+ 가속, 미도달 시 직접 업로드 자동 폴백)**, **Longhorn `validator.longhorn.io` 호환(128-hex SHA-512만 `spec.checksum` 전달, SHA-256은 `p2v.migration/sha256` 어노테이션 기록)**, **Harvester/Longhorn `PVC 크기 >= 실제 QCOW2 virtual-size` 불변식 보장(축소 성공 시 축소 크기 적용, 축소 스킵/미지원 시 실제 이미지 가상 크기로 폴백하여 `Unbound PVC` 차단)**, Direct 1-Pass 업로드 직후 Staging 즉시 회수 |
| FR-009 | RBAC 및 감사 | 6종 RBAC, 모든 변경(다중 클러스터·매핑 프로파일·보호그룹·이미지 마이그레이션·설정 포함) 및 Cutover 승인/실행 이력 보존, DB 영속화 및 비밀정보 일괄 마스킹 |
| FR-010 | 폐쇄망 설치 및 운영 | 오프라인 Docker 레이어 빌드(`ntfs-3g`, `e2fsprogs`, `parted`, `gdisk`, `util-linux`, `kmod`, `kpartx`, `wimtools`, `xfsprogs`, `xfsdump`, `dosfstools`, `rsync` 포함 및 `/lib/modules:ro` 마운트), `/var/lib/p2v/tools/disk2vhd64.exe` 로컬 캐시, 사설 레지스트리 VirtIO 이미지, 비커스텀 내장 스크립트 자동 업그레이드, **내부 운영 상수·변수 전 항목(축소 기본 정책·Disk2vhd 타임아웃 5종 및 Partial 보존·변환 타임아웃·블록 크기·Disk2vhd/VirtIO/PowerShell·Harvester/Worker/Agent/Cutover/JWT/Backoff 등 30종) DB 영속화 및 `Settings` 화면 전면 노출**, **`Infinitystack(소버린 HCI)` 로그인 브랜딩 및 GlideStack 종이비행기 CI 합성** |
| FR-011 | 다중 Infinitystack 클러스터 엔드포인트 관리 | 1개 이상의 Infinitystack(Harvester) API 등록·수정·삭제·기본 지정, 최소 1개 및 단일 기본 불변식 보장, 엔드포인트별 암호화 토큰·SSL/CA·기본 Namespace·Preflight 검증 |
| **FR-012** | **보호그룹(Wave) & 매핑 프로파일 일괄 Plan** | **매핑 프로파일(`MappingProfile`) CRUD 및 `subnet_network_map`(CIDR/프리픽스) 기반 자동 네트워크 매핑, 최대 250대 서버 일괄 Plan 생성(`POST /api/v1/mapping-profiles/bulk-plans`), 보호그룹(`ProtectionGroup`) Tier(`boot_order`) 순차 실행 및 동시성 제한(`max_concurrency` 1~5, 기본 2), 장애 정책(`PAUSE_ON_FAILURE` 기본 / `CONTINUE_OTHERS`), `orchestrator` 완료/장애 시 자동 다음 멤버 진행, 운영(`PRODUCTION_ACTIVE`) VM을 보호하는 원클릭 모의(Test) VM·이미지·스테이징 일괄 정리(`POST .../test-cleanup`)** |
| **FR-013** | **대용량 디스크 2-Tier 스테이징 오프라인 축소·재구성** | **물리 디스크 `>= 300 GiB` 대상(설정 가능), 목표 볼륨 `ceil(실제 사용량 × 1.30)`(기본 +30%, 500 GiB 상한) 산정, 원본 서버 무영향, `DiskPolicySchema` 정식 영속화, Precheck `shrink_runtime` 런타임 사전 진단. [Tier 1 In-place] `/dev/nbd*` 미존재 시 `modprobe nbd max_part=16` 자동 로드 및 `partx -u`/`kpartx -av` 폴백, VSS dirty NTFS(`ntfsfix -d` + `--force --force`), `pagefile.sys`/`hiberfil.sys`/`swapfile.sys` 스테이징 사전 정리 → 파일시스템 축소 → `kpartx -d`·`sgdisk -e` → Recovery 정리 → `parted resizepart` → `qemu-img resize --shrink`. [Tier 2 신규 타겟 재구성] Tier 1 불가 시(NTFS 비이동 메타데이터·XFS·후행 파티션) 목표 크기 신규 QCOW2 생성 → GPT/MBR GUID 보존 + EFI/MSR/System Reserved 섹터 `dd` 복제 → Windows NTFS(`wimlib-imagex capture/apply` 또는 `ntfs-3g+rsync`) 및 Linux ext2~4/XFS(`mkfs.ext4`/`mkfs.xfs` UUID 보존 + `rsync -aHAX`) 이식. [검증 게이트] `shrink_failure_policy=fail_fast`(권장 기본, 실패 시 `DISK_SHRINK_FAILED_STRICT` 중단) / `fallback_original`(원본 크기 유지 및 `PVC >= virtualSize` 불변식 유지)** |
| **FR-014** | **독립 이미지 마이그레이션 (`VHDX`/`VMDK`/`OVA`)** | **외부 백업 이미지(`VHDX`, `VMDK`, `OVA`)를 8 MiB 청크 스트리밍 업로드(Nginx 64m 프록시) 후 `qemu-img`로 QCOW2 변환 → Infinitystack 이미지 등록 → 대상 VM 자동 생성까지 단일 파이프라인으로 처리(`POST /api/v1/image-migrations`), 완료/삭제 시 임시 업로드·변환 아티팩트 정리** |
| **FR-015** | **Windows PowerShell 공통 실행기 보안 준수** | **Connection Test·Discovery·Precheck·VSS·Disk Inventory·Replication·Cleanup 전 구간 공통 `WindowsPowerShellExecutor` 적용, 기본 `strict` 모드(조직 ExecutionPolicy 및 서명 스크립트 우선) 및 이중 승인(`WINDOWS_POWERSHELL_POLICY_MODE=poc_bypass` + `WINDOWS_POWERSHELL_POC_BYPASS_APPROVED=true`) 시에만 프로세스 단위 Bypass 허용, `-NoLogo -NoProfile -NonInteractive -File`, LocalMachine/CurrentUser 정책·GPO·AppLocker·WDAC 무변경, Base64 + 임시 `.ps1` `finally` 무조건 삭제, 정확한 `$LASTEXITCODE` 전달, `PSSecurityException` 시 Non-Retryable `SOURCE_POWERSHELL_POLICY_BLOCKED` 분류** |

### 5.2 경쟁력 강화 요구사항 (FR-101 ~ FR-118)

| ID | 우선순위 | 요구사항 | 인수 기준 |
|---|---|---|---|
| FR-101 | P0 | Guest Adaptation Engine | 원본 불변, 8 MiB 청크 작업본 복제 후 독립 수정, 변경 manifest 및 SHA-256 불변 검증 기록 |
| FR-102 | P0 | Linux 부팅 복구 | 지원 OS별 initramfs/GRUB/fstab/UUID/스토리지 드라이버 검증 및 복구 |
| FR-103 | P0 | Windows Driver & Boot 호환 | 서명된 호환 VirtIO 스토리지(`viostor`/`vioscsi`) 및 NIC 6종 매핑, `containerDisk` 선택 장착, `System Reserved`/EFI 부트 파티션(`mountvol.exe` 폴백 포함) 완전 보존 및 BCD 검증 |
| FR-104 | P0 | Firmware 호환성 | BIOS/UEFI 및 GPT/MBR 판별, 호환되지 않으면 차단 |
| FR-105 | P0 | 증분 복제 | 변경 블록 및 삭제/zero 범위 반영(4 MiB Hash-Delta / Go Agent CBT gRPC), 세대별 검증, 재개 가능 |
| FR-106 | P0 | 최종 동기화 및 전환 모드 | `direct`(1-Pass 승격, 기본) 또는 `two_stage`(쓰기 중지 후 최종 동기화·재적응·Final VM 교체·Test 이미지 정리) 지원 |
| FR-107 | P0 | 네트워크 매핑 | 대상 클러스터별 `NetworkAttachmentDefinition` 조회(스토리지망 제외), 매핑 프로파일 서브넷 자동 매핑, NIC 6종 적용 |
| FR-108 | P0 | 격리 테스트 부팅 | 운영망 차단, Guest 및 서비스 검증, 2-Stage 시 테스트 쓰기 폐기, 보호그룹 단위 모의 VM 원클릭 정리 |
| FR-109 | P1 | 외부 CSI | 지원 StorageClass 선택 및 실제 VM 볼륨 Import 검증 |
| FR-110 | P1 | VMware V2V | 별도 Source Adapter, 안정된 Snapshot/VMDK 입력 (`FR-014` VMDK/OVA 직접 Import 선행 완료) |
| **FR-111** | **P0 (완료)** | **대량 이전 (보호그룹/Wave)** | **보호그룹, Tier 의존성, 동시성 제한(`max_concurrency` 1~5), 실패 격리(`PAUSE_ON_FAILURE`/`CONTINUE_OTHERS`), 매핑 프로파일 일괄 Plan (`FR-012`)** |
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
- **Windows**: `System Reserved`(BIOS/MBR) 및 `EFI System Partition`(UEFI/GPT) 보존을 전제로 BitLocker/Dynamic Disk/Secure Boot 점검, 계획의 NIC 모델 6종(`virtio`→`NetKVM`, `e1000`, `e1000e`, `ne2k_pci`, `pcnet`, `rtl8139`)과 스토리지 드라이버(`viostor`/`vioscsi`/`storahci`) 매핑 및 VirtIO `containerDisk` 이미지(기본 `registry.suse.com/suse/vmdp/vmdp:2.5.5`)를 VM 매니페스트에 반영.
- BIOS↔UEFI 자동 변환은 P0 범위에서 차단한다.

## 7. Capture, Replication 및 오프라인 볼륨 최적화

### 7.1 OS별 캡처

| 원본 | 초기 캡처 | 제한 및 보강 사항 (v1.5) |
|---|---|---|
| Linux LVM | 유효한 LV Snapshot + Sparse SSH 스트리밍 | COW 사용률 감시, all-zero 블록 `SEEK_CUR` 스킵으로 Staging 물리 용량 절감 |
| Linux Btrfs/ZFS | 파일시스템 Snapshot | 전체 디스크 이미지 재구성 별도 검증 |
| Linux 일반 파티션 (Non-LVM) | `FS_FREEZE` 직접 블록 캡처 (`sync` + 비루트 `fsfreeze` + Sparse 쓰기) | Precheck `WARNING`, `Crash-consistent` 폴백 허용 필요 |
| Windows | **공통 `WindowsPowerShellExecutor`(`strict`/이중 승인 `poc_bypass`)** + VSS 건강도 검증(`[1]`·`[5]/No error`, 3회 재조회) + Disk2vhd(미지원 `-accepteula` 제거, `HKCU`/`HKU\.DEFAULT` EULA 설정) + SMB 직접 스테이징 또는 8-스레드 병렬 GZip WinRM 전송 | 순수 `.NET DriveInfo` 여유 NTFS 드라이브 자동 선택, 분리 프로세스 `PSModulePath` 복원 및 `Storage` 모듈 미로드 방어, `mountvol.exe` EFI/System Reserved 부트 파티션 마운트 폴백, 20초 Usage 팝업/180초 stall 시 `-c` 직접 복사 및 명시 볼륨 자동 폴백, UTF-8 예외/FQID/라인 진단, 완료 후 원격 임시 VHDX 자동 삭제 |
| 외부 백업 이미지 (`VHDX`/`VMDK`/`OVA`) | 8 MiB 청크 업로드 → `qemu-img` QCOW2 변환 (`FR-014`) | 대용량 백업 파일 분리·개별 업로드로 Staging 부담 및 작업 시간 단축 |

### 7.2 증분 복제 및 고속 전송

| 방식 | 장점 | 제한 |
|---|---|---|
| 전체 재복제 | 단순하고 검증 용이 | 중단 시간 및 전송량 증가 |
| 4 MiB Hash-Delta | Agentless 환경에서 변경 블록·zero 범위 검증 가능 | 전체 읽기 비용, 안정된 스냅샷 필요 |
| Go Native Agent CBT (gRPC) | `dm-era` / `lvm_thin_delta` / `blksnap` / Windows CBT 고속 증분 | Agent 배포 및 커널/드라이버 사전 요건 필요 |

### 7.3 Checkpoint, Lease, 스테이징 자원 회수 및 오프라인 볼륨 축소 (v1.5 확장)

- **Celery 장시간 작업 보호**: `task_acks_late=False`, Redis `visibility_timeout=86400`(24시간).
- **PID 단위 배타적 Lease & Heartbeat**: `{worker_id}-pid{pid}` 단위 Lease 획득 및 40초 주기 하트비트 갱신.
- **Manifest / VHDX 기반 재개**: `generations/000001.manifest.json` 및 검증된 `.vhdx`/`.raw` 세대 파일이 존재하면 Step 4 재개 시 원본 재전송 생략.
- **Retry 시 스테이징 자원 자동 회수 (v1.5 신설)**: 실패 후 Retry 수행 시 `quarantine`, 미완료 `.tmp`/`.partial` 파일, 최신 검증 세대에 의해 대체된 이전 세대(gen1) 파일을 자동 삭제하여 디스크 고갈을 방지.
- **대용량 디스크 스테이징 오프라인 자동 축소 (`FR-013`, v1.5 신설)**:
  - 물리 디스크 `>= 300 GiB` 대상(설정 가능), 목표 크기 `ceil(실제 사용량 × 1.30)` (예: 2 TB / 130 GiB 사용 → 169 GiB).
  - 원본 서버 무영향; 스테이징 QCOW2에서 `qemu-img check + compare` 무손실 검증 직후 `qemu-nbd`로 마운트하여 `ntfsresize --info`/`resize2fs -P` 최소 크기 검증(+10%+1 GiB 안전 마진) → 파일시스템 축소 → `parted resizepart` → `qemu-img resize --shrink` → `sgdisk -e` GPT 백업 헤더 재작성 → `qemu-img check` 재검증 수행.
  - XFS·LVM·`/dev/nbd` 미지원 환경은 실패시키지 않고 `DISK_SHRINK_SKIPPED` 기록 후 안전 폴백.
- **스테이징 공간 최적화 3종**: Linux Sparse 쓰기, QCOW2 `-c` 압축(`qcow2_compression_enabled`), 중간 아티팩트 즉시 회수(`staging_auto_cleanup_intermediates`) + Step 16 완료 정리 + `POST /api/v1/staging/cleanup-completed`.

## 8. Infinitystack 다중 클러스터 Integration Engine

- **다중 클러스터 관리 (`infinitystack_endpoints`)**: 다중 Harvester 클러스터 CRUD·기본 지정 및 Plan별 `target.cluster_id` 라우팅(`HarvesterAdapter.for_cluster()`).
- **클러스터별 동적 리소스 조회**: Namespace, StorageClass(`backingImage`/`longhorn-image-*` 제외), Network(`storagenetwork` 제외), SSH KeyPair, Preflight 실시간 조회.
- **URL Download 우선 등록 & 직접 업로드 폴백 (`harvester_image_import_mode`, v1.5 확장)**:
  - `auto`(기본): Staging URL이 대상 클러스터에서 도달 가능하면 `sourceType=download`(Signed HMAC URL)를 우선 적용하여 파일 업로드 대비 3배 이상 빠른 이미지 등록을 달성하고, 미도달(예: `localhost`/`p2v-api`) 시 `sourceType=upload`(`curl -#`, 2시간+ 동적 타임아웃)로 자동 전환.
- **Longhorn 체크섬 웹훅 호환 (`validator.longhorn.io`, v1.5 보강)**: `VirtualMachineImage.spec.checksum`에는 128-hex SHA-512만 전달하고, 64-hex SHA-256 다이제스트는 `metadata.annotations["p2v.migration/sha256"]`에 보존하여 Longhorn admission 거부 오류를 방지.
- **부분 실패 이미지 자동 복구 & VM Spec 정합성**: `UploadFailed` 자동 정리·재생성, `resources.limits` 명시, 축소된 실제 QCOW2 `virtual-size`와 일치하는 PVC 크기(`<= 500 GiB` 가드레일) 산정, NIC 6종 및 Windows VirtIO `containerDisk` 반영.
- **소유권 충돌 안전 제어**: `RESOURCE_OWNERSHIP_CONFLICT` 시 자동 삭제 금지 및 UI 운영자 승인 해소.

## 9. 작업 상태, 보호그룹(Wave) 및 Cutover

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

- **보호그룹(Wave) 실행 오케스트레이션 (`FR-012`)**:
  - 그룹 내 멤버를 Tier(`boot_order`, 예: Tier 1 DB → Tier 2 WAS → Tier 3 WEB) 순으로 정렬하고, 현재 활성 Tier 내에서 최대 `max_concurrency`(1~5, 기본 2)개 Job만 동시 실행하여 스테이징 저장소 폭주를 방지.
  - 멤버가 `CUTOVER_PENDING`에 도달하면 다음 슬롯/다음 Tier를 자동 개시(`advance_protection_groups_for_job`).
  - 장애 발생 시 `PAUSE_ON_FAILURE`(기본)는 그룹을 `PAUSED`로 전환해 확산을 차단하고, `CONTINUE_OTHERS`는 실패 멤버만 격리한 채 나머지를 계속 진행.
  - 모의 전환 검증 완료 후 `POST /api/v1/protection-groups/{id}/test-cleanup`으로 운영(`PRODUCTION_ACTIVE`) VM은 보호하면서 모의(Test) VM·이미지·스테이징을 원클릭 일괄 정리.
- **Direct 1-Pass(기본) / 2-Stage Cutover & Rollback**: 기존 v1.4 정책 유지.

## 10. API 및 데이터 요구사항

| Method | Endpoint | 목적 |
|---|---|---|
| GET / POST / PATCH / DELETE | `/api/v1/settings/infinitystack-apis`, `.../{id}/set-default` | 다중 Infinitystack 클러스터 CRUD 및 기본 클러스터 전환 |
| **GET / POST / PATCH / DELETE** | **`/api/v1/mapping-profiles`, `.../{id}`** | **매핑 프로파일 CRUD (서브넷 CIDR→네트워크 자동 매핑 포함)** |
| **POST** | **`/api/v1/mapping-profiles/bulk-plans`** | **최대 250대 서버 일괄 Plan 생성 + 자동 Precheck + 선택적 보호그룹 편성** |
| **GET / POST / PATCH / DELETE** | **`/api/v1/protection-groups`, `.../{id}`** | **보호그룹(Wave) CRUD 및 Tier/동시성/장애 정책 관리** |
| **POST** | **`/api/v1/protection-groups/{id}/{precheck,execute,pause,resume,test-cleanup}`** | **보호그룹 일괄 Precheck, Wave 실행/일시중지/재개, 모의 VM·이미지·스테이징 원클릭 정리** |
| **GET / POST / DELETE** | **`/api/v1/image-migrations`, `.../{id}/upload-chunk`, `.../{id}/start`** | **독립 이미지 마이그레이션(`VHDX`/`VMDK`/`OVA` 8 MiB 청크 업로드 → QCOW2 → VM 자동 생성)** |
| POST / PATCH | `/api/v1/sources`, `/api/v1/sources/{id}` | 원본 등록·수정 (AES-256-GCM 암호화, 중복 `409`) |
| POST | `/api/v1/sources/{id}/discovery` | Discovery (`cloudinitdisk` 제외, Windows 실사용량·`manage-bde` 안전 처리) |
| GET | `/api/v1/targets/harvester/{preflight,capabilities,namespaces,storage-classes,networks,ssh-keys}?cluster_id=...` | 클러스터별 Preflight 및 동적 리소스 조회 |
| POST / PATCH / DELETE | `/api/v1/migration-plans` | Plan 생성·수정(디스크 개별 선택·목표 볼륨·자동 축소 옵션·NIC 6종·VirtIO)·삭제 |
| POST | `/api/v1/migration-plans/{id}/precheck` | 사전 검증 (`disk_shrink_plans`, 300 GiB/500 GiB 가드레일, VSS `[5]/No error`) |
| POST | `/api/v1/migration-plans/{id}/execute` | 비동기 Job 생성 (Celery 디스패치, 활성 Job 중복 `409` 차단) |
| GET | `/api/v1/jobs/{id}` | 상태, 진행률, `metrics.live_transfer`, `error_remediation`(`SOURCE_POWERSHELL_POLICY_BLOCKED`, `VSS_WRITER_ERROR` 포함) |
| POST | `/api/v1/jobs/{id}/{pause,resume,retry,cancel,resolve-ownership-conflict}` | 안전 제어, Checkpoint/VHDX 재개, Retry 스테이징 자동 회수, 소유권 충돌 해소 |
| DELETE / POST | `/api/v1/jobs/{id}`, `/api/v1/staging/cleanup-completed` | 비실행 Job 삭제 및 완료 Staging 일괄 정리 |
| POST | `/api/v1/jobs/{id}/cutover/{prepare,approve,execute}` | Cutover 승인 및 Direct/2-Stage 실행 |
| GET / PATCH | `/api/v1/settings` | 런타임 설정 조회·수정 (`harvester_image_import_mode`, `max_backup_image_gib`, `max_vm_volume_gib`, `qcow2_compression_enabled`, `staging_auto_cleanup_intermediates`, `windows_staging_smb_*`) |

## 11. UI 요구사항

- **SysMaster SaaS Center UI Standard v3.0 & KRDS/KWCAG 2.2 (`ERRORS: 0`)** 준수(외부 CDN 미사용 폐쇄망 번들).
- **브랜드 & 테마**: GlideStack 종이비행기 CI 로고(`BrandLogo.vue`) 및 파비콘(`favicon.svg`), 브라우저 탭 제목 `GlideStack —` 접두사 통일, 라이트(Blue/Orange) 및 다크(Black) 테마 명암 대비 균형 확보.
- **대규모 서버 선택 UX**: 100~200대 이상의 서버 환경에서 즉시 검색·필터링 가능한 `SearchableSelect.vue` 콤보박스를 Plan Wizard 및 Agents 화면에 전면 적용.
- **Protection Groups 화면 (`ProtectionGroupsView.vue`)**: KPI 카드, 보호그룹 목록 및 Tier 상세 테이블, 매핑 프로파일 관리 드로어, 최대 250대 다중 선택 일괄 Plan 생성 드로어, 보호그룹 생성/수정 드로어, 원클릭 **모의(Test) VM 일괄 정리** 버튼 제공.
- **Image Migration 화면 (`ImageMigrationView.vue`)**: `VHDX`/`VMDK`/`OVA` 드래그·청크 업로드 진행률, 변환·등록·VM 생성 상태 추적 제공.
- **Migration Plan Wizard 확장**: 대상 클러스터·NIC 6종·VirtIO 선택에 더해 **대상 디스크 개별 선택, 디스크별 목표 볼륨(GiB), 저용량 Staging 모드, 대용량 디스크 자동 볼륨 축소(기준 300 GiB / 여유율 30%) 토글 및 예상 축소 배지(`자동 축소 → 169GiB`)** 제공.
- **Settings 화면 확장**: 다중 Infinitystack API 관리, URL Download 우선 모드, 백업 300 GiB / VM 볼륨 500 GiB 가드레일, QCOW2 압축, 중간 스테이징 자동 정리, Windows SMB 공유 설정 제공.

## 12. 보안 및 폐쇄망

- 내부 CA 신뢰, TLS 검증, AES-256-GCM Credential/API Token/SMB Password 암호화, 전역 오류 응답 및 감사 로그의 비밀정보 일괄 마스킹.
- **Windows PowerShell 보안 통제 (`FR-015`)**: 운영 환경 기본 `strict` 정책 유지(GPO·AppLocker·WDAC·LocalMachine/CurrentUser 정책 무변경), 이중 승인된 PoC 환경에 한해 프로세스 단위 Bypass 허용, 임시 `.ps1` 파일 성공/실패 무관 `finally` 삭제.
- 폐쇄망 환경에서 로컬 Docker 베이스 이미지 기반 오프라인 재빌드(`ntfs-3g`, `e2fsprogs`, `parted`, `gdisk`, `util-linux` 포함), 호스트 `nbd` 커널 모듈(`modprobe nbd max_part=16`) 연동, `/var/lib/p2v/tools/disk2vhd64.exe` 로컬 캐시 배포, 사설 레지스트리 VirtIO 이미지 지정, 비커스텀 내장 스크립트 자동 업그레이드 지원.

## 13. 비기능 요구사항 (NFR-01 ~ NFR-08)

| ID | 요구사항 | 검증 |
|---|---|---|
| NFR-01 | 데이터 무결성 | 전체 논리 디스크/VHDX/QCOW2 SHA-256, `qemu-img check/compare`, 오프라인 축소 후 `qemu-img check` + GPT 백업 헤더(`sgdisk -e`) 검증 |
| NFR-02 | 장애 복구 | Checkpoint / `000001.manifest.json` / Windows VHDX 경로 재개, 24h Celery visibility, Retry 시 스테이징 자원 자동 회수, VSS 3회 재조회 및 Disk2vhd `-c`/명시 볼륨/`mountvol.exe` 자동 폴백 |
| NFR-03 | 확장성 | 다중 Infinitystack 클러스터 라우팅, **보호그룹 Wave(최대 250대 일괄 Plan, `max_concurrency` 동시성 제어)**, PID Lease + 40초 하트비트, SMB 직접 스테이징 또는 8-스레드 병렬 WinRM |
| NFR-04 | 보안 | TLS, 6종 RBAC, Credential/Token/SMB 비밀번호 AES-256-GCM 암호화 및 마스킹, **Windows PowerShell `strict` 정책 준수 및 `SOURCE_POWERSHELL_POLICY_BLOCKED` Non-Retryable 차단** |
| NFR-05 | 관측성 | 16단계 실시간 진척율(`shrinking_disk` 포함), `DISK_SHRINK_COMPLETED`/`SKIPPED` 로그, 회수된 Staging 용량 로그, UTF-8 예외/FQID/라인 진단 및 VSS Application 이벤트 수집 |
| NFR-06 | 호환성 | Linux(LVM/Non-LVM, ext4 오프라인 축소)·Windows(BIOS/UEFI, NTFS 오프라인 축소, Win10/11 OEM/WinRE, VSS `[5]/No error`, NIC 6종, PowerShell Restricted/RemoteSigned/AllSigned/GPO)·Longhorn SHA-512 웹훅 검증 |
| NFR-07 | 운영성 | 폐쇄망 설치, DB 설정/클러스터 영속화, 중간 아티팩트·Retry·Step 16·모의 VM 일괄 자동 정리, 내장 스크립트 자동 업그레이드 |
| NFR-08 | 성능 | **Harvester URL Download 우선 등록(3× 가속)**, **대용량 디스크 오프라인 자동 축소(예: 2 TB → 169 GiB, Longhorn 볼륨 ~90% 절감)**, WinRM 병렬 GZip 27.2× / SMB Zero-Copy, QCOW2 `-c` 압축(40~50% 절감), Linux Sparse 쓰기, Direct 1-Pass ~50% 단축 |

## 14. OS 지원 목표 및 시험 기준

- **P0**: Rocky 8/9, RHEL 7/8/9, Ubuntu 22.04/24.04 (실클러스터 검증 완료), CentOS 7, Windows Server 2019/2022 및 Windows 10/11 (실클러스터 VSS `[5]/No error`·PowerShell Executor·Disk2vhd `-c`/`mountvol.exe`/Recovery 폴백·SMB/WinRM·변환·URL Download/직접 업로드·부트 파티션 검증).
- **P1**: SLES 12/15, CentOS 6, Windows Server 2012 R2/2016.
- **P2**: CentOS 4/5 32bit, Windows Server 2003 R2/2008 R2.
- **자동화 테스트 스위트**:
  - `test_disk_shrink.py` (300 GiB 임계치·사용량 +30% 산정·NTFS/ext4/XFS 폴백·Recovery 정리·PVC 크기 일치)
  - `test_protection_groups_and_bulk_plans.py` (매핑 프로파일 CIDR 자동 매핑·일괄 Plan·보호그룹 Tier/동시성/장애 정책·모의 VM 정리)
  - `test_windows_powershell_executor.py` (`strict`/이중 승인 `poc_bypass`·`SOURCE_POWERSHELL_POLICY_BLOCKED`·임시 파일 정리·한글/CP949/UTF-8)
  - `test_windows_async_capture.py` (Disk2vhd `-c`/명시 볼륨/`mountvol.exe`·URL Download 우선·Longhorn SHA-512 체크섬·500 GiB 상한)
  - `test_agentless_mvp.py`, `test_runtime_settings_persistence.py`, `test_prd_v12_design_v11.py`, `test_p2v_platform.py`
  - KRDS/KWCAG 2.2 자동 감사(`check_krds.py`, `ERRORS: 0`) 및 프론트엔드 프로덕션 빌드 검증.

## 15. v1.4 → v1.5 변경 요약 (2026-12-18)

1. **보호그룹(Wave) & 매핑 프로파일 일괄 Plan (`FR-012`, `FR-111` P0 완료)**: `MappingProfile` CIDR 서브넷 자동 매핑, 최대 250대 일괄 Plan 생성, `ProtectionGroup` Tier 순차·동시성 제한(`max_concurrency` 1~5, 기본 2)·장애 정책(`PAUSE_ON_FAILURE`/`CONTINUE_OTHERS`), 운영 VM 보호 원클릭 모의(Test) VM 일괄 정리 및 전용 `ProtectionGroupsView.vue` 구축.
2. **대용량 디스크 스테이징 오프라인 자동 축소 (`FR-013`)**: `>= 300 GiB` 디스크를 원본 무영향 상태로 스테이징에서 `ceil(실제 사용량 × 1.30)` 크기로 NTFS/ext4 오프라인 축소(`qemu-nbd`/`ntfsresize`/`resize2fs`/`parted`/`sgdisk -e`)하고 Harvester PVC 크기와 자동 일치(XFS/미지원 환경 안전 폴백).
3. **독립 이미지 마이그레이션 & URL Download 우선 등록 (`FR-014`)**: `VHDX`/`VMDK`/`OVA` 8 MiB 청크 업로드 → QCOW2 → Infinitystack VM 자동 생성 워크플로우 신설, 클러스터 도달 가능 시 URL Download 우선 적용(3× 가속), Longhorn SHA-512 체크섬 웹훅 호환, 백업 `<= 300 GiB`/VM 볼륨 `<= 500 GiB` 가드레일 및 Retry 시 스테이징 자원 자동 회수.
4. **Windows PowerShell 보안 강화 & 캡처 안정화 (`FR-015`)**: 공통 `WindowsPowerShellExecutor`(`strict` 기본 / 이중 승인 `poc_bypass` / `SOURCE_POWERSHELL_POLICY_BLOCKED`), Disk2vhd `-accepteula` 제거·`-c` 폴백·순수 `.NET DriveInfo`·`PSModulePath` 복원·`mountvol.exe` 부트 파티션 보존·UTF-8 예외/FQID/라인 진단·VHDX 경로 재개.
5. **UI/UX 고도화**: GlideStack 종이비행기 CI 로고/파비콘·브라우저 탭 제목 통일, 다크 모드 대비 개선, 100~200대 서버 검색형 콤보박스(`SearchableSelect.vue`) 적용.

---
문서 끝 — P2V Migration Platform PRD v1.5
