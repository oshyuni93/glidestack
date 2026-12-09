<template>
  <div class="krds-users-wrap manual-wrap">
    <!-- Top Header Card: Progress Tracker + Track Tabs + Search + Print -->
    <section class="card" aria-labelledby="manual-hero-title">
      <div class="card-header">
        <div>
          <h3 id="manual-hero-title" class="card-title">
            GlideStack P2V 마이그레이션 사용자 매뉴얼 v1.3 (직접 따라하기 가이드)
          </h3>
          <p class="metric-sub" style="margin-top: 0.25rem;">
            PRD v1.3 · Detailed Design v1.2 기준 — Infinitystack v1.8.2 대상 물리·가상 서버 마이그레이션의 전 과정을 단계별로 따라하며 완료 체크할 수 있습니다.
          </p>
        </div>
        <div class="krds-action-row">
          <button type="button" class="btn btn-sm btn-secondary" @click="resetProgress">
            체크리스트 초기화
          </button>
          <button type="button" class="btn btn-sm" @click="printManual">
            매뉴얼 인쇄 / PDF
          </button>
        </div>
      </div>

      <!-- Walkthrough Progress Bar -->
      <div class="manual-progress-box" role="region" aria-label="따라하기 실습 진행률">
        <div class="manual-progress-header">
          <span>
            <strong>실습 진행률</strong>
            <span class="metric-sub">
              — 전체 {{ walkthroughSteps.length }}단계 중 <strong class="ui-num">{{ completedCount }}단계</strong> 완료
            </span>
          </span>
          <span class="badge" :class="progressPercent === 100 ? 'badge-success' : 'badge-info'">
            {{ progressPercent }}%
          </span>
        </div>
        <div
          class="ui-progress-track"
          role="progressbar"
          :aria-valuenow="progressPercent"
          aria-valuemin="0"
          aria-valuemax="100"
          aria-label="사용자 매뉴얼 실습 완료율"
        >
          <div class="ui-progress-fill" :style="{ width: `${progressPercent}%` }"></div>
        </div>
      </div>

      <!-- Track Tabs + Keyword Filter -->
      <div class="manual-toolbar">
        <div class="ui-tabs" role="tablist" aria-label="매뉴얼 트랙 선택">
          <button
            v-for="track in manualTracks"
            :key="track.id"
            type="button"
            role="tab"
            class="ui-tab-btn"
            :class="{ 'is-active': activeTrack === track.id }"
            :aria-selected="activeTrack === track.id"
            @click="activeTrack = track.id"
          >
            {{ track.label }}
          </button>
        </div>

        <div class="manual-search-wrap">
          <label for="manual-search-input" class="sr-only">매뉴얼 키워드 검색</label>
          <input
            id="manual-search-input"
            v-model="searchQuery"
            type="search"
            class="ui-input"
            placeholder="단계, 메뉴명, 오류 코드, 명령어 검색 (예: Cutover, dm-era, BitLocker)..."
            aria-label="매뉴얼 키워드 검색"
          />
        </div>
      </div>
    </section>

    <!-- ================================================================
         TRACK A: 9-Step End-to-End Hands-On Walkthrough
         ================================================================ -->
    <template v-if="activeTrack === 'walkthrough'">
      <!-- Quick Step Navigator Pills -->
      <nav class="card manual-step-nav" aria-label="실습 단계 빠른 이동">
        <div class="manual-step-pills">
          <button
            v-for="step in walkthroughSteps"
            :key="step.id"
            type="button"
            class="manual-step-pill"
            :class="{
              'is-done': Boolean(completedMap[step.id]),
              'is-expanded': expandedStepId === step.id,
            }"
            @click="focusStep(step.id)"
          >
            <span class="ui-num manual-pill-num">{{ completedMap[step.id] ? '✓' : step.number }}</span>
            <span>{{ step.shortTitle }}</span>
          </button>
        </div>
      </nav>

      <!-- Step-by-Step Hands-On Cards -->
      <div class="manual-step-list">
        <article
          v-for="step in filteredWalkthroughSteps"
          :id="`manual-${step.id}`"
          :key="step.id"
          class="card manual-step-card"
          :class="{ 'is-completed': Boolean(completedMap[step.id]) }"
        >
          <div class="manual-step-head">
            <div class="manual-step-title-group">
              <span class="badge" :class="completedMap[step.id] ? 'badge-success' : 'badge-info'">
                STEP {{ step.number }}
              </span>
              <span class="badge badge-purple">{{ step.menuLabel }}</span>
              <span class="badge badge-secondary">필요 권한: {{ step.requiredRole }}</span>
              <h4 class="manual-step-title">{{ step.title }}</h4>
            </div>
            <div class="manual-step-head-actions">
              <label :for="`chk-${step.id}`" class="ui-form-check-inline manual-done-toggle">
                <input
                  :id="`chk-${step.id}`"
                  type="checkbox"
                  :checked="Boolean(completedMap[step.id])"
                  @change="toggleStepDone(step.id)"
                />
                <span>완료 체크</span>
              </label>
              <button
                type="button"
                class="btn btn-sm"
                @click="goToTab(step.targetTab)"
              >
                {{ step.menuLabel }} 열기 →
              </button>
            </div>
          </div>

          <p class="manual-step-summary">{{ step.summary }}</p>

          <div class="manual-step-grid">
            <div class="manual-subbox">
              <h5 class="manual-subbox-title">따라하기 순서</h5>
              <ol class="manual-ordered-list">
                <li v-for="(item, idx) in step.actions" :key="idx">
                  <strong>{{ item.lead }}</strong> — {{ item.detail }}
                </li>
              </ol>
            </div>

            <div class="manual-subbox">
              <h5 class="manual-subbox-title">확인 포인트 (정상 결과)</h5>
              <ul class="manual-bullet-list">
                <li v-for="(ok, idx) in step.expected" :key="idx">{{ ok }}</li>
              </ul>

              <div v-if="step.sampleCommand" class="manual-cmd-wrap">
                <div class="manual-cmd-header">
                  <span class="metric-sub">참고 명령 / 예시 값</span>
                  <button
                    type="button"
                    class="btn btn-sm btn-secondary"
                    @click="copySnippet(step.sampleCommand, `STEP ${step.number} 예시`)"
                  >
                    복사
                  </button>
                </div>
                <pre class="code-block manual-code">{{ step.sampleCommand }}</pre>
              </div>

              <div v-if="step.caution" class="manual-caution-box" role="note">
                <strong>주의사항:</strong> {{ step.caution }}
              </div>
            </div>
          </div>
        </article>

        <div v-if="filteredWalkthroughSteps.length === 0" class="card ui-empty-row">
          검색어 '{{ searchQuery }}'에 일치하는 따라하기 단계가 없습니다.
        </div>
      </div>
    </template>

    <!-- ================================================================
         TRACK B: Phase 2 Air-gapped Go Agent & Multi-Backend CBT Guide
         ================================================================ -->
    <template v-else-if="activeTrack === 'agent_cbt'">
      <section class="card" aria-labelledby="manual-cbt-matrix-title">
        <div class="card-header">
          <div>
            <h3 id="manual-cbt-matrix-title" class="card-title">
              Phase 2 다중 CBT 백엔드 자동 감지 우선순위 및 선택 기준
            </h3>
            <p class="metric-sub" style="margin-top: 0.2rem;">
              Go Native Agent(<code>2.0.0-go-grpc</code>)는 원본 서버 OS에 따라 아래 순서로 변경 블록 추적 백엔드를 자동 감지합니다.
            </p>
          </div>
          <button type="button" class="btn btn-sm" @click="goToTab('agents')">
            Agents &amp; CBT 화면 열기 →
          </button>
        </div>

        <table aria-label="OS별 다중 CBT 백엔드 우선순위 표">
          <caption class="sr-only">OS, 우선순위, CBT 백엔드, 동작 메커니즘, 필수 전제 조건, 비고</caption>
          <thead>
            <tr>
              <th scope="col">OS</th>
              <th scope="col">순위</th>
              <th scope="col">백엔드 코드</th>
              <th scope="col">동작 메커니즘</th>
              <th scope="col">필수 전제 조건</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in filteredCbtMatrix" :key="row.backend">
              <td><strong>{{ row.os }}</strong></td>
              <td class="ui-num">{{ row.priority }}</td>
              <td><code>{{ row.backend }}</code></td>
              <td>{{ row.mechanism }}</td>
              <td class="metric-sub">{{ row.prereq }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <div class="grid-2">
        <section class="card" aria-labelledby="manual-linux-install-title">
          <div class="card-header">
            <h4 id="manual-linux-install-title" class="card-title">Linux 폐쇄망 Go Agent 수동 설치 따라하기</h4>
            <button
              type="button"
              class="btn btn-sm btn-secondary"
              @click="copySnippet(linuxInstallExample, 'Linux 설치 명령')"
            >
              명령 복사
            </button>
          </div>
          <ol class="manual-ordered-list" style="margin-bottom: 0.75rem;">
            <li><strong>Agents &amp; CBT → 등록 토큰 발급</strong>에서 Linux 원본 서버를 선택하고 1회용 토큰(<code>gsa_...</code>)을 발급합니다.</li>
            <li>원본 Linux 서버에 SSH 접속 후 아래 명령으로 폐쇄망 Control Plane에서 정적 바이너리를 내려받고 SHA-256을 검증합니다.</li>
            <li>서비스 실행 후 <code>Agents &amp; CBT</code> 목록에서 상태가 <code>ONLINE</code>으로 바뀌는지 확인합니다.</li>
          </ol>
          <pre class="code-block manual-code">{{ linuxInstallExample }}</pre>
        </section>

        <section class="card" aria-labelledby="manual-win-install-title">
          <div class="card-header">
            <h4 id="manual-win-install-title" class="card-title">Windows 폐쇄망 Go Agent 수동 설치 따라하기</h4>
            <button
              type="button"
              class="btn btn-sm btn-secondary"
              @click="copySnippet(windowsInstallExample, 'Windows 설치 명령')"
            >
              명령 복사
            </button>
          </div>
          <ol class="manual-ordered-list" style="margin-bottom: 0.75rem;">
            <li><strong>Agents &amp; CBT → 등록 토큰 발급</strong>에서 Windows 원본 서버용 1회용 토큰을 발급합니다.</li>
            <li>원본 Windows 서버에서 관리자 권한 PowerShell을 열고 아래 명령으로 <code>glidestack-agent.exe</code> 설치 및 SHA-256 검증을 수행합니다.</li>
            <li>BitLocker가 켜져 있다면 <code>manage-bde -off C:</code> 또는 일시 중단 후 Precheck를 재실행합니다.</li>
          </ol>
          <pre class="code-block manual-code">{{ windowsInstallExample }}</pre>
        </section>
      </div>

      <section class="card" aria-labelledby="manual-trouble-title">
        <div class="card-header">
          <h3 id="manual-trouble-title" class="card-title">주요 오류 코드별 현장 조치 가이드</h3>
        </div>
        <table aria-label="오류 코드별 원인 및 조치 가이드">
          <caption class="sr-only">오류 코드, 자동 재시도 여부, 발생 원인, 운영자 조치 절차</caption>
          <thead>
            <tr>
              <th scope="col">오류 코드</th>
              <th scope="col">재시도</th>
              <th scope="col">발생 원인</th>
              <th scope="col">운영자 조치 방법</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="err in filteredTroubleshooting" :key="err.code">
              <td><code>{{ err.code }}</code></td>
              <td>
                <span class="badge" :class="err.retryable ? 'badge-info' : 'badge-danger'">
                  {{ err.retryable ? '자동 재시도' : '운영자 조치 필수' }}
                </span>
              </td>
              <td>{{ err.cause }}</td>
              <td>{{ err.action }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>

    <!-- ================================================================
         TRACK C: RBAC Roles, Scripts & Operational Checklists
         ================================================================ -->
    <template v-else>
      <section class="card" aria-labelledby="manual-rbac-title">
        <div class="card-header">
          <div>
            <h3 id="manual-rbac-title" class="card-title">RBAC 5종 역할 및 권한 매트릭스</h3>
            <p class="metric-sub" style="margin-top: 0.2rem;">
              보안 정책상 일반 마이그레이션 실행 권한과 최종 Cutover 승인·실행 권한은 분리되어 있습니다.
            </p>
          </div>
          <button type="button" class="btn btn-sm" @click="goToTab('users')">
            User Accounts 열기 →
          </button>
        </div>

        <table aria-label="RBAC 역할별 권한 매트릭스">
          <caption class="sr-only">역할, 기본 테스트 계정, 원본/Agent 관리, 계획·Job 실행, Cutover/Rollback, 감사 로그, 시스템/사용자 관리</caption>
          <thead>
            <tr>
              <th scope="col">역할 (Role)</th>
              <th scope="col">샘플 계정</th>
              <th scope="col">원본 · Agent</th>
              <th scope="col">계획 · Job 실행</th>
              <th scope="col">Cutover · Rollback</th>
              <th scope="col">감사 로그</th>
              <th scope="col">설정 · 계정 관리</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in rbacMatrix" :key="r.role">
              <td><strong>{{ r.role }}</strong></td>
              <td><code>{{ r.sampleUser }}</code></td>
              <td><span class="badge" :class="r.source ? 'badge-success' : 'badge-secondary'">{{ r.source ? '허용' : '조회만' }}</span></td>
              <td><span class="badge" :class="r.job ? 'badge-success' : 'badge-secondary'">{{ r.job ? '허용' : '불가' }}</span></td>
              <td><span class="badge" :class="r.cutover ? 'badge-warn' : 'badge-secondary'">{{ r.cutover ? '승인/실행' : '불가' }}</span></td>
              <td><span class="badge" :class="r.audit ? 'badge-info' : 'badge-secondary'">{{ r.audit ? '조회 가능' : '불가' }}</span></td>
              <td><span class="badge" :class="r.admin ? 'badge-purple' : 'badge-secondary'">{{ r.admin ? '전체 관리' : '불가' }}</span></td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="card" aria-labelledby="manual-scripts-guide-title">
        <div class="card-header">
          <div>
            <h3 id="manual-scripts-guide-title" class="card-title">환경별 자동화 스크립트 커스터마이징 따라하기</h3>
            <p class="metric-sub" style="margin-top: 0.2rem;">
              DB별 Quiesce 명령(PostgreSQL, MySQL, Oracle 등)이나 폐쇄망 systemd 배포 옵션을 웹에서 직접 편집하고 언제든 기본값으로 복원할 수 있습니다.
            </p>
          </div>
          <button type="button" class="btn btn-sm" @click="goToTab('scripts')">
            Automation Scripts 열기 →
          </button>
        </div>

        <ol class="manual-ordered-list">
          <li><strong>Automation Scripts</strong> 메뉴에서 카테고리 탭(<code>DISCOVERY</code> / <code>PRECHECK</code> / <code>MIGRATION</code>) 또는 OS 필터를 선택합니다.</li>
          <li>대상 스크립트(예: <code>linux_cutover_quiesce</code>, <code>linux_agent_deploy</code>) 우측의 <strong>편집 아이콘</strong>을 클릭합니다.</li>
          <li>우측 슬라이드 드로어에서 치환 변수(<code>{snapshot_ref}</code>, <code>{binary_url}</code> 등)를 유지한 채 현장 환경에 맞게 코드를 수정하고 저장합니다.</li>
          <li>기본 스크립트로 되돌리려면 목록의 <strong>기본값 복원 아이콘</strong>을 클릭해 즉시 원복할 수 있습니다.</li>
        </ol>
      </section>
    </template>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'

const props = defineProps({
  controlPlaneBaseUrl: {
    type: String,
    default: 'http://localhost:8000',
  },
})

const emit = defineEmits(['navigate', 'notify'])

const STORAGE_KEY = 'glidestack_user_manual_progress_v2'

const activeTrack = ref('walkthrough')
const searchQuery = ref('')
const expandedStepId = ref('step-1')
const completedMap = reactive({})

const manualTracks = [
  { id: 'walkthrough', label: '1. 전체 P2V 따라하기 (9단계)' },
  { id: 'agent_cbt', label: '2. Go Agent · CBT 설치 및 장애 조치' },
  { id: 'rbac_ops', label: '3. RBAC 권한 · 스크립트 운영 가이드' },
]

const walkthroughSteps = [
  {
    id: 'step-1',
    number: 1,
    shortTitle: '환경 및 연결 점검',
    title: '로그인 및 Infinitystack v1.8.2 / 실행 모드 점검',
    menuLabel: 'Settings',
    targetTab: 'settings',
    requiredRole: 'Administrator',
    summary: '마이그레이션을 시작하기 전에 실행 모드(SIMULATION / PRODUCTION), Control Plane URL, Staging Storage, Infinitystack v1.8.2 API 연결 상태를 확인합니다.',
    actions: [
      { lead: '포털 로그인', detail: '관리자 계정(admin)으로 로그인하고, 우측 상단에서 원하는 화면 테마(블루/오렌지/다크)를 선택합니다.' },
      { lead: 'Settings 화면 이동', detail: '좌측 메뉴의 Settings에서 실행 모드, DNS, Staging URL, Phase 2 Go Agent gRPC 포트를 확인합니다.' },
      { lead: 'Infinitystack 사전 검증', detail: '상단의 [Infinitystack Preflight 검증] 버튼을 눌러 클러스터 API 응답 및 권한이 정상인지 확인합니다.' },
    ],
    expected: [
      'Phase 2 Go Native Agent 서비스 계약(p2v.agent.v1.AgentControlService) 및 Staging 여유 공간이 정상 표시됩니다.',
      'Worker 노드가 READY 상태이며 qemu-img 버전이 감지됩니다.',
    ],
    caution: '실제 물리 서버에 SSH/WinRM/gRPC로 접속하려면 Settings에서 실행 모드를 PRODUCTION으로 전환하고 Harvester API 토큰을 입력해야 합니다.',
  },
  {
    id: 'step-2',
    number: 2,
    shortTitle: '원본 서버 등록',
    title: '물리 원본 서버 등록 및 접속 테스트',
    menuLabel: 'Source Servers',
    targetTab: 'sources',
    requiredRole: 'Migration Operator',
    summary: '이전할 Linux 또는 Windows 물리 서버의 IP, 포트, 암호화된 접속 정보(SSH Key/Password 또는 WinRM)를 등록하고 연결을 검증합니다.',
    actions: [
      { lead: '서버 등록·수정 모달 열기', detail: 'Source Servers 화면 우측 상단의 [+ 원본 서버 등록] 또는 기존 행의 [수정(연필)] 버튼을 클릭합니다.' },
      { lead: '접속 정보 입력', detail: 'Hostname, OS Type(Linux/Windows), IP 주소, 포트(SSH 22 / WinRM 5986 또는 5985·15985), 계정 및 .pem 키/비밀번호를 입력 후 저장합니다. 수정 시 비밀값을 비우면 기존 암호화 값이 유지됩니다.' },
      { lead: '연결 테스트 실행', detail: '등록된 서버 행의 [연결 테스트] 아이콘을 클릭해 SSH 또는 WinRM 통신 및 관리자 권한(sudo/Admin)을 확인합니다.' },
    ],
    expected: [
      'Credential은 AES-256-GCM으로 암호화되어 저장되며 로그나 Outbox에 평문이 노출되지 않습니다.',
      '연결 테스트 결과 reachable: true, privileged_ready: true가 반환됩니다.',
    ],
    caution: '외부 SAN/iSCSI/FC LUN은 PRD 정책상 마이그레이션 제외 대상이며, 내부 물리 디스크만 복제됩니다.',
  },
  {
    id: 'step-3',
    number: 3,
    shortTitle: 'Go Agent & CBT 배포',
    title: 'Phase 2 Go Native Agent 배포 및 다중 CBT 활성화',
    menuLabel: 'Agents & CBT',
    targetTab: 'agents',
    requiredRole: 'Migration Operator',
    summary: '증분 복제(CBT)와 고속 gRPC 블록 스트리밍을 위해 원본 서버에 정적 Go Agent를 원격 배포하거나 1회용 토큰으로 폐쇄망 설치합니다.',
    actions: [
      { lead: '원격 자동 배포', detail: 'Agents & CBT 화면에서 [+ 원격 Agent 배포]를 눌러 대상 서버와 선호 CBT 백엔드(auto 권장)를 선택한 뒤 배포를 실행합니다.' },
      { lead: '또는 수동 폐쇄망 설치', detail: 'SSH/WinRM 자동 배포가 불가한 서버는 [등록 토큰 발급]으로 1회용 토큰과 설치 명령어를 복사해 원본 서버에서 직접 실행합니다.' },
      { lead: '다중 CBT 백엔드 진단', detail: 'Agent 행의 [상세 보기] 또는 [CBT 재탐지] 아이콘을 눌러 Linux(dm-era/lvm_thin_delta/blksnap) 또는 Windows(CBT Filter/VSS Diff) 활성 상태를 확인합니다.' },
      { lead: '원격 스크립트 실행 및 Agent 제어', detail: 'Agent 행의 [원격 스크립트 실행 및 Agent 제어] 아이콘을 클릭하면 Automation Scripts를 불러와 수정·저장 후 gRPC로 즉시 실행하거나 설정 변경·재시작·바이너리 업그레이드를 수행할 수 있습니다.' },
    ],
    expected: [
      'Agent 상태가 ONLINE, CBT 상태가 ACTIVE로 표시되고 원본 서버의 연결 방식이 Agent로 자동 동기화됩니다.',
      '추적 디스크별 현재 Generation / Era ID가 표시됩니다.',
    ],
    sampleCommand: 'curl -fsSL http://localhost:8000/api/v1/agents/binaries/glidestack-agent-linux-amd64 -o /usr/local/bin/glidestack-agent && chmod +x /usr/local/bin/glidestack-agent',
    caution: 'LVM COW 스냅샷이나 Disk2vhd 단독 구성은 CBT로 간주되지 않습니다. 증분 복제를 필수로 사용하려면 반드시 검증된 CBT 백엔드가 ACTIVE 상태여야 합니다.',
  },
  {
    id: 'step-4',
    number: 4,
    shortTitle: 'OS·디스크 Discovery',
    title: '하드웨어, 부팅 방식(BIOS/UEFI) 및 내부 디스크 수집',
    menuLabel: 'Discovery',
    targetTab: 'discovery',
    requiredRole: 'Migration Operator',
    summary: '원본 서버의 OS 버전, 커널, CPU/RAM, BIOS/UEFI, MBR/GPT, 내부 디스크 Serial/WWN 및 파티션(EFI/Boot/LVM)을 수집합니다.',
    actions: [
      { lead: '서버 선택 및 실행', detail: 'Discovery 화면에서 대상 원본 서버를 선택하고 [Discovery 실행] 버튼을 클릭합니다.' },
      { lead: '내부/외부 디스크 구분 확인', detail: '하단 디스크 테이블에서 내부 디스크(is_internal=true)와 자동 제외된 외부 SAN LUN을 확인합니다.' },
      { lead: '부팅 파티션 확인', detail: 'UEFI 서버는 /boot/efi(FAT32) 파티션이, BIOS 서버는 /boot 또는 System Reserved 파티션이 포함되었는지 확인합니다.' },
    ],
    expected: [
      'Support Grade(Supported / Conditional / Experimental)와 Firmware/Partition 구성이 정상 식별됩니다.',
      '등록된 Go Agent의 CBT 백엔드 정보가 유실되지 않고 함께 유지됩니다.',
    ],
  },
  {
    id: 'step-5',
    number: 5,
    shortTitle: '사전 검증 (Precheck)',
    title: '스냅샷 여유 공간, 암호화(BitLocker) 및 호환성 검증',
    menuLabel: 'Precheck',
    targetTab: 'precheck',
    requiredRole: 'Migration Operator',
    summary: '마이그레이션 실행 전 차단 요소(BitLocker, Dynamic Disk, LVM COW 공간 부족)와 경고 요소(DB 일관성, NIC 리네이밍, 구형 OS VirtIO)를 점검합니다.',
    actions: [
      { lead: 'Precheck 리포트 확인', detail: 'Precheck 화면에서 대상 서버를 선택해 항목별 결과(PASSED / WARNING / BLOCKED)를 확인합니다.' },
      { lead: '차단(BLOCKED) 해소', detail: 'Windows BitLocker나 Dynamic Disk가 감지된 경우 원본 서버에서 해제한 뒤 Discovery를 재실행합니다.' },
      { lead: '경고(WARNING) 계획 반영', detail: 'DB 워크로드 경고 시 다음 단계의 일관성 정책에 Quiesce 명령을, 구형 OS 경고 시 Disk Bus를 SATA로 선택합니다.' },
    ],
    expected: [
      '전체 상태가 PASSED 또는 조치 가능한 WARNING 상태로 전환되어 Migration Plan 생성이 가능합니다.',
    ],
    caution: 'BLOCKED 상태가 남아 있는 서버는 데이터 손상 방지를 위해 Job 실행 단계에서 자동 차단됩니다.',
  },
  {
    id: 'step-6',
    number: 6,
    shortTitle: '마이그레이션 계획 생성',
    title: 'Migration Plan 생성 및 정책 설정',
    menuLabel: 'Migration Wizard',
    targetTab: 'wizard',
    requiredRole: 'Migration Operator',
    summary: '대상 Harvester VM 스펙, 디스크 버스, 일관성 수준, 증분 복제 및 Rollback 안전 정책을 하나의 계획으로 정의합니다.',
    actions: [
      { lead: '계획 생성·수정 모달 열기', detail: 'Migration Wizard 화면에서 [+ Migration Plan 등록] 또는 기존 행의 [수정(연필)] 버튼을 클릭합니다.' },
      { lead: 'Infinitystack 동적 리소스 및 VirtIO 설정', detail: '대상 VM 이름(RFC 1123 실시간 검증), Namespace, StorageClass, 네트워크, SSH Key, vCPU/RAM, Disk Bus를 선택합니다. Windows 서버는 Windows VirtIO 이미지(기본 registry.suse.com/suse/vmdp/vmdp:2.5.5, 공란 시 미장착)를 지정할 수 있습니다.' },
      { lead: '전환 방식(Cutover Mode) 및 정책 선택', detail: '단일 전환(Direct 1-Pass 기본, 시간·스토리지 50% 절감) 또는 2단계 검증 전환(2-Stage)과 일관성·증분·Rollback 정책을 선택 후 저장합니다.' },
      { lead: '계획 실행(Execute)', detail: '검증된 계획 행의 [실행(▶)] 아이콘을 클릭해 비동기 Migration Job을 시작합니다.' },
    ],
    expected: [
      '동일한 Idempotency-Key로 중복 요청해도 Job이 이중 생성되지 않습니다.',
      'Transactional Outbox를 통해 Worker로 작업이 안전하게 전달됩니다.',
    ],
  },
  {
    id: 'step-7',
    number: 7,
    shortTitle: 'Job 모니터링 & 제어',
    title: '16단계 실시간 진척율, 병렬 전송 및 Checkpoint 추적',
    menuLabel: 'Migration Jobs',
    targetTab: 'jobs',
    requiredRole: 'Migration Operator',
    summary: '초기 캡처(병렬 GZip WinRM/SSH) → 증분 Sync → Guest Adaptation → qemu-img QCOW2 변환 → Infinitystack 직접 업로드 → VM 생성까지의 16단계 실시간 진척율(%·GiB·MB/s·ETA)과 로그를 추적합니다.',
    actions: [
      { lead: '16단계 실시간 진척율 확인', detail: 'Migration Jobs 화면에서 상단 실시간 게이지와 각 단계 박스 내 미니 진행바(Step 4~9, 12~14), 전체/단계별 경과 시간을 확인합니다.' },
      { lead: 'Checkpoint 및 무결성 로그 조회', detail: '하단 Checkpoint 탭에서 세대(Generation ID), SHA-256 체크섬, manifest 기반 재개 근거를 확인합니다.' },
      { lead: '일시 중지 / 재개 / 재시도 / 삭제', detail: '필요 시 [일시 중지(Pause)] 후 [재개(Resume)] 또는 [재시도(Retry)]로 이미 완료된 단계(1~7단계 등)를 건너뛰고 이어서 실행합니다.' },
    ],
    expected: [
      'Step 1~11이 완료되면 Job은 자동으로 CUTOVER_PENDING(승인 대기) 상태에 멈춰 원본 쓰기 중지를 대기합니다.',
      'Step 16(COMPLETED) 완료 시 해당 Job의 Staging 임시 디렉터리가 자동으로 정리됩니다.',
    ],
    caution: 'SNAPSHOT_OVERFLOW 또는 CBT_CONTINUITY_LOST 오류는 데이터 무결성 보호를 위해 자동 재시도가 차단되며 원인 해소 후 재실행해야 합니다.',
  },
  {
    id: 'step-8',
    number: 8,
    shortTitle: '이미지·VM 사전 검증',
    title: 'QCOW2 이미지 등록 및 격리 네트워크 VM 부팅 검증',
    menuLabel: 'Target VMs',
    targetTab: 'vms',
    requiredRole: 'Migration Operator',
    summary: '운영 서비스 전환 전에 Infinitystack Harvester에 등록된 QCOW2 이미지와 격리 VLAN에서 기동된 대상 VM의 부팅·드라이버·데이터 무결성을 확인합니다.',
    actions: [
      { lead: 'QCOW2 이미지 확인', detail: 'Disk Images 화면에서 qemu-img check 통과 여부, SHA-256 체크섬, Harvester VirtualMachineImage ACTIVE 상태를 확인합니다.' },
      { lead: '격리 VM 상태 점검', detail: 'Target VMs 화면에서 대상 VM이 Isolated Validation VLAN에서 기동(VALIDATED)되었는지 확인하고 KubeVirt YAML을 검토합니다.' },
      { lead: '검증 스위트 확인', detail: 'Validation 화면에서 Checksum, Partition Table, Filesystem, VirtIO Driver, OS Boot 검증 결과를 확인합니다.' },
    ],
    expected: [
      '원본 물리 서버는 여전히 정상 서비스 중인 상태에서 대상 VM의 사전 부팅 검증이 완료됩니다.',
    ],
  },
  {
    id: 'step-9',
    number: 9,
    shortTitle: '최종 Cutover & Rollback',
    title: 'Cutover 승인·최종 동기화·전환 및 Rollback 보호',
    menuLabel: 'Cutover & Rollback',
    targetTab: 'cutover',
    requiredRole: 'Cutover Operator',
    summary: '허용된 점검 시간(Maintenance Window)에 원본 쓰기를 중지하고 최종 증분 동기화·원본 격리·운영 네트워크 전환을 완료합니다.',
    actions: [
      { lead: '1단계 — Cutover 사전 검증 (Prepare)', detail: 'Cutover & Rollback 화면에서 대상 Job을 선택하고 [1. 사전 검증(Prepare)]을 실행합니다.' },
      { lead: '2단계 — 쓰기 중지 승인 (Approve)', detail: 'Cutover Operator 또는 Administrator 계정으로 원본 쓰기 중지 창을 인지하고 [2. Cutover 승인(Approve)]을 클릭합니다.' },
      { lead: '3단계 — 최종 전환 실행 (Execute)', detail: '[3. 최종 Cutover 실행]을 눌러 쓰기 중지 → 최종 블록 동기화 → SHA-256 검증 → 원본 Fence → 대상 VM 운영 VLAN 전환을 완료합니다.' },
      { lead: '비상 시 — 안전 Rollback', detail: '전환 직후 장애가 발생하면 [Rollback 준비/실행]에서 대상 VM 신규 쓰기 발생 여부에 맞는 복귀 정책을 선택해 원본 서버를 재가동합니다.' },
    ],
    expected: [
      '14단계 Cutover 체크리스트가 모두 COMPLETED 처리되고 대상 VM이 PRODUCTION_ACTIVE, 원본 서버가 FENCED 상태가 됩니다.',
      '모든 승인자·실행자 이력이 Audit & Outbox 감사 로그에 영구 기록됩니다.',
    ],
    caution: '대상 VM이 운영 네트워크로 전환되어 신규 쓰기가 발생한 이후에는 자동 Rollback을 수행하지 않으며, 역방향 동기화 또는 운영자 분기 위험 승인이 필요합니다.',
  },
]

const cbtMatrix = [
  {
    os: 'Linux',
    priority: 1,
    backend: 'dm-era',
    mechanism: 'Device-Mapper Era 메타데이터 스냅샷 + era_invalidate XML 변경 블록 추출',
    prereq: 'dm_era 커널 모듈 로드, dmsetup 및 thin-provisioning-tools(era_invalidate) 설치',
  },
  {
    os: 'Linux',
    priority: 2,
    backend: 'lvm_thin_delta',
    mechanism: 'LVM Thin Pool 스냅샷 간 메타데이터 차분(thin_delta) 기반 변경 Extent 식별',
    prereq: 'LVM Thin Provisioning Pool 구성 및 thin_delta 유틸리티 설치',
  },
  {
    os: 'Linux',
    priority: 3,
    backend: 'blksnap',
    mechanism: 'blksnap / dattobd 커널 블록 필터를 통한 실시간 변경 블록 비트맵 추적',
    prereq: '/dev/blksnap-control 또는 /dev/datto-ctl 커널 모듈 설치',
  },
  {
    os: 'Windows',
    priority: 1,
    backend: 'windows_cbt_filter',
    mechanism: 'Windows Upper-Filter 볼륨 CBT 드라이버를 통한 커널 레벨 변경 블록 추적',
    prereq: 'GlideStackCBT 필터 드라이버 등록(fltmc filters 확인)',
  },
  {
    os: 'Windows',
    priority: 2,
    backend: 'vss_block_hash_diff',
    mechanism: 'VSS Shadow Copy + 4 MiB 블록 단위 SHA-256 다이제스트 테이블 차분 비교',
    prereq: 'VSS Writers [1] Stable 상태 및 BitLocker 비활성화 (별도 드라이버 서명 불필요)',
  },
]

const troubleshootingRows = [
  {
    code: 'BITLOCKER_VOLUME_BLOCKED',
    retryable: false,
    cause: 'Windows 원본 부팅/데이터 볼륨에 BitLocker 암호화가 활성화됨',
    action: '원본 서버에서 manage-bde -protectors -disable 또는 복호화 완료 후 Discovery를 재실행합니다.',
  },
  {
    code: 'CBT_NOT_SUPPORTED',
    retryable: false,
    cause: 'Migration Plan은 증분 복제 필수(required)이나 검증된 CBT 백엔드가 없음',
    action: 'Go Native Agent를 배포해 CBT를 활성화하거나, 계획의 증분 복제 정책을 optional/disabled로 변경합니다.',
  },
  {
    code: 'CBT_CONTINUITY_LOST',
    retryable: false,
    cause: '원본 서버 재부팅/스토리지 구성 변경으로 CBT 세대 연속성이 끊어짐',
    action: 'Agents & CBT에서 ProbeCBT를 재실행하고 신규 초기 복제(Baseline)부터 다시 시작합니다.',
  },
  {
    code: 'SNAPSHOT_OVERFLOW',
    retryable: false,
    cause: '복제 중 원본 쓰기량이 LVM COW 할당 공간(100%)을 초과해 스냅샷 무효화됨',
    action: 'VG 여유 공간을 확보하고 LINUX_SNAPSHOT_COW_SIZE_GIB를 상향한 뒤 비피크 시간대에 재실행합니다.',
  },
  {
    code: 'CHECKSUM_MISMATCH',
    retryable: false,
    cause: 'gRPC 스트리밍 청크 또는 QCOW2 변환 파일의 SHA-256 해시 불일치',
    action: '네트워크/스토리지 오류를 점검하고 손상된 Staging 산출물을 격리 후 해당 구간을 재복제합니다.',
  },
  {
    code: 'SOURCE_CONNECTION_FAILED',
    retryable: true,
    cause: '원본 서버 SSH(22) / WinRM(5986, 5985·15985) / Agent gRPC(50052) 일시적 통신 단절 또는 인증 실패',
    action: '방화벽 포트 및 Source Servers [수정]에서 인증정보를 확인한 뒤 [Retry]를 실행합니다.',
  },
  {
    code: 'IMAGE_IMPORT_FAILED (rc=28)',
    retryable: true,
    cause: '대용량 QCOW2 업로드 중 네트워크 지연 또는 타임아웃 (v1.3 기본 2시간+ 동적 확장)',
    action: '[Retry]를 클릭하면 1~7단계를 건너뛰고 미완료 업로드 이미지를 자동 정리·재생성한 뒤 Step 8부터 재개합니다.',
  },
  {
    code: 'WINDOWS_BOOT_DISK_READ_ERROR',
    retryable: false,
    cause: '구 버전에서 C:만 캡처해 System Reserved(BIOS) 또는 EFI(UEFI) 부트 파티션이 누락된 경우',
    action: 'v1.3에서는 단일 디스크(*) 및 멀티 디스크 임시 마운트로 부트 파티션을 자동 포함합니다. 새 Migration Job으로 재실행하세요.',
  },
]

const rbacMatrix = [
  { role: 'Administrator', sampleUser: 'admin', source: true, job: true, cutover: true, audit: true, admin: true },
  { role: 'Migration Operator', sampleUser: 'operator', source: true, job: true, cutover: false, audit: false, admin: false },
  { role: 'Cutover Operator', sampleUser: 'cutover_lead', source: false, job: false, cutover: true, audit: false, admin: false },
  { role: 'Auditor', sampleUser: 'auditor', source: false, job: false, cutover: false, audit: true, admin: false },
  { role: 'Viewer', sampleUser: 'viewer', source: false, job: false, cutover: false, audit: false, admin: false },
]

const linuxInstallExample = computed(() => {
  const base = (props.controlPlaneBaseUrl || 'http://localhost:8000').replace(/\/$/, '')
  return `# 1. 폐쇄망 Control Plane에서 정적 바이너리 다운로드
curl -fsSL '${base}/api/v1/agents/binaries/glidestack-agent-linux-amd64' \\
  -o /usr/local/bin/glidestack-agent
chmod 0755 /usr/local/bin/glidestack-agent

# 2. 발급받은 1회용 토큰으로 등록 및 실행
/usr/local/bin/glidestack-agent \\
  --control-plane '${base}' \\
  --enroll-token 'gsa_<발급된_토큰>' \\
  --source-id '<원본_서버_ID>' \\
  --listen '0.0.0.0:50052' \\
  --advertise '<원본_서버_IP>:50052' \\
  --cbt-backend auto`
})

const windowsInstallExample = computed(() => {
  const base = (props.controlPlaneBaseUrl || 'http://localhost:8000').replace(/\/$/, '')
  return `# 1. 관리자 PowerShell에서 정적 바이너리 다운로드
$dest = 'C:\\Program Files\\GlideStack\\glidestack-agent.exe'
New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
Invoke-WebRequest -Uri '${base}/api/v1/agents/binaries/glidestack-agent-windows-amd64.exe' -OutFile $dest

# 2. 발급받은 1회용 토큰으로 등록 및 실행
& $dest --control-plane '${base}' \`
  --enroll-token 'gsa_<발급된_토큰>' \`
  --source-id '<원본_서버_ID>' \`
  --listen '0.0.0.0:50052' \`
  --advertise '<원본_서버_IP>:50052' \`
  --cbt-backend auto`
})

const completedCount = computed(() => walkthroughSteps.filter(s => completedMap[s.id]).length)
const progressPercent = computed(() =>
  walkthroughSteps.length ? Math.round((completedCount.value / walkthroughSteps.length) * 100) : 0
)

const normalizedQuery = computed(() => searchQuery.value.trim().toLowerCase())

const filteredWalkthroughSteps = computed(() => {
  const q = normalizedQuery.value
  if (!q) return walkthroughSteps
  return walkthroughSteps.filter(step => {
    const blob = [
      step.title,
      step.shortTitle,
      step.menuLabel,
      step.summary,
      step.requiredRole,
      step.caution || '',
      step.sampleCommand || '',
      ...step.actions.map(a => `${a.lead} ${a.detail}`),
      ...step.expected,
    ]
      .join(' ')
      .toLowerCase()
    return blob.includes(q)
  })
})

const filteredCbtMatrix = computed(() => {
  const q = normalizedQuery.value
  if (!q) return cbtMatrix
  return cbtMatrix.filter(r =>
    `${r.os} ${r.backend} ${r.mechanism} ${r.prereq}`.toLowerCase().includes(q)
  )
})

const filteredTroubleshooting = computed(() => {
  const q = normalizedQuery.value
  if (!q) return troubleshootingRows
  return troubleshootingRows.filter(r =>
    `${r.code} ${r.cause} ${r.action}`.toLowerCase().includes(q)
  )
})

function persistProgress() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(completedMap))
  } catch (_) {}
}

