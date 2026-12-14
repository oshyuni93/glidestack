<template>
  <div class="krds-users-wrap">
    <!-- Top KPI Strip: Native Go Agent & Multi-Backend CBT Overview -->
    <div class="grid-3">
      <section class="card kpi-strip-card" aria-label="등록 Agent 현황">
        <div>
          <div class="metric-sub">등록 Source Agent (Online / 전체)</div>
          <div class="metric-value ui-num">{{ onlineCount }} / {{ agents.length }}</div>
        </div>
        <div class="kpi-strip-metrics">
          <div class="kpi-mini-stat">
            <span class="kpi-mini-label">CBT 활성</span>
            <span class="kpi-mini-val ui-num">{{ cbtActiveCount }}대</span>
          </div>
        </div>
      </section>

      <section class="card kpi-strip-card" aria-label="Agent 통신 방식">
        <div>
          <div class="metric-sub">Agent 제어 방식 (인바운드 포트 불필요)</div>
          <div class="metric-value" style="font-size: 1.12rem;">Outbound POLL (Pull)</div>
        </div>
        <div class="kpi-strip-metrics">
          <div class="kpi-mini-stat">
            <span class="kpi-mini-label">버전</span>
            <span class="kpi-mini-val ui-num">{{ binaryManifest.version || '2.0.0-go-grpc' }}</span>
          </div>
        </div>
      </section>

      <section class="card kpi-strip-card" aria-label="폐쇄망 바이너리 패키지">
        <div>
          <div class="metric-sub">폐쇄망 정적 바이너리 (Linux / Windows)</div>
          <div class="metric-value ui-num">{{ availableBinaries.length }} / 2 Ready</div>
        </div>
        <div class="kpi-strip-metrics">
          <button
            type="button"
            class="btn btn-sm btn-secondary"
            @click="showBinariesDrawer = true"
          >
            바이너리 · SHA-256
          </button>
        </div>
      </section>
    </div>

    <!-- Primary Inquiry Table: Registered Source Agents -->
    <section class="card" aria-labelledby="agents-list-title">
      <div class="card-header">
        <div>
          <h3 id="agents-list-title" class="card-title">
            Source Agent 및 다중 백엔드 CBT 현황 ({{ filteredAgents.length }}건)
          </h3>
          <p class="metric-sub" style="margin-top: 0.2rem;">
            Linux(<code>dm-era</code> · <code>lvm_thin_delta</code> · <code>blksnap</code>) 및
            Windows(<code>windows_cbt_filter</code> · <code>vss_block_hash_diff</code>) 자동 감지 및 gRPC 블록 스트리밍을 관리합니다.
          </p>
        </div>
        <div class="krds-action-row">
          <button type="button" class="btn btn-sm btn-secondary" @click="loadAgents">새로고침</button>
          <button v-if="canManage" type="button" class="btn btn-sm btn-secondary" @click="openTokenDrawer">
            등록 토큰 발급
          </button>
          <button v-if="canManage" type="button" class="btn btn-sm" @click="openDeployDrawer">
            + 원격 Agent 배포
          </button>
        </div>
      </div>

      <TableFilterBar
        id-prefix="agents"
        v-model:query="agentSearch"
        v-model:filter-value="selectedStatus"
        :filter-options="statusFilterOptions"
        filter-label="Agent 상태 필터"
        placeholder="Agent 이름, Hostname, OS, CBT 백엔드, gRPC 엔드포인트 검색..."
        label="Source Agent 목록 필터 및 검색"
        :total-count="agents.length"
        :filtered-count="filteredAgents.length"
        @change="agentsPage = 1"
      />

      <table aria-label="등록된 Source Agent 목록">
        <caption class="sr-only">
          Agent 이름 및 원본 서버, OS 및 아키텍처, 상태, gRPC 엔드포인트, 활성 CBT 백엔드, CBT 상태, 리소스, 마지막 Heartbeat, 작업 목록
        </caption>
        <thead>
          <tr>
            <SortableTh label="Agent / 원본 서버" field="source_hostname" :sort-state="agentSort" @sort="onSortAgents" />
            <SortableTh label="OS / 버전" field="os_type" :sort-state="agentSort" @sort="onSortAgents" />
            <SortableTh label="상태" field="status" :sort-state="agentSort" @sort="onSortAgents" />
            <SortableTh label="통신 방식 / 큐" field="communication_mode" :sort-state="agentSort" @sort="onSortAgents" />
            <SortableTh label="활성 CBT 백엔드" field="cbt_backend" :sort-state="agentSort" @sort="onSortAgents" />
            <SortableTh label="CBT 상태" field="cbt_status" :sort-state="agentSort" @sort="onSortAgents" />
            <SortableTh label="Last Poll / Heartbeat" field="last_heartbeat" :sort-state="agentSort" @sort="onSortAgents" />
            <th scope="col" class="ui-col-actions">작업</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in pagedAgents" :key="a.id">
            <td>
              <strong>{{ a.source_hostname || a.hostname }}</strong>
              <div class="metric-sub"><code>{{ a.agent_name }}</code> ({{ a.source_id }})</div>
            </td>
            <td>
              <strong>{{ a.os_type }}</strong> <span class="metric-sub">({{ a.architecture }})</span>
              <div class="metric-sub"><code>{{ a.agent_version }}</code></div>
            </td>
            <td>
              <span class="badge" :class="agentStatusBadge(a.status)">{{ a.status }}</span>
            </td>
            <td>
              <div class="krds-badge-list">
                <span class="badge" :class="(a.communication_mode || 'POLL') === 'POLL' ? 'badge-info' : 'badge-purple'">
                  {{ a.communication_mode || 'POLL' }} ({{ a.poll_interval_seconds || 2 }}s)
                </span>
                <span v-if="a.pending_commands_count > 0" class="badge badge-warn">
                  대기 {{ a.pending_commands_count }}건
                </span>
              </div>
              <div v-if="a.grpc_endpoint" class="metric-sub"><code>{{ a.grpc_endpoint }}</code></div>
              <div v-else class="metric-sub">Outbound 전용 (인바운드 차단 안전)</div>
            </td>
            <td>
              <code>{{ a.cbt_backend }}</code>
              <div class="metric-sub">{{ (a.tracked_disks || []).length }}개 디스크 추적 중</div>
            </td>
            <td>
              <span class="badge" :class="cbtStatusBadge(a.cbt_status)">{{ a.cbt_status }}</span>
            </td>
            <td style="font-size: 0.78rem;">
              {{ (a.last_heartbeat || '').slice(0, 19).replace('T', ' ') }}
              <div class="metric-sub">CPU {{ a.cpu_percent }}% · {{ formatBytes(a.memory_used_bytes) }}</div>
            </td>
            <td class="ui-col-actions">
              <div class="ui-action-icons">
                <ActionIconButton
                  icon="code"
                  variant="primary"
                  tooltip="원격 스크립트 실행 및 Agent 제어"
                  :aria-label="`${a.source_hostname} 원격 스크립트 실행 및 Agent 제어`"
                  @click="openControlDrawer(a)"
                />
                <ActionIconButton
                  icon="view"
                  variant="secondary"
                  tooltip="상세 및 다중 CBT 백엔드 진단"
                  :aria-label="`${a.source_hostname} Agent 상세 보기`"
                  @click="openDetailDrawer(a)"
                />
                <ActionIconButton
                  v-if="canManage"
                  icon="refresh"
                  variant="secondary"
                  tooltip="다중 CBT 백엔드 즉시 재탐지 (gRPC ProbeCBT)"
                  :aria-label="`${a.source_hostname} CBT 재탐지`"
                  @click="runProbeCBT(a, 'auto')"
                />
                <ActionIconButton
                  v-if="canManage"
                  icon="delete"
                  variant="danger"
                  tooltip="Agent 연결 해제"
                  :aria-label="`${a.source_hostname} Agent 해제`"
                  @click="revokingAgent = a"
                />
              </div>
            </td>
          </tr>
          <tr v-if="pagedAgents.length === 0">
            <td colspan="8" class="ui-empty-row">
              등록된 Source Agent가 없습니다. 우측 상단의 '원격 Agent 배포' 또는 '등록 토큰 발급'을 이용해 등록해 주세요.
            </td>
          </tr>
        </tbody>
      </table>

      <PaginationBar
        v-model="agentsPage"
        :total-items="filteredAgents.length"
        :page-size="PAGE_SIZE"
        label="Source Agent 목록 페이지 이동"
      />
    </section>

    <!-- Drawer 1: One-Click Remote Go Agent Deploy (SSH/WinRM) -->
    <ModalPopup
      :open="showDeployDrawer"
      size="md"
      title="원격 Go Native Agent 자동 배포 (SSH / WinRM)"
      @close="showDeployDrawer = false"
    >
      <form id="deploy-agent-form" class="ui-form-rows" @submit.prevent="handleRemoteDeploy">
        <div class="ui-form-row">
          <label for="deploy-source" class="ui-form-label"><span class="ui-required-mark">*</span>대상 원본 서버</label>
          <div class="ui-form-control">
            <SearchableSelect
              id="deploy-source"
              v-model="deployForm.source_id"
              :options="sourceSelectOptions"
              :quick-filters="sourceQuickFilters"
              aria-label="원격 Agent 배포 대상 원본 서버 선택"
              placeholder="대상 원본 서버를 검색하여 선택하세요"
              search-placeholder="호스트명, IP, OS, 접속방식 검색..."
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="deploy-cbt-backend" class="ui-form-label">선호 CBT 백엔드</label>
          <div class="ui-form-control">
            <select id="deploy-cbt-backend" v-model="deployForm.preferred_cbt_backend">
              <option value="auto">자동 감지 (우선순위 최적 선택 권장)</option>
              <option value="dm-era">Linux: dm-era (Kernel Device-Mapper Era)</option>
              <option value="lvm_thin_delta">Linux: lvm_thin_delta (LVM Thin Snapshot Diff)</option>
              <option value="blksnap">Linux: blksnap / dattobd</option>
              <option value="windows_cbt_filter">Windows: Upper-Filter CBT Driver</option>
              <option value="vss_block_hash_diff">Windows: VSS Block-Hash Diff</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="deploy-comm-mode" class="ui-form-label">통신 방식</label>
          <div class="ui-form-control">
            <select id="deploy-comm-mode" v-model="deployForm.communication_mode">
              <option value="POLL">POLL — Agent 아웃바운드 폴링 (권장, 인바운드 포트 불필요)</option>
              <option value="HYBRID">HYBRID — Outbound 폴링 + gRPC 데이터 스트리밍 포트</option>
              <option value="PUSH">PUSH — Control Plane → Agent 직접 gRPC 호출</option>
            </select>
          </div>
        </div>
        <div v-if="deployForm.communication_mode !== 'POLL'" class="ui-form-row">
          <label for="deploy-grpc-port" class="ui-form-label">Agent gRPC 포트</label>
          <div class="ui-form-control">
            <input id="deploy-grpc-port" v-model.number="deployForm.grpc_port" type="number" min="1024" max="65535" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="deploy-cp-url" class="ui-form-label">Control Plane URL</label>
          <div class="ui-form-control">
            <input id="deploy-cp-url" v-model="deployForm.control_plane_url" placeholder="http://localhost:8000" />
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">gRPC TLS/mTLS</span>
          <div class="ui-form-control">
            <label for="deploy-tls" class="ui-form-check-inline">
              <input id="deploy-tls" v-model="deployForm.tls_enabled" type="checkbox" />
              <span>내부 CA 기반 TLS/mTLS 암호화 전송 활성화</span>
            </label>
          </div>
        </div>
      </form>
      <div v-if="deployOutput" style="margin-top: 1rem;">
        <div class="metric-sub" style="margin-bottom: 0.35rem;">배포 실행 결과</div>
        <pre class="code-block">{{ deployOutput }}</pre>
      </div>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showDeployDrawer = false">닫기</button>
        <button type="submit" form="deploy-agent-form" class="ui-btn" :disabled="deploying">
          {{ deploying ? '배포 진행 중...' : '원격 배포 실행' }}
        </button>
      </template>
    </ModalPopup>

    <!-- Drawer 2: Air-gapped Enrollment Token & Manual Install Commands -->
    <ModalPopup
      :open="showTokenDrawer"
      size="lg"
      title="폐쇄망 Agent 등록 토큰 발급 및 수동 설치 명령"
      @close="showTokenDrawer = false"
    >
      <form id="issue-token-form" class="ui-form-rows" @submit.prevent="handleIssueToken">
        <div class="ui-form-row">
          <label for="tok-source" class="ui-form-label"><span class="ui-required-mark">*</span>대상 원본 서버</label>
          <div class="ui-form-control">
            <SearchableSelect
              id="tok-source"
              v-model="tokenForm.source_id"
              :options="sourceSelectOptions"
              :quick-filters="sourceQuickFilters"
              aria-label="등록 토큰 발급 대상 원본 서버 선택"
              placeholder="대상 원본 서버를 검색하여 선택하세요"
              search-placeholder="호스트명, IP, OS 검색..."
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="tok-cbt" class="ui-form-label">선호 CBT 백엔드</label>
          <div class="ui-form-control">
            <select id="tok-cbt" v-model="tokenForm.preferred_cbt_backend">
              <option value="auto">자동 감지 (auto)</option>
              <option value="dm-era">dm-era (Linux)</option>
              <option value="lvm_thin_delta">lvm_thin_delta (Linux)</option>
              <option value="blksnap">blksnap (Linux)</option>
              <option value="windows_cbt_filter">windows_cbt_filter (Windows)</option>
              <option value="vss_block_hash_diff">vss_block_hash_diff (Windows)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="tok-ttl" class="ui-form-label">토큰 유효시간 (분)</label>
          <div class="ui-form-control">
            <input id="tok-ttl" v-model.number="tokenForm.ttl_minutes" type="number" min="5" max="1440" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="tok-cp-url" class="ui-form-label">Control Plane URL</label>
          <div class="ui-form-control">
            <input id="tok-cp-url" v-model="tokenForm.control_plane_url" />
          </div>
        </div>
      </form>

      <div v-if="issuedToken" style="margin-top: 1.1rem;">
        <div class="card" style="margin-bottom: 0.75rem;">
          <div class="card-header">
            <span class="card-title">1회용 등록 토큰 (1회만 표시됨)</span>
            <button type="button" class="btn btn-sm btn-secondary" @click="copyText(issuedToken.enrollment_token, '등록 토큰')">
              토큰 복사
            </button>
          </div>
          <code>{{ issuedToken.enrollment_token }}</code>
          <div class="metric-sub" style="margin-top: 0.3rem;">만료 시각: {{ issuedToken.expires_at }}</div>
        </div>

        <div class="card">
          <div class="card-header">
            <span class="card-title">권장 폐쇄망 설치 명령 ({{ issuedToken.os_type }})</span>
            <button type="button" class="btn btn-sm btn-secondary" @click="copyText(issuedToken.recommended_command, '설치 명령어')">
              명령어 복사
            </button>
          </div>
          <pre class="code-block" style="white-space: pre-wrap; word-break: break-all;">{{ issuedToken.recommended_command }}</pre>
        </div>
      </div>

      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showTokenDrawer = false">닫기</button>
        <button type="submit" form="issue-token-form" class="ui-btn">1회용 토큰 발급</button>
      </template>
    </ModalPopup>

    <!-- Drawer 3: Agent Detail & Multi-Backend CBT Diagnostics -->
    <ModalPopup
      :open="Boolean(selectedAgent)"
      size="lg"
      :title="selectedAgent ? `Agent 상세 및 다중 CBT 백엔드 진단 — ${selectedAgent.source_hostname}` : 'Agent 상세'"
      @close="selectedAgent = null"
    >
      <div v-if="selectedAgent">
        <table class="ui-table-detail" aria-label="Agent 기본 정보" style="margin-bottom: 1rem;">
          <caption class="sr-only">Agent 식별자, 엔드포인트, 버전, CBT 상태 상세</caption>
          <tbody>
            <tr>
              <th scope="row">Agent ID / 이름</th>
              <td><code>{{ selectedAgent.id }}</code> ({{ selectedAgent.agent_name }})</td>
              <th scope="row">상태</th>
              <td><span class="badge" :class="agentStatusBadge(selectedAgent.status)">{{ selectedAgent.status }}</span></td>
            </tr>
            <tr>
              <th scope="row">gRPC 엔드포인트</th>
              <td><code>{{ selectedAgent.grpc_endpoint }}</code></td>
              <th scope="row">OS / 버전</th>
              <td>{{ selectedAgent.os_type }} ({{ selectedAgent.architecture }}) · <code>{{ selectedAgent.agent_version }}</code></td>
            </tr>
            <tr>
              <th scope="row">활성 CBT 메커니즘</th>
              <td colspan="3"><strong>{{ selectedAgent.cbt_mechanism_label }}</strong></td>
            </tr>
          </tbody>
        </table>

        <div v-if="canManage" class="card" style="margin-bottom: 1rem;">
          <div class="card-header">
            <span class="card-title">다중 CBT 백엔드 전환 및 gRPC 재탐지</span>
          </div>
          <div class="ui-form-rows">
            <div class="ui-form-row">
              <label for="probe-backend-select" class="ui-form-label">선호 CBT 백엔드</label>
              <div class="ui-form-control" style="display: flex; gap: 0.5rem; align-items: center;">
                <select id="probe-backend-select" v-model="probePreferred">
                  <option value="auto">자동 최적 선택 (auto)</option>
                  <template v-if="selectedAgent.os_type === 'Linux'">
                    <option value="dm-era">dm-era (Priority 1)</option>
                    <option value="lvm_thin_delta">lvm_thin_delta (Priority 2)</option>
                    <option value="blksnap">blksnap (Priority 3)</option>
                  </template>
                  <template v-else>
                    <option value="windows_cbt_filter">windows_cbt_filter (Priority 1)</option>
                    <option value="vss_block_hash_diff">vss_block_hash_diff (Priority 2)</option>
                  </template>
                </select>
                <button type="button" class="btn btn-sm" @click="runProbeCBT(selectedAgent, probePreferred)">
                  ProbeCBT 실행
                </button>
              </div>
            </div>
          </div>
        </div>

        <h4 style="font-size: 0.9rem; margin-bottom: 0.45rem;">감지된 CBT 백엔드 후보 (우선순위 순)</h4>
        <table aria-label="감지된 CBT 백엔드 목록" style="margin-bottom: 1rem;">
          <caption class="sr-only">우선순위, 백엔드, 가용 여부, 활성 여부, 버전, 상세 진단</caption>
          <thead>
            <tr>
              <th scope="col">순위</th>
              <th scope="col">백엔드</th>
              <th scope="col">가용</th>
              <th scope="col">활성</th>
              <th scope="col">진단 상세</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in (selectedAgent.cbt_available_backends || [])" :key="c.backend">
              <td class="ui-num">{{ c.priority }}</td>
              <td><code>{{ c.backend }}</code></td>
              <td>
                <span class="badge" :class="c.available ? 'badge-success' : 'badge-danger'">
                  {{ c.available ? '가능' : '미지원' }}
                </span>
              </td>
              <td>
                <span class="badge" :class="c.active ? 'badge-info' : 'badge-secondary'">
                  {{ c.active ? 'ACTIVE' : 'STANDBY' }}
                </span>
              </td>
              <td class="metric-sub">{{ c.detail }}</td>
            </tr>
            <tr v-if="!(selectedAgent.cbt_available_backends || []).length">
              <td colspan="5" class="ui-empty-row">감지된 CBT 후보 정보가 없습니다. ProbeCBT를 실행해 주세요.</td>
            </tr>
          </tbody>
        </table>

        <h4 style="font-size: 0.9rem; margin-bottom: 0.45rem;">CBT 추적 디스크 및 Generation/Era 현황</h4>
        <table aria-label="CBT 추적 디스크 목록">
          <caption class="sr-only">디바이스, 시리얼, 용량, 레이아웃, 활성 CBT 백엔드, 현재 Generation ID</caption>
          <thead>
            <tr>
              <th scope="col">디바이스</th>
              <th scope="col">Serial</th>
              <th scope="col">용량</th>
              <th scope="col">CBT 백엔드</th>
              <th scope="col">현재 Generation / Era</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="d in (selectedAgent.tracked_disks || [])" :key="d.device + d.serial">
              <td><code>{{ d.device }}</code></td>
              <td><code>{{ d.serial }}</code></td>
              <td class="ui-num">{{ formatBytes(d.size_bytes) }}</td>
              <td><code>{{ d.cbt_backend || selectedAgent.cbt_backend }}</code></td>
              <td><code>{{ d.current_generation_id || '-' }}</code></td>
            </tr>
            <tr v-if="!(selectedAgent.tracked_disks || []).length">
              <td colspan="5" class="ui-empty-row">추적 중인 디스크 정보가 없습니다.</td>
            </tr>
          </tbody>
        </table>
      </div>
      <template #footer>
        <button type="button" class="ui-btn" @click="selectedAgent = null">닫기</button>
      </template>
    </ModalPopup>

    <!-- Drawer 4: Air-gapped Binary Catalog & SHA-256 -->
    <ModalPopup
      :open="showBinariesDrawer"
      size="lg"
      title="폐쇄망 Go Native Agent 정적 바이너리 패키지"
      @close="showBinariesDrawer = false"
    >
      <p class="metric-sub" style="margin-bottom: 0.85rem;">
        외부 인터넷 없이 Control Plane에서 원본 물리 서버로 직접 배포할 수 있는 정적 컴파일 바이너리(<code>CGO_ENABLED=0</code>)입니다.
      </p>
      <table aria-label="폐쇄망 Agent 바이너리 목록">
        <caption class="sr-only">파일명, OS 및 아키텍처, 용량, 지원 CBT 백엔드, SHA-256 및 다운로드</caption>
        <thead>
          <tr>
            <th scope="col">바이너리 파일명</th>
            <th scope="col">OS / Arch</th>
            <th scope="col">용량</th>
            <th scope="col">지원 CBT 백엔드</th>
            <th scope="col">SHA-256 체크섬</th>
            <th scope="col">다운로드</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="b in (binaryManifest.binaries || [])" :key="b.filename">
            <td><code>{{ b.filename }}</code></td>
            <td><strong>{{ b.os_type }}</strong> ({{ b.architecture }})</td>
            <td class="ui-num">{{ formatBytes(b.size_bytes) }}</td>
            <td>
              <div class="krds-badge-list">
                <span v-for="bk in (b.cbt_backends || [])" :key="bk" class="badge badge-info">{{ bk }}</span>
              </div>
            </td>
            <td><code style="font-size: 0.72rem;">{{ (b.sha256 || '').slice(0, 20) }}...</code></td>
            <td>
              <a
                v-if="b.available"
                :href="b.download_url"
                class="btn btn-sm btn-secondary"
                download
              >
                다운로드
              </a>
              <span v-else class="badge badge-danger">미빌드</span>
            </td>
          </tr>
        </tbody>
      </table>
      <template #footer>
        <button type="button" class="ui-btn" @click="showBinariesDrawer = false">닫기</button>
      </template>
    </ModalPopup>

    <!-- Drawer 5: Remote Script Execution & Agent Control Console -->
    <ModalPopup
      :open="Boolean(controllingAgent)"
      size="lg"
      :title="controllingAgent ? `Agent 원격 스크립트 실행 및 제어 — ${controllingAgent.source_hostname}` : 'Agent 원격 제어'"
      @close="controllingAgent = null"
    >
      <div v-if="controllingAgent">
        <div class="ui-tabs" role="tablist" aria-label="Agent 원격 제어 탭" style="margin-bottom: 1rem;">
          <button
            type="button"
            role="tab"
            class="ui-tab-btn"
            :class="{ 'is-active': controlTab === 'script' }"
            :aria-selected="controlTab === 'script'"
            @click="controlTab = 'script'"
          >
            스크립트 원격 실행 · 편집
          </button>
          <button
            type="button"
            role="tab"
            class="ui-tab-btn"
            :class="{ 'is-active': controlTab === 'control' }"
            :aria-selected="controlTab === 'control'"
            @click="controlTab = 'control'"
          >
            Agent 설정 · 재시작 · 업그레이드
          </button>
          <button
            type="button"
            role="tab"
            class="ui-tab-btn"
            :class="{ 'is-active': controlTab === 'history' }"
            :aria-selected="controlTab === 'history'"
            @click="controlTab = 'history'; loadAgentExecutions(controllingAgent.id)"
          >
            원격 실행 이력 ({{ agentExecutions.length }})
          </button>
        </div>

        <!-- Subtab 1: Remote Script Execution & Live Editing -->
        <div v-if="controlTab === 'script'">
          <form id="agent-exec-script-form" class="ui-form-rows" @submit.prevent="handleExecuteRemoteScript">
            <div class="ui-form-row">
              <label for="exec-script-select" class="ui-form-label">Automation Script 선택</label>
              <div class="ui-form-control">
                <select id="exec-script-select" v-model="scriptExecForm.script_key" @change="onSelectAutomationScript">
                  <option value="">직접 입력 (Custom Inline Script)</option>
                  <option
                    v-for="sc in matchingAutomationScripts"
                    :key="sc.script_key"
                    :value="sc.script_key"
                  >
                    [{{ sc.category }} · {{ sc.os_type }}] {{ sc.name }} ({{ sc.script_key }})
                  </option>
                </select>
              </div>
            </div>
            <div class="ui-form-row">
              <label for="exec-interpreter" class="ui-form-label">인터프리터</label>
              <div class="ui-form-control">
                <select id="exec-interpreter" v-model="scriptExecForm.interpreter">
                  <option value="bash">bash (Linux)</option>
                  <option value="sh">sh (POSIX)</option>
                  <option value="powershell">powershell (Windows)</option>
                </select>
              </div>
            </div>
            <div class="ui-form-row">
              <label for="exec-timeout" class="ui-form-label">실행 타임아웃 (초)</label>
              <div class="ui-form-control">
                <input id="exec-timeout" v-model.number="scriptExecForm.timeout_seconds" type="number" min="1" max="300" />
              </div>
            </div>
            <div class="ui-form-row">
              <label for="exec-content" class="ui-form-label"><span class="ui-required-mark">*</span>실행 스크립트 본문</label>
              <div class="ui-form-control">
                <textarea
                  id="exec-content"
                  v-model="scriptExecForm.content"
                  rows="8"
                  required
                  style="font-family: monospace; font-size: 0.8rem;"
                  placeholder="Agent gRPC를 통해 원본 서버에서 원격 실행할 스크립트를 입력하거나 수정하세요..."
                ></textarea>
              </div>
            </div>
            <div v-if="scriptExecForm.script_key" class="ui-form-row">
              <span class="ui-form-label">스크립트 레지스트리 반영</span>
              <div class="ui-form-control">
                <label for="exec-save-registry" class="ui-form-check-inline">
                  <input id="exec-save-registry" v-model="scriptExecForm.save_to_registry" type="checkbox" />
                  <span>수정한 내용을 Automation Scripts(<code>{{ scriptExecForm.script_key }}</code>)에 영구 저장</span>
                </label>
              </div>
            </div>
          </form>

          <div v-if="lastExecutionResult" class="card" style="margin-top: 1rem;">
            <div class="card-header">
              <span class="card-title">최근 원격 실행 결과 (<code>{{ lastExecutionResult.id }}</code>)</span>
              <div class="krds-badge-list">
                <span class="badge" :class="executionStatusBadge(lastExecutionResult.status)">
                  {{ lastExecutionResult.status }} (rc={{ lastExecutionResult.exit_code }})
                </span>
                <span class="badge badge-info">
                  {{ lastExecutionResult.dispatch_mode || 'POLL' }} · {{ lastExecutionResult.duration_ms }}ms
                </span>
              </div>
            </div>
            <pre class="code-block" style="white-space: pre-wrap; word-break: break-word;">{{ lastExecutionResult.stdout || (lastExecutionResult.status === 'QUEUED' ? '명령 큐에 안전하게 등록되었습니다. Agent의 다음 폴링 주기에서 자동 실행됩니다.' : '(출력 없음)') }}</pre>
            <div v-if="lastExecutionResult.stderr" style="margin-top: 0.5rem;">
              <div class="metric-sub">STDERR</div>
              <pre class="code-block" style="white-space: pre-wrap; word-break: break-word;">{{ lastExecutionResult.stderr }}</pre>
            </div>
          </div>
        </div>

        <!-- Subtab 2: Remote Agent Runtime Control -->
        <div v-else-if="controlTab === 'control'">
          <form id="agent-control-config-form" class="ui-form-rows" @submit.prevent="handleControlAction('update_config')">
            <div class="ui-form-row">
              <label for="ctrl-cbt-backend" class="ui-form-label">선호 CBT 백엔드 변경</label>
              <div class="ui-form-control">
                <select id="ctrl-cbt-backend" v-model="controlForm.preferred_cbt_backend">
                  <option value="auto">자동 최적 선택 (auto)</option>
                  <template v-if="controllingAgent.os_type === 'Linux'">
                    <option value="dm-era">dm-era (Priority 1)</option>
                    <option value="lvm_thin_delta">lvm_thin_delta (Priority 2)</option>
                    <option value="blksnap">blksnap (Priority 3)</option>
                  </template>
                  <template v-else>
                    <option value="windows_cbt_filter">windows_cbt_filter (Priority 1)</option>
                    <option value="vss_block_hash_diff">vss_block_hash_diff (Priority 2)</option>
                  </template>
                </select>
              </div>
            </div>
            <div class="ui-form-row">
              <label for="ctrl-hb-sec" class="ui-form-label">Heartbeat 주기 (초)</label>
              <div class="ui-form-control">
                <input id="ctrl-hb-sec" v-model.number="controlForm.heartbeat_interval_seconds" type="number" min="2" max="300" />
              </div>
            </div>
            <div class="ui-form-row">
              <label for="ctrl-log-level" class="ui-form-label">Agent 로그 레벨</label>
              <div class="ui-form-control">
                <select id="ctrl-log-level" v-model="controlForm.log_level">
                  <option value="INFO">INFO</option>
                  <option value="DEBUG">DEBUG</option>
                  <option value="WARN">WARN</option>
                  <option value="ERROR">ERROR</option>
                </select>
              </div>
            </div>
          </form>

          <div class="card" style="margin-top: 1rem;">
            <div class="card-header">
              <span class="card-title">Agent 라이프사이클 원격 제어</span>
            </div>
            <div class="krds-action-row" style="flex-wrap: wrap;">
              <button
                v-if="canManage"
                type="submit"
                form="agent-control-config-form"
                class="btn btn-sm"
                :disabled="executingRemote"
              >
                설정 즉시 적용 (Update Config)
              </button>
              <button
                v-if="canManage"
                type="button"
                class="btn btn-sm btn-secondary"
                :disabled="executingRemote"
                @click="handleControlAction('reload')"
              >
                런타임 리로드 (Reload)
              </button>
              <button
                v-if="canManage"
                type="button"
                class="btn btn-sm btn-secondary"
                :disabled="executingRemote"
                @click="handleControlAction('restart')"
              >
                Agent 재시작 (Restart)
              </button>
              <button
                v-if="canManage"
                type="button"
                class="btn btn-sm btn-secondary"
                :disabled="executingRemote"
                @click="handleControlAction('self_upgrade')"
              >
                폐쇄망 바이너리 업그레이드 (Self-Upgrade)
              </button>
            </div>
          </div>

          <div v-if="lastControlResult" class="card" style="margin-top: 1rem;">
            <div class="card-header">
              <span class="card-title">제어 명령 응답</span>
              <span class="badge badge-info">{{ lastControlResult.status }}</span>
            </div>
            <pre class="code-block" style="white-space: pre-wrap;">{{ lastControlResult.message }}</pre>
          </div>
        </div>

        <!-- Subtab 3: Execution & Control Audit History -->
        <div v-else>
          <div style="display: flex; justify-content: flex-end; margin-bottom: 0.6rem;">
            <button type="button" class="btn btn-sm btn-secondary" @click="loadAgentExecutions(controllingAgent.id)">
              큐 / 실행 이력 새로고침
            </button>
          </div>
          <table aria-label="Agent 원격 실행 이력">
            <caption class="sr-only">실행 시각, 유형, 스크립트/액션, 전달 방식 및 상태, 실행자, 출력 보기</caption>
            <thead>
              <tr>
                <SortableTh label="시각" field="created_at" :sort-state="executionSort" @sort="onSortExecutions" />
                <SortableTh label="유형" field="execution_type" :sort-state="executionSort" @sort="onSortExecutions" />
                <SortableTh label="스크립트 / 제어 액션" field="script_name" :sort-state="executionSort" @sort="onSortExecutions" />
                <SortableTh label="방식 / 결과" field="status" :sort-state="executionSort" @sort="onSortExecutions" />
                <SortableTh label="실행자" field="executed_by" :sort-state="executionSort" @sort="onSortExecutions" />
                <th scope="col">출력 보기</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="ex in sortedAgentExecutions" :key="ex.id">
                <td style="font-size: 0.76rem;">{{ (ex.created_at || '').slice(0, 19).replace('T', ' ') }}</td>
                <td><span class="badge" :class="ex.execution_type === 'SCRIPT' ? 'badge-purple' : 'badge-info'">{{ ex.execution_type }}</span></td>
                <td>
                  <strong>{{ ex.script_name || ex.action }}</strong>
                  <div class="metric-sub"><code>{{ ex.script_key || ex.action }}</code> ({{ ex.interpreter }})</div>
                </td>
                <td>
                  <div class="krds-badge-list">
                    <span class="badge badge-secondary">{{ ex.dispatch_mode || 'POLL' }}</span>
                    <span class="badge" :class="executionStatusBadge(ex.status)">
                      {{ ex.status }}<template v-if="ex.status !== 'QUEUED' && ex.status !== 'RUNNING'"> (rc={{ ex.exit_code }})</template>
                    </span>
                  </div>
                </td>
                <td><code>{{ ex.executed_by }}</code></td>
                <td>
                  <button type="button" class="btn btn-sm btn-secondary" @click="selectedExecutionLog = ex">
                    로그 보기
                  </button>
                </td>
              </tr>
              <tr v-if="agentExecutions.length === 0">
                <td colspan="6" class="ui-empty-row">원격 스크립트 실행 또는 제어 이력이 없습니다.</td>
              </tr>
            </tbody>
          </table>

          <div v-if="selectedExecutionLog" class="card" style="margin-top: 0.9rem;">
            <div class="card-header">
              <span class="card-title">실행 로그 상세 (<code>{{ selectedExecutionLog.id }}</code>)</span>
              <span class="badge" :class="selectedExecutionLog.live_grpc_used ? 'badge-info' : 'badge-secondary'">
                {{ selectedExecutionLog.live_grpc_used ? 'Live gRPC' : 'Simulated' }} · {{ selectedExecutionLog.duration_ms }}ms
              </span>
            </div>
            <pre class="code-block" style="white-space: pre-wrap; word-break: break-word;">{{ selectedExecutionLog.stdout || '(출력 없음)' }}</pre>
            <pre v-if="selectedExecutionLog.stderr" class="code-block" style="margin-top: 0.4rem; white-space: pre-wrap;">{{ selectedExecutionLog.stderr }}</pre>
          </div>
        </div>
      </div>

      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="controllingAgent = null">닫기</button>
        <button
          v-if="controlTab === 'script' && canManage"
          type="submit"
          form="agent-exec-script-form"
          class="ui-btn"
          :disabled="executingRemote"
        >
          {{ executingRemote ? '원격 실행 중...' : 'Agent로 원격 실행' }}
        </button>
      </template>
    </ModalPopup>

    <!-- Modal: Revoke Agent Confirmation (480x300 Delete Dialog) -->
    <ModalPopup
      :open="Boolean(revokingAgent)"
      variant="delete"
      title="Source Agent 연결 해제 확인"
      @close="revokingAgent = null"
    >
      <p v-if="revokingAgent">
        <strong>{{ revokingAgent.source_hostname }}</strong>의 Agent(<code>{{ revokingAgent.agent_name }}</code>) 연결을 해제하시겠습니까?<br />
        해제 시 원본 서버는 기존 Agentless(SSH/WinRM) 연결 방식으로 복귀합니다.
      </p>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="revokingAgent = null">취소</button>
        <button type="button" class="ui-btn btn-danger" @click="confirmRevokeAgent">연결 해제</button>
      </template>
    </ModalPopup>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { apiRequest, formatBytes, hasRole } from '../api'
