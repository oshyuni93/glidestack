# P2V Migration Platform
## Product Requirements Document (PRD) v1.1

| 항목 | 내용 |
|---|---|
| 문서 버전 | 1.1 |
| 문서 상태 | Architecture Revision |
| 대상 플랫폼 | Infinitystack (Custom SUSE Harvester v1.8.2) |
| Frontend | Vue.js 3 |
| Management Backend | Python FastAPI |
| Database | PostgreSQL |
| Task Orchestration | Celery + Redis (MVP 기준) |
| Disk Conversion | qemu-img |
| Optional Replication Engine | Rust |
| 지원 원본 OS | Linux / Windows |
| 배포 환경 | 폐쇄망(Offline / Air-gapped) 우선 |

---

# 1. 개요

## 1.1 목적

본 시스템은 기존 물리 서버의 운영체제와 내부 디스크를 Infinitystack 기반 가상머신으로 이전하는 웹 기반 P2V(Physical to Virtual) 마이그레이션 플랫폼이다.

Linux 및 Windows 물리 서버를 대상으로 디스크를 캡처하고, 서비스 운영을 유지한 상태에서 초기 데이터를 복사한 뒤, 변경 데이터 동기화와 최종 Cutover를 거쳐 Harvester VM으로 전환하는 것을 목표로 한다.

본 시스템은 단순한 디스크 포맷 변환 도구가 아니다. 다음 기능을 통합하는 마이그레이션 관리 플랫폼이다.

- 원본 서버 등록 및 OS·디스크 정보 수집
- 원본 서버의 디스크 캡처
- 서비스 운영 중 초기 데이터 복사
- 변경 블록 추적 및 증분 복제
- VMDK/VHDX/RAW 등 디스크 이미지 변환
- Infinitystack 이미지 등록
- 대상 VM 생성 및 부팅 검증
- 최종 데이터 동기화 및 서비스 Cutover
- 마이그레이션 이력, 작업 상태, 로그 및 감사 관리

## 1.2 핵심 설계 원칙

1. 관리 API와 데이터 복제 엔진을 분리한다.
2. 모든 장시간 작업은 비동기 Job으로 처리한다.
3. 원본 디스크의 안정적인 Snapshot 또는 일관성이 보장된 복제본만 변환한다.
4. 초기 복제와 증분 복제를 별도 단계로 관리한다.
5. 최종 Cutover 시점에는 반드시 원본 쓰기 중지 및 마지막 동기화 절차를 수행한다.
6. OS별 캡처 방식은 Adapter 구조로 분리한다.
7. Rust는 성능 병목이 확인된 경우에만 선택적으로 도입한다.
8. Harvester 연동은 공개된 API 및 Kubernetes 리소스를 기준으로 구현하며, 검증되지 않은 기능을 가정하지 않는다.

## 1.3 대상 및 범위

### 포함 범위

- Linux 및 Windows 물리 서버
- OS 버전 및 배포판이 사전에 확정되지 않은 환경
- 서버 내부 디스크
- BIOS/UEFI 부팅 환경
- MBR/GPT 파티션
- Linux LVM 및 파일시스템
- Windows 시스템 및 데이터 볼륨
- 서비스 가동 중 초기 데이터 복사
- 증분 데이터 복제 및 최종 Cutover
- QCOW2 변환 및 Harvester 이미지 등록
- Harvester VM 생성 및 검증

### 제외 범위

- 외부 SAN/LUN 자체의 스토리지 마이그레이션
- VMware 전체 클러스터 자동 이전
- 애플리케이션 재설계
- OS 업그레이드 및 라이선스 변경
- 애플리케이션별 데이터베이스 마이그레이션 자동화
- 무중단 Cutover 보장
- 모든 구형 OS의 자동 부팅 보장

**중요:** 서비스 운영 중 초기 데이터 복사가 가능하다는 것과 최종 서비스 전환이 무중단이라는 것은 서로 다른 요구사항이다. 본 시스템은 초기 복제 중 서비스 운영을 허용하지만, 최종 Cutover에는 별도의 쓰기 중지 시간이 필요하다.

---

# 2. 시스템 아키텍처

## 2.1 전체 아키텍처

```mermaid
flowchart TB
    USER[Administrator]
    subgraph FRONT["Frontend"]
        UI[Vue.js 3 Web UI]
    end

    subgraph CONTROL["Management / Control Plane"]
        API[FastAPI REST API]
        AUTH[Authentication / RBAC]
        DB[(PostgreSQL)]
        REDIS[(Redis)]
        AUDIT[Audit Log]
    end

    subgraph WORKER["Migration Execution Plane"]
        WORKER1[Python Migration Worker]
        LINUX[Linux Capture Adapter]
        WINDOWS[Windows Capture Adapter]
        QEMU[qemu-img Conversion]
        HAPI[Harvester API Adapter]
    end

    subgraph SOURCE["Source Servers"]
        LNX[Linux Physical Server]
        WIN[Windows Physical Server]
    end

    subgraph OPTIONAL["Optional Performance Plane"]
        RUST[Rust Replication Engine]
    end

    subgraph TARGET["Infinitystack"]
        IMAGE[Harvester VirtualMachineImage]
        VM[Harvester VirtualMachine]
        STORAGE[Longhorn Storage]
    end

    USER --> UI
    UI --> API
    API --> AUTH
    API --> DB
    API --> AUDIT
    API --> REDIS
    REDIS --> WORKER1

    WORKER1 --> LINUX
    WORKER1 --> WINDOWS
    LINUX --> LNX
    WINDOWS --> WIN

    WORKER1 --> QEMU
    WORKER1 --> HAPI
    WORKER1 -. Optional .-> RUST

    HAPI --> IMAGE
    IMAGE --> STORAGE
    HAPI --> VM
```

## 2.2 아키텍처 구성 원칙

시스템을 다음 세 영역으로 분리한다.

| 영역 | 구성요소 | 책임 |
|---|---|---|
| Presentation | Vue.js 3 | 화면, 사용자 입력, 작업 모니터링 |
| Control Plane | FastAPI, PostgreSQL, Redis | 인증, 정책, 작업 생성, 상태 관리 |
| Execution Plane | Python Worker, OS Adapter, qemu-img | 실제 디스크 캡처, 복제, 변환 |
| Target Integration | Harvester API Adapter | 이미지 등록, VM 생성, 상태 확인 |
| Optional Data Plane | Rust Engine | 고성능 블록 복제 및 데이터 전송 |

Control Plane은 디스크 데이터를 직접 전달하지 않는다. 대용량 디스크 복제와 변환은 Execution Plane에서 수행한다.

## 2.3 구성요소별 상세 책임

### Vue.js 3

- Dashboard
- Source Server 관리
- 서버 Discovery
- Migration Wizard
- Disk 및 Partition 정보
- Migration Job 모니터링
- 이미지 및 대상 VM 관리
- Cutover 승인 및 실행
- 로그 및 감사 이력

### FastAPI

- REST API 제공
- 사용자 인증 및 RBAC
- Source Server 및 Migration Plan 관리
- Job 생성 및 상태 관리
- PostgreSQL 데이터 관리
- Redis Task Queue 연동
- Worker 실행 요청
- Harvester API 연동 제어
- 감사 로그 및 작업 이력 관리