function toggleStepDone(stepId) {
  completedMap[stepId] = !completedMap[stepId]
  persistProgress()
}

function resetProgress() {
  for (const s of walkthroughSteps) {
    completedMap[s.id] = false
  }
  persistProgress()
  emit('notify', { message: '사용자 매뉴얼 실습 체크리스트가 초기화되었습니다.', type: 'success' })
}

function focusStep(stepId) {
  expandedStepId.value = stepId
  const el = document.getElementById(`manual-${stepId}`)
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

function goToTab(tabId) {
  emit('navigate', tabId)
}

function printManual() {
  if (typeof window !== 'undefined' && window.print) {
    window.print()
  }
}

async function copySnippet(text, label) {
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    }
    emit('notify', { message: `${label}이(가) 클립보드에 복사되었습니다.`, type: 'success' })
  } catch (_) {
    emit('notify', { message: '클립보드 복사에 실패했습니다. 직접 선택해 복사해 주세요.', type: 'warn' })
  }
}

onMounted(() => {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const saved = JSON.parse(raw)
      if (saved && typeof saved === 'object') {
        Object.keys(saved).forEach(k => {
          completedMap[k] = Boolean(saved[k])
        })
      }
    }
  } catch (_) {}
})
</script>

<style scoped>
.manual-wrap {
  display: flex;
  flex-direction: column;
  gap: 1.1rem;
}