import ModalPopup from './ModalPopup.vue'
import PaginationBar from './PaginationBar.vue'
import ActionIconButton from './ActionIconButton.vue'
import SortableTh from './SortableTh.vue'
import TableFilterBar from './TableFilterBar.vue'
import SearchableSelect from './SearchableSelect.vue'
import { filterItems, sortItems, toggleSort } from '../utils/tableSort'

const props = defineProps({
  sources: {
    type: Array,
    default: () => [],
  },
  controlPlaneBaseUrl: {
    type: String,
    default: 'http://localhost:8000',
  },
})

const emit = defineEmits(['notify', 'updated'])

const sourceQuickFilters = [
  { value: 'ALL', label: '전체' },
  { value: 'Linux', label: 'Linux' },
  { value: 'Windows', label: 'Windows' },
  { value: 'NO_AGENT', label: 'Agent 미설치' },
]

const sourceSelectOptions = computed(() =>
  (props.sources || []).map(s => ({
    value: s.id,
    label: s.hostname,
    sublabel: `${s.address || '-'} · ${s.os_type} · ${s.connection_method || '-'} · ${s.id}`,
    badge: s.os_type,
    badgeClass: s.os_type === 'Windows' ? 'badge-purple' : 'badge-info',
    groups: [s.os_type, !s.agent_id ? 'NO_AGENT' : 'HAS_AGENT'].filter(Boolean),
    searchText: `${s.hostname || ''} ${s.address || ''} ${s.os_type || ''} ${s.connection_method || ''} ${s.id || ''}`,
  }))
)