FastAPI는 디스크 복제 및 변환을 직접 수행하지 않는다.

### Python Worker

- 작업 실행 및 단계 관리
- OS별 Adapter 호출
- Snapshot 생성 요청
- 데이터 복제 실행
- qemu-img 실행 및 결과 검증
- Harvester 이미지 등록 요청
- VM 생성 요청
- 작업 재시도 및 복구
- Checkpoint 저장

### Linux Capture Adapter

- SSH 기반 시스템 정보 수집
- OS 및 Kernel 정보 확인
- 디스크 및 파티션 정보 수집
- LVM 및 파일시스템 정보 수집
- Snapshot 생성 및 관리
- 데이터 복제 도구 실행
- 원본 시스템 상태 검증

### Windows Capture Adapter

- PowerShell 기반 정보 수집
- OS 및 디스크 정보 수집
- VSS Writer 상태 확인
- VSS Snapshot 생성
- Snapshot Volume 접근
- 초기 디스크 데이터 캡처
- 증분 복제 방식 지원 여부 확인

### qemu-img

- VMDK → QCOW2
- VHDX → QCOW2
- RAW → QCOW2
- 이미지 정보 조회
- 이미지 무결성 검사
- 가상 디스크 크기 확인

qemu-img는 Snapshot 또는 독립적으로 확보된 안정적인 이미지에 대해서만 실행한다.

### Rust Replication Engine

MVP에서는 필수 구성요소가 아니다.

향후 다음 기능에서 성능 병목이 확인되면 도입한다.

- 대용량 블록 복제
- 고속 데이터 스트리밍
- 블록 단위 체크섬
- 압축 및 전송 최적화
- 병렬 전송
- 증분 복제 성능 개선

Rust Engine은 독립 프로세스 또는 서비스로 배포하며 FastAPI와 직접 결합하지 않는다.

---

# 3. 기술 스택

## 3.1 기본 기술 스택

| 구분 | 기술 | 적용 목적 |
|---|---|---|
| Frontend | Vue.js 3 | 사용자 인터페이스 |
| UI Framework | Vuetify 또는 Element Plus | UI 컴포넌트 |
| API Backend | Python FastAPI | 관리 API |
| ORM | SQLAlchemy 2.x | DB 연동 |
| Schema | Pydantic | 요청 및 응답 검증 |
| Database | PostgreSQL | 영속 데이터 |
| Task Queue | Celery | 비동기 작업 |
| Broker | Redis | Task Queue 및 상태 전달 |
| Worker | Python | 마이그레이션 작업 실행 |
| Disk Utility | qemu-img | 디스크 이미지 변환 |
| Linux Agent | Python + Shell | Linux 캡처 |
| Windows Agent | PowerShell | Windows 캡처 |
| Target API | Kubernetes / Harvester API | 대상 플랫폼 연동 |
| Optional Engine | Rust + Tokio | 고성능 복제 |
| Rust RPC | gRPC / Tonic | Worker와 Engine 간 통신 |

Redis는 MVP에서 Broker로 사용한다. 장기 작업의 유일한 상태 저장소로 사용하지 않고 PostgreSQL에 Job 및 Checkpoint를 영속화한다.

## 3.2 FastAPI와 Rust 역할 비교

| 항목 | FastAPI/Python | Rust |
|---|---|---|
| REST API | 적합 | 가능 |
| 인증 및 RBAC | 적합 | 가능 |
| PostgreSQL 연동 | 성숙한 생태계 | 가능 |
| Harvester API 연동 | Python Kubernetes Client 활용 | kube-rs 활용 가능 |
| 작업 오케스트레이션 | 적합 | 별도 구현 필요 |
| 디스크 변환 | qemu-img 호출 | qemu-img 호출 |
| 대용량 블록 스트리밍 | 성능 검증 필요 | 유리할 수 있음 |
| 메모리 안전성 | 런타임 특성에 의존 | 강점 |
| 초기 개발 생산성 | 높음 | 상대적으로 낮음 |

**최종 결정:** FastAPI를 주 관리 Backend로 채택한다. Rust는 독립적인 데이터 처리 엔진으로만 검토한다.

qemu-img가 실제 이미지 변환을 수행하므로 Backend를 Rust로 변경한다고 이미지 변환 자체가 자동으로 빨라지는 것은 아니다.

---

# 4. 배포 아키텍처

## 4.1 MVP 배포 구성

초기에는 별도 VM 또는 서버에 Docker 기반으로 배포한다.

| 서비스 | 권장 배포 | 역할 |
|---|---|---|
| p2v-frontend | Container | Vue.js 정적 웹 서비스 |
| p2v-api | Container | FastAPI |
| p2v-worker | Container 또는 VM | Python Worker |
| p2v-postgres | Container 또는 VM | PostgreSQL |
| p2v-redis | Container 또는 VM | Task Broker |
| p2v-storage | 별도 디스크/스토리지 | 임시 이미지 및 작업 파일 |
| p2v-proxy | Container | HTTPS Reverse Proxy |

Worker는 대용량 디스크 이미지 처리에 필요한 CPU, RAM, 임시 저장 공간을 확보해야 한다.

초기에는 관리 API와 Worker를 같은 VM에 설치할 수 있으나, 대용량 이미지 변환이 시작되면 Worker를 분리하는 것을 권장한다.

## 4.2 데이터 저장소 분리

다음 데이터는 저장 위치를 분리한다.

| 데이터 | 저장 위치 |
|---|---|
| 사용자, 설정, Job 정보 | PostgreSQL |
| Task Queue | Redis |
| 원본 Snapshot | 원본 서버 또는 Snapshot 전용 저장소 |
| 초기 복제 데이터 | P2V 임시 저장소 |
| 변환 중 QCOW2 | P2V 임시 저장소 |
| 최종 QCOW2 | Harvester 이미지 저장소 |
| 로그 | 로그 저장소 |
| 감사 이력 | PostgreSQL |

PostgreSQL에 QCOW2 파일을 BLOB 형태로 저장하지 않는다.

## 4.3 폐쇄망 배포 고려사항

- Container Image는 내부 Registry 또는 사전 반입 이미지로 제공한다.
- Python Package 및 Rust Binary를 사전에 패키징한다.
- qemu-img 버전을 고정한다.
- OS별 Agent 설치 파일을 내부 배포 저장소에서 제공한다.
- TLS 인증서는 내부 CA를 사용한다.
- 외부 인터넷 접속을 전제로 하는 기능은 배제한다.
- 설치 파일, 이미지, 패키지에 대한 SHA-256 체크섬을 관리한다.

---

# 5. 마이그레이션 처리 흐름

## 5.1 전체 Workflow

```mermaid
flowchart TD
    A[Source Server 등록]
    B[OS / Disk Discovery]
    C[Migration Plan 생성]
    D[사전 검증]
    E[Initial Snapshot]
    F[Initial Full Copy]
    G[Disk Conversion]
    H[Harvester Image 등록]
    I[Target VM 생성]
    J[Target VM 사전 검증]
    K[Final Write Quiesce]
    L[Final Incremental Sync]
    M[Source Service Stop]
    N[Target VM Boot]
    O[서비스 검증]
    P[Migration Complete]

    A --> B --> C --> D
    D --> E --> F --> G --> H --> I --> J
    J --> K --> L --> M --> N --> O --> P
```