.manual-progress-box {
  padding: 0.85rem 1rem;
  border: 1px solid var(--default-border-card-color);
  border-radius: 4px;
  background: var(--sub-surface);
  margin-bottom: 1rem;
}

.manual-progress-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  margin-bottom: 0.55rem;
  font-size: 0.88rem;
}

.manual-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.9rem;
  flex-wrap: wrap;
}

.manual-search-wrap {
  min-width: 280px;
  flex: 1 1 320px;
  max-width: 460px;
}

.manual-step-nav {
  padding: 0.85rem 1rem;
}

.manual-step-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.manual-step-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.36rem 0.72rem;
  border: 1px solid var(--default-border-card-color);
  border-radius: 999px;
  background: var(--default-bg-color);
  color: var(--font-color);
  font-size: 0.8rem;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.manual-step-pill:hover,
.manual-step-pill.is-expanded {
  border-color: var(--default-color);
  color: var(--default-color);
}

.manual-step-pill.is-done {
  border-color: var(--step-on-color);
  background: var(--sub-surface);
  color: var(--font-title-color);
}

.manual-pill-num {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--default-color);
  color: var(--default-bg-color);
  font-size: 0.72rem;
  font-weight: 700;
}

.manual-step-list {
  display: flex;
  flex-direction: column;
  gap: 1rem;
}