const PAGE_SIZE = 15
const agents = ref([])
const binaryManifest = ref({ version: '2.0.0-go-grpc', binaries: [] })
const agentSearch = ref('')
const selectedStatus = ref('ALL')
const agentsPage = ref(1)
const agentSort = reactive({ field: 'last_heartbeat', dir: 'desc' })
const executionSort = reactive({ field: 'created_at', dir: 'desc' })

const showDeployDrawer = ref(false)
const showTokenDrawer = ref(false)
const showBinariesDrawer = ref(false)
const selectedAgent = ref(null)
const controllingAgent = ref(null)
const controlTab = ref('script')
const automationScripts = ref([])
const agentExecutions = ref([])
const selectedExecutionLog = ref(null)
const lastExecutionResult = ref(null)
const lastControlResult = ref(null)
const executingRemote = ref(false)
const revokingAgent = ref(null)
const probePreferred = ref('auto')
const deploying = ref(false)
const deployOutput = ref('')
const issuedToken = ref(null)

const scriptExecForm = reactive({
  script_key: '',
  interpreter: 'bash',
  content: '',
  timeout_seconds: 60,
  save_to_registry: false,
})

const controlForm = reactive({
  preferred_cbt_backend: 'auto',
  heartbeat_interval_seconds: 15,
  log_level: 'INFO',
})