## 5.2 단계별 상세 처리

| 단계 | 처리 내용 | 결과 |
|---|---|---|
| Discovery | OS, CPU, RAM, Disk, Partition 확인 | Source Inventory |
| Precheck | 부팅 방식, 파일시스템, 복제 가능 여부 확인 | Precheck Report |
| Plan | 대상 VM 자원 및 디스크 설정 | Migration Plan |
| Snapshot | 일관된 시점의 Snapshot 생성 | Snapshot ID |
| Initial Copy | 전체 디스크 데이터 복사 | Initial Image |
| Incremental Sync | 변경 블록 복사 | Incremental Checkpoint |
| Conversion | QCOW2 변환 | QCOW2 Image |
| Registration | Harvester 이미지 등록 | Image Resource |
| VM Provisioning | VM 생성 | Target VM |
| Validation | 부팅 및 서비스 검증 | Validation Report |
| Cutover | 최종 동기화 및 서비스 전환 | Cutover Result |

## 5.3 초기 복제와 증분 복제

마이그레이션은 다음 두 가지 복제 단계로 구분한다.

**Initial Full Copy**

- 원본 디스크의 특정 시점 Snapshot을 확보한다.
- Snapshot을 기준으로 전체 데이터를 복사한다.
- 원본 서버는 운영을 지속할 수 있다.
- 복제 작업은 원본 Snapshot의 수명과 저장 공간에 영향을 받는다.

**Incremental Replication**

- 초기 복제 이후 변경된 블록만 추적한다.
- 변경 블록을 대상 이미지 또는 복제본에 반영한다.
- Checkpoint를 저장한다.
- 실패 시 마지막으로 검증된 Checkpoint부터 재개한다.

증분 복제는 단순히 파일을 다시 복사하는 방식으로 구현하지 않는다. 신뢰할 수 있는 변경 블록 추적 또는 검증된 Snapshot Difference 메커니즘이 필요하다.

---

# 6. OS별 캡처 설계

## 6.1 Linux

### Discovery

수집 정보:

- Distribution 및 Version
- Kernel Version
- CPU Architecture
- BIOS 또는 UEFI
- Disk Device
- Partition Table
- Filesystem
- LVM 구성
- Mount Point
- Bootloader
- Network Interface

예시 명령:

```bash
uname -a
cat /etc/os-release
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT
blkid
pvs
vgs
lvs
findmnt
```

### Snapshot

Linux Snapshot은 환경별로 구현한다.

| 환경 | 가능한 방식 | 주의사항 |
|---|---|---|
| LVM | LVM Snapshot | COW 공간 및 Overflow 관리 |
| 파일시스템 | 파일시스템별 Snapshot | 지원 기능 및 일관성 검증 |
| 블록 디바이스 | 스토리지 Snapshot | 스토리지별 API 필요 |
| 일반 디스크 | 백업/복제 Agent | 쓰기 일관성 보장 필요 |

LVM Snapshot은 특정 시점의 블록 상태를 보존하는 데 사용할 수 있지만, 그 자체가 CBT(Change Block Tracking) 기능을 제공하는 것은 아니다.

또한 LVM Snapshot만으로 애플리케이션 일관성이 자동으로 보장되는 것도 아니다.

데이터베이스 등 쓰기 집약적 애플리케이션은 별도의 애플리케이션 정지, Flush, 백업 API 또는 적절한 일관성 확보 절차가 필요하다.

### Linux Snapshot 설계

1. 디스크 및 LVM 구성 확인
2. Snapshot 생성 가능 여부 확인
3. Snapshot 공간 확보
4. 애플리케이션별 Quiesce 지원 여부 확인
5. 필요 시 파일시스템 Freeze 및 Snapshot 생성
6. Snapshot 상태 확인
7. Snapshot에서 복제 수행
8. 복제 검증 후 Snapshot 정리

Snapshot 생성과 해제는 장애 복구를 고려해 반드시 추적한다.

## 6.2 Windows

### Discovery

수집 정보:

- Windows Edition 및 Version
- Build Number
- BIOS/UEFI
- Disk 및 Partition
- GPT/MBR
- EFI System Partition
- System Reserved Partition
- Dynamic Disk 여부
- BitLocker 여부
- Volume 및 Drive Letter
- VSS Writer 상태

예시 PowerShell:

```powershell
Get-ComputerInfo
Get-Disk
Get-Partition
Get-Volume
Get-CimInstance Win32_OperatingSystem
vssadmin list writers
```

### VSS Snapshot

Windows에서는 VSS(Volume Shadow Copy Service)를 이용해 운영 중인 볼륨의 특정 시점 복사본을 확보할 수 있다.

VSS는 Requester, Writer, Provider의 협력 구조로 동작한다. VSS Writer를 지원하는 애플리케이션은 Snapshot 이전에 필요한 데이터 Flush 및 트랜잭션 정리 작업을 수행할 수 있다.

다만 모든 애플리케이션이 Writer를 제공하는 것은 아니다.

따라서 시스템은 다음 상태를 구분해야 한다.

- VSS Snapshot 성공
- VSS Writer 정상
- Writer 오류 또는 Timeout
- Application-consistent 확인
- Crash-consistent로만 확보
- Snapshot 생성 실패

### Disk2vhd 적용

Disk2vhd는 VSS 기반으로 Windows 시스템의 VHD/VHDX 파일을 생성하는 초기 캡처 방법으로 사용할 수 있다.

단, Disk2vhd 자체가 지속적인 변경 블록 복제 또는 실시간 Replication을 제공하는 것은 아니다.

따라서 다음과 같이 구분한다.

| 기능 | Disk2vhd |
|---|---|
| 초기 디스크 캡처 | 지원 |
| VSS 기반 Snapshot | 활용 |
| 지속적 CBT | 제공한다고 가정하지 않음 |
| 지속적 증분 복제 | 별도 기능 필요 |
| 최종 Cutover 동기화 | 별도 구현 필요 |

Windows 증분 복제는 검증된 CBT 드라이버, 백업/복제 솔루션 또는 Snapshot Difference 메커니즘을 통해 구현해야 한다.

---

# 7. 데이터 일관성 및 Cutover 정책

## 7.1 일관성 수준

| 수준 | 설명 | 보장 범위 |
|---|---|---|
| Crash-consistent | 장애 시점과 유사한 디스크 상태 | 파일시스템 복구가 필요할 수 있음 |
| Filesystem-consistent | 파일시스템 메타데이터 정합성 확보 | 애플리케이션 트랜잭션은 별도 |
| Application-consistent | 애플리케이션이 인지한 일관성 확보 | 지원 Writer/API 범위에 한정 |

시스템은 각 Snapshot에 일관성 수준을 기록해야 한다.

Application-consistent를 확인하지 못한 경우 자동으로 Application-consistent라고 표시하지 않는다.

## 7.2 최종 Cutover

온라인 초기 복제만으로 서비스 전환이 완료되는 것은 아니다.

최종 Cutover는 다음 순서로 처리한다.