.manual-step-card {
  border-left: 4px solid var(--default-color);
}

.manual-step-card.is-completed {
  border-left-color: var(--step-on-color);
}

.manual-step-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.9rem;
  flex-wrap: wrap;
  margin-bottom: 0.65rem;
}

.manual-step-title-group {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}

.manual-step-title {
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
  color: var(--font-title-color);
}

.manual-step-head-actions {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}

.manual-done-toggle {
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--font-title-color);
  cursor: pointer;
}

.manual-step-summary {
  margin: 0 0 0.9rem;
  font-size: 0.86rem;
  color: var(--font-desc-color);
  line-height: 1.55;
}

.manual-step-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1rem;
}

.manual-subbox {
  padding: 0.85rem 1rem;
  border: 1px solid var(--default-border-card-color);
  border-radius: 4px;
  background: var(--sub-surface);
}

.manual-subbox-title {
  margin: 0 0 0.55rem;
  font-size: 0.86rem;
  font-weight: 700;
  color: var(--font-title-color);
}

.manual-ordered-list,
.manual-bullet-list {
  margin: 0;
  padding-left: 1.2rem;
  font-size: 0.84rem;
  line-height: 1.6;
  color: var(--font-color);
}

.manual-ordered-list li + li,
.manual-bullet-list li + li {
  margin-top: 0.35rem;
}

.manual-cmd-wrap {
  margin-top: 0.75rem;
}

.manual-cmd-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 0.35rem;
}

.manual-code {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 0.76rem;
}

.manual-caution-box {
  margin-top: 0.75rem;
  padding: 0.6rem 0.75rem;
  border-left: 3px solid var(--alert-danger-color);
  background: var(--default-bg-color);
  font-size: 0.81rem;
  line-height: 1.5;
  color: var(--font-color);
}

@media (max-width: 1024px) {
  .manual-step-grid {
    grid-template-columns: 1fr;
  }
}
</style>