const deployForm = reactive({
  source_id: '',
  preferred_cbt_backend: 'auto',
  communication_mode: 'POLL',
  grpc_port: 50052,
  control_plane_url: props.controlPlaneBaseUrl,
  tls_enabled: false,
})

const tokenForm = reactive({
  source_id: '',
  preferred_cbt_backend: 'auto',
  communication_mode: 'POLL',
  ttl_minutes: 60,
  control_plane_url: props.controlPlaneBaseUrl,
})

const canManage = computed(() => hasRole('Migration Operator'))
const matchingAutomationScripts = computed(() => {
  if (!controllingAgent.value) return automationScripts.value
  const os = (controllingAgent.value.os_type || '').toLowerCase()
  return automationScripts.value.filter(
    s => s.enabled && (s.os_type.toLowerCase() === os || s.os_type.toLowerCase() === 'common')
  )
})
const onlineCount = computed(() => agents.value.filter(a => a.status === 'ONLINE').length)
const cbtActiveCount = computed(() => agents.value.filter(a => a.cbt_capable && a.cbt_status === 'ACTIVE').length)
const availableBinaries = computed(() => (binaryManifest.value.binaries || []).filter(b => b.available))

const statusFilterOptions = [
  { value: 'ALL', label: '전체 상태' },
  { value: 'ONLINE', label: 'ONLINE' },
  { value: 'DEGRADED', label: 'DEGRADED' },
  { value: 'OFFLINE', label: 'OFFLINE' },
]