1. 운영자에게 Cutover 시작 요청
2. 원본 애플리케이션 쓰기 중지 또는 Quiesce
3. 마지막 Snapshot 또는 변경 블록 경계 확보
4. 최종 Incremental Sync 실행
5. 복제 데이터 Checksum 및 Checkpoint 검증
6. 원본 서비스 종료 또는 네트워크 격리
7. 대상 VM 부팅
8. 파일시스템 및 OS 부팅 확인
9. 애플리케이션 서비스 확인
10. 네트워크 및 DNS 전환
11. 운영자 승인
12. Migration Complete 처리

### Rollback

Cutover 실패 시 원본 서버를 재가동할 수 있어야 한다.

단, 대상 VM에서 이미 신규 쓰기가 발생했다면 원본으로 단순 복귀할 경우 데이터 손실 또는 데이터 분기가 발생할 수 있다.

따라서 Cutover 이후 Rollback 정책은 다음 중 하나로 사전에 결정해야 한다.

- 대상 VM의 쓰기를 허용하기 전 검증 완료
- 대상 VM 쓰기 발생 시 역방향 동기화
- 운영자 승인 후 데이터 분기 위험을 수용한 복귀

자동 Rollback을 무조건 수행하는 방식은 채택하지 않는다.

---

# 8. 증분 복제 엔진 설계

## 8.1 변경 블록 추적 요구사항

증분 복제 엔진은 다음 기능을 제공해야 한다.

- 변경 블록 식별
- 변경 블록 범위 및 Offset 관리
- 복제 순서 보장
- 재전송 및 재시도
- Checksum 검증
- Checkpoint 관리
- 복제 완료 시점 식별
- Snapshot 및 변경 기록 수명 관리

변경 블록 추적은 원본 OS와 저장소의 특성에 따라 구현 방법이 다르다.

**설계 원칙:** CBT 또는 Snapshot Difference가 검증되지 않은 원본 서버는 증분 복제 가능 대상으로 표시하지 않는다. 이 경우 전체 재복제 또는 최종 Cutover 전 별도 백업 방식을 제안한다.

## 8.2 Rust Engine 도입 조건

다음 조건 중 하나 이상이 성능 측정으로 확인되면 Rust Engine 도입을 검토한다.

- Python Worker의 CPU 사용률이 복제 처리량을 제한
- 네트워크 전송 처리량이 목표치에 미달
- Checksum 및 압축 작업이 병목
- 동시 복제 세션 수가 증가하면서 Worker 자원 사용량이 과도해짐
- 메모리 사용량 및 데이터 복사 비용이 운영 목표를 초과

도입 전 기준 성능을 Python 구현으로 측정한다.

## 8.3 Rust Engine 인터페이스

Rust Engine은 gRPC 기반 별도 서비스로 설계한다.

gRPC를 선택하는 이유:

- 명시적인 Protocol Buffer 계약
- Streaming RPC 지원
- 서비스 버전 관리
- 언어 독립적 인터페이스
- Python Worker와 Rust Engine 간 명확한 경계

다만 MVP에서는 gRPC를 구현하지 않는다. Python Worker 내부 Adapter Interface를 먼저 정의하고, 향후 Rust 구현체로 교체할 수 있도록 한다.

### 인터페이스 버전

`p2v.replication.v1`

주요 RPC:

| RPC | 목적 |
|---|---|
| StartReplication | 복제 작업 시작 |
| GetReplicationStatus | 진행 상태 조회 |
| PauseReplication | 복제 일시 중지 |
| ResumeReplication | 복제 재개 |
| CancelReplication | 복제 취소 |
| GetCheckpoint | 마지막 Checkpoint 조회 |
| VerifyReplication | 복제 결과 검증 |

### 예시 Protocol Buffer

```protobuf
syntax = "proto3";

package p2v.replication.v1;

service ReplicationService {
  rpc StartReplication(StartRequest)
      returns (StartResponse);

  rpc GetStatus(StatusRequest)
      returns (StatusResponse);

  rpc Pause(PauseRequest)
      returns (OperationResponse);

  rpc Resume(ResumeRequest)
      returns (OperationResponse);

  rpc Cancel(CancelRequest)
      returns (OperationResponse);

  rpc GetCheckpoint(CheckpointRequest)
      returns (CheckpointResponse);
}

message StartRequest {
  string job_id = 1;
  string source_id = 2;
  string source_snapshot_id = 3;
  string destination_id = 4;
  uint64 disk_size_bytes = 5;
  uint32 block_size_bytes = 6;
}

message StartResponse {
  string engine_task_id = 1;
  string engine_version = 2;
}

message StatusRequest {
  string job_id = 1;
}

message StatusResponse {
  string state = 1;
  uint64 bytes_total = 2;
  uint64 bytes_completed = 3;
  string checkpoint_id = 4;
  string error_code = 5;
}

message PauseRequest {
  string job_id = 1;
}

message ResumeRequest {
  string job_id = 1;
}

message CancelRequest {
  string job_id = 1;
}

message CheckpointRequest {
  string job_id = 1;
}

message CheckpointResponse {
  string checkpoint_id = 1;
  uint64 completed_offset = 2;
  string checksum = 3;
}

message OperationResponse {
  bool accepted = 1;
  string message = 2;
}
```

실제 구현 시 Checkpoint는 단순 Offset만으로 정의하지 않는다. 변경 블록 세대, Snapshot ID, 디스크 ID, 대상 이미지 버전, 체크섬 알고리즘 및 검증 상태를 함께 관리한다.

---

# 9. Job 및 상태 관리

## 9.1 Job 상태

| 상태 | 의미 |
|---|---|
| CREATED | 작업 생성 |
| VALIDATING | 사전 검증 |
| READY | 실행 가능 |
| SNAPSHOTTING | Snapshot 생성 |
| INITIAL_COPY | 초기 복제 |
| INCREMENTAL_SYNC | 증분 복제 |
| CONVERTING | 이미지 변환 |
| REGISTERING_IMAGE | Harvester 이미지 등록 |
| PROVISIONING_VM | 대상 VM 생성 |
| VALIDATING_VM | VM 검증 |
| CUTOVER_PENDING | Cutover 승인 대기 |
| CUTOVER_RUNNING | 최종 동기화 및 전환 |
| COMPLETED | 완료 |
| PAUSING | 일시 중지 처리 |
| PAUSED | 일시 중지 |
| RETRYING | 재시도 |
| FAILED | 실패 |
| CANCELLING | 취소 처리 |
| CANCELLED | 취소 완료 |

상태 변경은 Backend에서 통제한다. Frontend가 임의로 상태를 변경할 수 없어야 한다.

## 9.2 재시도 정책

재시도 가능한 오류:

- 일시적인 네트워크 오류
- API Timeout
- Worker 재시작
- Redis 연결 실패
- 일시적인 Harvester API 오류

자동 재시도를 허용하지 않거나 운영자 승인이 필요한 오류:

- 디스크 손상
- Snapshot Overflow
- Checksum 불일치
- 원본 디스크 변경
- OS 부팅 불가능
- CBT 연속성 손실
- 데이터 일관성 검증 실패

재시도는 Exponential Backoff를 사용한다.

예시:

```text
Retry 1: 5 seconds
Retry 2: 15 seconds
Retry 3: 45 seconds
Retry 4: 120 seconds
```

재시도 횟수와 대기 시간은 설정으로 관리한다.

## 9.3 Idempotency

모든 작업 생성 API는 Idempotency Key를 지원한다.

동일한 Idempotency Key로 반복 요청이 들어오면 기존 Job을 반환한다.

Harvester 리소스 생성 시에도 Job ID를 식별 가능한 Annotation 또는 Label로 연결하는 방식을 검토한다. 실제 지원 필드와 권한은 Harvester API 스키마에서 검증한 뒤 적용한다.

## 9.4 Checkpoint 및 Resume

Checkpoint에는 다음 정보를 저장한다.

- Job ID
- Source Disk ID
- Source Snapshot ID
- Replication Generation
- Completed Block Range
- Destination Image ID
- Checksum
- Checkpoint Timestamp
- Engine Version
- Verification Status

Worker 재시작 후에는 마지막 Checkpoint와 원본 Snapshot의 유효성을 확인한다.

원본 Snapshot이 제거되었거나 변경 블록 추적 연속성이 손실되었다면 기존 Checkpoint에서 재개하지 않는다.

---

# 10. PostgreSQL 데이터 모델

## 10.1 주요 Entity

| 테이블 | 주요 컬럼 | 설명 |
|---|---|---|
| users | id, username, password_hash, status | 사용자 |
| roles | id, name | 역할 |
| user_roles | user_id, role_id | 사용자 권한 |
| source_servers | id, name, os_type, os_version, address | 원본 서버 |
| source_disks | id, source_id, device, size_bytes, bus_type | 원본 디스크 |
| source_partitions | id, disk_id, start_offset, size_bytes, fs_type | 파티션 |
| migration_plans | id, source_id, target_config, status | 마이그레이션 계획 |
| migration_jobs | id, plan_id, state, progress, error_code | Job |
| snapshots | id, job_id, source_snapshot_id, consistency_level | Snapshot |
| replication_sessions | id, job_id, engine_type, state | 복제 세션 |
| checkpoints | id, job_id, generation, offset, checksum | 복제 Checkpoint |
| disk_images | id, job_id, format, path, checksum | 변환 이미지 |
| target_vms | id, job_id, namespace, vm_name, vm_uid | 대상 VM |
| validation_results | id, job_id, test_type, result | 검증 결과 |
| job_logs | id, job_id, level, message, created_at | 작업 로그 |
| audit_logs | id, user_id, action, resource, created_at | 감사 이력 |

## 10.2 데이터 관리 정책

- Job 및 Audit Log는 기본적으로 영속 보관한다.
- 임시 Snapshot과 복제 파일은 Job 상태 및 보존정책에 따라 정리한다.
- 완료된 QCOW2는 Harvester 이미지 등록 여부를 확인한 후 임시 파일을 삭제한다.
- 실패한 작업의 원본 및 중간 산출물은 운영자 확인 전 자동 삭제하지 않는다.
- Checkpoint와 Snapshot의 참조 관계를 보존한다.
- 삭제 작업은 사전 검증 및 감사 로그를 남긴다.

보존기간은 운영 정책에서 결정한다. 기본값은 운영자 설정으로 제공한다.

---

# 11. REST API 설계

Base URL:

```text
/api/v1
```

## 11.1 Source Server

| Method | Endpoint | 설명 |
|---|---|---|
| GET | /sources | 서버 목록 |
| POST | /sources | 서버 등록 |
| GET | /sources/{id} | 서버 상세 |
| PATCH | /sources/{id} | 서버 정보 수정 |
| DELETE | /sources/{id} | 서버 삭제 |
| POST | /sources/{id}/discovery | Discovery 실행 |
| GET | /sources/{id}/disks | 디스크 목록 |

## 11.2 Migration Plan

| Method | Endpoint | 설명 |
|---|---|---|
| GET | /migration-plans | 계획 목록 |
| POST | /migration-plans | 계획 생성 |
| GET | /migration-plans/{id} | 계획 조회 |
| PATCH | /migration-plans/{id} | 계획 수정 |
| POST | /migration-plans/{id}/precheck | 사전 검증 |
| POST | /migration-plans/{id}/execute | 작업 실행 |

## 11.3 Migration Job

| Method | Endpoint | 설명 |
|---|---|---|
| GET | /jobs | Job 목록 |
| GET | /jobs/{id} | Job 상세 |
| POST | /jobs/{id}/pause | 일시 중지 |
| POST | /jobs/{id}/resume | 재개 |
| POST | /jobs/{id}/cancel | 취소 |
| POST | /jobs/{id}/retry | 재시도 |
| GET | /jobs/{id}/logs | 작업 로그 |
| GET | /jobs/{id}/checkpoints | Checkpoint 조회 |

## 11.4 Target VM

| Method | Endpoint | 설명 |
|---|---|---|
| GET | /targets/images | 이미지 목록 |
| POST | /targets/images | 이미지 등록 요청 |
| GET | /targets/vms | VM 목록 |
| POST | /targets/vms | VM 생성 요청 |
| GET | /targets/vms/{id} | VM 상세 |
| POST | /targets/vms/{id}/validate | VM 검증 |

## 11.5 Cutover

| Method | Endpoint | 설명 |
|---|---|---|
| POST | /jobs/{id}/cutover/prepare | Cutover 사전 검증 |
| POST | /jobs/{id}/cutover/approve | Cutover 승인 |
| POST | /jobs/{id}/cutover/execute | Cutover 실행 |
| GET | /jobs/{id}/cutover/status | Cutover 상태 |

Cutover API는 별도 권한을 요구한다. 일반 Job 실행 권한과 분리한다.

## 11.6 API 예시

Migration Plan 생성:

```http
POST /api/v1/migration-plans
Content-Type: application/json
Authorization: Bearer <token>
Idempotency-Key: 7e4f...
```

```json
{
  "name": "legacy-linux-server-migration",
  "source_id": "src-001",
  "target": {
    "platform": "harvester",
    "namespace": "default",
    "vm_name": "legacy-linux-01",
    "cpu": 4,
    "memory_gib": 8
  },
  "disk_policy": {
    "format": "qcow2",
    "include_internal_disks": true
  },
  "consistency_policy": {
    "required_level": "filesystem-consistent",
    "allow_crash_consistent": false
  }
}
```

응답:

```json
{
  "id": "plan-001",
  "status": "CREATED",
  "created_at": "2026-11-11T09:00:00+09:00"
}
```

실제 Snapshot 및 증분 복제 가능 여부는 Precheck 결과를 통해 확정한다.

---

# 12. Harvester 연동 설계

## 12.1 연동 방식

Infinitystack은 Harvester v1.8.2 기반이므로 Kubernetes API 및 Harvester API를 이용해 대상 VM과 이미지를 관리한다.

주요 연동 리소스:

| 리소스 | API / 목적 |
|---|---|
| VirtualMachineImage | QCOW2 이미지 등록 |
| VirtualMachine | 대상 VM 생성 및 조회 |
| PersistentVolumeClaim | 디스크 볼륨 연결 상태 확인 |
| DataVolume | 이미지 Import 흐름이 필요한 경우 검토 |
| VirtualMachineInstance | 실제 VM 실행 상태 확인 |