const filteredAgents = computed(() => {
  const base = filterItems(agents.value, agentSearch.value, selectedStatus.value, 'status')
  return sortItems(base, agentSort.field, agentSort.dir)
})

const pagedAgents = computed(() => {
  const start = (agentsPage.value - 1) * PAGE_SIZE
  return filteredAgents.value.slice(start, start + PAGE_SIZE)
})

function onSortAgents(field) {
  toggleSort(agentSort, field)
  agentsPage.value = 1
}

const sortedAgentExecutions = computed(() =>
  sortItems(agentExecutions.value, executionSort.field, executionSort.dir)
)

function onSortExecutions(field) {
  toggleSort(executionSort, field)
}

function agentStatusBadge(status) {
  if (status === 'ONLINE') return 'badge-success'
  if (status === 'DEGRADED') return 'badge-warn'
  return 'badge-danger'
}

function cbtStatusBadge(status) {
  if (status === 'ACTIVE') return 'badge-success'
  if (status === 'STANDBY') return 'badge-info'
  if (status === 'CONTINUITY_LOST') return 'badge-danger'
  return 'badge-warn'
}

function executionStatusBadge(status) {
  if (status === 'SUCCEEDED') return 'badge-success'
  if (status === 'QUEUED') return 'badge-warn'
  if (status === 'RUNNING') return 'badge-info'
  return 'badge-danger'
}

async function loadAgents() {
  try {
    const [list, manifest] = await Promise.all([
      apiRequest('/agents'),
      apiRequest('/agents/binaries'),
    ])
    agents.value = list
    binaryManifest.value = manifest
    if (selectedAgent.value) {
      const updated = list.find(x => x.id === selectedAgent.value.id)
      if (updated) selectedAgent.value = updated
    }
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

function openDeployDrawer() {
  deployOutput.value = ''
  deployForm.control_plane_url = props.controlPlaneBaseUrl || 'http://localhost:8000'
  if (!deployForm.source_id && props.sources.length) {
    const noAgent = props.sources.find(s => !s.agent_id)
    deployForm.source_id = (noAgent || props.sources[0]).id
  }
  showDeployDrawer.value = true
}

function openTokenDrawer() {
  issuedToken.value = null
  tokenForm.control_plane_url = props.controlPlaneBaseUrl || 'http://localhost:8000'
  if (!tokenForm.source_id && props.sources.length) {
    tokenForm.source_id = props.sources[0].id
  }
  showTokenDrawer.value = true
}

function openDetailDrawer(agent) {
  selectedAgent.value = agent
  probePreferred.value = agent.cbt_backend || 'auto'
}

async function loadAutomationScripts() {
  try {
    automationScripts.value = await apiRequest('/scripts')
  } catch (_) {}
}

async function loadAgentExecutions(agentId) {
  try {
    agentExecutions.value = await apiRequest(`/agents/${agentId}/executions`)
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function openControlDrawer(agent) {
  controllingAgent.value = agent
  controlTab.value = 'script'
  lastExecutionResult.value = null
  lastControlResult.value = null
  selectedExecutionLog.value = null
  controlForm.preferred_cbt_backend = agent.cbt_backend || 'auto'
  controlForm.heartbeat_interval_seconds = 15
  controlForm.log_level = 'INFO'

  await Promise.all([loadAutomationScripts(), loadAgentExecutions(agent.id)])
  const defaultKey = agent.os_type === 'Windows' ? 'windows_cbt_probe' : 'linux_cbt_probe'
  const match = matchingAutomationScripts.value.find(s => s.script_key === defaultKey) || matchingAutomationScripts.value[0]
  if (match) {
    scriptExecForm.script_key = match.script_key
    scriptExecForm.interpreter = match.interpreter
    scriptExecForm.content = match.content
  } else {
    scriptExecForm.script_key = ''
    scriptExecForm.interpreter = agent.os_type === 'Windows' ? 'powershell' : 'bash'
    scriptExecForm.content = agent.os_type === 'Windows' ? 'Get-Disk | Format-Table -AutoSize' : 'uname -a && lsblk'
  }
  scriptExecForm.timeout_seconds = 60
  scriptExecForm.save_to_registry = false
}

function onSelectAutomationScript() {
  const sc = automationScripts.value.find(s => s.script_key === scriptExecForm.script_key)
  if (sc) {
    scriptExecForm.interpreter = sc.interpreter
    scriptExecForm.content = sc.content
  }
  scriptExecForm.save_to_registry = false
}

async function handleExecuteRemoteScript() {
  if (!controllingAgent.value) return
  executingRemote.value = true
  try {
    const res = await apiRequest(`/agents/${controllingAgent.value.id}/execute-script`, {
      method: 'POST',
      body: JSON.stringify({
        script_key: scriptExecForm.script_key || null,
        interpreter: scriptExecForm.interpreter,
        content: scriptExecForm.content,
        timeout_seconds: scriptExecForm.timeout_seconds,
        save_to_registry: scriptExecForm.save_to_registry,
      }),
    })
    lastExecutionResult.value = res.execution
    emit('notify', {
      message: res.queued
        ? `원격 스크립트가 POLL 큐(${res.execution.id})에 등록되었습니다. Agent가 다음 폴링 주기에서 자동 실행합니다.`
        : `원격 스크립트 실행 완료 (${res.execution.status}, ${res.dispatch_mode || 'POLL'}${res.saved_to_registry ? ', 스크립트 저장됨' : ''}).`,
      type: res.execution.status === 'FAILED' || res.execution.status === 'TIMEOUT' ? 'error' : 'success',
    })
    await Promise.all([loadAgents(), loadAgentExecutions(controllingAgent.value.id)])
    if (res.saved_to_registry) {
      await loadAutomationScripts()
    }
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    executingRemote.value = false
  }
}

async function handleControlAction(action) {
  if (!controllingAgent.value) return
  executingRemote.value = true
  try {
    const payload = {
      action,
      control_plane_url: props.controlPlaneBaseUrl || 'http://localhost:8000',
    }
    if (action === 'update_config') {
      payload.preferred_cbt_backend = controlForm.preferred_cbt_backend
      payload.heartbeat_interval_seconds = controlForm.heartbeat_interval_seconds
      payload.log_level = controlForm.log_level
    }
    const res = await apiRequest(`/agents/${controllingAgent.value.id}/control`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    lastControlResult.value = res.control
    if (res.agent) {
      controllingAgent.value = res.agent
    }
    emit('notify', {
      message: res.queued
        ? `Agent 제어 명령 '${action}'이 POLL 큐에 등록되었습니다. Agent의 다음 폴링에서 자동 반영됩니다.`
        : `Agent 원격 제어 '${action}' 완료 (${res.dispatch_mode || 'POLL'}).`,
      type: 'success',
    })
    await Promise.all([loadAgents(), loadAgentExecutions(controllingAgent.value.id)])
    emit('updated')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    executingRemote.value = false
  }
}

async function handleRemoteDeploy() {
  deploying.value = true
  deployOutput.value = ''
  try {
    const res = await apiRequest('/agents/deploy', {
      method: 'POST',
      body: JSON.stringify(deployForm),
    })
    deployOutput.value = res.output || '배포가 완료되었습니다.'
    emit('notify', {
      message: `Go Native Agent 원격 배포 완료 (활성 CBT: ${res.agent?.cbt_backend || 'auto'}).`,
      type: 'success',
    })
    await loadAgents()
    emit('updated')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    deploying.value = false
  }
}

async function handleIssueToken() {
  try {
    const res = await apiRequest('/agents/tokens', {
      method: 'POST',
      body: JSON.stringify(tokenForm),
    })
    issuedToken.value = res
    emit('notify', { message: `'${res.source_hostname}' 1회용 등록 토큰이 발급되었습니다.`, type: 'success' })
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function runProbeCBT(agent, preferred = 'auto') {
  try {
    const res = await apiRequest(`/agents/${agent.id}/probe-cbt`, {
      method: 'POST',
      body: JSON.stringify({ preferred_backend: preferred }),
    })
    emit('notify', {
      message: res.queued
        ? `CBT 재탐지(ProbeCBT)가 POLL 큐에 등록되었습니다. Agent 폴링 후 자동 갱신됩니다.`
        : `CBT 재탐지 완료: 활성 백엔드 '${res.agent.cbt_backend}' (${res.dispatch_mode || 'POLL'}).`,
      type: 'success',
    })
    await loadAgents()
    emit('updated')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function confirmRevokeAgent() {
  if (!revokingAgent.value) return
  try {
    const target = revokingAgent.value
    await apiRequest(`/agents/${target.id}`, { method: 'DELETE' })
    revokingAgent.value = null
    emit('notify', { message: `'${target.source_hostname}' Agent 연결이 해제되었습니다.`, type: 'success' })
    await loadAgents()
    emit('updated')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function copyText(text, label) {
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    }
    emit('notify', { message: `${label}이(가) 클립보드에 복사되었습니다.`, type: 'success' })
  } catch (_) {
    emit('notify', { message: `${label} 복사에 실패했습니다. 직접 선택해 복사해 주세요.`, type: 'warn' })
  }
}

onMounted(() => {
  loadAgents()
})
</script>