구체적인 API 버전, 필드, 업로드 절차는 설치된 Infinitystack v1.8.2의 CRD 및 API 문서와 실제 클러스터에서 검증한다.

## 12.2 이미지 등록

Harvester v1.8 문서에는 `VirtualMachineImage` 리소스 및 관련 API가 문서화되어 있다.

이미지 등록 방식은 다음을 검토한다.

- API 기반 이미지 생성
- 클러스터가 접근 가능한 URL을 통한 이미지 Import
- 지원되는 이미지 업로드 경로

대용량 이미지 업로드는 API의 요청 크기, 인증, 전송 방식 및 저장소 동작을 검증해야 한다.

이미지 등록 성공 여부는 HTTP 응답만으로 판단하지 않는다. VirtualMachineImage의 상태와 실제 볼륨 준비 상태를 확인한다.

## 12.3 VM 생성

대상 VM 생성은 다음 절차로 진행한다.

1. 이미지 등록 완료 확인
2. VM CPU 및 Memory 설정
3. 디스크 Bus 및 Boot 설정
4. Network 설정
5. BIOS/UEFI 설정
6. VM 리소스 생성
7. VirtualMachine 및 VirtualMachineInstance 상태 확인
8. Guest OS 부팅 확인

Windows VM은 VirtIO Driver 준비 여부를 확인한다. Harvester 문서에서 Windows VM 구성 시 VirtIO 드라이버 필요성을 안내하고 있으므로, 기존 물리 서버의 드라이버와 대상 VM의 가상 하드웨어 호환성을 별도로 검증한다.

## 12.4 Harvester 연동 제한사항

다음 항목은 구현 전에 검증한다.

- 실제 업로드 API 및 대용량 업로드 제한
- VirtualMachineImage 상태 전이
- VM 생성 시 지원되는 Disk Bus
- EFI 및 Secure Boot 관련 지원 범위
- VM 생성 이후 디스크 변경 지원 범위
- API 인증 및 RBAC 권한
- Longhorn 용량 및 Replica 정책
- VM 및 이미지 삭제 시 의존성 처리

Harvester가 제공하지 않는 기능을 자체 API 기능인 것처럼 가정하지 않는다.

---

# 13. 보안 설계

## 13.1 사용자 인증 및 권한

초기에는 Local Account를 지원하고, 향후 Keycloak/OIDC 연동을 고려한다.

| Role | 권한 |
|---|---|
| Administrator | 전체 시스템 관리 |
| Migration Operator | 서버 등록, 계획 생성, 작업 실행 |
| Cutover Operator | 최종 전환 승인 및 실행 |
| Viewer | 조회 전용 |

## 13.2 Credential 관리

원본 서버 접속 정보는 PostgreSQL에 평문으로 저장하지 않는다.

- Linux SSH Private Key: 암호화 저장 또는 외부 Secret Store 사용
- Windows Credential: 암호화 저장 또는 외부 Secret Store 사용
- Harvester API Credential: 최소 권한 계정 사용
- TLS: 내부 CA 인증서 적용
- Secret 조회: 권한 및 감사 로그 적용

## 13.3 네트워크 보안

| 통신 구간 | 목적 | 보안 |
|---|---|---|
| Browser → API | Web/API | HTTPS |
| API → PostgreSQL | DB | TLS 및 접근 제한 |
| API → Redis | Task Broker | 인증 및 네트워크 제한 |
| Worker → Linux | SSH/Agent | SSH Key 또는 mTLS |
| Worker → Windows | WinRM/Agent | HTTPS 및 인증 |
| Worker → Harvester | Kubernetes API | Service Account 또는 API Credential |
| Worker → Rust | gRPC | mTLS |

원본 서버에 설치되는 Agent는 최소 권한으로 실행한다.

---

# 14. 모니터링 및 운영

## 14.1 Dashboard 지표

- 등록된 원본 서버 수
- 마이그레이션 진행 중 Job
- 완료 및 실패 Job
- 전체 복제 데이터 용량
- 평균 복제 속도
- 예상 잔여 시간
- Worker CPU/Memory
- 임시 저장소 사용량
- Snapshot 사용량
- Harvester 이미지 등록 상태
- VM 검증 결과

## 14.2 Job 로그

모든 작업은 Job ID를 기준으로 추적한다.

로그 필드:

```text
timestamp
job_id
source_id
component
stage
level
event_code
message
duration_ms
bytes_processed
error_code
```

비밀번호, Token, Private Key, 인증 헤더는 로그에 기록하지 않는다.

## 14.3 장애 대응

| 장애 | 대응 |
|---|---|
| API 재시작 | PostgreSQL 상태 기준 복구 |
| Worker 재시작 | Checkpoint 기반 재개 |
| Redis 장애 | DB Job 상태와 Queue 재조정 |
| Snapshot Overflow | 복제 중단 및 운영자 알림 |
| 네트워크 단절 | Retry 및 Checkpoint 확인 |
| 이미지 변환 실패 | 원본 Snapshot 보존 |
| Harvester API 실패 | 등록 상태 재조회 후 재시도 |
| VM 부팅 실패 | Validation 실패 및 원인 기록 |
| Checksum 불일치 | 해당 복제 구간 폐기 및 재복제 |

---

# 15. 성능 및 용량 설계

## 15.1 성능 지표

| 항목 | 측정값 |
|---|---|
| Initial Copy Throughput | MB/s 또는 GB/h |
| Incremental Throughput | MB/s |
| Replication IOPS | IOPS |
| Replication Latency | ms |
| Conversion Throughput | GB/h |
| Checksum Throughput | GB/s |
| Worker CPU | % |
| Worker Memory | GB |
| Temporary Storage | GB |
| Network Throughput | Mbps/Gbps |

## 15.2 성능 시험

다음 조건으로 시험한다.

- 소형 디스크
- 대형 디스크
- 변경률이 낮은 서버
- 변경률이 높은 서버
- 동시 복제 작업 1개
- 동시 복제 작업 다수
- 네트워크 지연 및 단절
- Worker 재시작
- Snapshot 공간 부족

초기 목표 성능은 실제 하드웨어, 네트워크, 디스크 종류를 측정한 후 확정한다.

특정 처리량을 근거 없이 제품 성능으로 보장하지 않는다.

---

# 16. 테스트 및 검증 계획

## 16.1 기능 테스트

| 테스트 | 검증 내용 |
|---|---|
| Linux Discovery | OS 및 Disk 정보 수집 |
| Windows Discovery | OS 및 Disk 정보 수집 |
| Snapshot | Snapshot 생성 및 정리 |
| Initial Copy | 전체 데이터 복사 |
| Incremental Sync | 변경 블록 반영 |
| Conversion | QCOW2 변환 |
| Image Registration | Harvester 이미지 등록 |
| VM Provisioning | 대상 VM 생성 |
| Boot Validation | OS 부팅 |
| Cutover | 최종 동기화 및 전환 |
| Rollback | 원본 복귀 정책 검증 |

## 16.2 데이터 무결성 테스트

- 원본 Snapshot과 복제본의 블록 체크섬 비교
- 파티션 테이블 비교
- 파일시스템 검사
- OS 부팅
- 애플리케이션 데이터 확인
- 데이터베이스 Recovery
- 증분 복제 후 최종 데이터 비교

## 16.3 OS 호환성 테스트

OS 버전이 미확정이므로 초기에는 지원 범위를 제한적으로 확정한다.

| 분류 | 테스트 |
|---|---|
| Linux BIOS/MBR | 부팅 검증 |
| Linux UEFI/GPT | 부팅 검증 |
| Linux LVM | Snapshot 및 복제 |
| Windows BIOS/MBR | 부팅 검증 |
| Windows UEFI/GPT | 부팅 검증 |
| Windows VSS | Writer 및 Snapshot |
| Windows BitLocker | 사전 검증 및 제한 처리 |
| 구형 OS | 개별 호환성 검증 |

Harvester v1.8의 공식 검증 OS 목록은 지원 범위 결정의 참고자료로 활용한다. 공식 목록에 없다는 이유만으로 부팅 불가능하다고 단정하지 않으며, 실제 Guest OS와 가상 하드웨어 조합으로 검증한다.

## 16.4 장애 테스트

- 네트워크 단절
- 원본 서버 재부팅
- Worker 강제 종료
- PostgreSQL 재시작
- Redis 재시작
- Snapshot 공간 부족
- 이미지 변환 중 디스크 공간 부족
- Harvester API Timeout
- VM 생성 실패
- Cutover 중단

---

# 17. 단계별 개발 계획

## Phase 1: MVP

<badge>필수</badge>

목표: P2V 기본 기능 구현

- Vue.js 3 Web UI
- FastAPI REST API
- PostgreSQL
- Redis + Celery
- Python Worker
- Linux Discovery
- Windows Discovery
- 초기 Snapshot 기반 캡처
- qemu-img 변환
- Harvester 이미지 등록
- Harvester VM 생성
- Job 및 로그 관리
- 기본 부팅 검증

증분 복제는 지원되는 메커니즘이 검증된 OS/환경에 한정한다.

## Phase 2: Advanced Migration

- OS별 Snapshot Adapter 고도화
- CBT 또는 Snapshot Difference 기반 증분 복제
- Checkpoint 및 Resume
- 최종 Cutover 자동화
- Rollback 정책
- 다중 Worker
- 성능 및 자원 모니터링
- 애플리케이션 일관성 지원 범위 확대

## Phase 3: Performance Optimization

- Python 복제 성능 Benchmark
- 병목 구간 분석
- Rust Replication Engine 구현 여부 결정
- gRPC Interface 적용
- 고속 스트리밍
- 병렬 복제
- 압축 및 Checksum 최적화

Rust Engine은 성능 개선 효과가 측정으로 확인될 때만 도입한다.

---

# 18. 인수 기준(Acceptance Criteria)

## 18.1 MVP 인수 기준

1. Linux 및 Windows 서버의 기본 Discovery가 가능해야 한다.
2. 원본 디스크와 파티션 구성을 조회할 수 있어야 한다.
3. Snapshot 가능 여부 및 일관성 수준을 표시해야 한다.
4. 안정적으로 확보된 Snapshot에서 초기 디스크 복사가 가능해야 한다.
5. qemu-img를 이용한 QCOW2 변환이 가능해야 한다.
6. 변환 결과의 무결성을 검사해야 한다.
7. Infinitystack에 이미지 등록이 가능해야 한다.
8. 등록된 이미지로 대상 VM을 생성할 수 있어야 한다.
9. Job 상태와 로그를 웹에서 확인할 수 있어야 한다.
10. Worker 재시작 이후 작업 상태를 복구할 수 있어야 한다.
11. 실패한 작업의 원인과 복구 방법을 확인할 수 있어야 한다.
12. Cutover 전에 최종 동기화 가능 여부를 검증해야 한다.

## 18.2 Advanced 인수 기준

1. 검증된 CBT 또는 Snapshot Difference 방식으로 증분 복제가 가능해야 한다.
2. Checkpoint를 기준으로 복제 작업을 재개할 수 있어야 한다.
3. 최종 동기화 및 Cutover 절차가 추적 가능해야 한다.
4. 원본과 대상의 데이터 일관성 검증이 가능해야 한다.
5. Cutover 실패 시 사전에 정의한 Rollback 절차를 수행할 수 있어야 한다.

---

# 19. 주요 위험 및 대응

| 위험 | 영향 | 대응 |
|---|---|---|
| OS 버전 미확정 | 호환성 불확실 | Discovery 후 지원 범위 판정 |
| Snapshot 미지원 | 온라인 복제 불가 | 별도 Agent 또는 백업 방식 |
| CBT 미지원 | 증분 복제 불가 | Snapshot Difference 또는 재복제 |
| Snapshot 공간 부족 | 원본 서비스 영향 | 사전 용량 검증 및 모니터링 |
| Application Writer 미지원 | 데이터 일관성 저하 | Crash-consistent로 분류하거나 앱별 절차 |
| 구형 OS 드라이버 | 부팅 실패 | SATA 등 호환성 우선 장치로 시험 |
| EFI/BIOS 차이 | 부팅 실패 | 원본 부팅 방식 보존 |
| Windows VirtIO 미설치 | 부팅/디스크 인식 실패 | 드라이버 주입 및 초기 Bus 검증 |
| 대용량 변환 | 긴 작업 시간 | Worker 분리 및 임시 저장소 확보 |
| 네트워크 단절 | 복제 실패 | Checkpoint 및 재시도 |
| Harvester API 변경 | 연동 실패 | 버전별 Adapter 및 API 검증 |
| Cutover 데이터 분기 | 데이터 손실 | 쓰기 중지 및 Rollback 정책 |

---

# 20. 미결정 사항(Open Decisions)

다음 항목은 상세 설계 착수 전에 확정해야 한다.

| 항목 | 결정 필요 내용 |
|---|---|
| Linux 지원 OS | 배포판 및 최소 버전 |
| Windows 지원 OS | Client/Server 및 최소 버전 |
| Linux Snapshot | LVM, 파일시스템, 백업 Agent 중 지원 범위 |
| Windows Snapshot | VSS 및 Disk2vhd 활용 범위 |
| 증분 복제 | CBT 제품/기술 또는 Snapshot Difference 방식 |
| Agent 설치 | 설치형 Agent 또는 SSH/PowerShell 원격 실행 |
| 데이터 전송 | SSH, HTTPS, 전용 Streaming Protocol |
| 임시 저장소 | Worker Local Disk 또는 공유 스토리지 |
| 최종 이미지 저장 | Harvester 직접 Import 또는 중간 저장소 |
| Cutover 목표 | 허용 가능한 서비스 중단 시간 |
| Rollback | 대상 VM 쓰기 발생 이후 복귀 정책 |
| Rust 도입 | 성능 Benchmark 이후 결정 |
| 인증 | Local Account 또는 Keycloak/OIDC |
| 로그 보존 | 보존기간 및 외부 로그 시스템 연동 |
| 동시 작업 수 | Worker 수 및 동시 복제 제한 |

---

# 21. PRD v1.0 대비 주요 변경점

| 항목 | PRD v1.0 | PRD v1.1 |
|---|---|---|
| Backend | FastAPI 중심 | FastAPI Control Plane 명확화 |
| 작업 처리 | 비동기 Worker | Control Plane / Execution Plane 분리 |
| Rust | 기술 선택지 | 성능 측정 후 선택 도입 |
| 복제 엔진 | Python 기반 중심 | Replication Engine 독립 인터페이스 |
| RPC | 구체화되지 않음 | Rust 도입 시 gRPC v1 |
| Snapshot | OS별 캡처 개념 | 일관성 수준 및 Snapshot Lifecycle 명시 |
| 증분 복제 | 기능 요구사항 | CBT/Snapshot Difference 검증 필수 |
| qemu-img | 변환 도구 | 안정된 Snapshot 전용 변환 원칙 |
| Job 관리 | 작업 상태 관리 | Idempotency, Retry, Checkpoint, Resume |
| Cutover | 마이그레이션 마지막 단계 | 쓰기 중지, 최종 동기화, Rollback 정책 구체화 |
| Harvester 연동 | 이미지 및 VM 연동 | v1.8 API/CRD 검증 원칙 추가 |
| 보안 | 인증 및 권한 | Credential, Secret, mTLS 및 최소 권한 구체화 |
| 테스트 | 기능 테스트 | 데이터 일관성, 장애 복구, 성능 테스트 추가 |

---

# 22. 최종 아키텍처 결정

본 프로젝트의 최종 권장 아키텍처는 다음과 같다.

| 구성요소 | 최종 결정 |
|---|---|
| Frontend | Vue.js 3 |
| Management Backend | FastAPI |
| Database | PostgreSQL |
| Task Queue | Celery + Redis |
| Migration Worker | Python |
| Linux Capture | Python/Shell Adapter |
| Windows Capture | PowerShell Adapter |
| Disk Conversion | qemu-img |
| Harvester Integration | Kubernetes API 및 Harvester API |
| Replication Engine | MVP Python, 향후 Rust 선택 도입 |
| Rust Interface | gRPC / Protocol Buffers |
| Deployment | Docker 기반 분리 배포, 필요 시 Worker 확장 |

**최종 결론**

P2V 시스템은 관리 API와 실제 데이터 처리 엔진을 분리하는 것이 가장 중요하다.

FastAPI는 사용자·정책·작업·이력·Harvester 리소스를 관리하고, Python Worker는 마이그레이션 작업을 실행한다. qemu-img는 안정적으로 확보된 디스크 이미지의 변환을 담당한다. Rust는 증분 복제 및 고속 데이터 전송에서 실제 성능 병목이 확인된 경우에만 독립 엔진으로 추가한다.

이 구조는 초기 개발 복잡도를 낮추면서도 향후 대용량·다중 서버 마이그레이션으로 확장할 수 있다.

---

# 참고 문서 및 기술 근거

1. **Harvester v1.8 API 문서**  
   https://docs.harvesterhci.io/v1.8/category/api/

2. **Harvester v1.8 Virtual Machines**  
   https://docs.harvesterhci.io/v1.8/vm/virtual-machines/

3. **Harvester v1.8 VirtualMachineImage 생성 API**  
   https://docs.harvesterhci.io/v1.8/api/create-namespaced-virtual-machine-image/

4. **Harvester v1.8 VirtualMachine 조회 API**  
   https://docs.harvesterhci.io/v1.8/api/read-namespaced-virtual-machine/

5. **QEMU qemu-img 공식 문서**  
   https://www.qemu.org/docs/master/tools/qemu-img.html

6. **Microsoft VSS 개요**  
   https://learn.microsoft.com/en-us/windows/desktop/vss/volume-shadow-copy-service-overview

7. **Microsoft Windows Server VSS**  
   https://learn.microsoft.com/en-us/windows-server/storage/file-server/volume-shadow-copy-service

8. **Microsoft VSS Model**  
   https://learn.microsoft.com/en-us/windows/win32/vss/the-vss-model

## 기술 근거 적용 시 주의사항

- Harvester 문서상 VirtualMachine 및 VirtualMachineImage API가 제공되지만, 실제 Infinitystack 커스텀 빌드에서의 동작과 권한은 별도 검증이 필요하다.
- qemu-img 문서는 실행 중인 VM 또는 다른 프로세스가 사용 중인 이미지의 수정을 금지하도록 경고한다. 따라서 원본의 변경 중인 디스크를 직접 변환하지 않고 Snapshot 기반의 안정된 입력을 사용한다.
- Microsoft VSS는 Writer와 Provider 등의 협력으로 Snapshot 시점의 일관성을 확보하는 프레임워크다. 모든 애플리케이션의 Writer 지원이나 지속적인 증분 복제를 보장하지 않는다.
- Disk2vhd는 초기 캡처 수단으로 취급하며 CBT 엔진으로 간주하지 않는다.
- LVM Snapshot은 CBT와 동일한 기능이 아니다. 증분 복제는 별도의 변경 블록 추적 또는 검증된 Snapshot Difference 기술을 필요로 한다.

**문서 끝 — PRD v1.1**

## 공식 문서 기준으로 확인한 핵심 사항

- Harvester v1.8은 `VirtualMachineImage` 생성 API와 `VirtualMachine` API를 문서화하고 있습니다. 따라서 이미지 등록과 VM 생성은 실제 API 스키마를 확인하는 Adapter 방식으로 설계했습니다. 
  [Harvester](https://docs.harvesterhci.io/v1.8/category/api/?utm_source=chatgpt.com) · [Harvester](https://docs.harvesterhci.io/v1.8/api/create-namespaced-virtual-machine-image/?utm_source=chatgpt.com) · [Harvester](https://docs.harvesterhci.io/v1.8/api/read-namespaced-virtual-machine/?utm_source=chatgpt.com)
- qemu-img 공식 문서는 실행 중인 VM 또는 다른 프로세스가 사용 중인 이미지를 수정하면 손상될 수 있다고 경고합니다. Snapshot 기반 입력을 요구사항으로 둔 이유입니다. 
  [QEMU documentation](https://www.qemu.org/docs/master/tools/qemu-img.html?utm_source=chatgpt.com)
- Microsoft VSS는 Writer와 Provider가 협력하는 Snapshot 프레임워크입니다. 애플리케이션이 Writer를 지원하는지에 따라 일관성 수준이 달라질 수 있습니다. 
  [Microsoft Learn](https://learn.microsoft.com/en-us/windows/desktop/vss/volume-shadow-copy-service-overview?utm_source=chatgpt.com) · [Microsoft Learn](https://learn.microsoft.com/en-us/windows-server/storage/file-server/volume-shadow-copy-service?utm_source=chatgpt.com) · [Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/vss/the-vss-model?utm_source=chatgpt.com)

**실무적으로 가장 먼저 확정해야 할 항목은 증분 복제 방식입니다.** FastAPI와 Rust 선택보다 이 부분이 P2V 프로젝트의 기술적 난이도와 성공 가능성을 더 크게 좌우합니다. 특히 Linux와 Windows 모두에서 어떤 CBT 또는 Snapshot Difference 기술을 사용할 것인지 결정해야 구체적인 구현 설계와 개발 일정을 산정할 수 있습니다.