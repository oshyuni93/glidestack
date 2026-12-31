<template>
  <LoginView v-if="!authState.isAuthenticated" @logged-in="onLoggedIn" />
  <div v-else class="layout" :class="{ 'is-collapsed': sidebarCollapsed }">
    <!-- Sidebar Navigation (Infinitystack UI Standard v3.0 Side Type) -->
    <aside class="sidebar" aria-label="주 메뉴">
      <div class="brand">
        <BrandLogo
          variant="sidebar"
          :collapsed="sidebarCollapsed"
          subtitle="P2V Migration • Infinitystack"
        />
      </div>
      <nav class="nav-list" aria-label="포털 기능 내비게이션">
        <button
          v-for="tab in navTabs"
          :key="tab.id"
          type="button"
          class="nav-btn"
          :class="{ active: activeTab === tab.id }"
          :title="tab.label"
          :aria-label="tab.label"
          :aria-current="activeTab === tab.id ? 'page' : undefined"
          @click="selectTab(tab.id)"
        >
          <span class="nav-btn-left">
            <MenuIcon :name="tab.icon" />
            <span v-if="!sidebarCollapsed" class="nav-label">{{ tab.label }}</span>
          </span>
          <span
            v-if="!sidebarCollapsed && tab.badge !== null"
            class="badge"
            :class="tab.badgeClass"
          >{{ tab.badge }}</span>
        </button>
      </nav>
      <div class="sidebar-toggle-row">
        <button
          type="button"
          class="ui-side-toggle"
          :aria-label="sidebarCollapsed ? '좌측 메뉴 펼치기' : '좌측 메뉴 접기'"
          :title="sidebarCollapsed ? '메뉴 펼치기' : '메뉴 접기'"
          @click="sidebarCollapsed = !sidebarCollapsed"
        >
          <MenuIcon :name="sidebarCollapsed ? 'chevron-right' : 'chevron-left'" />
        </button>
      </div>
    </aside>

    <!-- Main Content Area -->
    <div class="main-area">
      <!-- Topbar with Theme Select & User Profile Dropdown -->
      <header class="topbar">
        <div>
          <h2 style="font-size: 1.1rem; font-weight: 700;">{{ currentTabObj.title }}</h2>
          <p style="font-size: 0.78rem; color: var(--text-secondary);">{{ currentTabObj.subtitle }}</p>
        </div>
        <div class="topbar-actions">
          <div class="topbar-theme">
            <label for="topbar-theme-select" class="topbar-theme-label">테마</label>
            <div class="topbar-theme-select-wrap">
              <select
                id="topbar-theme-select"
                class="topbar-theme-select"
                :value="activeSkin"
                aria-label="테마 선택"
                @change="selectSkin($event.target.value)"
              >
                <option v-for="skin in availableSkins" :key="skin.id" :value="skin.id">
                  {{ skin.label }}
                </option>
              </select>
              <svg
                class="topbar-select-chevron"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
                focusable="false"
              >
                <path d="m4 6 4 4 4-4" />
              </svg>
            </div>
          </div>

          <button
            type="button"
            class="topbar-manual-btn"
            :class="{ 'is-active': activeTab === 'manual' }"
            :aria-current="activeTab === 'manual' ? 'page' : undefined"
            aria-label="사용자 매뉴얼 열기"
            @click="selectTab('manual')"
          >
            <svg
              class="topbar-manual-icon"
              viewBox="0 0 20 20"
              fill="none"
              stroke="currentColor"
              stroke-width="1.7"
              stroke-linecap="round"
              stroke-linejoin="round"
              aria-hidden="true"
              focusable="false"
            >
              <path d="M3.2 4.6A1.6 1.6 0 0 1 4.8 3h4.1A2.1 2.1 0 0 1 10 3.7 2.1 2.1 0 0 1 11.1 3h4.1a1.6 1.6 0 0 1 1.6 1.6v10.6a1.2 1.2 0 0 1-1.2 1.2h-4.3a1.8 1.8 0 0 0-1.3.6 1.8 1.8 0 0 0-1.3-.6H4.4a1.2 1.2 0 0 1-1.2-1.2V4.6Z" />
              <path d="M10 3.7v13.1" />
            </svg>
            <span>사용자 매뉴얼</span>
          </button>

          <div ref="userMenuRef" class="topbar-user-menu">
            <button
              type="button"
              class="topbar-user-trigger"
              :class="{ 'is-open': userMenuOpen }"
              aria-haspopup="menu"
              :aria-expanded="userMenuOpen"
              :aria-label="`${authState.displayName || authState.username} 사용자 메뉴`"
              @click="userMenuOpen = !userMenuOpen"
            >
              <span class="topbar-user-avatar" aria-hidden="true">{{ userAvatarInitial }}</span>
              <span class="topbar-user-text">
                <span class="topbar-user-name">{{ authState.displayName || authState.username }}</span>
                <span class="topbar-user-role">{{ userRoleShort }}</span>
              </span>
              <svg
                class="topbar-user-chevron"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
                focusable="false"
              >
                <path d="m4 6 4 4 4-4" />
              </svg>
            </button>

            <Transition name="ui-dropdown-fade">
              <div v-if="userMenuOpen" class="topbar-user-dropdown" role="menu" aria-label="사용자 계정 및 환경 메뉴">
                <div class="topbar-dropdown-header">
                  <div class="topbar-dropdown-identity">
                    <strong>{{ authState.displayName || authState.username }}</strong>
                    <code>{{ authState.username }}</code>
                  </div>
                  <div class="topbar-dropdown-badges">
                    <span
                      class="badge"
                      :class="settingsData.execution_mode === 'production' ? 'badge-danger' : 'badge-info'"
                    >
                      Mode: {{ settingsData.execution_mode?.toUpperCase() || 'SIMULATION' }}
                    </span>
                    <span v-for="r in authState.roles" :key="r" class="badge badge-purple">{{ r }}</span>
                  </div>
                </div>

                <div class="topbar-dropdown-list">
                  <button
                    type="button"
                    class="topbar-dropdown-item"
                    role="menuitem"
                    @click="openMyAccountFromMenu"
                  >
                    <svg class="topbar-dropdown-icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true" focusable="false">
                      <circle cx="10" cy="7" r="3.2" />
                      <path d="M4 16.5c.8-3 3.1-4.5 6-4.5s5.2 1.5 6 4.5" stroke-linecap="round" />
                    </svg>
                    <span>내 계정 / 비밀번호 관리</span>
                  </button>
                  <button
                    type="button"
                    class="topbar-dropdown-item"
                    role="menuitem"
                    @click="refreshFromMenu"
                  >
                    <svg class="topbar-dropdown-icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
                      <path d="M16 4v4.2h-4.2" />
                      <path d="M15.4 8.2A6 6 0 1 0 16 12.2" />
                    </svg>
                    <span>데이터 새로고침</span>
                  </button>
                </div>

                <div class="topbar-dropdown-divider"></div>

                <div class="topbar-dropdown-list">
                  <button
                    type="button"
                    class="topbar-dropdown-item is-danger"
                    role="menuitem"
                    @click="logoutFromMenu"
                  >
                    <svg class="topbar-dropdown-icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
                      <path d="M8 3.5H4.8A1.3 1.3 0 0 0 3.5 4.8v10.4a1.3 1.3 0 0 0 1.3 1.3H8" />
                      <path d="m12.8 6.5 3.7 3.5-3.7 3.5" />
                      <path d="M16.5 10H8" />
                    </svg>
                    <span>로그아웃</span>
                  </button>
                </div>
              </div>
            </Transition>
          </div>
        </div>
      </header>

      <main class="content">
        <!-- Notification Banner -->
        <div
          v-if="banner.message"
          class="toast-banner"
          :class="banner.type === 'error' ? 'badge-danger' : 'badge-success'"
        >
          <span>{{ banner.message }}</span>
          <button class="btn btn-sm btn-secondary" @click="banner.message = ''">Dismiss</button>
        </div>

        <!-- 1. DASHBOARD SCREEN (PRD Section 3.3.A & 16.1 — Pie Charts + Performance KPIs) -->
        <section v-if="activeTab === 'dashboard'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <!-- 6 Proportional Pie/Donut Charts (3x2 Grid) -->
          <div class="grid-3">
            <DashboardPieChart
              title="전체 원본 서버 (Linux / Windows)"
              :center-value="`${dashboard.total_source_servers || 0}대`"
              center-label="원본 서버"
              :segments="dashSourcePieSegments"
              :footer-text="`Linux ${dashboard.linux_sources || 0}대 • Windows ${dashboard.windows_sources || 0}대`"
            />

            <DashboardPieChart
              title="마이그레이션 Job 현황"
              :center-value="`${dashboard.active_jobs_count || 0}`"
              center-label="Active Jobs"
              :segments="dashJobPieSegments"
              :footer-text="`전체 ${jobs.length}건 • 완료 ${dashboard.completed_jobs_count || 0} • Cutover 대기 ${dashboard.cutover_pending_count || 0} • 실패 ${dashboard.failed_jobs_count || 0}`"
            />

            <DashboardPieChart
              title="Worker CPU / Memory"
              :center-value="`${Number(dashboard.worker_metrics?.cpu_usage_percent || 0).toFixed(1)}%`"
              center-label="CPU 사용률"
              :segments="dashWorkerCpuPieSegments"
              :badge="`${dashboard.worker_metrics?.worker_nodes_online || 0} Workers`"
              badge-class="badge-info"
              :footer-text="`RAM: ${dashboard.worker_metrics?.memory_used_gib || 0} / ${dashboard.worker_metrics?.memory_total_gib || 32} GiB (${workerRamPercent}%)`"
            />

            <DashboardPieChart
              title="Staging Storage 사용량"
              :center-value="`${Number(dashboard.worker_metrics?.staging_usage_percent || 0).toFixed(1)}%`"
              center-label="사용률"
              :segments="dashStagingPieSegments"
              :footer-text="`전체 ${dashboard.worker_metrics?.staging_total_gib || 1024} GiB 중 ${dashboard.worker_metrics?.staging_used_gib || 0} GiB 사용`"
            />

            <DashboardPieChart
              title="Snapshot COW 사용률"
              :center-value="`${Number(dashboard.snapshot_metrics?.avg_cow_usage_percent || 0).toFixed(1)}%`"
              center-label="COW 평균"
              :segments="dashCowPieSegments"
              :badge="(dashboard.snapshot_metrics?.overflow_snapshots || 0) > 0 ? `Overflow ${dashboard.snapshot_metrics.overflow_snapshots}` : '정상'"
              :badge-class="(dashboard.snapshot_metrics?.overflow_snapshots || 0) > 0 ? 'badge-danger' : 'badge-success'"
              :footer-text="`활성 Snapshot: ${dashboard.snapshot_metrics?.active_snapshots || 0}개 • Overflow: ${dashboard.snapshot_metrics?.overflow_snapshots || 0}개`"
            />

            <DashboardPieChart
              title="Infinitystack 리소스"
              :center-value="`${dashboard.target_vm_summary?.total || 0} VMs`"
              center-label="대상 VM"
              :segments="dashHarvesterPieSegments"
              :footer-text="`등록 이미지: ${dashboard.harvester_image_summary?.active || 0} • 격리검증 VM: ${dashboard.target_vm_summary?.running_isolated || 0} • 운영전환 VM: ${dashboard.target_vm_summary?.production_active || 0}`"
            />
          </div>

          <!-- 2 Real-time Throughput & Cumulative Replication KPI Cards -->
          <div class="grid-2">
            <div class="card kpi-strip-card">
              <div>
                <div style="font-size: 0.78rem; color: var(--text-secondary);">복제 성능 (Throughput / IOPS / 지연)</div>
                <div class="metric-value">{{ dashboard.replication_throughput_mbps || 0 }} MB/s</div>
              </div>
              <div class="kpi-strip-metrics">
                <div class="kpi-mini-stat">
                  <span class="kpi-mini-label">IOPS</span>
                  <span class="kpi-mini-val ui-num">{{ dashboard.replication_iops || 0 }}</span>
                </div>
                <div class="kpi-mini-stat">
                  <span class="kpi-mini-label">지연 (Latency)</span>
                  <span class="kpi-mini-val ui-num">{{ dashboard.replication_latency_ms || 0 }} ms</span>
                </div>
              </div>
            </div>

            <div class="card kpi-strip-card">
              <div>
                <div style="font-size: 0.78rem; color: var(--text-secondary);">누적 복제 데이터 (초기 / 증분 CBT)</div>
                <div class="metric-value">{{ formatBytes(dashboard.initial_replication_bytes) }}</div>
              </div>
              <div class="kpi-strip-metrics">
                <div class="kpi-mini-stat">
                  <span class="kpi-mini-label">증분 (CBT) 델타</span>
                  <span class="kpi-mini-val ui-num">{{ formatBytes(dashboard.incremental_replication_bytes) }}</span>
                </div>
                <div class="kpi-mini-stat">
                  <span class="kpi-mini-label">Online Agents</span>
                  <span class="kpi-mini-val ui-num">{{ dashboard.agent_summary?.online_agents || 0 }} / {{ dashboard.agent_summary?.total_agents || 0 }}</span>
                </div>
              </div>
            </div>
          </div>

          <!-- Image File Migration Summary Card -->
          <div class="card">
            <div class="card-header">
              <div>
                <span class="card-title">이미지 파일 마이그레이션 현황 (VHDX · VMDK · OVA · QCOW2)</span>
                <div style="font-size: 0.78rem; color: var(--text-secondary); margin-top: 0.15rem;">
                  전체 <strong class="ui-num">{{ dashboard.image_migration_summary?.total || 0 }}건</strong>
                  • 진행 중 <strong class="ui-num" style="color: var(--default-color);">{{ dashboard.image_migration_summary?.running || 0 }}건</strong>
                  • 완료 <strong class="ui-num" style="color: var(--success);">{{ dashboard.image_migration_summary?.completed || 0 }}건</strong>
                  • 실패 <strong class="ui-num" style="color: var(--danger);">{{ dashboard.image_migration_summary?.failed || 0 }}건</strong>
                  • 누적 이미지 용량 <strong class="ui-num">{{ formatBytes(dashboard.image_migration_summary?.total_source_bytes || 0) }}</strong>
                </div>
              </div>
              <button type="button" class="btn btn-sm btn-secondary" @click="selectTab('image-migration')">이미지 마이그레이션 보기</button>
            </div>
            <table aria-label="최근 이미지 파일 마이그레이션 현황">
              <caption class="sr-only">최근 이미지 파일 마이그레이션 작업 ID, 파일명, 포맷, 대상 VM, 단계, 진행률, 상태</caption>
              <thead>
                <tr>
                  <th scope="col">작업 ID / 파일</th>
                  <th scope="col">포맷 / 크기</th>
                  <th scope="col">대상 VM</th>
                  <th scope="col">현재 단계</th>
                  <th scope="col">진행률</th>
                  <th scope="col">상태</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="ij in (dashboard.image_migration_summary?.recent || [])" :key="ij.id">
                  <td><code>{{ ij.id }}</code> · {{ ij.source_filename }}</td>
                  <td><span class="badge badge-info">{{ (ij.source_format || '').toUpperCase() }}</span> {{ formatBytes(ij.source_size_bytes) }}</td>
                  <td><code>{{ ij.vm_name }}</code></td>
                  <td><code>{{ ij.current_stage }}</code></td>
                  <td class="ui-num">{{ Number(ij.progress || 0).toFixed(1) }}%</td>
                  <td><span class="badge" :class="stateBadgeClass(ij.state)">{{ ij.state }}</span></td>
                </tr>
                <tr v-if="!(dashboard.image_migration_summary?.recent || []).length">
                  <td colspan="6" class="ui-empty-row">등록된 이미지 파일 마이그레이션 작업이 없습니다.</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="grid-2">
            <div class="card">
              <div class="card-header">
                <span class="card-title">최근 마이그레이션 Job 진행 상태</span>
                <button class="btn btn-sm btn-secondary" @click="selectTab('jobs')">전체 Job 보기</button>
              </div>
              <TableFilterBar
                id-prefix="dash-jobs"
                v-model:query="filterMap.dashJobs.q"
                v-model:filter-value="filterMap.dashJobs.f"
                :filter-options="filterOptionSets.jobState"
                filter-label="Job 상태 필터"
                placeholder="Job ID, 원본 서버, 단계 검색..."
                label="최근 마이그레이션 Job 필터 검색"
                :total-count="jobs.length"
                :filtered-count="getFiltered(jobs, 'dashJobs').length"
                @change="pageMap.dashJobs = 1"
              />
              <table>
                <thead>
                  <tr>
                    <SortableTh label="Job ID" field="id" :sort-state="sortMap.dashJobs" @sort="onTableSort('dashJobs', $event)" />
                    <SortableTh label="원본 서버" field="source_hostname" :sort-state="sortMap.dashJobs" @sort="onTableSort('dashJobs', $event)" />
                    <SortableTh label="상태" field="state" :sort-state="sortMap.dashJobs" @sort="onTableSort('dashJobs', $event)" />
                    <SortableTh label="현재 단계" field="current_step" :sort-state="sortMap.dashJobs" @sort="onTableSort('dashJobs', $event)" />
                    <SortableTh label="진행률" field="progress" :sort-state="sortMap.dashJobs" @sort="onTableSort('dashJobs', $event)" />
                    <SortableTh label="총 경과시간" field="_elapsed_ms" :sort-state="sortMap.dashJobs" @sort="onTableSort('dashJobs', $event)" />
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="j in paginate(enrichedJobs, 'dashJobs')" :key="j.id">
                    <td><code>{{ j.id }}</code></td>
                    <td>{{ j.source_hostname }} ({{ j.source_os_type }})</td>
                    <td><span class="badge" :class="stateBadgeClass(j.state)">{{ j.state }}</span></td>
                    <td><code>{{ j.current_step }}</code></td>
                    <td>{{ j.progress }}%</td>
                    <td style="white-space: nowrap;" :title="formatJobElapsedTooltip(j)">
                      <strong>{{ formatJobElapsed(j) }}</strong>
                    </td>
                  </tr>
                  <tr v-if="getFiltered(enrichedJobs, 'dashJobs').length === 0">
                    <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 Job이 없습니다.</td>
                  </tr>
                </tbody>
              </table>
              <PaginationBar
                v-model="pageMap.dashJobs"
                :total-items="getFiltered(jobs, 'dashJobs').length"
                :page-size="DEFAULT_PAGE_SIZE"
                label="최근 마이그레이션 Job 목록 페이지 이동"
              />
            </div>

            <div class="card">
              <div class="card-header">
                <span class="card-title">원본 물리 서버 인벤토리 요약</span>
                <button class="btn btn-sm btn-secondary" @click="selectTab('sources')">서버 관리</button>
              </div>
              <TableFilterBar
                id-prefix="dash-sources"
                v-model:query="filterMap.dashSources.q"
                v-model:filter-value="filterMap.dashSources.f"
                :filter-options="filterOptionSets.osType"
                filter-label="OS 유형 필터"
                placeholder="Hostname, OS, 등급, 상태 검색..."
                label="원본 물리 서버 요약 필터 검색"
                :total-count="sources.length"
                :filtered-count="getFiltered(sources, 'dashSources').length"
                @change="pageMap.dashSources = 1"
              />
              <table>
                <thead>
                  <tr>
                    <SortableTh label="Hostname" field="hostname" :sort-state="sortMap.dashSources" @sort="onTableSort('dashSources', $event)" />
                    <SortableTh label="OS / Firmware" field="os_type" :sort-state="sortMap.dashSources" @sort="onTableSort('dashSources', $event)" />
                    <SortableTh label="지원 등급" field="support_grade" :sort-state="sortMap.dashSources" @sort="onTableSort('dashSources', $event)" />
                    <SortableTh label="Precheck" field="precheck_status" :sort-state="sortMap.dashSources" @sort="onTableSort('dashSources', $event)" />
                    <SortableTh label="상태" field="status" :sort-state="sortMap.dashSources" @sort="onTableSort('dashSources', $event)" />
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="s in paginate(sources, 'dashSources')" :key="s.id">
                    <td><strong>{{ s.hostname }}</strong></td>
                    <td>{{ s.os_type }} • {{ s.firmware_type }}/{{ s.partition_style }}</td>
                    <td><span class="badge" :class="gradeBadgeClass(s.support_grade)">{{ s.support_grade }}</span></td>
                    <td><span class="badge" :class="statusBadgeClass(s.precheck_status)">{{ s.precheck_status }}</span></td>
                    <td><span class="badge badge-info">{{ s.status }}</span></td>
                  </tr>
                  <tr v-if="getFiltered(sources, 'dashSources').length === 0">
                    <td colspan="5" class="ui-empty-row">검색 조건에 일치하는 원본 서버가 없습니다.</td>
                  </tr>
                </tbody>
              </table>
              <PaginationBar
                v-model="pageMap.dashSources"
                :total-items="getFiltered(sources, 'dashSources').length"
                :page-size="DEFAULT_PAGE_SIZE"
                label="원본 물리 서버 요약 목록 페이지 이동"
              />
            </div>
          </div>
        </section>

        <!-- 2. SOURCE SERVERS SCREEN (Inquiry-first + Register/Delete Pop-ups) -->
        <section v-if="activeTab === 'sources'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">등록된 원본 서버 목록 ({{ sources.length }}대)</span>
              <button type="button" class="btn btn-sm" @click="openCreateSourceModal">+ 원본 서버 등록</button>
            </div>
            <TableFilterBar
              id-prefix="sources"
              v-model:query="filterMap.sources.q"
              v-model:filter-value="filterMap.sources.f"
              :filter-options="filterOptionSets.osType"
              filter-label="OS 유형 필터"
              placeholder="ID, Hostname, IP, OS, Snapshot, Precheck 검색..."
              label="원본 서버 목록 필터 검색"
              :total-count="sources.length"
              :filtered-count="getFiltered(sources, 'sources').length"
              @change="pageMap.sources = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="ID" field="id" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <SortableTh label="Hostname / IP" field="hostname" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <SortableTh label="OS 버전" field="os_version" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <SortableTh label="Firmware / 파티션" field="firmware_type" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <SortableTh label="내부 디스크 (전체)" field="total_internal_bytes" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <SortableTh label="Snapshot / CBT" field="snapshot_mechanism" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <SortableTh label="Precheck" field="precheck_status" :sort-state="sortMap.sources" @sort="onTableSort('sources', $event)" />
                  <th scope="col" class="ui-col-actions">작업</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="s in paginate(sources, 'sources')" :key="s.id">
                  <td><code>{{ s.id }}</code></td>
                  <td>
                    <strong>{{ s.hostname }}</strong>
                    <div style="font-size: 0.75rem; color: var(--text-secondary);">{{ s.address }}:{{ s.port }} ({{ s.connection_method }})</div>
                  </td>
                  <td>
                    {{ s.os_version }}
                    <div><span class="badge" :class="gradeBadgeClass(s.support_grade)">{{ s.support_grade }}</span></div>
                  </td>
                  <td>{{ s.firmware_type }} / {{ s.partition_style }}</td>
                  <td>{{ s.internal_disk_count }}개 ({{ formatBytes(s.total_internal_bytes) }}) / 총 {{ s.total_disk_count }}개</td>
                  <td>
                    <div>Snap: <code>{{ s.snapshot_mechanism }}</code></div>
                    <div style="font-size: 0.74rem; color: var(--text-secondary);">CBT: {{ s.cbt_capable ? 'Verified' : 'Unsupported' }}</div>
                  </td>
                  <td><span class="badge" :class="statusBadgeClass(s.precheck_status)">{{ s.precheck_status }}</span></td>
                  <td class="ui-col-actions">
                    <div class="ui-action-icons">
                      <ActionIconButton
                        icon="connect"
                        variant="secondary"
                        tooltip="연결 테스트"
                        :aria-label="`${s.hostname} 연결 테스트`"
                        @click="testSourceConnection(s.id)"
                      />
                      <ActionIconButton
                        icon="scan"
                        variant="primary"
                        tooltip="Discovery 실행"
                        :aria-label="`${s.hostname} Discovery 실행`"
                        @click="triggerDiscovery(s.id)"
                      />
                      <ActionIconButton
                        icon="view"
                        variant="secondary"
                        tooltip="상세 디스크 조회"
                        :aria-label="`${s.hostname} 상세 디스크 조회`"
                        @click="inspectDiscovery(s.id)"
                      />
                      <ActionIconButton
                        icon="edit"
                        variant="secondary"
                        tooltip="원본 서버 수정"
                        :aria-label="`${s.hostname} 원본 서버 수정`"
                        @click="openEditSourceModal(s)"
                      />
                      <ActionIconButton
                        icon="delete"
                        variant="danger"
                        tooltip="원본 서버 삭제"
                        :aria-label="`${s.hostname} 원본 서버 삭제`"
                        @click="deletingSource = s"
                      />
                    </div>
                  </td>
                </tr>
                <tr v-if="getFiltered(sources, 'sources').length === 0">
                  <td colspan="8" class="ui-empty-row">검색 조건에 일치하는 원본 서버가 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.sources"
              :total-items="getFiltered(sources, 'sources').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="등록된 원본 서버 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 3. DISCOVERY SCREEN (PRD Section 6) -->
        <section v-if="activeTab === 'discovery'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">원본 서버 Discovery 상세 조회 (내부 디스크만 포함, 외부 SAN/NAS 자동 제외)</span>
              <div style="display: flex; gap: 0.6rem; align-items: center;">
                <SearchableSelect
                  id="discovery-source-select"
                  v-model="selectedSourceId"
                  :options="sourceSelectOptions"
                  :quick-filters="sourceQuickFilters"
                  aria-label="Discovery 대상 서버 선택"
                  placeholder="원본 서버 선택"
                  search-placeholder="호스트명, IP, OS, Precheck, ID 검색..."
                  width="360px"
                  @change="loadSourceDisksAndPrecheck"
                />
                <button type="button" class="btn btn-sm btn-secondary" @click="openScripts('DISCOVERY')">Discovery 스크립트 보기/수정</button>
                <button class="btn btn-sm" @click="triggerDiscovery(selectedSourceId)">Discovery 재수집</button>
              </div>
            </div>

            <div v-if="currentSourceObj" class="grid-4" style="margin-bottom: 1rem;">
              <div class="step-box">
                <div style="color: var(--text-secondary);">OS & 아키텍처</div>
                <strong>{{ currentSourceObj.os_version }}</strong>
                <div>Arch: {{ currentSourceObj.architecture }} | Grade: {{ currentSourceObj.support_grade }}</div>
              </div>
              <div class="step-box">
                <div style="color: var(--text-secondary);">CPU / Memory</div>
                <strong>{{ currentSourceObj.cpu_cores }} Cores ({{ currentSourceObj.cpu_threads }} Threads)</strong>
                <div>RAM: {{ formatBytes(currentSourceObj.memory_bytes) }}</div>
              </div>
              <div class="step-box">
                <div style="color: var(--text-secondary);">부팅 Firmware / 파티션</div>
                <strong>{{ currentSourceObj.firmware_type }} / {{ currentSourceObj.partition_style }}</strong>
                <div>Bootloader: {{ currentSourceObj.bootloader }}</div>
              </div>
              <div class="step-box">
                <div style="color: var(--text-secondary);">암호화 및 CBT 메커니즘</div>
                <strong>암호화: {{ currentSourceObj.encryption_type }}</strong>
                <div>CBT: {{ currentSourceObj.cbt_mechanism }}</div>
              </div>
            </div>

            <h4 style="margin-bottom: 0.6rem; font-size: 0.9rem;">디스크 및 파티션 구성 (WWN / Serial / Device UUID 식별)</h4>
            <TableFilterBar
              id-prefix="source-disks"
              v-model:query="filterMap.sourceDisks.q"
              v-model:filter-value="filterMap.sourceDisks.f"
              :filter-options="filterOptionSets.diskScope"
              filter-label="디스크 내부/외부 구분 필터"
              placeholder="Device, Model, Serial, WWN, 마운트, 파일시스템 검색..."
              label="디스크 및 파티션 목록 필터 검색"
              :total-count="sourceDisks.length"
              :filtered-count="getFiltered(sourceDisks, 'sourceDisks').length"
              @change="pageMap.sourceDisks = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="Device" field="device" :sort-state="sortMap.sourceDisks" @sort="onTableSort('sourceDisks', $event)" />
                  <SortableTh label="Model / Serial / WWN" field="model" :sort-state="sortMap.sourceDisks" @sort="onTableSort('sourceDisks', $event)" />
                  <SortableTh label="크기 (사용량)" field="size_bytes" :sort-state="sortMap.sourceDisks" @sort="onTableSort('sourceDisks', $event)" />
                  <SortableTh label="구분 (내부/외부)" field="is_internal" :sort-state="sortMap.sourceDisks" @sort="onTableSort('sourceDisks', $event)" />
                  <SortableTh label="레이아웃 / 암호화" field="storage_layout" :sort-state="sortMap.sourceDisks" @sort="onTableSort('sourceDisks', $event)" />
                  <SortableTh label="파티션 및 파일시스템 UUID" field="partitions.length" :sort-state="sortMap.sourceDisks" @sort="onTableSort('sourceDisks', $event)" />
                </tr>
              </thead>
              <tbody>
                <tr v-for="d in paginate(sourceDisks, 'sourceDisks')" :key="d.id">
                  <td>
                    <code>{{ d.device }}</code>
                    <div v-if="d.is_boot_disk"><span class="badge badge-info">Boot Disk</span></div>
                  </td>
                  <td>
                    <div><strong>{{ d.model }}</strong></div>
                    <div style="font-size: 0.75rem; color: var(--text-secondary);">Serial: <code>{{ d.serial }}</code> | WWN: <code>{{ d.wwn }}</code></div>
                  </td>
                  <td>{{ formatBytes(d.size_bytes) }} ({{ formatBytes(d.used_bytes) }})</td>
                  <td>
                    <span class="badge" :class="d.is_internal ? 'badge-success' : 'badge-warn'">
                      {{ d.is_internal ? 'Internal (마이그레이션 대상)' : 'External SAN/LUN (범위 제외)' }}
                    </span>
                  </td>
                  <td>{{ d.partition_table }} / {{ d.storage_layout }} / {{ d.encryption }}</td>
                  <td>
                    <div v-for="p in d.partitions" :key="p.id" style="font-size: 0.76rem; margin-bottom: 0.2rem;">
                      <code>{{ p.name }}</code> ({{ p.fs_type }}, {{ formatBytes(p.size_bytes) }}) → <strong>{{ p.mountpoint || 'raw' }}</strong> [UUID: <code>{{ p.fs_uuid }}</code>]
                    </div>
                    <div v-if="!d.partitions?.length" style="font-size: 0.75rem; color: var(--text-secondary);">외부 스토리지 제외됨</div>
                  </td>
                </tr>
                <tr v-if="getFiltered(sourceDisks, 'sourceDisks').length === 0">
                  <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 디스크가 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.sourceDisks"
              :total-items="getFiltered(sourceDisks, 'sourceDisks').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="디스크 및 파티션 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 4. PRECHECK SCREEN -->
        <section v-if="activeTab === 'precheck'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">사전 호환성 및 Snapshot/CBT 검증 (Precheck)</span>
              <div style="display: flex; gap: 0.6rem; align-items: center;">
                <SearchableSelect
                  id="precheck-source-select"
                  v-model="selectedSourceId"
                  :options="sourceSelectOptions"
                  :quick-filters="sourceQuickFilters"
                  aria-label="Precheck 대상 서버 선택"
                  placeholder="원본 서버 선택"
                  search-placeholder="호스트명, IP, OS, Precheck, ID 검색..."
                  width="360px"
                  @change="loadSourceDisksAndPrecheck"
                />
                <button type="button" class="btn btn-sm btn-secondary" @click="openScripts('PRECHECK')">Precheck 스크립트 보기/수정</button>
              </div>
            </div>

            <div v-if="precheckData.precheck_report" style="display: flex; flex-direction: column; gap: 0.85rem;">
              <div style="display: flex; gap: 1rem; align-items: center;">
                <span>종합 판정:</span>
                <span class="badge" :class="statusBadgeClass(precheckData.precheck_status)">{{ precheckData.precheck_status }}</span>
                <span>증분 복제(CBT) 가능 여부:</span>
                <span class="badge" :class="precheckData.cbt_capable ? 'badge-success' : 'badge-warn'">
                  {{ precheckData.cbt_capable ? 'Supported (검증된 변경 블록 추적)' : 'Unsupported (초기 복제만 지원 / Cutover 시 전체 재복제 필요)' }}
                </span>
              </div>

              <TableFilterBar
                id-prefix="precheck-checks"
                v-model:query="filterMap.precheckChecks.q"
                v-model:filter-value="filterMap.precheckChecks.f"
                :filter-options="filterOptionSets.checkStatus"
                filter-label="사전 검증 결과 필터"
                placeholder="검증 항목, 상세 근거 및 정책 검색..."
                label="사전 검증 항목 필터 검색"
                :total-count="(precheckData.precheck_report.checks || []).length"
                :filtered-count="getFiltered(precheckData.precheck_report.checks || [], 'precheckChecks').length"
                @change="pageMap.precheckChecks = 1"
              />

              <table>
                <thead>
                  <tr>
                    <SortableTh label="검증 항목" field="check" :sort-state="sortMap.precheckChecks" @sort="onTableSort('precheckChecks', $event)" />
                    <SortableTh label="결과" field="status" :sort-state="sortMap.precheckChecks" @sort="onTableSort('precheckChecks', $event)" />
                    <SortableTh label="상세 근거 및 PRD 정책" field="detail" :sort-state="sortMap.precheckChecks" @sort="onTableSort('precheckChecks', $event)" />
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(chk, idx) in paginate(precheckData.precheck_report.checks || [], 'precheckChecks')" :key="idx">
                    <td><code>{{ chk.check }}</code></td>
                    <td><span class="badge" :class="statusBadgeClass(chk.status)">{{ chk.status }}</span></td>
                    <td>{{ chk.detail }}</td>
                  </tr>
                  <tr v-if="getFiltered(precheckData.precheck_report.checks || [], 'precheckChecks').length === 0">
                    <td colspan="3" class="ui-empty-row">검색 조건에 일치하는 사전 검증 항목이 없습니다.</td>
                  </tr>
                </tbody>
              </table>
              <PaginationBar
                v-model="pageMap.precheckChecks"
                :total-items="getFiltered(precheckData.precheck_report.checks || [], 'precheckChecks').length"
                :page-size="DEFAULT_PAGE_SIZE"
                label="사전 검증 항목 목록 페이지 이동"
              />
            </div>
          </div>
        </section>

        <!-- 5. MIGRATION WIZARD SCREEN (Inquiry-first + Create Plan Pop-up) -->
        <section v-if="activeTab === 'wizard'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">등록된 Migration Plans ({{ plans.length }}건)</span>
              <button type="button" class="btn btn-sm" @click="openCreatePlanModal">+ Migration Plan 등록</button>
            </div>
            <TableFilterBar
              id-prefix="plans"
              v-model:query="filterMap.plans.q"
              v-model:filter-value="filterMap.plans.f"
              :filter-options="filterOptionSets.planStatus"
              filter-label="Plan 상태 필터"
              placeholder="Plan ID, 이름, 원본 서버, 대상 VM, 정책 검색..."
              label="Migration Plans 목록 필터 검색"
              :total-count="plans.length"
              :filtered-count="getFiltered(plans, 'plans').length"
              @change="pageMap.plans = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="Plan ID" field="id" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="이름" field="name" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="원본 서버" field="source_id" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="대상 Harvester VM" field="target.vm_name" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="일관성 / 증분 정책" field="consistency_policy.required_level" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="Precheck" field="precheck_status" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="상태" field="status" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <SortableTh label="Job 실행 / 총 경과시간" field="_elapsed_ms" :sort-state="sortMap.plans" @sort="onTableSort('plans', $event)" />
                  <th scope="col" class="ui-col-actions">작업</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="p in paginate(enrichedPlans, 'plans')" :key="p.id">
                  <td>
                    <code>{{ p.id }}</code>
                    <div style="font-size: 0.72rem; color: var(--text-secondary);">v{{ p.version || 1 }} • <code>{{ (p.spec_hash || '').slice(0, 10) }}</code></div>
                  </td>
                  <td><strong>{{ p.name }}</strong></td>
                  <td><code>{{ p.source_id }}</code></td>
                  <td>
                    <div><code>{{ p.target?.vm_name }}</code> ({{ p.target?.cpu }}C / {{ p.target?.memory_gib }}GiB / {{ p.target?.firmware }})</div>
                    <div style="font-size: 0.72rem; color: var(--text-secondary);">
                      API: <code>{{ getHarvesterClusterLabel(p.target?.cluster_id) }}</code> • NS: <code>{{ p.target?.namespace || 'default' }}</code>
                    </div>
                    <div style="font-size: 0.72rem; color: var(--text-secondary);">
                      SC: <code>{{ p.target?.storage_class || 'harvester-longhorn' }}</code> • Net: <code>{{ p.target?.network_name || 'management' }}</code> • NIC: <code>{{ p.target?.nic_model || 'virtio' }}</code>
                    </div>
                    <div v-if="(p.target?.ssh_key_names || []).length" style="font-size: 0.72rem; color: var(--text-secondary);">
                      SSH Key: <code>{{ p.target.ssh_key_names.join(', ') }}</code>
                    </div>
                  </td>
                  <td>
                    <div>{{ p.consistency_policy?.required_level }}</div>
                    <div style="font-size: 0.74rem; color: var(--text-secondary);">
                      Incremental: {{ p.replication_policy?.incremental_copy }} • Mode: <code>{{ p.replication_policy?.replication_mode || 'auto' }}</code>
                    </div>
                    <div style="font-size: 0.72rem; margin-top: 0.15rem;">
                      <span
                        class="badge"
                        :class="(p.replication_policy?.cutover_mode || 'direct') === 'two_stage' ? 'badge-warn' : 'badge-info'"
                      >
                        {{ (p.replication_policy?.cutover_mode || 'direct') === 'two_stage' ? '2-Stage (Final 재동기화·교체)' : 'Direct 1-Pass (단일 전환)' }}
                      </span>
                    </div>
                  </td>
                  <td>
                    <span class="badge" :class="statusBadgeClass(p.precheck_status)">{{ p.precheck_status }}</span>
                    <div v-if="p.precheck_details?.issues?.length" style="font-size: 0.73rem; color: var(--alert-danger-color); margin-top: 0.2rem;">
                      {{ p.precheck_details.issues[0] }}
                    </div>
                  </td>
                  <td><span class="badge badge-info">{{ p.status }}</span></td>
                  <td style="white-space: nowrap;">
                    <template v-if="p._latest_job">
                      <div style="display: flex; align-items: center; gap: 0.35rem;">
                        <button
                          type="button"
                          class="btn btn-sm btn-secondary"
                          style="padding: 0.1rem 0.4rem; font-size: 0.72rem;"
                          @click="openJobFromPlan(p._latest_job.id)"
                        >
                          <code>{{ p._latest_job.id }}</code>
                        </button>
                        <span class="badge" :class="stateBadgeClass(p._latest_job.state)">
                          {{ p._latest_job.state }} ({{ p._latest_job.progress }}%)
                        </span>
                      </div>
                      <div
                        style="font-size: 0.74rem; color: var(--text-secondary); margin-top: 0.2rem;"
                        :title="formatJobElapsedTooltip(p._latest_job)"
                      >
                        총 경과시간: <strong style="color: var(--font-color);">{{ formatJobElapsed(p._latest_job) }}</strong>
                      </div>
                    </template>
                    <span v-else style="font-size: 0.76rem; color: var(--text-secondary);">미실행 (—)</span>
                  </td>
                  <td class="ui-col-actions">
                    <div class="ui-action-icons">
                      <ActionIconButton
                        icon="precheck"
                        variant="secondary"
                        tooltip="사전검증 실행"
                        :aria-label="`${p.name} 사전검증 실행`"
                        @click="runPlanPrecheck(p.id)"
                      />
                      <ActionIconButton
                        icon="edit"
                        variant="secondary"
                        tooltip="계획 수정"
                        :aria-label="`${p.name} 계획 수정`"
                        @click="openEditPlanModal(p)"
                      />
                      <ActionIconButton
                        icon="play"
                        variant="success"
                        :disabled="p.status === 'BLOCKED' || Boolean(activeJobForPlan(p)) || executingPlanId === p.id"
                        :tooltip="planExecuteTooltip(p)"
                        :aria-label="`${p.name} Job 실행 (Outbox 발행)`"
                        @click="executeMigrationPlan(p.id)"
                      />
                      <ActionIconButton
                        icon="delete"
                        variant="danger"
                        tooltip="계획 삭제"
                        :aria-label="`${p.name} 계획 삭제`"
                        @click="deletingPlan = p"
                      />
                    </div>
                  </td>
                </tr>
                <tr v-if="getFiltered(enrichedPlans, 'plans').length === 0">
                  <td colspan="9" class="ui-empty-row">검색 조건에 일치하는 Migration Plan이 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.plans"
              :total-items="getFiltered(plans, 'plans').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="등록된 Migration Plans 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 6. MIGRATION JOBS SCREEN (PRD Section 12 & 16.2) -->
        <section v-if="activeTab === 'jobs'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">Migration Jobs 오케스트레이션 (16단계 파이프라인, Guest Adaptation, Checkpoint/Resume, 구조화 로그)</span>
              <div style="display: flex; gap: 0.6rem; align-items: center;">
                <SearchableSelect
                  id="jobs-select"
                  v-model="selectedJobId"
                  :options="jobSelectOptions"
                  :quick-filters="jobQuickFilters"
                  aria-label="Migration Job 선택"
                  placeholder="Migration Job 선택"
                  search-placeholder="호스트명, Job ID, 상태, 단계 검색..."
                  width="380px"
                  @change="loadJobDetails"
                />
                <button type="button" class="btn btn-sm btn-secondary" @click="selectTab('adaptation')">Adaptation Report</button>
                <button type="button" class="btn btn-sm btn-secondary" @click="openScripts('MIGRATION')">Migration 스크립트</button>
              </div>
            </div>

            <div v-if="currentJobObj" style="display: flex; flex-direction: column; gap: 1rem;">
              <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.75rem;">
                <div style="display: flex; gap: 0.65rem; align-items: center; flex-wrap: wrap;">
                  <span class="badge" :class="stateBadgeClass(currentJobObj.state)">{{ currentJobObj.state }}</span>
                  <span>현재 단계: <code>{{ currentJobObj.current_step }}</code> ({{ currentJobObj.progress }}%)</span>
                  <span :title="formatJobElapsedTooltip(currentJobObj)">
                    총 경과시간: <strong>{{ formatJobElapsed(currentJobObj) }}</strong>
                  </span>
                  <span>Verified: <strong>{{ formatBytes(currentJobObj.verified_bytes) }}</strong></span>
                  <span>Epoch: <code>{{ currentJobObj.lease_epoch || 0 }}</code></span>
                  <span>Trace ID: <code>{{ currentJobObj.trace_id }}</code></span>
                  <span>Retry: {{ currentJobObj.retry_count }}/{{ currentJobObj.max_retries }}</span>
                </div>
                <div style="display: flex; gap: 0.45rem; flex-wrap: wrap;">
                  <button type="button" class="btn btn-sm btn-warning" @click="jobAction('pause')">일시 중지 (Pause)</button>
                  <button type="button" class="btn btn-sm btn-success" @click="jobAction('resume')">Checkpoint 재개 (Resume)</button>
                  <button type="button" class="btn btn-sm btn-secondary" @click="jobAction('retry')">재시도 (Retry)</button>
                  <button type="button" class="btn btn-sm btn-danger" @click="jobAction('cancel')">작업 취소 (Cancel)</button>
                  <button
                    type="button"
                    class="btn btn-sm btn-danger"
                    :disabled="['QUEUED', 'PREFLIGHT', 'RUNNING', 'CUTOVER_RUNNING'].includes(currentJobObj.state)"
                    :title="['QUEUED', 'PREFLIGHT', 'RUNNING', 'CUTOVER_RUNNING'].includes(currentJobObj.state) ? '실행 중인 작업은 먼저 취소(Cancel) 후 삭제하세요' : '현재 Job 및 관련 임시 리소스 삭제'"
                    @click="openDeleteJobModal(currentJobObj)"
                  >
                    작업 삭제 (Delete)
                  </button>
                  <button
                    v-if="currentJobObj.state === 'CUTOVER_PENDING'"
                    type="button"
                    class="btn btn-sm"
                    @click="selectTab('cutover')"
                  >
                    Cutover 전환 화면으로 이동 →
                  </button>
                </div>
              </div>

              <div
                v-if="currentJobObj.error_code"
                class="card"
                style="border-left: 4px solid var(--alert-danger-color); background: var(--box-bg-color); padding: 0.85rem;"
                role="alert"
              >
                <div style="display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; margin-bottom: 0.3rem;">
                  <span class="badge badge-danger">{{ currentJobObj.error_code }}</span>
                  <span class="badge" :class="currentJobObj.is_retryable ? 'badge-warn' : 'badge-danger'">
                    {{ currentJobObj.is_retryable ? 'Retryable' : 'Non-Retryable (조치 필요)' }}
                  </span>
                  <span style="font-size: 0.78rem;">Phase: <code>{{ currentJobObj.current_step }}</code> • Correlation: <code>{{ currentJobObj.trace_id }}</code></span>
                </div>
                <div style="font-size: 0.84rem; margin-bottom: 0.25rem;">{{ currentJobObj.error_message }}</div>
                <div v-if="currentJobObj.error_remediation" style="font-size: 0.82rem; color: var(--alert-danger-color);">
                  <strong>권장 조치 (Remediation):</strong> {{ currentJobObj.error_remediation }}
                </div>
                <div
                  v-if="currentJobObj.error_code === 'RESOURCE_OWNERSHIP_CONFLICT'"
                  style="display: flex; gap: 0.5rem; flex-wrap: wrap; margin-top: 0.7rem; padding-top: 0.65rem; border-top: 1px solid var(--border-color);"
                >
                  <button
                    type="button"
                    class="btn btn-sm btn-danger"
                    :disabled="isResolvingConflict"
                    @click="resolveJobOwnershipConflict('delete_conflicting')"
                  >
                    {{ isResolvingConflict ? '조치 실행 중...' : '충돌 Harvester 리소스 삭제 후 재개 (운영자 승인)' }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-sm btn-secondary"
                    :disabled="isResolvingConflict"
                    @click="resolveJobOwnershipConflict('rename_and_resume')"
                  >
                    {{ isResolvingConflict ? '조치 실행 중...' : '고유 이미지 이름으로 변경 후 재개 (기존 리소스 보존)' }}
                  </button>
                </div>
              </div>

              <!-- Live Pipeline Stage Progress Bar & Throughput -->
              <div
                v-if="currentLiveTransfer"
                class="live-transfer-panel"
                role="status"
                aria-live="polite"
              >
                <div class="live-transfer-header">
                  <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;">
                    <span class="badge badge-info">{{ currentLiveTransfer.step }}</span>
                    <strong>{{ formatLiveTransferStage(currentLiveTransfer.sub_stage) }}</strong>
                    <span v-if="currentLiveTransfer.disk_id" style="font-size: 0.78rem; color: var(--text-secondary);">
                      디스크 {{ currentLiveTransfer.disk_index }}/{{ currentLiveTransfer.disk_count }}
                      (<code>{{ currentLiveTransfer.disk_id }}</code>)
                    </span>
                  </div>
                  <div style="display: flex; align-items: center; gap: 0.85rem; flex-wrap: wrap; font-size: 0.82rem;">
                    <span v-if="Number(currentLiveTransfer.total_bytes || 0) > 0">
                      처리량:
                      <strong>{{ formatBytes(currentLiveTransfer.transferred_bytes) }}</strong>
                      / {{ formatBytes(currentLiveTransfer.total_bytes) }}
                      (<strong>{{ Number(currentLiveTransfer.percent || 0).toFixed(1) }}%</strong>)
                    </span>
                    <span v-else>
                      진행률:
                      <strong>{{ Number(currentLiveTransfer.percent || 0).toFixed(1) }}%</strong>
                    </span>
                    <span v-if="Number(currentLiveTransfer.speed_mbps || 0) > 0">
                      속도: <strong>{{ Number(currentLiveTransfer.speed_mbps).toFixed(2) }} MB/s</strong>
                    </span>
                    <span v-if="Number(currentLiveTransfer.eta_seconds || 0) > 0" style="color: var(--text-secondary);">
                      예상 잔여: <strong>{{ formatElapsedMs(currentLiveTransfer.eta_seconds * 1000) }}</strong>
                    </span>
                  </div>
                </div>
                <div
                  class="live-progress-track"
                  role="progressbar"
                  :aria-valuenow="Math.round(Number(currentLiveTransfer.percent || 0))"
                  aria-valuemin="0"
                  aria-valuemax="100"
                  :aria-label="`${currentLiveTransfer.step} 실시간 진행률`"
                >
                  <div
                    class="live-progress-fill"
                    :style="{ width: `${Math.min(100, Math.max(2, Number(currentLiveTransfer.percent || 0)))}%` }"
                  />
                </div>
              </div>

              <!-- 13-Step Pipeline Visualization -->
              <div class="step-pipeline">
                <div
                  v-for="st in jobSteps"
                  :key="st.id"
                  class="step-box"
                  :class="st.status"
                >
                  <div style="font-weight: 700; color: #93c5fd;">{{ st.step_order }}. {{ st.step_type }}</div>
                  <div style="margin-top: 0.2rem; display: flex; align-items: center; gap: 0.35rem; flex-wrap: wrap;">
                    <span class="badge" :class="statusBadgeClass(st.status)">{{ st.status }}</span>
                    <span v-if="formatStepElapsed(st)" style="font-size: 0.68rem; color: var(--text-secondary);">
                      {{ formatStepElapsed(st) }}
                    </span>
                  </div>
                  <div
                    v-if="st.status === 'RUNNING' && Number(st.progress || 0) > 0 && Number(st.progress || 0) < 100"
                    class="step-mini-progress"
                  >
                    <div class="live-progress-track is-mini">
                      <div
                        class="live-progress-fill"
                        :style="{ width: `${Math.min(100, Math.max(0, Number(st.progress || 0)))}%` }"
                      />
                    </div>
                    <span class="step-mini-pct">{{ Number(st.progress).toFixed(1) }}%</span>
                  </div>
                  <div style="font-size: 0.7rem; color: var(--text-secondary); margin-top: 0.25rem;">
                    {{ st.message || 'Waiting...' }}
                  </div>
                </div>
              </div>

              <!-- Snapshots & Checkpoints (PRD Section 7 & 12.5) -->
              <div class="grid-2">
                <div class="card" style="background: var(--bg-secondary);">
                  <div class="card-header">
                    <span class="card-title">Snapshot 메타데이터 및 일관성 근거 ({{ jobCheckpoints.snapshots?.length || 0 }})</span>
                  </div>
                  <TableFilterBar
                    id-prefix="job-snapshots"
                    v-model:query="filterMap.jobSnapshots.q"
                    placeholder="Snapshot Ref, 방식, 일관성 수준 검색..."
                    label="Snapshot 목록 필터 검색"
                    :total-count="(jobCheckpoints.snapshots || []).length"
                    :filtered-count="getFiltered(jobCheckpoints.snapshots || [], 'jobSnapshots').length"
                    @change="pageMap.jobSnapshots = 1"
                  />
                  <table>
                    <thead>
                      <tr>
                        <SortableTh label="Snapshot Ref" field="snapshot_ref" :sort-state="sortMap.jobSnapshots" @sort="onTableSort('jobSnapshots', $event)" />
                        <SortableTh label="방식 / 일관성 수준" field="consistency_level" :sort-state="sortMap.jobSnapshots" @sort="onTableSort('jobSnapshots', $event)" />
                        <SortableTh label="COW 사용률" field="cow_usage_percent" :sort-state="sortMap.jobSnapshots" @sort="onTableSort('jobSnapshots', $event)" />
                        <SortableTh label="상태" field="status" :sort-state="sortMap.jobSnapshots" @sort="onTableSort('jobSnapshots', $event)" />
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="sn in paginate(jobCheckpoints.snapshots || [], 'jobSnapshots')" :key="sn.id">
                        <td><code style="font-size: 0.73rem;">{{ sn.snapshot_ref }}</code></td>
                        <td>
                          <div><strong>{{ sn.consistency_level }}</strong> ({{ sn.mechanism }})</div>
                          <div style="font-size: 0.7rem; color: var(--text-secondary);">{{ sn.consistency_evidence }}</div>
                        </td>
                        <td>{{ sn.cow_usage_percent }}%</td>
                        <td><span class="badge badge-success">{{ sn.status }}</span></td>
                      </tr>
                      <tr v-if="getFiltered(jobCheckpoints.snapshots || [], 'jobSnapshots').length === 0">
                        <td colspan="4" class="ui-empty-row">검색 조건에 일치하는 Snapshot이 없습니다.</td>
                      </tr>
                    </tbody>
                  </table>
                  <PaginationBar
                    v-model="pageMap.jobSnapshots"
                    :total-items="getFiltered(jobCheckpoints.snapshots || [], 'jobSnapshots').length"
                    :page-size="DEFAULT_PAGE_SIZE"
                    label="Snapshot 목록 페이지 이동"
                  />
                </div>

                <div class="card" style="background: var(--bg-secondary);">
                  <div class="card-header">
                    <span class="card-title">Committed Checkpoints ({{ jobCheckpoints.checkpoints?.length || 0 }})</span>
                  </div>
                  <TableFilterBar
                    id-prefix="job-checkpoints"
                    v-model:query="filterMap.jobCheckpoints.q"
                    placeholder="Checkpoint ID, 세대, Checksum 검색..."
                    label="Checkpoint 목록 필터 검색"
                    :total-count="(jobCheckpoints.checkpoints || []).length"
                    :filtered-count="getFiltered(jobCheckpoints.checkpoints || [], 'jobCheckpoints').length"
                    @change="pageMap.jobCheckpoints = 1"
                  />
                  <table>
                    <thead>
                      <tr>
                        <SortableTh label="Checkpoint ID" field="id" :sort-state="sortMap.jobCheckpoints" @sort="onTableSort('jobCheckpoints', $event)" />
                        <SortableTh label="세대 (Generation)" field="generation_id" :sort-state="sortMap.jobCheckpoints" @sort="onTableSort('jobCheckpoints', $event)" />
                        <SortableTh label="완료 데이터" field="completed_bytes" :sort-state="sortMap.jobCheckpoints" @sort="onTableSort('jobCheckpoints', $event)" />
                        <SortableTh label="SHA-256 Checksum" field="checksum" :sort-state="sortMap.jobCheckpoints" @sort="onTableSort('jobCheckpoints', $event)" />
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="ck in paginate(jobCheckpoints.checkpoints || [], 'jobCheckpoints')" :key="ck.id">
                        <td><code>{{ ck.id }}</code></td>
                        <td><code>{{ ck.generation_id }}</code></td>
                        <td>{{ formatBytes(ck.completed_bytes) }}</td>
                        <td><code style="font-size: 0.72rem;">{{ ck.checksum.slice(0, 18) }}...</code></td>
                      </tr>
                      <tr v-if="getFiltered(jobCheckpoints.checkpoints || [], 'jobCheckpoints').length === 0">
                        <td colspan="4" class="ui-empty-row">검색 조건에 일치하는 Checkpoint가 없습니다.</td>
                      </tr>
                    </tbody>
                  </table>
                  <PaginationBar
                    v-model="pageMap.jobCheckpoints"
                    :total-items="getFiltered(jobCheckpoints.checkpoints || [], 'jobCheckpoints').length"
                    :page-size="DEFAULT_PAGE_SIZE"
                    label="Checkpoint 목록 페이지 이동"
                  />
                </div>
              </div>

              <!-- Structured Job Logs (PRD Section 16.2) -->
              <div class="card" style="background: var(--bg-secondary);">
                <div class="card-header">
                  <span class="card-title">구조화 작업 로그 (Job ID 기준 전체 추적 • Secret 자동 마스킹)</span>
                </div>
                <TableFilterBar
                  id-prefix="job-logs"
                  v-model:query="filterMap.jobLogs.q"
                  v-model:filter-value="filterMap.jobLogs.f"
                  :filter-options="filterOptionSets.logLevel"
                  filter-label="로그 레벨 필터"
                  placeholder="Component, Step, Event Code, 메시지 검색..."
                  label="구조화 작업 로그 필터 검색"
                  :total-count="jobLogs.length"
                  :filtered-count="getFiltered(jobLogs, 'jobLogs').length"
                  @change="pageMap.jobLogs = 1"
                />
                <table>
                  <thead>
                    <tr>
                      <SortableTh label="시각 (UTC)" field="timestamp" :sort-state="sortMap.jobLogs" @sort="onTableSort('jobLogs', $event)" />
                      <SortableTh label="Component" field="component" :sort-state="sortMap.jobLogs" @sort="onTableSort('jobLogs', $event)" />
                      <SortableTh label="Step / Event Code" field="step_id" :sort-state="sortMap.jobLogs" @sort="onTableSort('jobLogs', $event)" />
                      <SortableTh label="Level" field="level" :sort-state="sortMap.jobLogs" @sort="onTableSort('jobLogs', $event)" />
                      <SortableTh label="메시지" field="message" :sort-state="sortMap.jobLogs" @sort="onTableSort('jobLogs', $event)" />
                      <SortableTh label="소요시간 / 처리량" field="duration_ms" :sort-state="sortMap.jobLogs" @sort="onTableSort('jobLogs', $event)" />
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="lg in paginate(jobLogs, 'jobLogs')" :key="lg.id">
                      <td style="font-size: 0.74rem; white-space: nowrap;">{{ lg.timestamp.slice(11, 19) }}</td>
                      <td><code>{{ lg.component }}</code></td>
                      <td>
                        <div><code>{{ lg.step_id }}</code></div>
                        <div style="font-size: 0.72rem; color: var(--text-secondary);">{{ lg.event_code }}</div>
                      </td>
                      <td><span class="badge" :class="lg.level === 'ERROR' ? 'badge-danger' : lg.level === 'WARN' ? 'badge-warn' : 'badge-info'">{{ lg.level }}</span></td>
                      <td>{{ lg.message }}</td>
                      <td style="font-size: 0.75rem;">{{ lg.duration_ms }}ms / {{ formatBytes(lg.bytes_processed) }}</td>
                    </tr>
                    <tr v-if="getFiltered(jobLogs, 'jobLogs').length === 0">
                      <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 작업 로그가 없습니다.</td>
                    </tr>
                  </tbody>
                </table>
                <PaginationBar
                  v-model="pageMap.jobLogs"
                  :total-items="getFiltered(jobLogs, 'jobLogs').length"
                  :page-size="DEFAULT_PAGE_SIZE"
                  label="구조화 작업 로그 페이지 이동"
                />
              </div>
            </div>
          </div>
        </section>

        <!-- 7. DISK IMAGES SCREEN (PRD Section 10 & 11.2) -->
        <section v-if="activeTab === 'images'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">Staging 디스크 이미지 변환 (qemu-img QCOW2) 및 Harvester VirtualMachineImage 등록</span>
            </div>
            <TableFilterBar
              id-prefix="disk-images"
              v-model:query="filterMap.diskImages.q"
              v-model:filter-value="filterMap.diskImages.f"
              :filter-options="filterOptionSets.imageFormat"
              filter-label="이미지 포맷 필터"
              placeholder="Image ID, Job, Disk, Harvester 이미지명, URL 검색..."
              label="디스크 이미지 목록 필터 검색"
              :total-count="diskImages.length"
              :filtered-count="getFiltered(diskImages, 'diskImages').length"
              @change="pageMap.diskImages = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="Image ID" field="id" :sort-state="sortMap.diskImages" @sort="onTableSort('diskImages', $event)" />
                  <SortableTh label="Job / Disk" field="job_id" :sort-state="sortMap.diskImages" @sort="onTableSort('diskImages', $event)" />
                  <SortableTh label="포맷 변환" field="format" :sort-state="sortMap.diskImages" @sort="onTableSort('diskImages', $event)" />
                  <SortableTh label="가상 크기 / 실제 크기" field="virtual_size_bytes" :sort-state="sortMap.diskImages" @sort="onTableSort('diskImages', $event)" />
                  <SortableTh label="qemu-img check & SHA-256" field="qemu_check_status" :sort-state="sortMap.diskImages" @sort="onTableSort('diskImages', $event)" />
                  <SortableTh label="Harvester URL Import 상태" field="harvester_image_name" :sort-state="sortMap.diskImages" @sort="onTableSort('diskImages', $event)" />
                  <th scope="col" class="ui-col-actions">작업</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="img in paginate(diskImages, 'diskImages')" :key="img.id">
                  <td>
                    <code>{{ img.id }}</code>
                    <div style="margin-top: 0.2rem;">
                      <span class="badge" :class="img.image_stage === 'final' ? 'badge-purple' : 'badge-info'">
                        {{ (img.image_stage || 'test').toUpperCase() }} • G{{ img.generation || 1 }}
                      </span>
                    </div>
                  </td>
                  <td><code>{{ img.job_id }}</code> / <code>{{ img.disk_id }}</code></td>
                  <td>{{ img.source_format.toUpperCase() }} → <strong>{{ img.format.toUpperCase() }}</strong></td>
                  <td>{{ formatBytes(img.virtual_size_bytes) }} / {{ formatBytes(img.actual_size_bytes) }}</td>
                  <td>
                    <div><span class="badge badge-success">{{ img.qemu_check_status }}</span></div>
                    <div style="font-size: 0.72rem; color: var(--text-secondary); margin-top: 0.2rem;">SHA256: <code>{{ img.checksum.slice(0, 24) }}...</code></div>
                  </td>
                  <td>
                    <div><strong>{{ img.harvester_image_name }}</strong> ({{ img.harvester_namespace }})</div>
                    <div style="font-size: 0.72rem; color: var(--text-secondary);">{{ img.staging_url }}</div>
                    <span class="badge badge-info">{{ img.harvester_status }}</span>
                  </td>
                  <td class="ui-col-actions">
                    <div class="ui-action-icons">
                      <ActionIconButton
                        icon="code"
                        variant="secondary"
                        tooltip="CRD Manifest 보기"
                        :aria-label="`${img.harvester_image_name} CRD Manifest 보기`"
                        @click="selectedManifest = JSON.stringify(img.harvester_manifest, null, 2)"
                      />
                    </div>
                  </td>
                </tr>
                <tr v-if="getFiltered(diskImages, 'diskImages').length === 0">
                  <td colspan="7" class="ui-empty-row">검색 조건에 일치하는 디스크 이미지가 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.diskImages"
              :total-items="getFiltered(diskImages, 'diskImages').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="Staging 디스크 이미지 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 8. TARGET VMS SCREEN (PRD Section 11.3 & 11.4) -->
        <section v-if="activeTab === 'vms'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">Infinitystack v1.8.2 대상 가상머신 목록</span>
            </div>
            <TableFilterBar
              id-prefix="target-vms"
              v-model:query="filterMap.targetVms.q"
              v-model:filter-value="filterMap.targetVms.f"
              :filter-options="filterOptionSets.vmIsolation"
              filter-label="네트워크 격리 상태 필터"
              placeholder="VM ID, 이름, Namespace, IP, Bus, 상태 검색..."
              label="대상 가상머신 목록 필터 검색"
              :total-count="targetVms.length"
              :filtered-count="getFiltered(targetVms, 'targetVms').length"
              @change="pageMap.targetVms = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="VM ID / UID" field="id" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <SortableTh label="VM Name (Namespace)" field="vm_name" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <SortableTh label="스펙 (vCPU / RAM / Firmware)" field="cpu_cores" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <SortableTh label="Bus / NIC" field="disk_bus" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <SortableTh label="네트워크 격리 상태" field="network_isolated" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <SortableTh label="IP Address" field="ip_address" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <SortableTh label="상태" field="status" :sort-state="sortMap.targetVms" @sort="onTableSort('targetVms', $event)" />
                  <th scope="col" class="ui-col-actions">작업</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="vm in paginate(targetVms, 'targetVms')" :key="vm.id">
                  <td>
                    <code>{{ vm.id }}</code>
                    <div style="font-size: 0.72rem; color: var(--text-secondary);">{{ vm.vm_uid }}</div>
                  </td>
                  <td>
                    <div><strong>{{ vm.vm_name }}</strong> (<code>{{ vm.namespace }}</code>)</div>
                    <div style="font-size: 0.72rem; color: var(--text-secondary);">
                      Stage: <code>{{ (vm.vm_stage || 'test').toUpperCase() }}</code> • SC: <code>{{ vm.storage_class || 'harvester-longhorn' }}</code>
                    </div>
                  </td>
                  <td>{{ vm.cpu_cores }} Cores / {{ vm.memory_gib }} GiB / <strong>{{ vm.firmware }}</strong></td>
                  <td>Disk: <code>{{ vm.disk_bus }}</code> | NIC: <code>{{ vm.nic_model }}</code></td>
                  <td>
                    <span class="badge" :class="vm.network_isolated ? 'badge-warn' : 'badge-success'">
                      {{ vm.network_isolated ? 'Isolated Validation VLAN' : 'Production VLAN Active' }}
                    </span>
                    <div v-if="vm.production_writes_started_at" style="font-size: 0.71rem; color: var(--alert-danger-color); margin-top: 0.2rem;">
                      운영 쓰기 시작: {{ vm.production_writes_started_at.slice(0, 19) }}
                    </div>
                  </td>
                  <td><code>{{ vm.ip_address }}</code></td>
                  <td><span class="badge badge-info">{{ vm.status }}</span></td>
                  <td class="ui-col-actions">
                    <div class="ui-action-icons">
                      <ActionIconButton
                        icon="verify"
                        variant="primary"
                        tooltip="부팅/서비스 재검증"
                        :aria-label="`${vm.vm_name} 부팅/서비스 재검증`"
                        @click="triggerVmValidation(vm.id)"
                      />
                      <ActionIconButton
                        icon="code"
                        variant="secondary"
                        tooltip="KubeVirt Manifest 보기"
                        :aria-label="`${vm.vm_name} KubeVirt Manifest 보기`"
                        @click="selectedVmYaml = vm.manifest_yaml"
                      />
                    </div>
                  </td>
                </tr>
                <tr v-if="getFiltered(targetVms, 'targetVms').length === 0">
                  <td colspan="8" class="ui-empty-row">검색 조건에 일치하는 대상 가상머신이 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.targetVms"
              :total-items="getFiltered(targetVms, 'targetVms').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="대상 가상머신 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 9. CUTOVER & ROLLBACK SCREEN (PRD v1.2 Section 9 & Detailed Design v1.1 Section 11) -->
        <section v-if="activeTab === 'cutover'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">최종 Cutover 승인·전환 및 Rollback 제어 (Plan Hash 검증 • Approver/Operator 역할 분리)</span>
              <SearchableSelect
                id="cutover-job-select"
                v-model="selectedJobId"
                :options="jobSelectOptions"
                :quick-filters="jobQuickFilters"
                aria-label="Cutover 대상 Job 선택"
                placeholder="Cutover 대상 Job 선택"
                search-placeholder="호스트명, Job ID, 상태 검색..."
                width="380px"
                @change="loadCutoverStatus"
              />
            </div>

            <div v-if="cutoverStatus.job_id" style="display: flex; flex-direction: column; gap: 1rem;">
              <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.75rem;">
                <div style="display: flex; gap: 0.75rem; align-items: center; flex-wrap: wrap; font-size: 0.84rem;">
                  <span class="badge" :class="stateBadgeClass(cutoverStatus.job_state)">Cutover: {{ cutoverStatus.cutover_state }}</span>
                  <span
                    class="badge"
                    :class="cutoverStatus.cutover_mode === 'two_stage' ? 'badge-warn' : 'badge-info'"
                  >
                    {{ cutoverStatus.cutover_mode === 'two_stage' ? '모드: 2-Stage (Final 재동기화·VM 교체)' : '모드: Direct 1-Pass (기존 VM 승격)' }}
                  </span>
                  <span class="badge badge-warn">Rollback: {{ cutoverStatus.rollback_state }}</span>
                  <span>Plan: <strong>v{{ cutoverStatus.plan_version || 1 }}</strong> (<code>{{ (cutoverStatus.plan_hash || '').slice(0, 12) || 'N/A' }}</code>)</span>
                  <span>원본: <strong>{{ cutoverStatus.source_status }}</strong></span>
                  <span>대상 VM: <strong>{{ cutoverStatus.target_vm_status }}</strong> ({{ (cutoverStatus.target_vm_stage || 'test').toUpperCase() }})</span>
                  <span>승인자: <strong>{{ cutoverStatus.cutover_approved_by || '미승인' }}</strong></span>
                  <span v-if="cutoverStatus.production_writes_started_at" class="badge badge-danger">
                    운영 쓰기 시작: {{ cutoverStatus.production_writes_started_at.slice(0, 19) }}
                  </span>
                </div>
                <div style="display: flex; gap: 0.45rem; flex-wrap: wrap;">
                  <button type="button" class="btn btn-sm btn-secondary" @click="runCutoverPrepare">1. Cutover 사전검증</button>
                  <button type="button" class="btn btn-sm btn-warning" @click="runCutoverApprove">2. Cutover 승인 (Plan Hash)</button>
                  <button type="button" class="btn btn-sm btn-success" @click="runCutoverExecute">
                    {{ cutoverStatus.cutover_mode === 'two_stage' ? '3. 최종 동기화·적응·VM 교체 실행' : '3. 최종 전환 실행 (Direct VM 승격)' }}
                  </button>
                  <button type="button" class="btn btn-sm btn-danger" @click="showRollbackModal = true">Rollback 설정 / 실행</button>
                </div>
              </div>

              <!-- Cutover Downtime Breakdown & Active Approval Summary -->
              <div class="grid-2" style="gap: 1rem;">
                <div class="card" style="background: var(--box-bg-color); padding: 0.85rem;">
                  <div style="font-weight: 700; font-size: 0.86rem; margin-bottom: 0.45rem;">
                    Cutover 예상 중단 시간 구성 (Detailed Design v1.1 Section 14)
                  </div>
                  <div v-if="cutoverStatus.downtime_breakdown" style="font-size: 0.8rem; display: flex; flex-direction: column; gap: 0.2rem;">
                    <div>
                      총 예상 중단 시간: <strong>{{ cutoverStatus.downtime_breakdown.estimated_total_seconds }}초</strong>
                      / 승인 예산: <strong>{{ cutoverStatus.downtime_breakdown.approved_max_downtime_seconds }}초</strong>
                      <span
                        class="badge"
                        style="margin-left: 0.35rem;"
                        :class="cutoverStatus.downtime_breakdown.within_budget ? 'badge-success' : 'badge-danger'"
                      >
                        {{ cutoverStatus.downtime_breakdown.within_budget ? '예산 이내' : '예산 초과' }}
                      </span>
                    </div>
                    <div style="color: var(--text-secondary);">
                      Quiesce/Snap {{ cutoverStatus.downtime_breakdown.components?.quiesce_and_snapshot_sec }}s •
                      Scan/Hash {{ cutoverStatus.downtime_breakdown.components?.scan_and_hash_sec }}s •
                      Transfer {{ cutoverStatus.downtime_breakdown.components?.final_transfer_and_verify_sec }}s •
                      Adapt/Conv {{ cutoverStatus.downtime_breakdown.components?.final_adaptation_and_conversion_sec }}s •
                      Final Import {{ cutoverStatus.downtime_breakdown.components?.final_harvester_import_sec }}s •
                      Fence/Boot {{ cutoverStatus.downtime_breakdown.components?.source_fencing_and_boot_sec }}s
                    </div>
                  </div>
                </div>

                <div class="card" style="background: var(--box-bg-color); padding: 0.85rem;">
                  <div style="font-weight: 700; font-size: 0.86rem; margin-bottom: 0.45rem;">
                    승인 유효성 및 직무 분리 (SoD: {{ cutoverStatus.sod_enforced ? '엄격 분리 활성' : '기본 호환 모드' }})
                  </div>
                  <div v-if="cutoverStatus.active_approval" style="font-size: 0.8rem; display: flex; flex-direction: column; gap: 0.2rem;">
                    <div>
                      승인 ID: <code>{{ cutoverStatus.active_approval.id }}</code> •
                      승인자: <strong>{{ cutoverStatus.active_approval.approver }}</strong> •
                      복구 담당: <strong>{{ cutoverStatus.active_approval.recovery_owner }}</strong>
                    </div>
                    <div style="color: var(--text-secondary);">
                      만료 시각: <code>{{ cutoverStatus.active_approval.expires_at.slice(0, 19) }}</code> •
                      Plan Hash: <code>{{ (cutoverStatus.active_approval.plan_hash || '').slice(0, 16) }}...</code>
                    </div>
                  </div>
                  <div v-else style="font-size: 0.8rem; color: var(--text-secondary);">
                    활성 승인 없음 — Plan 수정 시 기존 승인은 자동 무효화되며 최신 Plan Hash로 재승인이 필요합니다.
                  </div>
                </div>
              </div>

              <TableFilterBar
                id-prefix="cutover-checklist"
                v-model:query="filterMap.cutoverChecklist.q"
                placeholder="Cutover 단계명, 상태 검색..."
                label="Cutover 체크리스트 필터 검색"
                :total-count="cutoverChecklistRows.length"
                :filtered-count="getFiltered(cutoverChecklistRows, 'cutoverChecklist').length"
                @change="pageMap.cutoverChecklist = 1"
              />

              <table>
                <thead>
                  <tr>
                    <SortableTh label="Cutover 단계" field="key" :sort-state="sortMap.cutoverChecklist" @sort="onTableSort('cutoverChecklist', $event)" />
                    <SortableTh label="상태" field="val" :sort-state="sortMap.cutoverChecklist" @sort="onTableSort('cutoverChecklist', $event)" />
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in paginate(cutoverChecklistRows, 'cutoverChecklist')" :key="row.key">
                    <td><code>{{ row.key }}</code></td>
                    <td><span class="badge" :class="statusBadgeClass(row.val)">{{ row.val }}</span></td>
                  </tr>
                  <tr v-if="getFiltered(cutoverChecklistRows, 'cutoverChecklist').length === 0">
                    <td colspan="2" class="ui-empty-row">검색 조건에 일치하는 Cutover 단계가 없습니다.</td>
                  </tr>
                </tbody>
              </table>
              <PaginationBar
                v-model="pageMap.cutoverChecklist"
                :total-items="getFiltered(cutoverChecklistRows, 'cutoverChecklist').length"
                :page-size="DEFAULT_PAGE_SIZE"
                label="Cutover 체크리스트 페이지 이동"
              />
            </div>
          </div>
        </section>

        <!-- 10. VALIDATION SCREEN (PRD Section 18.2) -->
        <section v-if="activeTab === 'validation'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">부팅 호환성, 데이터 무결성(Checksum), VirtIO 드라이버 및 서비스 검증 결과</span>
            </div>
            <TableFilterBar
              id-prefix="validations"
              v-model:query="filterMap.validations.q"
              v-model:filter-value="filterMap.validations.f"
              :filter-options="filterOptionSets.checkStatus"
              filter-label="검증 결과 필터"
              placeholder="검증 ID, Job/VM ID, 테스트 유형, 상세 내역 검색..."
              label="검증 결과 목록 필터 검색"
              :total-count="validations.length"
              :filtered-count="getFiltered(validations, 'validations').length"
              @change="pageMap.validations = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="검증 ID" field="id" :sort-state="sortMap.validations" @sort="onTableSort('validations', $event)" />
                  <SortableTh label="Job ID / VM ID" field="job_id" :sort-state="sortMap.validations" @sort="onTableSort('validations', $event)" />
                  <SortableTh label="테스트 유형" field="test_type" :sort-state="sortMap.validations" @sort="onTableSort('validations', $event)" />
                  <SortableTh label="결과" field="result" :sort-state="sortMap.validations" @sort="onTableSort('validations', $event)" />
                  <SortableTh label="상세 검증 내역" field="details" :sort-state="sortMap.validations" @sort="onTableSort('validations', $event)" />
                  <SortableTh label="검증 시각" field="checked_at" :sort-state="sortMap.validations" @sort="onTableSort('validations', $event)" />
                </tr>
              </thead>
              <tbody>
                <tr v-for="v in paginate(validations, 'validations')" :key="v.id">
                  <td><code>{{ v.id }}</code></td>
                  <td><code>{{ v.job_id }}</code> / <code>{{ v.vm_id }}</code></td>
                  <td><strong>{{ v.test_type }}</strong></td>
                  <td><span class="badge" :class="statusBadgeClass(v.result)">{{ v.result }}</span></td>
                  <td>{{ v.details }}</td>
                  <td style="font-size: 0.75rem;">{{ v.checked_at.slice(0, 19) }}</td>
                </tr>
                <tr v-if="getFiltered(validations, 'validations').length === 0">
                  <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 검증 결과가 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.validations"
              :total-items="getFiltered(validations, 'validations').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="검증 결과 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 11. AUDIT & OUTBOX SCREEN (PRD Section 5.1 & 15.3) -->
        <section v-if="activeTab === 'audit'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">보안 감사 이력 (Audit Logs — 사용자/역할/Cutover 승인/Secret 마스킹)</span>
            </div>
            <TableFilterBar
              id-prefix="audit-logs"
              v-model:query="filterMap.auditLogs.q"
              placeholder="Audit ID, 사용자, 역할, Action, Resource, 상세 내역 검색..."
              label="보안 감사 이력 필터 검색"
              :total-count="auditLogs.length"
              :filtered-count="getFiltered(auditLogs, 'auditLogs').length"
              @change="pageMap.auditLogs = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="Audit ID" field="id" :sort-state="sortMap.auditLogs" @sort="onTableSort('auditLogs', $event)" />
                  <SortableTh label="시각" field="created_at" :sort-state="sortMap.auditLogs" @sort="onTableSort('auditLogs', $event)" />
                  <SortableTh label="사용자 (RBAC 역할)" field="username" :sort-state="sortMap.auditLogs" @sort="onTableSort('auditLogs', $event)" />
                  <SortableTh label="Action" field="action" :sort-state="sortMap.auditLogs" @sort="onTableSort('auditLogs', $event)" />
                  <SortableTh label="Resource" field="resource" :sort-state="sortMap.auditLogs" @sort="onTableSort('auditLogs', $event)" />
                  <SortableTh label="상세 내역" field="details" :sort-state="sortMap.auditLogs" @sort="onTableSort('auditLogs', $event)" />
                </tr>
              </thead>
              <tbody>
                <tr v-for="a in paginate(auditLogs, 'auditLogs')" :key="a.id">
                  <td><code>{{ a.id }}</code></td>
                  <td style="font-size: 0.75rem;">{{ a.created_at.slice(0, 19) }}</td>
                  <td><strong>{{ a.username }}</strong> <span style="font-size: 0.73rem; color: var(--text-secondary);">({{ a.user_role }})</span></td>
                  <td><span class="badge badge-purple">{{ a.action }}</span></td>
                  <td><code>{{ a.resource }}</code></td>
                  <td style="font-size: 0.76rem;"><code>{{ JSON.stringify(a.details) }}</code></td>
                </tr>
                <tr v-if="getFiltered(auditLogs, 'auditLogs').length === 0">
                  <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 감사 이력이 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.auditLogs"
              :total-items="getFiltered(auditLogs, 'auditLogs').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="보안 감사 이력 페이지 이동"
            />
          </div>

          <div class="card">
            <div class="card-header">
              <span class="card-title">Transactional Outbox 이벤트 큐 이력 (`outbox_events` — 메시지 내 평문 Credential 미포함 검증)</span>
            </div>
            <TableFilterBar
              id-prefix="outbox-events"
              v-model:query="filterMap.outboxEvents.q"
              v-model:filter-value="filterMap.outboxEvents.f"
              :filter-options="filterOptionSets.outboxStatus"
              filter-label="Outbox 상태 필터"
              placeholder="Outbox ID, Job ID, Event Type, Payload 검색..."
              label="Outbox 이벤트 이력 필터 검색"
              :total-count="outboxEvents.length"
              :filtered-count="getFiltered(outboxEvents, 'outboxEvents').length"
              @change="pageMap.outboxEvents = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="Outbox ID" field="id" :sort-state="sortMap.outboxEvents" @sort="onTableSort('outboxEvents', $event)" />
                  <SortableTh label="Job ID" field="job_id" :sort-state="sortMap.outboxEvents" @sort="onTableSort('outboxEvents', $event)" />
                  <SortableTh label="Event Type" field="event_type" :sort-state="sortMap.outboxEvents" @sort="onTableSort('outboxEvents', $event)" />
                  <SortableTh label="상태" field="status" :sort-state="sortMap.outboxEvents" @sort="onTableSort('outboxEvents', $event)" />
                  <SortableTh label="WorkerTaskMessage v1.0 Payload" field="payload" :sort-state="sortMap.outboxEvents" @sort="onTableSort('outboxEvents', $event)" />
                </tr>
              </thead>
              <tbody>
                <tr v-for="ob in paginate(outboxEvents, 'outboxEvents')" :key="ob.id">
                  <td><code>{{ ob.id }}</code></td>
                  <td><code>{{ ob.job_id }}</code></td>
                  <td><code>{{ ob.event_type }}</code></td>
                  <td><span class="badge badge-success">{{ ob.status }}</span></td>
                  <td style="font-size: 0.74rem;"><code>{{ JSON.stringify(ob.payload) }}</code></td>
                </tr>
                <tr v-if="getFiltered(outboxEvents, 'outboxEvents').length === 0">
                  <td colspan="5" class="ui-empty-row">검색 조건에 일치하는 Outbox 이벤트가 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.outboxEvents"
              :total-items="getFiltered(outboxEvents, 'outboxEvents').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="Outbox 이벤트 이력 페이지 이동"
            />
          </div>
        </section>

        <!-- 12. SETTINGS SCREEN (Inquiry Detail View + Multi-Infinitystack API Registry + Edit Pop-up) -->
        <section v-if="activeTab === 'settings'" style="display: flex; flex-direction: column; gap: 1.25rem;">
          <div class="card">
            <div class="card-header">
              <span class="card-title">플랫폼 환경 설정 현황 (Execution Mode, Infinitystack v1.8.2 API, Staging Storage, Rust gRPC Engine)</span>
              <div class="krds-action-row">
                <button type="button" class="btn btn-sm btn-secondary" @click="runHarvesterPreflight()">기본 Infinitystack Preflight 검증</button>
                <button type="button" class="btn btn-sm" @click="openSettingsModal">환경 설정 수정</button>
              </div>
            </div>
            <table class="ui-table-detail" aria-label="플랫폼 환경 설정 상세 현황">
              <caption class="sr-only">현재 적용된 실행 모드, DNS, Infinitystack API, Staging URL 및 엔진 설정</caption>
              <tbody>
                <tr>
                  <th scope="row">Adapter 실행 모드</th>
                  <td>
                    <span class="badge" :class="settingsData.execution_mode === 'production' ? 'badge-danger' : 'badge-info'">
                      {{ settingsData.execution_mode || 'simulation' }}
                    </span>
                  </td>
                  <th scope="row">DNS 서버</th>
                  <td><code>{{ (settingsData.dns_servers || ['8.8.8.8', '8.8.4.4']).join(', ') }}</code></td>
                </tr>
                <tr>
                  <th scope="row">등록된 Infinitystack API</th>
                  <td>
                    <span class="badge badge-info">총 {{ harvesterEndpoints.length }}개 등록</span>
                    <span v-if="defaultHarvesterEndpoint" style="margin-left: 0.45rem;">
                      기본: <strong>{{ defaultHarvesterEndpoint.name }}</strong>
                      (<code>{{ defaultHarvesterEndpoint.api_url }}</code>)
                    </span>
                    <span v-else style="margin-left: 0.45rem;">
                      <code>{{ settingsData.harvester_api_url || '-' }}</code>
                    </span>
                  </td>
                  <th scope="row">기본 Namespace / TLS 검증</th>
                  <td>
                    <code>{{ defaultHarvesterEndpoint?.namespace || settingsData.harvester_namespace || 'default' }}</code> /
                    <span class="badge" :class="(defaultHarvesterEndpoint ? defaultHarvesterEndpoint.verify_ssl : settingsData.harvester_verify_ssl) ? 'badge-success' : 'badge-warn'">
                      {{ (defaultHarvesterEndpoint ? defaultHarvesterEndpoint.verify_ssl : settingsData.harvester_verify_ssl) ? 'TLS 검증 활성' : 'TLS 검증 비활성' }}
                    </span>
                  </td>
                </tr>
                <tr>
                  <th scope="row">내부 Staging Image URL</th>
                  <td><code>{{ settingsData.staging_base_url || '-' }}</code></td>
                  <th scope="row">최대 재시도 횟수</th>
                  <td><strong class="ui-num">{{ settingsData.max_retries ?? 4 }}</strong>회</td>
                </tr>
                <tr>
                  <th scope="row">Phase 2 Go Native Agent</th>
                  <td><code>{{ settingsData.agent_grpc_service || 'p2v.agent.v1.AgentControlService' }}</code></td>
                  <th scope="row">Control Plane URL / gRPC 포트</th>
                  <td><code>{{ settingsData.control_plane_base_url || 'http://localhost:8000' }}</code> / <code>:{{ settingsData.agent_grpc_default_port || 50052 }}</code></td>
                </tr>
                <tr>
                  <th scope="row">Rust gRPC Engine</th>
                  <td>
                    <span class="badge" :class="settingsData.rust_engine_enabled ? 'badge-success' : 'badge-info'">
                      {{ settingsData.rust_engine_enabled ? 'Enabled' : 'Disabled (Python MVP)' }}
                    </span>
                  </td>
                  <th scope="row">Rust Engine Endpoint</th>
                  <td><code>{{ settingsData.rust_engine_endpoint || '-' }}</code></td>
                </tr>
                <tr>
                  <th scope="row">기본 StorageClass (P0)</th>
                  <td><code>{{ settingsData.default_storage_class || 'harvester-longhorn' }}</code></td>
                  <th scope="row">Cutover 직무 분리 (SoD)</th>
                  <td>
                    <span class="badge" :class="settingsData.cutover_enforce_sod ? 'badge-success' : 'badge-info'">
                      {{ settingsData.cutover_enforce_sod ? 'Approver / Operator 엄격 분리' : '기본 호환 모드' }}
                    </span>
                  </td>
                </tr>
                <tr>
                  <th scope="row">Harvester 이미지 등록 방식</th>
                  <td>
                    <span class="badge" :class="settingsData.harvester_image_import_mode === 'upload' ? 'badge-warn' : 'badge-success'">
                      {{
                        settingsData.harvester_image_import_mode === 'download'
                          ? 'URL Download (고속 · 3배+)'
                          : settingsData.harvester_image_import_mode === 'upload'
                            ? 'Direct Upload (파일 직접 업로드)'
                            : 'Auto (Staging URL 우선 Download)'
                      }}
                    </span>
                  </td>
                  <th scope="row">용량 가드레일 (백업 / VM 볼륨)</th>
                  <td>
                    <span class="badge badge-info">백업 이미지 ≤ {{ settingsData.max_backup_image_gib || 300 }} GiB</span>
                    <span class="badge badge-warn" style="margin-left: 0.35rem;">VM 볼륨 ≤ {{ settingsData.max_vm_volume_gib || 500 }} GiB</span>
                  </td>
                </tr>
                <tr>
                  <th scope="row">스테이징 용량 최적화</th>
                  <td>
                    <span class="badge" :class="settingsData.qcow2_compression_enabled !== false ? 'badge-success' : 'badge-secondary'">
                      {{ settingsData.qcow2_compression_enabled !== false ? 'QCOW2 압축 (-c) 활성' : 'QCOW2 압축 비활성' }}
                    </span>
                    <span
                      class="badge"
                      style="margin-left: 0.35rem;"
                      :class="settingsData.staging_auto_cleanup_intermediates !== false ? 'badge-success' : 'badge-secondary'"
                    >
                      {{ settingsData.staging_auto_cleanup_intermediates !== false ? '중간 파일 자동 정리' : '중간 파일 유지' }}
                    </span>
                  </td>
                  <th scope="row">Windows SMB 스테이징 공유</th>
                  <td>
                    <template v-if="settingsData.windows_staging_smb_share">
                      <span class="badge badge-success">SMB 직접 캡처</span>
                      <code style="margin-left: 0.35rem;">{{ settingsData.windows_staging_smb_share }}</code>
                      <span v-if="settingsData.windows_staging_smb_local_path" style="font-size: 0.76rem; color: var(--font-desc-color);">
                        (로컬: <code>{{ settingsData.windows_staging_smb_local_path }}</code>)
                      </span>
                    </template>
                    <template v-else>
                      <span class="badge badge-info">미설정 (WinRM 병렬 전송)</span>
                    </template>
                  </td>
                </tr>
                <tr>
                  <th scope="row">대용량 디스크 자동 축소 (2-Tier)</th>
                  <td>
                    <span class="badge" :class="settingsData.disk_auto_shrink_enabled !== false ? 'badge-success' : 'badge-secondary'">
                      {{ settingsData.disk_auto_shrink_enabled !== false ? '활성' : '비활성' }}
                    </span>
                    <span style="margin-left: 0.4rem; font-size: 0.78rem;">
                      기준 ≥ <strong>{{ settingsData.disk_auto_shrink_threshold_gib ?? 300 }} GiB</strong> ·
                      여유율 <strong>+{{ settingsData.disk_auto_shrink_headroom_pct ?? 30 }}%</strong> ·
                      실패 시 <code>{{ settingsData.disk_auto_shrink_failure_policy || 'fail_fast' }}</code>
                    </span>
                  </td>
                  <th scope="row">변환·복제 타임아웃 / 블록 크기</th>
                  <td style="font-size: 0.78rem;">
                    QCOW2 <code>{{ settingsData.qemu_convert_timeout_seconds ?? 3600 }}s</code> ·
                    URL TTL <code>{{ settingsData.staging_download_ttl_seconds ?? 14400 }}s</code> ·
                    LVM COW <code>{{ settingsData.linux_snapshot_cow_size_gib ?? 16 }} GiB</code> ·
                    Chunk/Delta <code>{{ Math.round((settingsData.linux_copy_chunk_bytes || 4194304) / 1048576) }}/{{ Math.round((settingsData.hash_delta_block_size || 4194304) / 1048576) }} MiB</code>
                  </td>
                </tr>
                <tr>
                  <th scope="row">Windows 캡처 · VirtIO · PowerShell</th>
                  <td style="font-size: 0.78rem;">
                    Disk2vhd <code>{{ settingsData.windows_disk2vhd_path || 'C:\\Tools\\disk2vhd64.exe' }}</code> ·
                    임시 <code>{{ settingsData.windows_temp_capture_dir || 'C:\\P2VTemp' }}</code> ·
                    PS 정책 <span class="badge" :class="settingsData.windows_powershell_policy_mode === 'poc_bypass' ? 'badge-warn' : 'badge-success'">{{ settingsData.windows_powershell_policy_mode || 'strict' }}</span>
                  </td>
                  <th scope="row">운영 TTL · 백오프 · JWT</th>
                  <td style="font-size: 0.78rem;">
                    Harvester Poll <code>{{ settingsData.harvester_image_poll_timeout_seconds ?? 7200 }}s</code> ·
                    Lease <code>{{ settingsData.worker_lease_ttl_seconds ?? 120 }}s</code> ·
                    Cutover TTL <code>{{ settingsData.cutover_approval_ttl_minutes ?? 240 }}m</code> ·
                    JWT <code>{{ settingsData.access_token_expire_minutes ?? 480 }}m</code> ·
                    Backoff <code>[{{ (settingsData.retry_backoff_seconds || [5, 15, 45, 120]).join(', ') }}]s</code>
                  </td>
                </tr>
              </tbody>
            </table>

            <!-- Multi-Infinitystack API Registry (1 or more required) -->
            <div style="margin-top: 1.35rem; padding-top: 1.15rem; border-top: 1px solid var(--default-border-color);">
              <div class="card-header" style="margin-bottom: 0.75rem; padding-bottom: 0.5rem;">
                <div>
                  <span class="card-title">Infinitystack v1.8.2 API 등록 목록 ({{ harvesterEndpoints.length }}개)</span>
                  <div style="font-size: 0.76rem; color: var(--font-desc-color); margin-top: 0.2rem;">
                    1개 이상의 Infinitystack API 클러스터를 등록·관리할 수 있으며, 마이그레이션 계획 생성 시 대상 클러스터를 선택합니다. (최소 1개 유지 필수)
                  </div>
                </div>
                <div class="krds-action-row">
                  <button type="button" class="btn btn-sm" @click="openCreateEndpointModal">+ Infinitystack API 추가</button>
                </div>
              </div>
              <table class="ui-table-list" aria-label="등록된 Infinitystack API 목록">
                <caption class="sr-only">플랫폼에 등록된 Infinitystack v1.8.2 API 엔드포인트 목록</caption>
                <thead>
                  <tr>
                    <th scope="col">이름 / 클러스터 ID</th>
                    <th scope="col">Infinitystack API URL</th>
                    <th scope="col">기본 Namespace</th>
                    <th scope="col">TLS 검증</th>
                    <th scope="col">Bearer Token</th>
                    <th scope="col" class="ui-col-actions">작업</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="ep in harvesterEndpoints" :key="ep.id">
                    <td>
                      <div style="display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap;">
                        <strong>{{ ep.name }}</strong>
                        <span v-if="ep.is_default" class="badge badge-info">기본</span>
                      </div>
                      <div style="font-size: 0.73rem; color: var(--font-desc-color);">
                        <code>{{ ep.id }}</code>
                        <span v-if="ep.description"> · {{ ep.description }}</span>
                      </div>
                    </td>
                    <td><code>{{ ep.api_url }}</code></td>
                    <td><code>{{ ep.namespace || 'default' }}</code></td>
                    <td>
                      <span class="badge" :class="ep.verify_ssl ? 'badge-success' : 'badge-warn'">
                        {{ ep.verify_ssl ? 'TLS 검증 활성' : 'TLS 검증 비활성' }}
                      </span>
                    </td>
                    <td>
                      <span class="badge" :class="ep.token_configured ? 'badge-success' : 'badge-secondary'">
                        {{ ep.token_configured ? '설정됨' : '미설정' }}
                      </span>
                    </td>
                    <td class="ui-col-actions">
                      <div class="ui-icon-action-group">
                        <ActionIconButton
                          icon="connect"
                          tooltip="Preflight 연결 검증"
                          :aria-label="`${ep.name} Preflight 연결 검증`"
                          variant="secondary"
                          :disabled="preflightingEndpointId === ep.id"
                          @click="runHarvesterPreflight(ep)"
                        />
                        <ActionIconButton
                          v-if="!ep.is_default"
                          icon="verify"
                          tooltip="기본 API로 지정"
                          :aria-label="`${ep.name}을(를) 기본 Infinitystack API로 지정`"
                          variant="success"
                          @click="setDefaultInfinitystackEndpoint(ep)"
                        />
                        <ActionIconButton
                          icon="edit"
                          tooltip="API 설정 수정"
                          :aria-label="`${ep.name} 설정 수정`"
                          variant="primary"
                          @click="openEditEndpointModal(ep)"
                        />
                        <ActionIconButton
                          icon="delete"
                          :tooltip="harvesterEndpoints.length <= 1 ? '최소 1개 이상의 API가 유지되어야 합니다' : 'API 삭제'"
                          :aria-label="`${ep.name} 삭제`"
                          variant="danger"
                          :disabled="harvesterEndpoints.length <= 1"
                          @click="requestDeleteEndpoint(ep)"
                        />
                      </div>
                    </td>
                  </tr>
                  <tr v-if="harvesterEndpoints.length === 0">
                    <td colspan="6" class="ui-empty-row">등록된 Infinitystack API가 없습니다. '+ Infinitystack API 추가' 버튼으로 등록해 주세요.</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header">
              <span class="card-title">Worker 노드 상태 및 Staging 스토리지 / qemu-img 버전 ({{ workerData.workers?.length || 0 }})</span>
            </div>
            <TableFilterBar
              id-prefix="workers"
              v-model:query="filterMap.workers.q"
              placeholder="Worker ID, Hostname, 상태, qemu-img 버전 검색..."
              label="Worker 노드 목록 필터 검색"
              :total-count="(workerData.workers || []).length"
              :filtered-count="getFiltered(workerData.workers || [], 'workers').length"
              @change="pageMap.workers = 1"
            />
            <table>
              <thead>
                <tr>
                  <SortableTh label="Worker ID" field="worker_id" :sort-state="sortMap.workers" @sort="onTableSort('workers', $event)" />
                  <SortableTh label="상태" field="status" :sort-state="sortMap.workers" @sort="onTableSort('workers', $event)" />
                  <SortableTh label="CPU / RAM" field="cpu_percent" :sort-state="sortMap.workers" @sort="onTableSort('workers', $event)" />
                  <SortableTh label="Staging 여유 / 전체" field="staging_free_bytes" :sort-state="sortMap.workers" @sort="onTableSort('workers', $event)" />
                  <SortableTh label="qemu-img 버전" field="qemu_img_version" :sort-state="sortMap.workers" @sort="onTableSort('workers', $event)" />
                  <SortableTh label="Last Heartbeat" field="last_heartbeat" :sort-state="sortMap.workers" @sort="onTableSort('workers', $event)" />
                </tr>
              </thead>
              <tbody>
                <tr v-for="w in paginate(workerData.workers || [], 'workers')" :key="w.worker_id">
                  <td><code>{{ w.worker_id }}</code> ({{ w.hostname }})</td>
                  <td><span class="badge badge-success">{{ w.status }}</span></td>
                  <td>{{ w.cpu_percent }}% / {{ formatBytes(w.memory_used_bytes) }}</td>
                  <td>{{ formatBytes(w.staging_free_bytes) }} / {{ formatBytes(w.staging_total_bytes) }}</td>
                  <td><code style="font-size: 0.74rem;">{{ w.qemu_img_version }}</code></td>
                  <td style="font-size: 0.74rem;">{{ w.last_heartbeat.slice(0, 19) }}</td>
                </tr>
                <tr v-if="getFiltered(workerData.workers || [], 'workers').length === 0">
                  <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 Worker 노드가 없습니다.</td>
                </tr>
              </tbody>
            </table>
            <PaginationBar
              v-model="pageMap.workers"
              :total-items="getFiltered(workerData.workers || [], 'workers').length"
              :page-size="DEFAULT_PAGE_SIZE"
              label="Worker 노드 목록 페이지 이동"
            />
          </div>
        </section>

        <!-- 13c. PROTECTION GROUPS (WAVE) & BULK PLAN GENERATION -->
        <section v-if="activeTab === 'protection-groups'">
          <ProtectionGroupsView
            :sources="sources"
            :plans="plans"
            :harvester-endpoints="harvesterEndpoints"
            @notify="onChildNotify"
            @updated="refreshAllData"
            @open-job="openJobFromPlan"
          />
        </section>

        <!-- 13b. STANDALONE IMAGE FILE MIGRATION (VHDX / VMDK / OVA -> QCOW2 -> Infinitystack VM) -->
        <section v-if="activeTab === 'image-migration'">
          <ImageMigrationView
            :harvester-endpoints="harvesterEndpoints"
            :max-backup-gib="Number(settingsData.max_backup_image_gib || 300)"
            :max-vm-vol-gib="Number(settingsData.max_vm_volume_gib || 500)"
            @notify="onChildNotify"
          />
        </section>

        <!-- 13. AUTOMATION SCRIPTS SCREEN (Editable Discovery / Precheck / Migration Scripts) -->
        <section v-if="activeTab === 'scripts'">
          <ScriptsView :initial-category="scriptCategoryFilter" @notify="onChildNotify" />
        </section>

        <!-- 14. PHASE 2 SOURCE AGENTS & MULTI-BACKEND CBT SCREEN -->
        <section v-if="activeTab === 'agents'">
          <AgentsView
            :sources="sources"
            :control-plane-base-url="settingsData.control_plane_base_url || 'http://localhost:8000'"
            @notify="onChildNotify"
            @updated="refreshAllData"
          />
        </section>

        <!-- 14b. GUEST ADAPTATION ENGINE REPORT (PRD v1.2 FR-101~104) -->
        <section v-if="activeTab === 'adaptation'">
          <AdaptationReportView @notify="onChildNotify" />
        </section>

        <!-- 14c. OS COMPATIBILITY & CERTIFICATION MATRIX (PRD v1.2 Section 14) -->
        <section v-if="activeTab === 'compatibility'">
          <CompatibilityMatrixView @notify="onChildNotify" />
        </section>

        <!-- 15. USER ACCOUNT MANAGEMENT SCREEN (KRDS + RBAC) -->
        <section v-if="activeTab === 'users'">
          <UsersView @notify="onChildNotify" />
        </section>

        <!-- 16. INTERACTIVE HANDS-ON USER MANUAL (Topbar Menu) -->
        <section v-if="activeTab === 'manual'">
          <UserManualView
            :control-plane-base-url="settingsData.control_plane_base_url || 'http://localhost:8000'"
            @navigate="selectTab"
            @notify="onChildNotify"
          />
        </section>
      </main>
    </div>

    <!-- ================================================================
         UI Standard v3.0 Section 4 — Layer Pop-ups (General & Delete)
         ================================================================ -->

    <!-- Pop-up: Register / Edit Physical Source Server (Dynamic Size: md — 9 rows, 1 item/row) -->
    <ModalPopup
      :open="showCreateSourceModal"
      size="md"
      :title="editingSourceId ? `원본 물리 서버 정보 수정 (${editingSourceId})` : '신규 물리 원본 서버 등록 (Credential 암호화 저장)'"
      @close="closeSourceModal"
    >
      <form id="create-source-form" class="ui-form-rows" @submit.prevent="registerSource">
        <div class="ui-form-row">
          <label for="src-hostname" class="ui-form-label"><span class="ui-required-mark">*</span>Hostname</label>
          <div class="ui-form-control">
            <input id="src-hostname" v-model="newSource.hostname" placeholder="e.g. billing-db-01.corp.internal" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-os-type" class="ui-form-label">OS Type</label>
          <div class="ui-form-control">
            <select
              id="src-os-type"
              v-model="newSource.os_type"
              @change="onSourceOsTypeChange"
            >
              <option value="Linux">Linux (Agentless SSH)</option>
              <option value="Windows">Windows (Agentless WinRM)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-address" class="ui-form-label"><span class="ui-required-mark">*</span>IP / Address</label>
          <div class="ui-form-control">
            <input id="src-address" v-model="newSource.address" placeholder="10.20.10.50" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-port" class="ui-form-label"><span class="ui-required-mark">*</span>접속 포트 (Port)</label>
          <div class="ui-form-control">
            <input id="src-port" v-model.number="newSource.port" type="number" min="1" max="65535" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-auth-type" class="ui-form-label">인증 방식</label>
          <div class="ui-form-control">
            <select id="src-auth-type" v-model="newSource.auth_type" @change="onSourceAuthTypeChange">
              <option value="ssh_key">SSH Private Key (.pem)</option>
              <option value="ssh_password">SSH Password</option>
              <option value="winrm_ntlm">WinRM NTLM</option>
              <option value="winrm_password">WinRM Password</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-username" class="ui-form-label"><span class="ui-required-mark">*</span>계정 (Username)</label>
          <div class="ui-form-control">
            <input id="src-username" v-model="newSource.username" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-secret" class="ui-form-label">
            <span v-if="!editingSourceId" class="ui-required-mark">*</span>{{ isPemAuthMode ? 'SSH Key (.pem)' : 'SSH Key / Password' }}
          </label>
          <div class="ui-form-control credential-control">
            <div v-if="editingSourceId" class="pem-upload-hint" style="margin-bottom: 0.25rem;">
              비워 두면 기존에 AES-256-GCM 암호화 저장된 키/패스워드가 유지됩니다. 교체할 경우에만 새로 입력하거나 <code>.pem</code> 파일을 선택하세요.
            </div>
            <div class="cred-mode-tabs" role="group" aria-label="인증 자격 증명 입력 방식 선택">
              <button
                type="button"
                class="cred-mode-btn"
                :class="{ active: isPemAuthMode }"
                :aria-pressed="isPemAuthMode"
                @click="setSourceCredentialMode('pem')"
              >
                PEM 파일 등록 (.pem)
              </button>
              <button
                type="button"
                class="cred-mode-btn"
                :class="{ active: !isPemAuthMode }"
                :aria-pressed="!isPemAuthMode"
                @click="setSourceCredentialMode('password')"
              >
                패스워드 입력
              </button>
            </div>

            <template v-if="isPemAuthMode">
              <div class="pem-upload-bar">
                <input
                  ref="pemFileInputRef"
                  id="src-pem-file"
                  type="file"
                  accept=".pem,.key,.ppk,application/x-pem-file,text/plain"
                  class="sr-only"
                  aria-label="SSH 개인키 PEM 파일 선택"
                  @change="handlePemFileSelect"
                />
                <button
                  type="button"
                  class="ui-btn ui-btn-gray pem-upload-btn"
                  @click="triggerPemFilePicker"
                >
                  .pem 파일 선택
                </button>
                <div v-if="pemFileName" class="pem-file-chip">
                  <span class="pem-file-name">{{ pemFileName }}</span>
                  <span class="pem-file-meta">({{ formatPemFileSize(pemFileSize) }})</span>
                  <button
                    type="button"
                    class="pem-clear-btn"
                    aria-label="선택된 PEM 파일 제거"
                    @click="clearPemFile"
                  >
                    제거
                  </button>
                </div>
                <span v-else class="pem-upload-hint">.pem / .key 파일을 업로드하거나 아래에 직접 붙여넣으세요.</span>
              </div>
              <textarea
                id="src-secret"
                v-model="newSource.secret_payload"
                rows="4"
                class="pem-textarea"
                spellcheck="false"
                autocomplete="off"
                placeholder="-----BEGIN OPENSSH PRIVATE KEY-----&#10;...&#10;-----END OPENSSH PRIVATE KEY-----"
                :required="!editingSourceId"
              />
              <div v-if="pemFileError" class="ui-error-msg" role="alert">{{ pemFileError }}</div>
              <div v-else-if="hasValidPemHeader" class="pem-valid-hint">
                PEM 개인키 형식 확인됨 · AES-256-GCM 암호화 저장
              </div>
            </template>

            <template v-else>
              <div class="password-input-wrap">
                <input
                  id="src-secret"
                  v-model="newSource.secret_payload"
                  :type="showSourcePassword ? 'text' : 'password'"
                  autocomplete="new-password"
                  :placeholder="editingSourceId ? '변경 시에만 새 패스워드 입력 (비워 두면 기존 유지)' : '접속 패스워드를 입력하세요 (AES-256-GCM 암호화 저장)'"
                  :required="!editingSourceId"
                />
                <button
                  type="button"
                  class="ui-btn ui-btn-gray pwd-toggle-btn"
                  :aria-pressed="showSourcePassword"
                  @click="showSourcePassword = !showSourcePassword"
                >
                  {{ showSourcePassword ? '숨기기' : '보기' }}
                </button>
              </div>
            </template>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-os-hint" class="ui-form-label">OS 버전 힌트</label>
          <div class="ui-form-control">
            <input id="src-os-hint" v-model="newSource.os_version_hint" placeholder="Ubuntu 24.04 LTS / Windows Server 2025" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="src-sim-profile" class="ui-form-label">시뮬레이션 프로파일</label>
          <div class="ui-form-control">
            <select id="src-sim-profile" v-model="newSource.simulation_profile">
              <option value="standard">Standard (UEFI/GPT + LVM/VSS + CBT 지원)</option>
              <option value="legacy_bios">Legacy BIOS/MBR</option>
              <option value="bitlocker_enabled">BitLocker 암호화 활성화 (사전 검사 차단 검증용)</option>
              <option value="non_lvm_no_cbt">Non-LVM / CBT 미지원 (증분 복제 차단 검증용)</option>
            </select>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" :disabled="isRegisteringSource" @click="closeSourceModal">취소</button>
        <button type="submit" form="create-source-form" class="ui-btn" :disabled="isRegisteringSource">
          {{ isRegisteringSource ? (editingSourceId ? '수정 저장 중...' : '등록 및 Discovery 중...') : (editingSourceId ? '원본 서버 수정 저장' : '원본 서버 등록') }}
        </button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Delete Physical Source Server Confirmation (Delete Pop-up 480x300) -->
    <ModalPopup
      :open="Boolean(deletingSource)"
      title="원본 서버 삭제"
      variant="delete"
      @close="deletingSource = null"
    >
      <p v-if="deletingSource">
        원본 서버 <strong>{{ deletingSource.hostname }}</strong> (<code>{{ deletingSource.id }}</code>)를 삭제하시겠습니까?<br />
        연결된 Credential 및 Discovery 정보도 함께 제거됩니다.
      </p>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="deletingSource = null">취소</button>
        <button type="button" class="ui-btn btn-danger" @click="confirmRemoveSource">삭제 확인</button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Create / Edit Migration Plan (Dynamic Size: lg — 11 rows, 1 item/row) -->
    <ModalPopup
      :open="showCreatePlanModal"
      size="lg"
      :title="editingPlanId ? `마이그레이션 계획 수정 (${editingPlanId})` : '마이그레이션 계획 생성 (Migration Plan Wizard)'"
      @close="closePlanModal"
    >
      <form id="create-plan-form" class="ui-form-rows" @submit.prevent="submitMigrationPlan">
        <div class="ui-form-row">
          <label for="plan-name" class="ui-form-label"><span class="ui-required-mark">*</span>계획 이름 (Plan Name)</label>
          <div class="ui-form-control">
            <input id="plan-name" v-model="newPlan.name" placeholder="legacy-linux-server-01-plan" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-source" class="ui-form-label"><span class="ui-required-mark">*</span>원본 서버 선택</label>
          <div class="ui-form-control">
            <SearchableSelect
              id="plan-source"
              v-model="newPlan.source_id"
              :options="sourceSelectOptions"
              :quick-filters="sourceQuickFilters"
              :disabled="Boolean(editingPlanId)"
              aria-label="Migration Plan 원본 서버 선택"
              placeholder="원본 서버를 검색하여 선택하세요"
              search-placeholder="호스트명, IP, OS, 펌웨어, Precheck 검색..."
              @change="onPlanSourceChange"
            />
          </div>
        </div>
        <div v-if="planSourceDisks.length > 0" class="ui-form-row">
          <span class="ui-form-label">대상 디스크 및 볼륨 재구성</span>
          <div class="ui-form-control credential-control">
            <div style="display: flex; flex-direction: column; gap: 0.45rem; width: 100%;">
              <div
                v-for="d in planSourceDisks"
                :key="d.id"
                style="display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; flex-wrap: wrap; padding: 0.45rem 0.6rem; border: 1px solid var(--default-border-color); border-radius: 3px; background: var(--sub-surface);"
              >
                <label :for="`plan-dsk-${d.id}`" class="ui-form-check-inline" style="margin: 0; gap: 0.45rem; flex: 1; min-width: 180px;">
                  <input
                    :id="`plan-dsk-${d.id}`"
                    type="checkbox"
                    :checked="isPlanDiskSelected(d.id)"
                    @change="togglePlanDiskSelection(d.id, $event.target.checked)"
                  />
                  <span>
                    <strong><code>{{ d.device }}</code></strong>
                    <span style="font-size: 0.74rem; color: var(--font-desc-color); margin-left: 0.35rem;">
                      물리 {{ Math.ceil((d.size_bytes || 0) / 1073741824) }} GiB / 사용 {{ ((d.used_bytes || 0) / 1073741824).toFixed(1) }} GiB
                    </span>
                    <span
                      v-if="((d.used_bytes || 0) / 1073741824) > (settingsData.max_backup_image_gib || 300)"
                      class="badge badge-danger"
                      style="margin-left: 0.3rem;"
                    >
                      백업 상한({{ settingsData.max_backup_image_gib || 300 }}GiB) 초과
                    </span>
                    <span
                      v-else-if="newPlan.auto_shrink_enabled && Math.ceil((d.size_bytes || 0) / 1073741824) >= Number(newPlan.auto_shrink_threshold_gib || 300) && recommendedPlanDiskSizeGib(d) <= Math.ceil((d.size_bytes || 0) / 1073741824) - 5"
                      class="badge badge-info"
                      style="margin-left: 0.3rem;"
                    >
                      자동 축소 → {{ recommendedPlanDiskSizeGib(d) }}GiB (사용+{{ newPlan.auto_shrink_headroom_pct || 30 }}%)
                    </span>
                    <span
                      v-else-if="Math.ceil((d.size_bytes || 0) / 1073741824) > (settingsData.max_vm_volume_gib || 500)"
                      class="badge badge-warn"
                      style="margin-left: 0.3rem;"
                    >
                      {{ settingsData.max_vm_volume_gib || 500 }}GiB 이하 재구성 권장
                    </span>
                  </span>
                </label>
                <div style="display: flex; align-items: center; gap: 0.35rem;">
                  <span style="font-size: 0.72rem; color: var(--font-desc-color); white-space: nowrap;">목표 VM 볼륨(GiB):</span>
                  <input
                    :aria-label="`${d.device} 목표 VM 볼륨 크기 (GiB)`"
                    type="number"
                    min="10"
                    :max="settingsData.max_vm_volume_gib || 500"
                    :value="newPlan.target_volume_sizes_gib[d.id] ?? recommendedPlanDiskSizeGib(d)"
                    :disabled="!isPlanDiskSelected(d.id)"
                    style="width: 92px; padding: 0.25rem 0.45rem;"
                    @input="setPlanDiskTargetSize(d.id, $event.target.value)"
                  />
                </div>
              </div>
              <label for="plan-per-disk-stream" class="ui-form-check-inline" style="justify-content: flex-start; margin-top: 0.15rem;">
                <input id="plan-per-disk-stream" v-model="newPlan.per_disk_streaming" type="checkbox" />
                <span>저용량 Staging 모드 (디스크별 개별 백업·등록 및 즉시 정리 권장)</span>
              </label>
              <div style="display: flex; flex-wrap: wrap; align-items: center; gap: 0.6rem; margin-top: 0.2rem;">
                <label for="plan-auto-shrink" class="ui-form-check-inline" style="justify-content: flex-start;">
                  <input id="plan-auto-shrink" v-model="newPlan.auto_shrink_enabled" type="checkbox" @change="recomputePlanDiskTargetSizes" />
                  <span>대용량 디스크 자동 볼륨 축소 (원본 무영향, 스테이징 오프라인 축소)</span>
                </label>
                <div v-if="newPlan.auto_shrink_enabled" style="display: flex; align-items: center; gap: 0.35rem; font-size: 0.74rem; color: var(--font-desc-color);">
                  <span>기준(GiB):</span>
                  <input
                    v-model.number="newPlan.auto_shrink_threshold_gib"
                    aria-label="자동 볼륨 축소 기준 크기 (GiB)"
                    type="number"
                    min="20"
                    max="4096"
                    style="width: 72px; padding: 0.2rem 0.4rem;"
                    @change="recomputePlanDiskTargetSizes"
                  />
                  <span>여유율(%):</span>
                  <input
                    v-model.number="newPlan.auto_shrink_headroom_pct"
                    aria-label="자동 볼륨 축소 여유율 (%)"
                    type="number"
                    min="10"
                    max="100"
                    style="width: 62px; padding: 0.2rem 0.4rem;"
                    @change="recomputePlanDiskTargetSizes"
                  />
                  <span>실패 시:</span>
                  <select
                    v-model="newPlan.shrink_failure_policy"
                    aria-label="축소 실패 시 정책"
                    style="width: auto; padding: 0.2rem 0.4rem; font-size: 0.74rem;"
                  >
                    <option value="fail_fast">즉시 중단 (권장 — 2TB 등록 차단)</option>
                    <option value="fallback_original">원본 크기 폴백 (이미지=PVC 일치)</option>
                  </select>
                </div>
              </div>
              <div class="pem-upload-hint">
                {{ newPlan.auto_shrink_threshold_gib || 300 }} GiB 이상 디스크는 스테이징에서 실제 사용량 + {{ newPlan.auto_shrink_headroom_pct || 30 }}% 크기로 2-Tier 오프라인 축소(Tier 1 In-place → Tier 2 신규 타겟 QCOW2 재구성, NTFS/ext4/XFS)를 수행해 QCOW2 가상 크기와 VM PVC를 일치시킵니다. (원본 서버 무영향, VM 볼륨 ≤ {{ settingsData.max_vm_volume_gib || 500 }} GiB)
              </div>
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-vm-name" class="ui-form-label"><span class="ui-required-mark">*</span>대상 Harvester VM 이름</label>
          <div class="ui-form-control credential-control">
            <input
              id="plan-vm-name"
              v-model="newPlan.vm_name"
              :class="{ 'is-error': isPlanVmNameInvalid }"
              placeholder="legacy-linux-01-vm (소문자, 숫자, 하이픈만 허용)"
              required
            />
            <div v-if="isPlanVmNameInvalid" class="pem-upload-bar" role="alert">
              <span class="ui-error-msg">
                RFC 1123 규칙 위반: 영문 소문자(a-z), 숫자(0-9), 하이픈(-)만 허용됩니다 (마침표 '.' 불가).
              </span>
              <button
                type="button"
                class="ui-btn ui-btn-gray pem-upload-btn"
                @click="newPlan.vm_name = suggestedPlanVmName"
              >
                권장 이름으로 변환 ({{ suggestedPlanVmName }})
              </button>
            </div>
            <div v-else class="pem-upload-hint">
              Kubernetes/Harvester RFC 1123 규칙 준수 (소문자·숫자·하이픈, 최대 63자)
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-cluster-id" class="ui-form-label"><span class="ui-required-mark">*</span>대상 Infinitystack API</label>
          <div class="ui-form-control credential-control">
            <select id="plan-cluster-id" v-model="newPlan.cluster_id" required @change="onPlanClusterChange">
              <option
                v-for="ep in harvesterEndpoints"
                :key="ep.id"
                :value="ep.id"
              >
                {{ ep.name }}{{ ep.is_default ? ' (기본)' : '' }} — {{ ep.api_url }}
              </option>
              <option
                v-if="newPlan.cluster_id && !harvesterEndpoints.some(e => e.id === newPlan.cluster_id)"
                :value="newPlan.cluster_id"
              >
                {{ newPlan.cluster_id }} (저장된 클러스터)
              </option>
            </select>
            <div class="pem-upload-hint">
              플랫폼 환경 설정 현황에 등록된 Infinitystack API({{ harvesterEndpoints.length }}개) 중 대상 클러스터를 선택합니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-namespace" class="ui-form-label"><span class="ui-required-mark">*</span>Namespace</label>
          <div class="ui-form-control credential-control">
            <div class="password-input-wrap">
              <select id="plan-namespace" v-model="newPlan.namespace" required>
                <option v-if="isLoadingHarvesterResources && harvesterNamespaces.length === 0" value="default">
                  Namespace 목록 조회 중...
                </option>
                <option
                  v-for="ns in harvesterNamespaces"
                  :key="ns.name"
                  :value="ns.name"
                >
                  {{ ns.name }}{{ ns.is_default ? ' (기본)' : '' }}
                </option>
                <option
                  v-if="newPlan.namespace && !harvesterNamespaces.some(n => n.name === newPlan.namespace)"
                  :value="newPlan.namespace"
                >
                  {{ newPlan.namespace }}
                </option>
              </select>
              <button
                type="button"
                class="ui-btn ui-btn-gray pwd-toggle-btn"
                :disabled="isLoadingHarvesterResources"
                @click="loadHarvesterResources"
              >
                {{ isLoadingHarvesterResources ? '조회 중...' : '재조회' }}
              </button>
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-storage-class" class="ui-form-label"><span class="ui-required-mark">*</span>StorageClass</label>
          <div class="ui-form-control credential-control">
            <div class="password-input-wrap">
              <select id="plan-storage-class" v-model="newPlan.storage_class" required>
                <option v-if="isLoadingHarvesterResources && harvesterStorageClasses.length === 0" value="harvester-longhorn">
                  StorageClass 목록 조회 중...
                </option>
                <option
                  v-for="sc in harvesterStorageClasses"
                  :key="sc.name"
                  :value="sc.name"
                >
                  {{ sc.name }}{{ sc.is_default ? ' (기본)' : '' }}{{ sc.provisioner ? ` · ${sc.provisioner}` : '' }}
                </option>
                <option
                  v-if="newPlan.storage_class && !harvesterStorageClasses.some(s => s.name === newPlan.storage_class)"
                  :value="newPlan.storage_class"
                >
                  {{ newPlan.storage_class }}
                </option>
              </select>
              <button
                type="button"
                class="ui-btn ui-btn-gray pwd-toggle-btn"
                :disabled="isLoadingHarvesterResources"
                @click="loadHarvesterResources"
              >
                {{ isLoadingHarvesterResources ? '조회 중...' : '재조회' }}
              </button>
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-network" class="ui-form-label"><span class="ui-required-mark">*</span>대상 네트워크 (Infinitystack)</label>
          <div class="ui-form-control credential-control">
            <div class="password-input-wrap">
              <select id="plan-network" v-model="newPlan.network_name" required>
                <option v-if="isLoadingHarvesterResources && harvesterNetworks.length === 0" value="">
                  Infinitystack 네트워크 목록 조회 중...
                </option>
                <option
                  v-for="net in harvesterNetworks"
                  :key="net.id"
                  :value="net.id"
                >
                  {{ net.id }} ({{ net.network_type }}{{ net.vlan_id ? ` · VLAN ${net.vlan_id}` : '' }}{{ net.cluster_network ? ` · ${net.cluster_network}` : '' }})
                </option>
                <option
                  v-if="newPlan.network_name && !harvesterNetworks.some(n => n.id === newPlan.network_name)"
                  :value="newPlan.network_name"
                >
                  {{ newPlan.network_name }} (현재 저장된 값 — 클러스터 목록에 없음)
                </option>
              </select>
              <button
                type="button"
                class="ui-btn ui-btn-gray pwd-toggle-btn"
                :disabled="isLoadingHarvesterResources"
                @click="loadHarvesterResources"
              >
                {{ isLoadingHarvesterResources ? '조회 중...' : '재조회' }}
              </button>
            </div>
            <div class="pem-upload-hint">
              Infinitystack 클러스터의 실제 NetworkAttachmentDefinition(VLAN/Overlay) 및 Management 네트워크를 조회해 선택합니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-nic-model" class="ui-form-label"><span class="ui-required-mark">*</span>대상 네트워크 모델 (NIC)</label>
          <div class="ui-form-control credential-control">
            <select id="plan-nic-model" v-model="newPlan.nic_model" required>
              <option value="virtio">virtio (권장 · 고성능 반가상화 NIC)</option>
              <option value="e1000">e1000 (Intel 82540EM Gigabit · 레거시 호환)</option>
              <option value="e1000e">e1000e (Intel 82574L PCIe · Windows 기본 호환)</option>
              <option value="ne2k_pci">ne2k_pci (NE2000 PCI)</option>
              <option value="pcnet">pcnet (AMD PCnet-PCI II)</option>
              <option value="rtl8139">rtl8139 (Realtek RTL8139)</option>
            </select>
            <div class="pem-upload-hint">
              Infinitystack(Harvester) 가상머신 네트워크 인터페이스 모델 6종 중 선택합니다. (VirtIO 드라이버 미설치 Windows 초기 부팅 시 <code>e1000</code>/<code>e1000e</code> 권장)
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">SSH Key (Infinitystack KeyPair)</span>
          <div class="ui-form-control credential-control">
            <div class="pem-upload-bar">
              <button
                type="button"
                class="ui-btn ui-btn-gray pem-upload-btn"
                :disabled="isLoadingHarvesterResources"
                @click="loadHarvesterResources"
              >
                {{ isLoadingHarvesterResources ? 'SSH Key 조회 중...' : 'SSH Key 목록 재조회' }}
              </button>
              <span class="pem-upload-hint">
                조회된 키 {{ harvesterSshKeys.length }}건 · 선택 {{ (newPlan.ssh_key_names || []).length }}건
              </span>
            </div>
            <div v-if="harvesterSshKeys.length" style="display: flex; flex-direction: column; gap: 6px; width: 100%;">
              <label
                v-for="kp in harvesterSshKeys"
                :key="kp.id"
                :for="`plan-sshkey-${kp.id.replace(/[^a-zA-Z0-9_-]/g, '-')}`"
                class="ui-form-check-inline"
                style="justify-content: flex-start;"
              >
                <input
                  :id="`plan-sshkey-${kp.id.replace(/[^a-zA-Z0-9_-]/g, '-')}`"
                  v-model="newPlan.ssh_key_names"
                  type="checkbox"
                  :value="kp.id"
                />
                <span><code>{{ kp.id }}</code> <small style="color: var(--font-desc-color);">{{ kp.public_key_preview }}</small></span>
              </label>
            </div>
            <div v-else class="pem-upload-hint">
              조회된 Infinitystack SSH KeyPair가 없습니다. (선택 없이 진행 가능)
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-cpu" class="ui-form-label">대상 VM vCPU (Cores)</label>
          <div class="ui-form-control">
            <input id="plan-cpu" v-model.number="newPlan.cpu" type="number" min="1" max="128" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-memory" class="ui-form-label">대상 VM Memory (GiB)</label>
          <div class="ui-form-control">
            <input id="plan-memory" v-model.number="newPlan.memory_gib" type="number" min="2" max="512" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-consistency" class="ui-form-label">요구 일관성 수준</label>
          <div class="ui-form-control credential-control">
            <select id="plan-consistency" v-model="newPlan.required_level">
              <option value="application-consistent">Application-consistent (VSS Writer / Quiesce Hook)</option>
              <option value="filesystem-consistent">Filesystem-consistent (fsfreeze / Flush)</option>
              <option value="crash-consistent">Crash-consistent (Non-LVM 직접 블록 복제 권장)</option>
            </select>
            <label for="plan-allow-crash" class="ui-form-check-inline" style="justify-content: flex-start;">
              <input id="plan-allow-crash" v-model="newPlan.allow_crash_consistent" type="checkbox" />
              <span>Crash-consistent 폴백 허용 (Non-LVM 서버 직접 블록 복제 시 필요)</span>
            </label>
            <div v-if="selectedPlanSource?.snapshot_mechanism === 'FS_FREEZE'" class="pem-upload-hint">
              선택한 서버는 Non-LVM(<code>FS_FREEZE</code>) 구성입니다. 유지보수 창(쓰기 최소화) 또는 Crash-consistent 허용 상태로 복제를 진행합니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-incremental" class="ui-form-label">증분 복제 정책</label>
          <div class="ui-form-control">
            <select id="plan-incremental" v-model="newPlan.incremental_copy">
              <option value="optional">Optional (초기 복제 우선, CBT/Hash-Delta 지원 시 증분)</option>
              <option value="disabled">Disabled (초기 전체 복제만 수행)</option>
              <option value="required">Required (증분 불가 시 사전 차단)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-rep-mode" class="ui-form-label">증분 복제 방식 (PRD v1.2)</label>
          <div class="ui-form-control">
            <select id="plan-rep-mode" v-model="newPlan.replication_mode">
              <option value="auto">Auto (Native CBT 우선, 미지원 시 fallback)</option>
              <option value="hash_delta">Hash-Delta (4 MiB 논리 블록 해시 비교 — P0 후보)</option>
              <option value="cbt">Native CBT (Go Agent dm-era / Win CBT Filter)</option>
              <option value="full_recopy">Full Re-copy (전체 재복제 모드)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-cutover-mode" class="ui-form-label">전환 방식 (Cutover Mode)</label>
          <div class="ui-form-control credential-control">
            <select id="plan-cutover-mode" v-model="newPlan.cutover_mode">
              <option value="direct">단일 전환 — Direct 1-Pass (권장 · 이미지 1회 등록 후 기존 VM 승격)</option>
              <option value="two_stage">2단계 검증 전환 — Test + Final (최종 증분 재동기화 · Final VM 교체 생성)</option>
            </select>
            <div class="pem-upload-hint">
              <template v-if="newPlan.cutover_mode === 'two_stage'">
                2-Stage 모드: Cutover 시 최종 증분 동기화·재적응·Final 이미지 업로드를 수행하고 기존 Test VM을 Final VM으로 교체한 뒤 Test 이미지를 자동 정리합니다.
              </template>
              <template v-else>
                Direct 1-Pass 모드(기본): 12~14단계 중복 변환·업로드를 생략하고 8~9단계에서 검증된 이미지와 VM을 그대로 운영 전환하여 시간·스토리지를 약 50% 절감합니다.
              </template>
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-max-downtime" class="ui-form-label">허용 최대 중단 시간 (초)</label>
          <div class="ui-form-control">
            <input id="plan-max-downtime" v-model.number="newPlan.max_downtime_seconds" type="number" min="60" max="86400" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-disk-bus" class="ui-form-label">Disk Bus</label>
          <div class="ui-form-control">
            <select id="plan-disk-bus" v-model="newPlan.disk_bus">
              <option value="virtio">virtio (고성능 기본)</option>
              <option value="sata">sata (초기 부팅 호환성 우선)</option>
              <option value="scsi">scsi</option>
            </select>
          </div>
        </div>
        <div v-if="(selectedPlanSource?.os_type || '').toLowerCase() === 'windows'" class="ui-form-row">
          <label for="plan-virtio-image" class="ui-form-label">Windows VirtIO 이미지</label>
          <div class="ui-form-control credential-control">
            <input
              id="plan-virtio-image"
              v-model="newPlan.virtio_container_disk_image"
              placeholder="registry.suse.com/suse/vmdp/vmdp:2.5.5 (비우면 미장착)"
            />
            <div class="pem-upload-hint">
              Windows VM에 VirtIO 드라이버 CD-ROM(<code>containerDisk</code>)으로 장착됩니다. 폐쇄망 사설 레지스트리 주소로 수정하거나, 비워두면 CD-ROM을 장착하지 않습니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="plan-rollback-policy" class="ui-form-label">Rollback 안전 정책</label>
          <div class="ui-form-control">
            <select id="plan-rollback-policy" v-model="newPlan.rollback_policy">
              <option value="READ_ONLY_UNTIL_VALIDATED">검증 완료까지 대상 VM 쓰기 차단 (권장)</option>
              <option value="REVERSE_SYNC">대상 VM 변경분 원본 역방향 동기화</option>
              <option value="OPERATOR_ACKNOWLEDGED_DIVERGENCE">데이터 분기 가능성 운영자 승인 후 원본 재가동</option>
            </select>
          </div>
        </div>
        <div v-if="!editingPlanId" class="ui-form-row">
          <label for="plan-idempotency" class="ui-form-label">Idempotency-Key</label>
          <div class="ui-form-control">
            <input id="plan-idempotency" v-model="newPlan.idempotency_key" />
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" :disabled="isSavingPlan" @click="closePlanModal">취소</button>
        <button type="submit" form="create-plan-form" class="ui-btn" :disabled="isSavingPlan">
          {{ isSavingPlan ? '저장 및 사전검증 중...' : (editingPlanId ? '수정 저장 및 사전검증' : 'Migration Plan 생성') }}
        </button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Delete Migration Plan Confirmation (Delete Pop-up 480x300) -->
    <ModalPopup
      :open="Boolean(deletingPlan)"
      title="마이그레이션 계획 삭제"
      variant="delete"
      @close="deletingPlan = null"
    >
      <p v-if="deletingPlan">
        <strong>{{ deletingPlan.name }}</strong> (<code>{{ deletingPlan.id }}</code>)<br />
        마이그레이션 계획을 삭제하시겠습니까?<br />
        진행 중인 작업이 없는 경우에만 삭제되며, 삭제 후에는 되돌릴 수 없습니다.
      </p>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="deletingPlan = null">취소</button>
        <button type="button" class="ui-btn btn-danger" @click="confirmDeletePlan">삭제 확인</button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Delete Migration Job Confirmation (Delete Pop-up 480x300) -->
    <ModalPopup
      :open="Boolean(deletingJob)"
      title="마이그레이션 작업(Job) 삭제"
      variant="delete"
      @close="deletingJob = null"
    >
      <div v-if="deletingJob" style="display: flex; flex-direction: column; gap: 0.65rem;">
        <p>
          <strong>{{ deletingJob.id }}</strong> ({{ deletingJob.source_hostname }} · <code>{{ deletingJob.state }}</code>)<br />
          작업을 삭제하시겠습니까? 삭제 후에는 되돌릴 수 없습니다.
        </p>
        <label for="del-job-harvester" class="ui-form-check-inline" style="justify-content: flex-start;">
          <input id="del-job-harvester" v-model="deleteJobOpts.cleanup_harvester" type="checkbox" />
          <span>Harvester의 해당 Job 소유 이미지/테스트 VM 함께 삭제</span>
        </label>
        <label for="del-job-staging" class="ui-form-check-inline" style="justify-content: flex-start;">
          <input id="del-job-staging" v-model="deleteJobOpts.cleanup_staging" type="checkbox" />
          <span>Staging 임시 파일 디렉터리 함께 삭제 (디스크 공간 회수)</span>
        </label>
      </div>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" :disabled="isDeletingJob" @click="deletingJob = null">취소</button>
        <button type="button" class="ui-btn btn-danger" :disabled="isDeletingJob" @click="confirmDeleteJob">
          {{ isDeletingJob ? '삭제 중...' : '작업 삭제 확인' }}
        </button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Rollback Configuration & Execution (Dynamic Size: sm — 2 rows) -->
    <ModalPopup
      :open="showRollbackModal"
      size="sm"
      title="Rollback 복귀 설정 및 데이터 분기 보호"
      @close="showRollbackModal = false"
    >
      <p style="font-size: 0.84rem; color: var(--text-secondary); margin-bottom: 0.9rem;">
        대상 VM이 운영 네트워크로 전환되어 신규 데이터를 쓰기 시작한 후에는 단순 복귀 시 데이터 분기가 발생할 수 있습니다.
      </p>
      <div class="ui-form-rows">
        <div class="ui-form-row">
          <label for="rollback-mode-select" class="ui-form-label">Rollback 실행 방식</label>
          <div class="ui-form-control">
            <select id="rollback-mode-select" v-model="rollbackForm.rollback_mode">
              <option value="READ_ONLY_UNTIL_VALIDATED">READ_ONLY_UNTIL_VALIDATED (안전 복귀)</option>
              <option value="REVERSE_SYNC">REVERSE_SYNC (역동기화 후 복귀)</option>
              <option value="OPERATOR_ACKNOWLEDGED_DIVERGENCE">OPERATOR_ACKNOWLEDGED_DIVERGENCE (분기 감수 승인)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">데이터 분기 위험 승인</span>
          <div class="ui-form-control">
            <label for="ack-div" class="ui-form-check-inline">
              <input id="ack-div" v-model="rollbackForm.acknowledge_data_divergence_risk" type="checkbox" />
              <span>데이터 분기 분석 완료 및 수동 승인</span>
            </label>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="rollback-div-note" class="ui-form-label">데이터 분기 분석 메모</label>
          <div class="ui-form-control">
            <input id="rollback-div-note" v-model="rollbackForm.divergence_analysis_note" placeholder="운영 쓰기 발생 시 분기 영향도 분석 기록" />
          </div>
        </div>
      </div>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showRollbackModal = false">닫기</button>
        <button type="button" class="ui-btn ui-btn-outline" @click="runRollbackPrepare">Rollback 사전검증</button>
        <button type="button" class="ui-btn btn-danger" @click="runRollbackExecute">원본 서버로 Rollback 실행</button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Edit Platform Runtime Settings (Dynamic Size: lg) -->
    <ModalPopup
      :open="showSettingsModal"
      size="lg"
      title="플랫폼 환경 설정 수정 (Administrator 권한)"
      @close="showSettingsModal = false"
    >
      <form id="edit-settings-form" class="ui-form-rows" @submit.prevent="saveRuntimeSettings">
        <div class="ui-form-row">
          <label for="set-exec-mode" class="ui-form-label">Adapter 실행 모드</label>
          <div class="ui-form-control">
            <select id="set-exec-mode" v-model="settingsForm.execution_mode">
              <option value="simulation">simulation (로컬 시뮬레이션 + 워크플로우 검증)</option>
              <option value="production">production (실제 SSH / WinRM / qemu-img / Infinitystack API 호출)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-dns-servers" class="ui-form-label">DNS 서버 (쉼표 구분)</label>
          <div class="ui-form-control">
            <input id="set-dns-servers" v-model="settingsForm.dns_servers_text" placeholder="8.8.8.8, 8.8.4.4" />
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">Infinitystack API 관리</span>
          <div class="ui-form-control">
            <div class="pem-upload-hint">
              현재 <strong>{{ harvesterEndpoints.length }}개</strong>의 Infinitystack API가 등록되어 있습니다.
              API 추가·수정·삭제 및 기본 지정은 '플랫폼 환경 설정 현황'의 <strong>Infinitystack v1.8.2 API 등록 목록</strong>에서 관리해 주세요.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-staging-url" class="ui-form-label">Staging Image URL</label>
          <div class="ui-form-control">
            <input id="set-staging-url" v-model="settingsForm.staging_base_url" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-max-retries" class="ui-form-label">최대 재시도 횟수</label>
          <div class="ui-form-control">
            <input id="set-max-retries" v-model.number="settingsForm.max_retries" type="number" min="0" max="20" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-rust-enabled" class="ui-form-label">Rust gRPC Engine</label>
          <div class="ui-form-control">
            <select id="set-rust-enabled" v-model="settingsForm.rust_engine_enabled">
              <option :value="false">Disabled (MVP Python Replication Engine 사용)</option>
              <option :value="true">Enabled (Rust gRPC v1 Engine 연동)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-rust-endpoint" class="ui-form-label">Rust Engine Endpoint</label>
          <div class="ui-form-control">
            <input id="set-rust-endpoint" v-model="settingsForm.rust_engine_endpoint" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-storage-class" class="ui-form-label">기본 StorageClass (P0)</label>
          <div class="ui-form-control">
            <input id="set-storage-class" v-model="settingsForm.default_storage_class" placeholder="harvester-longhorn" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-cutover-sod" class="ui-form-label">Cutover 직무 분리 (SoD)</label>
          <div class="ui-form-control">
            <select id="set-cutover-sod" v-model="settingsForm.cutover_enforce_sod">
              <option :value="false">기본 호환 모드 (Cutover Approver / Operator 허용)</option>
              <option :value="true">엄격 분리 (Approver 승인 ↔ 별도 Operator 실행 강제)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-harvester-import-mode" class="ui-form-label">Harvester 이미지 등록 방식</label>
          <div class="ui-form-control credential-control">
            <select id="set-harvester-import-mode" v-model="settingsForm.harvester_image_import_mode">
              <option value="auto">Auto (Staging URL이 외부 IP/도메인이면 고속 URL Download 우선 · 권장)</option>
              <option value="download">URL Download (Harvester가 Staging URL에서 직접 다운로드 · 3배+ 고속)</option>
              <option value="upload">Direct Upload (Worker에서 curl 직접 스트리밍 업로드)</option>
            </select>
            <div class="pem-upload-hint">
              Harvester 노드에서 Staging Base URL(예: <code>http://192.168.202.11:8000/staging-images</code>)로 접근 가능하면 URL Download가 파일 업로드보다 3배 이상 빠릅니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-max-backup-gib" class="ui-form-label">백업 이미지 최대 용량 (GiB)</label>
          <div class="ui-form-control">
            <input id="set-max-backup-gib" v-model.number="settingsForm.max_backup_image_gib" type="number" min="20" max="2048" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-max-vm-vol-gib" class="ui-form-label">생성 VM 볼륨 최대 용량 (GiB)</label>
          <div class="ui-form-control">
            <input id="set-max-vm-vol-gib" v-model.number="settingsForm.max_vm_volume_gib" type="number" min="20" max="4096" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-qcow2-compress" class="ui-form-label">QCOW2 이미지 압축 (-c)</label>
          <div class="ui-form-control credential-control">
            <select id="set-qcow2-compress" v-model="settingsForm.qcow2_compression_enabled">
              <option :value="true">Enabled (권장 · 스테이징 용량 및 Harvester 업로드 약 40~50% 절감)</option>
              <option :value="false">Disabled (무압축 변환 · CPU 사용량 최소화)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-auto-cleanup" class="ui-form-label">중간 스테이징 자동 정리</label>
          <div class="ui-form-control credential-control">
            <select id="set-auto-cleanup" v-model="settingsForm.staging_auto_cleanup_intermediates">
              <option :value="true">Enabled (권장 · 변환 후 작업본 및 업로드 완료 후 임시 이미지 즉시 삭제)</option>
              <option :value="false">Disabled (모든 중간 아티팩트 수동 정리 전까지 유지)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-smb-share" class="ui-form-label">Windows SMB 공유 (UNC)</label>
          <div class="ui-form-control credential-control">
            <input
              id="set-win-smb-share"
              v-model="settingsForm.windows_staging_smb_share"
              placeholder="예: \\172.21.73.106\p2v-staging (비우면 WinRM 전송 사용)"
            />
            <div class="pem-upload-hint">
              설정 시 Disk2vhd가 원본 로컬 디스크 대신 SMB 공유로 직접 VHDX를 생성하여 원본 여유 공간 부담을 없애고 LAN 속도로 캡처합니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-smb-local" class="ui-form-label">Worker SMB 로컬 경로</label>
          <div class="ui-form-control">
            <input
              id="set-win-smb-local"
              v-model="settingsForm.windows_staging_smb_local_path"
              placeholder="예: /var/lib/p2v/staging/smb (Worker 컨테이너 마운트 경로)"
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-smb-user" class="ui-form-label">SMB 접속 계정 (선택)</label>
          <div class="ui-form-control">
            <input
              id="set-win-smb-user"
              v-model="settingsForm.windows_staging_smb_username"
              placeholder="인증이 필요한 SMB 공유일 때 입력 (예: DOMAIN\\user 또는 p2vsmb)"
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-smb-pass" class="ui-form-label">SMB 접속 비밀번호 (선택)</label>
          <div class="ui-form-control credential-control">
            <input
              id="set-win-smb-pass"
              v-model="settingsForm.windows_staging_smb_password"
              type="password"
              :disabled="settingsForm.clear_windows_smb_password"
              placeholder="변경 시에만 입력 (AES-256-GCM 암호화 저장)"
            />
            <label
              v-if="settingsData.windows_staging_smb_password_configured"
              for="set-win-smb-clear-pass"
              class="ui-form-check-inline"
              style="justify-content: flex-start;"
            >
              <input id="set-win-smb-clear-pass" v-model="settingsForm.clear_windows_smb_password" type="checkbox" />
              <span>저장된 SMB 비밀번호 초기화</span>
            </label>
          </div>
        </div>

        <!-- Section: Disk Auto-Shrink Defaults -->
        <div class="ui-form-row" style="background: var(--subtle-bg, rgba(30, 110, 207, 0.06)); padding: 0.45rem 0.65rem; border-radius: 4px; margin-top: 0.5rem;">
          <strong style="font-size: 0.8rem;">대용량 디스크 2-Tier 오프라인 자동 축소 기본 정책</strong>
        </div>
        <div class="ui-form-row">
          <label for="set-shrink-enabled" class="ui-form-label">자동 볼륨 축소 기본값</label>
          <div class="ui-form-control">
            <select id="set-shrink-enabled" v-model="settingsForm.disk_auto_shrink_enabled">
              <option :value="true">Enabled (기준 이상 디스크 자동 축소)</option>
              <option :value="false">Disabled (원본 디스크 크기 유지)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-shrink-threshold" class="ui-form-label">자동 축소 기준 크기 (GiB)</label>
          <div class="ui-form-control">
            <input id="set-shrink-threshold" v-model.number="settingsForm.disk_auto_shrink_threshold_gib" type="number" min="20" max="4096" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-shrink-headroom" class="ui-form-label">실사용량 여유율 (%)</label>
          <div class="ui-form-control">
            <input id="set-shrink-headroom" v-model.number="settingsForm.disk_auto_shrink_headroom_pct" type="number" min="10" max="100" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-shrink-drop-rec" class="ui-form-label">후행 Recovery 파티션 정리</label>
          <div class="ui-form-control">
            <select id="set-shrink-drop-rec" v-model="settingsForm.disk_auto_shrink_drop_trailing_recovery">
              <option :value="true">Enabled (스테이징 사본에서 뒤쪽 Recovery/OEM 정리 허용)</option>
              <option :value="false">Disabled (뒤쪽 Recovery 유지)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-shrink-fail-policy" class="ui-form-label">축소 실패 시 기본 정책</label>
          <div class="ui-form-control">
            <select id="set-shrink-fail-policy" v-model="settingsForm.disk_auto_shrink_failure_policy">
              <option value="fail_fast">fail_fast (즉시 중단 — 2TB 이미지 등록 차단, 권장)</option>
              <option value="fallback_original">fallback_original (원본 크기 유지 및 PVC 일치 폴백)</option>
            </select>
          </div>
        </div>

        <!-- Section: Staging / Conversion / Replication Performance -->
        <div class="ui-form-row" style="background: var(--subtle-bg, rgba(30, 110, 207, 0.06)); padding: 0.45rem 0.65rem; border-radius: 4px; margin-top: 0.5rem;">
          <strong style="font-size: 0.8rem;">스테이징 · 변환 · 복제 성능 및 타임아웃 상수</strong>
        </div>
        <div class="ui-form-row">
          <label for="set-qemu-timeout" class="ui-form-label">QCOW2 변환 타임아웃 (초)</label>
          <div class="ui-form-control">
            <input id="set-qemu-timeout" v-model.number="settingsForm.qemu_convert_timeout_seconds" type="number" min="300" max="86400" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-staging-ttl" class="ui-form-label">Staging 다운로드 URL TTL (초)</label>
          <div class="ui-form-control">
            <input id="set-staging-ttl" v-model.number="settingsForm.staging_download_ttl_seconds" type="number" min="300" max="86400" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-linux-cow" class="ui-form-label">Linux LVM Snapshot COW (GiB)</label>
          <div class="ui-form-control">
            <input id="set-linux-cow" v-model.number="settingsForm.linux_snapshot_cow_size_gib" type="number" min="1" max="1024" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-linux-chunk" class="ui-form-label">Linux 복제 Chunk 크기 (Bytes)</label>
          <div class="ui-form-control">
            <input id="set-linux-chunk" v-model.number="settingsForm.linux_copy_chunk_bytes" type="number" min="65536" max="67108864" step="65536" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-hash-block" class="ui-form-label">Hash-Delta 블록 크기 (Bytes)</label>
          <div class="ui-form-control">
            <input id="set-hash-block" v-model.number="settingsForm.hash_delta_block_size" type="number" min="65536" max="67108864" step="65536" />
          </div>
        </div>

        <!-- Section: Windows Capture / Disk2vhd / VirtIO / PowerShell -->
        <div class="ui-form-row" style="background: var(--subtle-bg, rgba(30, 110, 207, 0.06)); padding: 0.45rem 0.65rem; border-radius: 4px; margin-top: 0.5rem;">
          <strong style="font-size: 0.8rem;">Windows 캡처 · Disk2vhd · VirtIO · PowerShell 보안</strong>
        </div>
        <div class="ui-form-row">
          <label for="set-win-disk2vhd-path" class="ui-form-label">원본 Disk2vhd 경로</label>
          <div class="ui-form-control">
            <input id="set-win-disk2vhd-path" v-model="settingsForm.windows_disk2vhd_path" placeholder="C:\Tools\disk2vhd64.exe" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-disk2vhd-cache" class="ui-form-label">Worker Disk2vhd 로컬 캐시</label>
          <div class="ui-form-control">
            <input id="set-win-disk2vhd-cache" v-model="settingsForm.windows_disk2vhd_local_cache_path" placeholder="/var/lib/p2v/tools/disk2vhd64.exe" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-disk2vhd-url" class="ui-form-label">Disk2vhd 다운로드 URL</label>
          <div class="ui-form-control">
            <input id="set-win-disk2vhd-url" v-model="settingsForm.windows_disk2vhd_download_url" placeholder="https://download.sysinternals.com/files/Disk2vhd.zip" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-disk2vhd-auto" class="ui-form-label">Disk2vhd 자동 설치 / 임시 정리</label>
          <div class="ui-form-control" style="display: flex; gap: 1rem; align-items: center;">
            <label for="set-win-disk2vhd-auto" class="ui-form-check-inline">
              <input id="set-win-disk2vhd-auto" v-model="settingsForm.windows_disk2vhd_auto_install" type="checkbox" />
              <span>자동 배포</span>
            </label>
            <label for="set-win-cleanup-vhdx" class="ui-form-check-inline">
              <input id="set-win-cleanup-vhdx" v-model="settingsForm.windows_cleanup_remote_temp_vhdx" type="checkbox" />
              <span>원격 임시 VHDX 자동 삭제</span>
            </label>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-temp-dir" class="ui-form-label">Windows 임시 캡처 디렉터리</label>
          <div class="ui-form-control">
            <input id="set-win-temp-dir" v-model="settingsForm.windows_temp_capture_dir" placeholder="C:\P2VTemp" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-d2v-poll" class="ui-form-label">Disk2vhd 폴링 / 기동 유예 (초)</label>
          <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
            <input id="set-d2v-poll" v-model.number="settingsForm.disk2vhd_poll_interval_seconds" aria-label="Disk2vhd 폴링 간격 (초)" type="number" min="5" max="120" style="width: 110px;" />
            <input id="set-d2v-grace" v-model.number="settingsForm.disk2vhd_startup_grace_seconds" aria-label="Disk2vhd 기동 유예 (초)" type="number" min="30" max="1800" style="width: 110px;" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-d2v-warn" class="ui-form-label">Disk2vhd Stall 경고 / 타임아웃 / 재확인 (초)</label>
          <div class="ui-form-control" style="display: flex; gap: 0.5rem; flex-wrap: wrap;">
            <input id="set-d2v-warn" v-model.number="settingsForm.disk2vhd_stall_warning_seconds" aria-label="Disk2vhd Stall 경고 (초)" type="number" min="60" max="7200" style="width: 100px;" />
            <input id="set-d2v-timeout" v-model.number="settingsForm.disk2vhd_stall_timeout_seconds" aria-label="Disk2vhd Stall 타임아웃 (초)" type="number" min="300" max="28800" style="width: 100px;" />
            <input id="set-d2v-recheck" v-model.number="settingsForm.disk2vhd_final_recheck_seconds" aria-label="Disk2vhd 최종 재확인 (초)" type="number" min="15" max="600" style="width: 100px;" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-d2v-preserve" class="ui-form-label">실패 시 Partial VHDX 보존 (진단용)</label>
          <div class="ui-form-control">
            <label for="set-d2v-preserve" class="ui-form-check-inline" style="justify-content: flex-start;">
              <input id="set-d2v-preserve" v-model="settingsForm.disk2vhd_preserve_partial_on_failure" type="checkbox" />
              <span>실패 시 미검증 partial VHDX 삭제하지 않고 관리자 진단용 보존</span>
            </label>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-virtio-img" class="ui-form-label">기본 Windows VirtIO 이미지</label>
          <div class="ui-form-control">
            <input id="set-win-virtio-img" v-model="settingsForm.windows_virtio_container_disk_image" placeholder="registry.suse.com/suse/vmdp/vmdp:2.5.5" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-win-ps-mode" class="ui-form-label">Windows PowerShell 실행 정책</label>
          <div class="ui-form-control credential-control">
            <select id="set-win-ps-mode" v-model="settingsForm.windows_powershell_policy_mode">
              <option value="strict">strict (조직 정책 및 서명 스크립트 준수 — 기본)</option>
              <option value="poc_bypass">poc_bypass (이중 승인 시 프로세스 단위 Bypass)</option>
            </select>
            <label v-if="settingsForm.windows_powershell_policy_mode === 'poc_bypass'" for="set-win-ps-approved" class="ui-form-check-inline" style="justify-content: flex-start;">
              <input id="set-win-ps-approved" v-model="settingsForm.windows_powershell_poc_bypass_approved" type="checkbox" />
              <span>PoC Bypass 보안 승인 확인 (이중 승인)</span>
            </label>
          </div>
        </div>

        <!-- Section: Harvester / Worker / Agent / Cutover / JWT -->
        <div class="ui-form-row" style="background: var(--subtle-bg, rgba(30, 110, 207, 0.06)); padding: 0.45rem 0.65rem; border-radius: 4px; margin-top: 0.5rem;">
          <strong style="font-size: 0.8rem;">Harvester · Worker · Agent · Cutover · 인증 TTL 설정</strong>
        </div>
        <div class="ui-form-row">
          <label for="set-harv-poll" class="ui-form-label">Harvester 이미지 폴링 타임아웃 (초)</label>
          <div class="ui-form-control">
            <input id="set-harv-poll" v-model.number="settingsForm.harvester_image_poll_timeout_seconds" type="number" min="300" max="86400" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-harv-ca" class="ui-form-label">Harvester 내부 CA 인증서 경로</label>
          <div class="ui-form-control">
            <input id="set-harv-ca" v-model="settingsForm.harvester_ca_cert_path" placeholder="/etc/ssl/certs/harvester-ca.crt (선택)" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-worker-lease" class="ui-form-label">Worker Lease TTL (초)</label>
          <div class="ui-form-control">
            <input id="set-worker-lease" v-model.number="settingsForm.worker_lease_ttl_seconds" type="number" min="30" max="3600" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-agent-port" class="ui-form-label">Agent 기본 gRPC 포트 / 하트비트(초)</label>
          <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
            <input id="set-agent-port" v-model.number="settingsForm.agent_grpc_default_port" aria-label="Agent 기본 gRPC 포트" type="number" min="1024" max="65535" style="width: 120px;" />
            <input id="set-agent-hb" v-model.number="settingsForm.agent_heartbeat_timeout_seconds" aria-label="Agent 하트비트 타임아웃 (초)" type="number" min="15" max="3600" style="width: 120px;" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-cutover-ttl" class="ui-form-label">Cutover 승인 유효시간 / JWT 만료 (분)</label>
          <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
            <input id="set-cutover-ttl" v-model.number="settingsForm.cutover_approval_ttl_minutes" aria-label="Cutover 승인 유효시간 (분)" type="number" min="10" max="10080" style="width: 120px;" />
            <input id="set-jwt-ttl" v-model.number="settingsForm.access_token_expire_minutes" aria-label="JWT 액세스 토큰 만료 (분)" type="number" min="15" max="10080" style="width: 120px;" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="set-retry-backoff" class="ui-form-label">재시도 백오프 간격 (초, 쉼표 구분)</label>
          <div class="ui-form-control">
            <input id="set-retry-backoff" v-model="settingsForm.retry_backoff_seconds_text" placeholder="5, 15, 45, 120" />
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showSettingsModal = false">취소</button>
        <button type="submit" form="edit-settings-form" class="ui-btn">설정 저장</button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Add / Edit Infinitystack API Endpoint (Slide Drawer: lg) -->
    <ModalPopup
      :open="showEndpointModal"
      size="lg"
      :title="editingEndpointId ? 'Infinitystack API 설정 수정' : 'Infinitystack API 추가 등록'"
      @close="closeEndpointModal"
    >
      <form id="infinitystack-endpoint-form" class="ui-form-rows" @submit.prevent="saveInfinitystackEndpoint">
        <div class="ui-form-row">
          <label for="istack-ep-name" class="ui-form-label"><span class="ui-required-mark">*</span>API 이름 (클러스터명)</label>
          <div class="ui-form-control">
            <input
              id="istack-ep-name"
              v-model="endpointForm.name"
              placeholder="예: 운영 Infinitystack #1, DR 클러스터"
              maxlength="128"
              required
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="istack-ep-url" class="ui-form-label"><span class="ui-required-mark">*</span>Infinitystack API URL</label>
          <div class="ui-form-control credential-control">
            <input
              id="istack-ep-url"
              v-model="endpointForm.api_url"
              placeholder="https://<VIP>:6443 또는 https://<VIP>/k8s/clusters/local"
              maxlength="512"
              required
            />
            <div class="pem-upload-hint">
              Harvester UI의 <code>/v3</code> 주소를 입력하면 내부적으로 <code>/k8s/clusters/local</code>로 자동 매핑됩니다.
            </div>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="istack-ep-ns" class="ui-form-label"><span class="ui-required-mark">*</span>기본 Namespace</label>
          <div class="ui-form-control">
            <input id="istack-ep-ns" v-model="endpointForm.namespace" placeholder="default" maxlength="128" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="istack-ep-token" class="ui-form-label">Infinitystack Bearer Token</label>
          <div class="ui-form-control credential-control">
            <input
              id="istack-ep-token"
              v-model="endpointForm.api_token"
              type="password"
              :disabled="endpointForm.clear_api_token"
              :placeholder="editingEndpointId ? '변경 시에만 입력 (미입력 시 기존 토큰 유지)' : 'Bearer Token 입력 (AES-256-GCM 암호화 저장)'"
            />
            <label
              v-if="editingEndpointId && endpointForm.token_configured"
              for="istack-ep-clear-token"
              class="ui-form-check-inline"
              style="justify-content: flex-start;"
            >
              <input id="istack-ep-clear-token" v-model="endpointForm.clear_api_token" type="checkbox" />
              <span>저장된 Bearer Token 초기화</span>
            </label>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="istack-ep-tls" class="ui-form-label">Infinitystack TLS 검증</label>
          <div class="ui-form-control">
            <select id="istack-ep-tls" v-model="endpointForm.verify_ssl">
              <option :value="true">Enabled (내부 CA 검증 권장)</option>
              <option :value="false">Disabled (테스트 클러스터 자체 서명 인증서)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="istack-ep-desc" class="ui-form-label">설명 (선택)</label>
          <div class="ui-form-control">
            <input id="istack-ep-desc" v-model="endpointForm.description" placeholder="클러스터 용도, 리전 또는 비고" maxlength="500" />
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">기본 API 지정</span>
          <div class="ui-form-control credential-control">
            <label for="istack-ep-default" class="ui-form-check-inline" style="justify-content: flex-start;">
              <input
                id="istack-ep-default"
                v-model="endpointForm.is_default"
                type="checkbox"
                :disabled="Boolean(editingEndpointId && endpointForm.was_default && harvesterEndpoints.length <= 1)"
              />
              <span>이 엔드포인트를 플랫폼 기본 Infinitystack API로 사용</span>
            </label>
            <div v-if="editingEndpointId && endpointForm.was_default && harvesterEndpoints.length <= 1" class="pem-upload-hint">
              등록된 API가 1개인 경우 기본 지정을 해제할 수 없습니다.
            </div>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" :disabled="isSavingEndpoint" @click="closeEndpointModal">취소</button>
        <button type="submit" form="infinitystack-endpoint-form" class="ui-btn" :disabled="isSavingEndpoint">
          {{ isSavingEndpoint ? '저장 중...' : (editingEndpointId ? '수정 저장' : 'API 등록') }}
        </button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Delete Infinitystack API Confirm (480x300) -->
    <ModalPopup
      :open="Boolean(deletingEndpoint)"
      size="delete"
      title="Infinitystack API 삭제 확인"
      @close="deletingEndpoint = null"
    >
      <div v-if="deletingEndpoint" class="ui-delete-confirm">
        <p class="ui-delete-msg">
          Infinitystack API <strong>{{ deletingEndpoint.name }}</strong> (<code>{{ deletingEndpoint.api_url }}</code>)을(를) 삭제하시겠습니까?
        </p>
        <p v-if="deletingEndpoint.is_default" class="ui-delete-sub">
          현재 기본 API로 지정되어 있으므로 삭제 시 다른 등록 API가 자동으로 기본 API로 승격됩니다.
        </p>
        <p v-else class="ui-delete-sub">
          삭제된 API 설정과 암호화된 인증 토큰은 즉시 제거되며 복구할 수 없습니다.
        </p>
      </div>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" :disabled="isDeletingEndpoint" @click="deletingEndpoint = null">취소</button>
        <button type="button" class="ui-btn ui-btn-danger" :disabled="isDeletingEndpoint" @click="confirmDeleteEndpoint">
          {{ isDeletingEndpoint ? '삭제 중...' : '삭제' }}
        </button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Infinitystack Preflight Result (Dynamic Size: lg) -->
    <ModalPopup
      :open="Boolean(harvesterPreflight)"
      size="lg"
      title="Infinitystack 연결 사전 검증 결과 (Preflight)"
      @close="harvesterPreflight = null"
    >
      <pre v-if="harvesterPreflight" class="code-block">{{ JSON.stringify(harvesterPreflight, null, 2) }}</pre>
      <template #footer>
        <button type="button" class="ui-btn" @click="harvesterPreflight = null">확인</button>
      </template>
    </ModalPopup>

    <!-- Pop-up: Harvester Image CRD Manifest (Dynamic Size: lg) -->
    <ModalPopup
      :open="Boolean(selectedManifest)"
      size="lg"
      title="Harvester VirtualMachineImage CRD (harvesterhci.io/v1beta1)"
      @close="selectedManifest = ''"
    >
      <pre class="code-block">{{ selectedManifest }}</pre>
      <template #footer>
        <button type="button" class="ui-btn" @click="selectedManifest = ''">닫기</button>
      </template>
    </ModalPopup>

    <!-- Pop-up: KubeVirt VM Manifest YAML (Dynamic Size: lg) -->
    <ModalPopup
      :open="Boolean(selectedVmYaml)"
      size="lg"
      title="KubeVirt / Harvester VirtualMachine Manifest (kubevirt.io/v1)"
      @close="selectedVmYaml = ''"
    >
      <pre class="code-block">{{ selectedVmYaml }}</pre>
      <template #footer>
        <button type="button" class="ui-btn" @click="selectedVmYaml = ''">닫기</button>
      </template>
    </ModalPopup>
  </div>
</template>

<script setup>
import { ref, reactive, computed, watch, onMounted, onUnmounted } from 'vue'
import { apiRequest, authState, formatBytes, logoutUser, verifySession } from './api'
import LoginView from './components/LoginView.vue'
import UsersView from './components/UsersView.vue'
import ScriptsView from './components/ScriptsView.vue'
import AgentsView from './components/AgentsView.vue'
import AdaptationReportView from './components/AdaptationReportView.vue'
import CompatibilityMatrixView from './components/CompatibilityMatrixView.vue'
import UserManualView from './components/UserManualView.vue'
import MenuIcon from './components/MenuIcon.vue'
import BrandLogo from './components/BrandLogo.vue'
import PaginationBar from './components/PaginationBar.vue'
import ModalPopup from './components/ModalPopup.vue'
import ActionIconButton from './components/ActionIconButton.vue'
import SortableTh from './components/SortableTh.vue'
import TableFilterBar from './components/TableFilterBar.vue'
import DashboardPieChart from './components/DashboardPieChart.vue'
import SearchableSelect from './components/SearchableSelect.vue'
import ImageMigrationView from './components/ImageMigrationView.vue'
import ProtectionGroupsView from './components/ProtectionGroupsView.vue'
import { filterItems, sortItems, toggleSort } from './utils/tableSort'

const scriptCategoryFilter = ref('ALL')
const showCreateSourceModal = ref(false)
const deletingSource = ref(null)
const showCreatePlanModal = ref(false)
const showRollbackModal = ref(false)
const showSettingsModal = ref(false)
const showEndpointModal = ref(false)
const editingEndpointId = ref(null)
const isSavingEndpoint = ref(false)
const deletingEndpoint = ref(null)
const isDeletingEndpoint = ref(false)
const preflightingEndpointId = ref('')
const endpointForm = ref({
  name: '',
  api_url: '',
  namespace: 'default',
  api_token: '',
  clear_api_token: false,
  token_configured: false,
  verify_ssl: true,
  description: '',
  is_default: false,
  was_default: false,
})

const DEFAULT_PAGE_SIZE = 15
const pageMap = reactive({
  dashJobs: 1,
  dashSources: 1,
  sources: 1,
  sourceDisks: 1,
  precheckChecks: 1,
  plans: 1,
  jobSnapshots: 1,
  jobCheckpoints: 1,
  jobLogs: 1,
  diskImages: 1,
  targetVms: 1,
  cutoverChecklist: 1,
  validations: 1,
  auditLogs: 1,
  outboxEvents: 1,
  workers: 1,
})

const filterMap = reactive({
  dashJobs: { q: '', f: 'ALL', field: 'state' },
  dashSources: { q: '', f: 'ALL', field: 'os_type' },
  sources: { q: '', f: 'ALL', field: 'os_type' },
  sourceDisks: { q: '', f: 'ALL', field: 'is_internal' },
  precheckChecks: { q: '', f: 'ALL', field: 'status' },
  plans: { q: '', f: 'ALL', field: 'status' },
  jobSnapshots: { q: '', f: 'ALL', field: '' },
  jobCheckpoints: { q: '', f: 'ALL', field: '' },
  jobLogs: { q: '', f: 'ALL', field: 'level' },
  diskImages: { q: '', f: 'ALL', field: 'format' },
  targetVms: { q: '', f: 'ALL', field: 'network_isolated' },
  cutoverChecklist: { q: '', f: 'ALL', field: '' },
  validations: { q: '', f: 'ALL', field: 'result' },
  auditLogs: { q: '', f: 'ALL', field: '' },
  outboxEvents: { q: '', f: 'ALL', field: 'status' },
  workers: { q: '', f: 'ALL', field: '' },
})

const filterOptionSets = {
  osType: [
    { value: 'ALL', label: '전체 OS' },
    { value: 'Linux', label: 'Linux' },
    { value: 'Windows', label: 'Windows' },
  ],
  jobState: [
    { value: 'ALL', label: '전체 상태' },
    { value: 'COMPLETED', label: 'COMPLETED' },
    { value: 'RUNNING', label: 'RUNNING' },
    { value: 'CUTOVER_PENDING', label: 'CUTOVER_PENDING' },
    { value: 'PAUSED', label: 'PAUSED' },
    { value: 'FAILED', label: 'FAILED' },
  ],
  diskScope: [
    { value: 'ALL', label: '전체 디스크' },
    { value: 'true', label: '내부 디스크 (대상)' },
    { value: 'false', label: '외부 SAN/LUN (제외)' },
  ],
  checkStatus: [
    { value: 'ALL', label: '전체 결과' },
    { value: 'PASS', label: 'PASS' },
    { value: 'WARN', label: 'WARN' },
    { value: 'FAIL', label: 'FAIL' },
    { value: 'BLOCKED', label: 'BLOCKED' },
  ],
  planStatus: [
    { value: 'ALL', label: '전체 상태' },
    { value: 'READY', label: 'READY' },
    { value: 'DRAFT', label: 'DRAFT' },
    { value: 'BLOCKED', label: 'BLOCKED' },
    { value: 'EXECUTED', label: 'EXECUTED' },
  ],
  logLevel: [
    { value: 'ALL', label: '전체 레벨' },
    { value: 'INFO', label: 'INFO' },
    { value: 'WARN', label: 'WARN' },
    { value: 'ERROR', label: 'ERROR' },
  ],
  imageFormat: [
    { value: 'ALL', label: '전체 포맷' },
    { value: 'qcow2', label: 'QCOW2' },
    { value: 'raw', label: 'RAW' },
    { value: 'vhdx', label: 'VHDX' },
  ],
  vmIsolation: [
    { value: 'ALL', label: '전체 네트워크' },
    { value: 'true', label: 'Isolated Validation VLAN' },
    { value: 'false', label: 'Production VLAN Active' },
  ],
  outboxStatus: [
    { value: 'ALL', label: '전체 상태' },
    { value: 'PUBLISHED', label: 'PUBLISHED' },
    { value: 'PENDING', label: 'PENDING' },
    { value: 'PROCESSED', label: 'PROCESSED' },
    { value: 'FAILED', label: 'FAILED' },
  ],
}

const sortMap = reactive({
  dashJobs: { field: 'updated_at', dir: 'desc' },
  dashSources: { field: 'updated_at', dir: 'desc' },
  sources: { field: 'updated_at', dir: 'desc' },
  sourceDisks: { field: '', dir: '' },
  precheckChecks: { field: '', dir: '' },
  plans: { field: 'updated_at', dir: 'desc' },
  jobSnapshots: { field: 'created_at', dir: 'desc' },
  jobCheckpoints: { field: 'committed_at', dir: 'desc' },
  jobLogs: { field: 'timestamp', dir: 'desc' },
  diskImages: { field: 'created_at', dir: 'desc' },
  targetVms: { field: 'created_at', dir: 'desc' },
  cutoverChecklist: { field: '', dir: '' },
  validations: { field: 'checked_at', dir: 'desc' },
  auditLogs: { field: 'created_at', dir: 'desc' },
  outboxEvents: { field: 'created_at', dir: 'desc' },
  workers: { field: 'last_heartbeat', dir: 'desc' },
})

function onTableSort(tableKey, field) {
  if (!sortMap[tableKey]) {
    sortMap[tableKey] = { field: '', dir: '' }
  }
  toggleSort(sortMap[tableKey], field)
  pageMap[tableKey] = 1
}

function getFiltered(items, key) {
  const fl = filterMap[key]
  if (!fl) return Array.isArray(items) ? items : []
  return filterItems(items, fl.q, fl.f, fl.field)
}

function paginate(items, key, size = DEFAULT_PAGE_SIZE) {
  const filtered = getFiltered(items, key)
  const st = sortMap[key]
  const list = st ? sortItems(filtered, st.field, st.dir) : filtered
  const totalPages = Math.max(1, Math.ceil(list.length / size))
  const current = Math.min(Math.max(1, pageMap[key] || 1), totalPages)
  const start = (current - 1) * size
  return list.slice(start, start + size)
}

const activeTab = ref('dashboard')
const sidebarCollapsed = ref(false)
const userMenuOpen = ref(false)

watch(
  [() => authState.isAuthenticated, activeTab],
  ([authed]) => {
    if (typeof document === 'undefined') return
    if (!authed) {
      document.title = 'GlideStack — 로그인'
      return
    }
    const tabTitle = currentTabObj.value?.title
    document.title = tabTitle ? `GlideStack — ${tabTitle}` : 'GlideStack — P2V Migration Portal'
  },
  { immediate: true }
)
const userMenuRef = ref(null)
const availableSkins = [
  { id: 'blue', label: '블루 (Blue)' },
  { id: 'orange', label: '오렌지 (Orange)' },
  { id: 'black', label: '다크 (Black)' },
]
const activeSkin = ref('blue')

const userAvatarInitial = computed(() => {
  const src = (authState.username || authState.displayName || 'U').trim()
  return src.charAt(0).toUpperCase()
})

const userRoleShort = computed(() => {
  const roles = authState.roles || []
  if (roles.includes('Administrator')) return 'ADMIN'
  if (roles.includes('Cutover Approver')) return 'APPROVER'
  if (roles.includes('Cutover Operator')) return 'CUTOVER'
  if (roles.includes('Migration Operator')) return 'OPERATOR'
  if (roles.includes('Auditor') || roles.includes('Security Auditor')) return 'AUDITOR'
  if (roles.includes('Viewer')) return 'VIEWER'
  return (authState.username || 'USER').toUpperCase()
})

function openMyAccountFromMenu() {
  userMenuOpen.value = false
  selectTab('users')
}

async function refreshFromMenu() {
  userMenuOpen.value = false
  await refreshAllData()
}

function logoutFromMenu() {
  userMenuOpen.value = false
  handleLogout()
}

function onDocumentClick(event) {
  if (!userMenuOpen.value) return
  if (userMenuRef.value && !userMenuRef.value.contains(event.target)) {
    userMenuOpen.value = false
  }
}

function onDocumentKeydown(event) {
  if (event.key === 'Escape' && userMenuOpen.value) {
    userMenuOpen.value = false
  }
}

// Dashboard Pie Chart Data Models
const dashSourcePieSegments = computed(() => [
  { key: 'linux', label: 'Linux', value: dashboard.value.linux_sources || 0, displayValue: `${dashboard.value.linux_sources || 0}대`, color: 'blue' },
  { key: 'windows', label: 'Windows', value: dashboard.value.windows_sources || 0, displayValue: `${dashboard.value.windows_sources || 0}대`, color: 'teal' },
])

const dashJobPieSegments = computed(() => {
  const active = dashboard.value.active_jobs_count || 0
  const completed = dashboard.value.completed_jobs_count || 0
  const cutover = dashboard.value.cutover_pending_count || 0
  const failed = dashboard.value.failed_jobs_count || 0
  const other = Math.max(0, jobs.value.length - (active + completed + cutover + failed))
  const list = [
    { key: 'active', label: '진행 중 (Active)', value: active, displayValue: `${active}건`, color: 'blue' },
    { key: 'completed', label: '완료', value: completed, displayValue: `${completed}건`, color: 'teal' },
    { key: 'cutover', label: 'Cutover 대기', value: cutover, displayValue: `${cutover}건`, color: 'amber' },
    { key: 'failed', label: '실패', value: failed, displayValue: `${failed}건`, color: 'red' },
  ]
  if (other > 0) {
    list.push({ key: 'other', label: '기타/중지', value: other, displayValue: `${other}건`, color: 'muted' })
  }
  return list
})

const workerRamPercent = computed(() => {
  const used = Number(dashboard.value.worker_metrics?.memory_used_gib || 0)
  const total = Number(dashboard.value.worker_metrics?.memory_total_gib || 32)
  if (total <= 0) return '0.0'
  return Math.min(100, (used / total) * 100).toFixed(1)
})

const dashWorkerCpuPieSegments = computed(() => {
  const cpu = Math.min(100, Math.max(0, Number(dashboard.value.worker_metrics?.cpu_usage_percent || 0)))
  const idle = Math.max(0, Number((100 - cpu).toFixed(1)))
  const color = cpu >= 85 ? 'red' : cpu >= 70 ? 'amber' : 'blue'
  return [
    { key: 'cpu-used', label: 'CPU 사용', value: cpu, displayValue: `${cpu.toFixed(1)}%`, color },
    { key: 'cpu-idle', label: 'CPU 유휴', value: idle, displayValue: `${idle.toFixed(1)}%`, color: 'muted' },
  ]
})

const dashStagingPieSegments = computed(() => {
  const used = Math.max(0, Number(dashboard.value.worker_metrics?.staging_used_gib || 0))
  const total = Math.max(used, Number(dashboard.value.worker_metrics?.staging_total_gib || 1024))
  const free = Math.max(0, Number((total - used).toFixed(1)))
  const pct = total > 0 ? (used / total) * 100 : 0
  const color = pct >= 90 ? 'red' : pct >= 75 ? 'amber' : 'purple'
  return [
    { key: 'stg-used', label: '사용 공간', value: used, displayValue: `${used.toFixed(1)} GiB`, color },
    { key: 'stg-free', label: '여유 공간', value: free, displayValue: `${free.toFixed(1)} GiB`, color: 'muted' },
  ]
})

const dashCowPieSegments = computed(() => {
  const cow = Math.min(100, Math.max(0, Number(dashboard.value.snapshot_metrics?.avg_cow_usage_percent || 0)))
  const remain = Math.max(0, Number((100 - cow).toFixed(1)))
  const overflow = dashboard.value.snapshot_metrics?.overflow_snapshots || 0
  const color = overflow > 0 || cow >= 80 ? 'red' : cow >= 60 ? 'amber' : 'teal'
  return [
    { key: 'cow-used', label: 'COW 사용', value: cow, displayValue: `${cow.toFixed(1)}%`, color },
    { key: 'cow-free', label: '잔여 버퍼', value: remain, displayValue: `${remain.toFixed(1)}%`, color: 'muted' },
  ]
})

const dashHarvesterPieSegments = computed(() => {
  const images = dashboard.value.harvester_image_summary?.active || 0
  const isolated = dashboard.value.target_vm_summary?.running_isolated || 0
  const prod = dashboard.value.target_vm_summary?.production_active || 0
  const totalVms = dashboard.value.target_vm_summary?.total || 0
  const standbyVm = Math.max(0, totalVms - isolated - prod)
  const list = [
    { key: 'img', label: '등록 이미지', value: images, displayValue: `${images}개`, color: 'purple' },
    { key: 'iso', label: '격리검증 VM', value: isolated, displayValue: `${isolated}대`, color: 'amber' },
    { key: 'prod', label: '운영전환 VM', value: prod, displayValue: `${prod}대`, color: 'teal' },
  ]
  if (standbyVm > 0) {
    list.push({ key: 'standby', label: '대기/준비 VM', value: standbyVm, displayValue: `${standbyVm}대`, color: 'blue' })
  }
  return list
})

function skinStorageKey(username) {
  return `glidestack_ui_skin_${username || 'default'}`
}

function applySkin(skinId) {
  const valid = availableSkins.some(s => s.id === skinId) ? skinId : 'blue'
  activeSkin.value = valid
  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', valid)
  }
}

function loadUserSkin(username) {
  if (typeof localStorage === 'undefined') {
    applySkin('blue')
    return
  }
  const saved = localStorage.getItem(skinStorageKey(username)) || 'blue'
  applySkin(saved)
}

function selectSkin(skinId) {
  applySkin(skinId)
  if (typeof localStorage !== 'undefined') {
    localStorage.setItem(skinStorageKey(authState.username), activeSkin.value)
  }
}

const banner = ref({ message: '', type: 'success' })
const dashboard = ref({})
const sources = ref([])
const selectedSourceId = ref('src-lnx-001')
const sourceDisks = ref([])
const precheckData = ref({})
const plans = ref([])
const jobs = ref([])
const selectedJobId = ref('job-001')
const jobSteps = ref([])
const jobLogs = ref([])
const jobCheckpoints = ref({ checkpoints: [], snapshots: [], sessions: [] })
const diskImages = ref([])
const selectedManifest = ref('')
const targetVms = ref([])
const selectedVmYaml = ref('')
const cutoverStatus = ref({})
const validations = ref([])
const auditLogs = ref([])
const outboxEvents = ref([])
const settingsData = ref({})
const workerData = ref({ workers: [], active_leases: [] })
const harvesterPreflight = ref(null)

const newSource = ref({
  hostname: 'crm-app-ubuntu24.corp.internal',
  os_type: 'Linux',
  address: '10.20.10.35',
  port: 22,
  connection_method: 'SSH',
  auth_type: 'ssh_key',
  username: 'root',
  secret_payload: '',
  os_version_hint: 'Ubuntu 24.04.1 LTS',
  simulation_profile: 'standard',
})

const pemFileInputRef = ref(null)
const pemFileName = ref('')
const pemFileSize = ref(0)
const pemFileError = ref('')
const showSourcePassword = ref(false)
const isRegisteringSource = ref(false)
const editingSourceId = ref(null)

const isPemAuthMode = computed(() => newSource.value.auth_type === 'ssh_key')
const hasValidPemHeader = computed(() => {
  const txt = (newSource.value.secret_payload || '').trim()
  return txt.includes('-----BEGIN ') && txt.includes('PRIVATE KEY-----')
})

function resetSourceCredentialState() {
  pemFileName.value = ''
  pemFileSize.value = 0
  pemFileError.value = ''
  showSourcePassword.value = false
  if (pemFileInputRef.value) {
    pemFileInputRef.value.value = ''
  }
}

function openCreateSourceModal() {
  editingSourceId.value = null
  resetSourceCredentialState()
  newSource.value = {
    hostname: '',
    os_type: 'Linux',
    address: '',
    port: 22,
    connection_method: 'SSH',
    auth_type: 'ssh_key',
    username: 'root',
    secret_payload: '',
    os_version_hint: '',
    simulation_profile: 'standard',
  }
  showCreateSourceModal.value = true
}

function openEditSourceModal(src) {
  if (!src) return
  editingSourceId.value = src.id
  resetSourceCredentialState()
  const isWin = String(src.os_type || '').toLowerCase() === 'windows'
  newSource.value = {
    hostname: src.hostname || '',
    os_type: isWin ? 'Windows' : 'Linux',
    address: src.address || '',
    port: Number(src.port || (isWin ? 5986 : 22)),
    connection_method: src.connection_method || (isWin ? 'WinRM' : 'SSH'),
    auth_type: src.auth_type || (isWin ? 'winrm_ntlm' : 'ssh_key'),
    username: src.username || (isWin ? 'Administrator' : 'root'),
    secret_payload: '',
    os_version_hint: src.os_version || '',
    simulation_profile: src.discovery_metadata?.simulation_profile || 'standard',
  }
  showCreateSourceModal.value = true
}

function closeSourceModal() {
  if (isRegisteringSource.value) return
  showCreateSourceModal.value = false
  editingSourceId.value = null
}

function onSourceOsTypeChange() {
  const isWin = newSource.value.os_type === 'Windows'
  newSource.value.port = isWin ? 5986 : 22
  newSource.value.connection_method = isWin ? 'WinRM' : 'SSH'
  newSource.value.auth_type = isWin ? 'winrm_ntlm' : 'ssh_key'
  newSource.value.username = isWin ? 'Administrator' : 'root'
  newSource.value.secret_payload = ''
  resetSourceCredentialState()
}

function onSourceAuthTypeChange() {
  if (newSource.value.auth_type === 'ssh_key') {
    newSource.value.connection_method = 'SSH'
    if (newSource.value.secret_payload && !newSource.value.secret_payload.includes('PRIVATE KEY')) {
      newSource.value.secret_payload = ''
    }
    showSourcePassword.value = false
    pemFileError.value = ''
  } else {
    if (newSource.value.auth_type.startsWith('winrm_')) {
      newSource.value.connection_method = 'WinRM'
    } else if (newSource.value.auth_type === 'ssh_password') {
      newSource.value.connection_method = 'SSH'
    }
    if (newSource.value.secret_payload && newSource.value.secret_payload.includes('PRIVATE KEY')) {
      newSource.value.secret_payload = ''
    }
    resetSourceCredentialState()
  }
}

function setSourceCredentialMode(mode) {
  if (mode === 'pem') {
    if (newSource.value.auth_type !== 'ssh_key') {
      newSource.value.auth_type = 'ssh_key'
      newSource.value.connection_method = 'SSH'
      if (newSource.value.port === 5986) {
        newSource.value.port = 22
      }
      newSource.value.secret_payload = ''
      resetSourceCredentialState()
    }
  } else {
    if (newSource.value.auth_type === 'ssh_key') {
      newSource.value.auth_type = newSource.value.os_type === 'Windows' ? 'winrm_ntlm' : 'ssh_password'
      newSource.value.secret_payload = ''
      resetSourceCredentialState()
    }
  }
}

function triggerPemFilePicker() {
  pemFileError.value = ''
  if (pemFileInputRef.value) {
    pemFileInputRef.value.click()
  }
}

function formatPemFileSize(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`
  return `${(bytes / 1024).toFixed(1)} KB`
}

function clearPemFile() {
  newSource.value.secret_payload = ''
  resetSourceCredentialState()
}

function handlePemFileSelect(event) {
  pemFileError.value = ''
  const file = event?.target?.files?.[0]
  if (!file) return
  if (file.size === 0) {
    pemFileError.value = '선택한 파일이 비어 있습니다. 유효한 .pem 개인키 파일을 선택해 주세요.'
    return
  }
  if (file.size > 65536) {
    pemFileError.value = 'PEM 파일 크기가 너무 큽니다 (최대 64KB). 올바른 SSH 개인키 파일인지 확인해 주세요.'
    return
  }
  const reader = new FileReader()
  reader.onload = () => {
    const rawText = String(reader.result || '')
      .replace(/^\uFEFF/, '')
      .replace(/\r\n/g, '\n')
      .replace(/\r/g, '\n')
      .trim()
    if (!rawText.includes('-----BEGIN ') || !rawText.includes('PRIVATE KEY-----')) {
      pemFileName.value = ''
      pemFileSize.value = 0
      newSource.value.secret_payload = ''
      pemFileError.value = '유효한 PEM 개인키(-----BEGIN ... PRIVATE KEY-----) 형식이 아닙니다.'
      return
    }
    pemFileName.value = file.name
    pemFileSize.value = file.size
    newSource.value.secret_payload = `${rawText}\n`
  }
  reader.onerror = () => {
    pemFileError.value = 'PEM 파일을 읽는 중 오류가 발생했습니다.'
  }
  reader.readAsText(file)
}

const DEFAULT_WINDOWS_VIRTIO_IMAGE = 'registry.suse.com/suse/vmdp/vmdp:2.5.5'

const newPlan = ref({
  name: 'ad-sql-win2025-plan',
  source_id: 'src-win-001',
  cluster_id: 'infinitystack-local',
  vm_name: 'ad-sql-win2025-vm',
  namespace: 'default',
  storage_class: 'harvester-longhorn',
  network_name: 'management',
  nic_model: 'virtio',
  ssh_key_names: [],
  cpu: 8,
  memory_gib: 32,
  disk_bus: 'virtio',
  virtio_container_disk_image: DEFAULT_WINDOWS_VIRTIO_IMAGE,
  required_level: 'filesystem-consistent',
  allow_crash_consistent: false,
  incremental_copy: 'optional',
  replication_mode: 'hash_delta',
  cutover_mode: 'direct',
  max_downtime_seconds: 900,
  rollback_policy: 'READ_ONLY_UNTIL_VALIDATED',
  selected_disk_ids: [],
  target_volume_sizes_gib: {},
  per_disk_streaming: true,
  auto_shrink_enabled: true,
  auto_shrink_threshold_gib: 300,
  auto_shrink_headroom_pct: 30,
  auto_shrink_drop_trailing_recovery: true,
  shrink_failure_policy: 'fail_fast',
  idempotency_key: `p2v-plan-${Date.now()}`,
})
const planSourceDisks = ref([])

function recommendedPlanDiskSizeGib(d) {
  const maxVol = Number(settingsData.value.max_vm_volume_gib || 500)
  const physGib = Math.max(10, Math.ceil((d.size_bytes || 0) / 1073741824))
  const usedGib = Math.ceil((d.used_bytes || 0) / 1073741824)
  const shrinkOn = newPlan.value.auto_shrink_enabled !== false
  const thresholdGib = Math.max(20, Number(newPlan.value.auto_shrink_threshold_gib || 300))
  const headroomPct = Math.max(10, Math.min(100, Number(newPlan.value.auto_shrink_headroom_pct || 30)))
  if (shrinkOn && physGib >= thresholdGib && usedGib > 0) {
    const rawTarget = Math.ceil(usedGib * (1 + headroomPct / 100))
    return Math.max(20, Math.min(maxVol, physGib, rawTarget))
  }
  if (physGib <= maxVol) return physGib
  if (usedGib > 0) {
    return Math.max(20, Math.min(maxVol, Math.ceil(usedGib * (1 + headroomPct / 100))))
  }
  return maxVol
}

function recomputePlanDiskTargetSizes() {
  const defaults = {}
  planSourceDisks.value.forEach(d => {
    defaults[d.id] = recommendedPlanDiskSizeGib(d)
  })
  newPlan.value.target_volume_sizes_gib = defaults
}

function isPlanDiskSelected(diskId) {
  if (!Array.isArray(newPlan.value.selected_disk_ids) || newPlan.value.selected_disk_ids.length === 0) {
    return true
  }
  return newPlan.value.selected_disk_ids.includes(diskId)
}

function togglePlanDiskSelection(diskId, checked) {
  const allIds = planSourceDisks.value.map(d => d.id)
  const current =
    Array.isArray(newPlan.value.selected_disk_ids) && newPlan.value.selected_disk_ids.length > 0
      ? [...newPlan.value.selected_disk_ids]
      : [...allIds]
  if (checked) {
    if (!current.includes(diskId)) current.push(diskId)
  } else {
    const next = current.filter(id => id !== diskId)
    if (next.length === 0) {
      showNotice('최소 1개 이상의 디스크를 선택해야 합니다.', 'error')
      return
    }
    newPlan.value.selected_disk_ids = next
    return
  }
  newPlan.value.selected_disk_ids = current
}

function setPlanDiskTargetSize(diskId, rawVal) {
  const maxVol = Number(settingsData.value.max_vm_volume_gib || 500)
  const n = Math.max(10, Math.min(maxVol, Number(rawVal) || 10))
  newPlan.value.target_volume_sizes_gib = {
    ...(newPlan.value.target_volume_sizes_gib || {}),
    [diskId]: n,
  }
}

async function loadPlanSourceDisks(sourceId) {
  if (!sourceId) {
    planSourceDisks.value = []
    return
  }
  try {
    const dList = await apiRequest(`/sources/${sourceId}/disks`)
    const internals = (Array.isArray(dList) ? dList : []).filter(d => d.is_internal !== false)
    planSourceDisks.value = internals
    if (!editingPlanId.value) {
      newPlan.value.selected_disk_ids = internals.map(d => d.id)
      const defaults = {}
      internals.forEach(d => {
        defaults[d.id] = recommendedPlanDiskSizeGib(d)
      })
      newPlan.value.target_volume_sizes_gib = defaults
    }
  } catch {
    planSourceDisks.value = []
  }
}

const harvesterEndpoints = computed(() =>
  Array.isArray(settingsData.value.harvester_endpoints) ? settingsData.value.harvester_endpoints : []
)
const defaultHarvesterEndpoint = computed(
  () => harvesterEndpoints.value.find(ep => ep.is_default) || harvesterEndpoints.value[0] || null
)
function getHarvesterClusterLabel(clusterId) {
  if (!clusterId) return defaultHarvesterEndpoint.value?.name || '기본 Infinitystack 클러스터'
  const ep = harvesterEndpoints.value.find(e => e.id === clusterId)
  return ep ? ep.name : clusterId
}

const harvesterNamespaces = ref([])
const harvesterStorageClasses = ref([])
const harvesterNetworks = ref([])
const harvesterSshKeys = ref([])
const isLoadingHarvesterResources = ref(false)

async function loadHarvesterResources() {
  isLoadingHarvesterResources.value = true
  try {
    const cid = newPlan.value.cluster_id || defaultHarvesterEndpoint.value?.id || ''
    const q = cid ? `?cluster_id=${encodeURIComponent(cid)}` : ''
    const [namespaces, storageClasses, nets, keys] = await Promise.all([
      apiRequest(`/targets/harvester/namespaces${q}`),
      apiRequest(`/targets/harvester/storage-classes${q}`),
      apiRequest(`/targets/harvester/networks${q}`),
      apiRequest(`/targets/harvester/ssh-keys${q}`),
    ])
    harvesterNamespaces.value = Array.isArray(namespaces) ? namespaces : []
    harvesterStorageClasses.value = Array.isArray(storageClasses) ? storageClasses : []
    harvesterNetworks.value = Array.isArray(nets) ? nets : []
    harvesterSshKeys.value = Array.isArray(keys) ? keys : []

    if (!editingPlanId.value) {
      // Prioritize 'default' namespace and cluster default StorageClass when creating a new plan
      const defNs = harvesterNamespaces.value.find(n => n.name === 'default') || harvesterNamespaces.value[0]
      if (defNs && (!newPlan.value.namespace || !harvesterNamespaces.value.some(n => n.name === newPlan.value.namespace))) {
        newPlan.value.namespace = defNs.name
      }
      const defSc = harvesterStorageClasses.value.find(s => s.is_default) || harvesterStorageClasses.value[0]
      if (defSc) {
        newPlan.value.storage_class = defSc.name
      }
    } else {
      if (!newPlan.value.namespace && harvesterNamespaces.value.length) {
        const defNs = harvesterNamespaces.value.find(n => n.name === 'default') || harvesterNamespaces.value[0]
        newPlan.value.namespace = defNs.name
      }
      if (!newPlan.value.storage_class && harvesterStorageClasses.value.length) {
        const defSc = harvesterStorageClasses.value.find(s => s.is_default) || harvesterStorageClasses.value[0]
        newPlan.value.storage_class = defSc.name
      }
    }

    if (
      harvesterNetworks.value.length &&
      (!newPlan.value.network_name || newPlan.value.network_name === 'mgmt-vlan10')
    ) {
      newPlan.value.network_name = harvesterNetworks.value[0].id
    }
  } catch (err) {
    showNotice(`Infinitystack 리소스(Namespace/StorageClass/네트워크/SSH Key) 조회 실패: ${err.message}`, 'error')
  } finally {
    isLoadingHarvesterResources.value = false
  }
}

const selectedPlanSource = computed(() => sources.value.find(s => s.id === newPlan.value.source_id) || null)
const editingPlanId = ref(null)
const deletingPlan = ref(null)
const isSavingPlan = ref(false)
const executingPlanId = ref(null)
const deletingJob = ref(null)
const isDeletingJob = ref(false)
const deleteJobOpts = ref({
  cleanup_harvester: true,
  cleanup_staging: true,
})
const isResolvingConflict = ref(false)

const ACTIVE_PLAN_JOB_STATES = new Set([
  'CREATED',
  'QUEUED',
  'PREFLIGHT',
  'RUNNING',
  'PAUSED',
  'RETRY_WAIT',
  'CUTOVER_PENDING',
  'CUTOVER_RUNNING',
])
const ACTIVELY_RUNNING_SOURCE_STATES = new Set(['QUEUED', 'PREFLIGHT', 'RUNNING', 'CUTOVER_RUNNING'])
const LIVE_ELAPSED_JOB_STATES = new Set(['CREATED', 'QUEUED', 'PREFLIGHT', 'RUNNING', 'RETRY_WAIT', 'CUTOVER_RUNNING'])
const nowTick = ref(Date.now())

function formatElapsedMs(ms) {
  if (ms === null || ms === undefined || Number.isNaN(ms) || ms < 0) return '—'
  const totalSec = Math.floor(ms / 1000)
  const days = Math.floor(totalSec / 86400)
  const hours = Math.floor((totalSec % 86400) / 3600)
  const mins = Math.floor((totalSec % 3600) / 60)
  const secs = totalSec % 60
  if (days > 0) return `${days}일 ${hours}시간 ${mins}분`
  if (hours > 0) return `${hours}시간 ${mins}분 ${String(secs).padStart(2, '0')}초`
  if (mins > 0) return `${mins}분 ${String(secs).padStart(2, '0')}초`
  return `${secs}초`
}

function getJobElapsedMs(job) {
  if (!job || !job.created_at) return null
  const startMs = Date.parse(job.created_at)
  if (Number.isNaN(startMs)) return null
  let endMs
  if (LIVE_ELAPSED_JOB_STATES.has(job.state)) {
    endMs = nowTick.value
  } else {
    const endRaw = job.completed_at || job.updated_at
    endMs = endRaw ? Date.parse(endRaw) : nowTick.value
  }
  if (Number.isNaN(endMs)) return null
  return Math.max(0, endMs - startMs)
}

function formatJobElapsed(job) {
  return formatElapsedMs(getJobElapsedMs(job))
}

function formatJobElapsedTooltip(job) {
  if (!job || !job.created_at) return ''
  const start = job.created_at.slice(0, 19).replace('T', ' ')
  if (LIVE_ELAPSED_JOB_STATES.has(job.state)) {
    return `시작(UTC): ${start} • 진행 중`
  }
  const end = (job.completed_at || job.updated_at || '').slice(0, 19).replace('T', ' ')
  return `시작(UTC): ${start} → 종료/갱신(UTC): ${end}`
}

function formatStepElapsed(st) {
  if (!st || !st.started_at || st.status === 'PENDING' || st.status === 'SKIPPED') return ''
  const startMs = Date.parse(st.started_at)
  if (Number.isNaN(startMs)) return ''
  const endMs = st.status === 'RUNNING' ? nowTick.value : (st.completed_at ? Date.parse(st.completed_at) : nowTick.value)
  if (Number.isNaN(endMs)) return ''
  return formatElapsedMs(Math.max(0, endMs - startMs))
}

function latestJobForPlan(plan) {
  if (!plan) return null
  const active = activeJobForPlan(plan)
  if (active && active.plan_id === plan.id) return active
  const matching = jobs.value.filter(j => j.plan_id === plan.id)
  if (!matching.length) return null
  return [...matching].sort(
    (a, b) => Date.parse(b.updated_at || b.created_at || 0) - Date.parse(a.updated_at || a.created_at || 0),
  )[0]
}

const enrichedPlans = computed(() =>
  plans.value.map(p => {
    const lj = latestJobForPlan(p)
    return {
      ...p,
      _latest_job: lj,
      _elapsed_ms: lj ? getJobElapsedMs(lj) : null,
    }
  }),
)

const enrichedJobs = computed(() =>
  jobs.value.map(j => ({
    ...j,
    _elapsed_ms: getJobElapsedMs(j),
  })),
)

function openJobFromPlan(jobId) {
  if (!jobId) return
  selectedJobId.value = jobId
  selectTab('jobs')
}

function activeJobForPlan(plan) {
  if (!plan) return null
  const planJob = jobs.value.find(
    j => j.plan_id === plan.id && ACTIVE_PLAN_JOB_STATES.has(j.state),
  )
  if (planJob) return planJob
  return (
    jobs.value.find(
      j => j.source_id === plan.source_id && ACTIVELY_RUNNING_SOURCE_STATES.has(j.state),
    ) || null
  )
}

function planExecuteTooltip(plan) {
  if (executingPlanId.value === plan.id) return 'Job 실행 요청 중...'
  const active = activeJobForPlan(plan)
  if (active) return `이미 진행 중인 작업 존재 (${active.id} · ${active.state})`
  if (plan.status === 'BLOCKED') return '사전검증 차단 상태 (수정 후 사전검증 필요)'
  return 'Job 실행 (Outbox 발행)'
}

const K8S_DNS_LABEL_RE = /^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/

function sanitizeK8sVmName(rawName) {
  let cleaned = String(rawName || '')
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-+|-+$/g, '')
  if (cleaned.length > 63) {
    cleaned = cleaned.slice(0, 63).replace(/-+$/g, '')
  }
  return cleaned || 'p2v-target-vm'
}

const isPlanVmNameInvalid = computed(() => {
  const name = (newPlan.value.vm_name || '').trim()
  return Boolean(name) && !K8S_DNS_LABEL_RE.test(name)
})

const suggestedPlanVmName = computed(() => sanitizeK8sVmName(newPlan.value.vm_name))

function onPlanSourceChange() {
  const src = selectedPlanSource.value
  if (src && src.snapshot_mechanism === 'FS_FREEZE') {
    newPlan.value.required_level = 'crash-consistent'
    newPlan.value.allow_crash_consistent = true
  }
  loadPlanSourceDisks(newPlan.value.source_id)
}

const rollbackForm = ref({
  rollback_mode: 'READ_ONLY_UNTIL_VALIDATED',
  acknowledge_data_divergence_risk: false,
  divergence_analysis_note: '',
})

const settingsForm = ref({
  execution_mode: 'simulation',
  dns_servers_text: '8.8.8.8, 8.8.4.4',
  harvester_api_url: 'https://harvester.infinitystack.internal:6443',
  harvester_namespace: 'default',
  harvester_api_token: '',
  harvester_verify_ssl: true,
  staging_base_url: 'http://localhost:8000/staging-images',
  max_retries: 4,
  rust_engine_enabled: false,
  rust_engine_endpoint: 'localhost:50051',
  default_storage_class: 'harvester-longhorn',
  cutover_enforce_sod: false,
  qcow2_compression_enabled: true,
  staging_auto_cleanup_intermediates: true,
  harvester_image_import_mode: 'auto',
  max_backup_image_gib: 300,
  max_vm_volume_gib: 500,
  windows_staging_smb_share: '',
  windows_staging_smb_local_path: '',
  windows_staging_smb_username: '',
  windows_staging_smb_password: '',
  clear_windows_smb_password: false,
})

const navTabs = computed(() => [
  { id: 'dashboard', icon: 'dashboard', label: '대시보드', title: '전체 마이그레이션 현황 대시보드', subtitle: '실시간 복제 처리량, IOPS, Staging Storage, Snapshot COW, Go Agent/CBT 및 Harvester 상태', badge: null },
  { id: 'sources', icon: 'sources', label: '원본 서버 관리', title: '원본 물리 서버 등록 및 관리', subtitle: 'Linux (SSH/Agent) 및 Windows (WinRM/Agent) 원본 서버 등록, Credential 암호화 관리', badge: sources.value.length, badgeClass: 'badge-info' },
  { id: 'agents', icon: 'agents', label: '에이전트 · CBT', title: 'Go Native Source Agent 및 다중 백엔드 CBT 관리', subtitle: 'Linux(dm-era/thin_delta/blksnap) · Windows(CBT Filter/VSS Diff) 자동 감지, 원격 배포 및 gRPC 스트리밍', badge: dashboard.value.agent_summary?.online_agents ?? null, badgeClass: 'badge-success' },
  { id: 'discovery', icon: 'discovery', label: '인벤토리 탐색', title: 'OS·하드웨어 및 내부 디스크 Discovery', subtitle: 'BIOS/UEFI, MBR/GPT, WWN/Serial/UUID 식별 및 외부 SAN 자동 제외', badge: null },
  { id: 'precheck', icon: 'precheck', label: '사전 점검', title: '호환성 및 복제 가능 여부 사전 검증', subtitle: 'Snapshot 여유 공간, BitLocker 제한, Firmware 보존 및 증분 복제 지원 여부 판정', badge: null },
  { id: 'wizard', icon: 'wizard', label: '마이그레이션 계획', title: '마이그레이션 계획 생성 (Migration Plan)', subtitle: '대상 Harvester VM 설정, StorageClass, Hash-Delta/CBT 정책, 버전·Spec Hash 및 Idempotency-Key 적용', badge: plans.value.length, badgeClass: 'badge-info' },
  { id: 'protection-groups', icon: 'wizard', label: '보호그룹 관리', title: '보호그룹 (Wave) 및 일괄 Plan 생성', subtitle: '매핑 프로파일 기반 대량 Plan 일괄 생성, Tier 순서(DB→WAS→WEB) · 동시성 제한 순차 실행 및 모의 VM 일괄 정리', badge: null },
  { id: 'jobs', icon: 'jobs', label: '마이그레이션 작업', title: 'Migration Job 실행 및 Checkpoint 관리', subtitle: '16단계 파이프라인, Guest Adaptation(test/final), Pause/Resume/Retry/Cancel 및 구조화 로그', badge: jobs.value.length, badgeClass: 'badge-purple' },
  { id: 'image-migration', icon: 'images', label: '이미지 마이그레이션', title: '이미지 파일 마이그레이션 (VHDX · VMDK · OVA)', subtitle: 'VHDX · VMDK · OVA 업로드/Staging → QCOW2 변환 → Infinitystack 이미지 등록 및 VM 자동 생성', badge: dashboard.value.image_migration_summary?.total || null, badgeClass: 'badge-info' },
  { id: 'adaptation', icon: 'adaptation', label: '게스트 적응 보고서', title: 'Guest Adaptation Engine 보고서 (FR-101~104)', subtitle: '원본 세대 불변 보장, Linux initramfs/GRUB · Windows DISM/BCD 적응 규칙 및 변경 Manifest 조회', badge: dashboard.value.adaptation_summary?.total || null, badgeClass: 'badge-purple' },
  { id: 'images', icon: 'images', label: '디스크 이미지', title: 'QCOW2 디스크 이미지 변환 및 등록', subtitle: '안정된 Snapshot 전용 qemu-img 변환·비교(compare), Test/Final 이미지 분리 및 Harvester URL Import', badge: diskImages.value.length, badgeClass: 'badge-success' },
  { id: 'vms', icon: 'vms', label: '대상 가상머신', title: '대상 가상머신 (Infinitystack Harvester)', subtitle: 'KubeVirt/Harvester VirtualMachine 프로비저닝, StorageClass, VirtIO 및 격리 네트워크 검증', badge: targetVms.value.length, badgeClass: 'badge-success' },
  { id: 'cutover', icon: 'cutover', label: '컷오버 · 롤백', title: '최종 Cutover 전환 승인 및 Rollback', subtitle: 'Plan Hash 승인, 최종 재적응·Import, 원본 Fence 및 운영 쓰기 경계 기반 Rollback 데이터 분기 보호', badge: dashboard.value.cutover_pending_count || null, badgeClass: 'badge-warn' },
  { id: 'validation', icon: 'validation', label: '무결성 검증', title: '부팅 및 데이터 무결성 검증', subtitle: '블록 Checksum, 파티션 테이블, VirtIO 드라이버, OS 부팅 및 서비스 검증', badge: validations.value.length, badgeClass: 'badge-info' },
  { id: 'compatibility', icon: 'compatibility', label: '호환성 매트릭스', title: 'OS 인증 매트릭스 및 Cluster Capability Profile', subtitle: 'P0/P1/P2 후보 OS별 8개 인증 차원, EOL 보안 격리 정책 및 Infinitystack CRD/StorageClass 계약', badge: null },
  { id: 'audit', icon: 'audit', label: '감사 로그', title: '감사 로그 및 Transactional Outbox', subtitle: 'RBAC 권한 통제 이력, Secret 마스킹 및 Outbox 이벤트 발행 추적', badge: null },
  { id: 'scripts', icon: 'scripts', label: '자동화 스크립트', title: '자동화 스크립트 관리 (Discovery / Precheck / Migration)', subtitle: '환경별 Linux SSH / Windows WinRM / qemu-img 실행 스크립트 조회·커스터마이징 및 기본값 복원', badge: null },
  { id: 'settings', icon: 'settings', label: '시스템 설정', title: '시스템 및 엔진 설정', subtitle: 'Worker, Staging Storage, Infinitystack API, SoD 정책 및 Rust gRPC Engine 설정', badge: null },
  { id: 'users', icon: 'users', label: '사용자 계정', title: '사용자 계정 및 RBAC 권한 관리', subtitle: '사용자 계정 생성·역할 부여(Cutover Approver 포함)·잠금/비활성화·비밀번호 변경 (KRDS 표준 UI)', badge: null },
])

const MANUAL_TAB_META = {
  id: 'manual',
  label: '사용자 매뉴얼',
  title: 'GlideStack 사용자 매뉴얼 (직접 따라하기)',
  subtitle: '원본 서버 등록, Go Agent/CBT 배포, Discovery·Precheck, Job 실행 및 Cutover/Rollback 단계별 실습 가이드',
}

const currentTabObj = computed(() => {
  if (activeTab.value === 'manual') return MANUAL_TAB_META
  return navTabs.value.find(t => t.id === activeTab.value) || navTabs.value[0]
})
const currentSourceObj = computed(() => sources.value.find(s => s.id === selectedSourceId.value) || sources.value[0])
const currentJobObj = computed(() => jobs.value.find(j => j.id === selectedJobId.value) || jobs.value[0])

const sourceQuickFilters = [
  { value: 'ALL', label: '전체' },
  { value: 'Linux', label: 'Linux' },
  { value: 'Windows', label: 'Windows' },
  { value: 'PASSED', label: 'PASSED' },
  { value: 'BLOCKED', label: 'BLOCKED' },
]

const sourceSelectOptions = computed(() =>
  sources.value.map(s => ({
    value: s.id,
    label: s.hostname,
    sublabel: `${s.address || '-'} · ${s.os_type}${s.firmware_type ? ` / ${s.firmware_type}` : ''} · Precheck: ${s.precheck_status || '-'} · ${s.id}`,
    badge: s.os_type,
    badgeClass: s.os_type === 'Windows' ? 'badge-purple' : 'badge-info',
    groups: [s.os_type, s.precheck_status].filter(Boolean),
    searchText: `${s.hostname || ''} ${s.address || ''} ${s.os_type || ''} ${s.os_version || ''} ${s.firmware_type || ''} ${s.precheck_status || ''} ${s.id || ''}`,
  }))
)

const jobQuickFilters = [
  { value: 'ALL', label: '전체' },
  { value: 'RUNNING', label: 'RUNNING' },
  { value: 'CUTOVER_PENDING', label: 'CUTOVER_PENDING' },
  { value: 'FAILED', label: 'FAILED' },
  { value: 'COMPLETED', label: 'COMPLETED' },
]

const jobSelectOptions = computed(() =>
  jobs.value.map(j => ({
    value: j.id,
    label: `${j.source_hostname || j.id} (${j.id})`,
    sublabel: `${j.current_step || '-'} · ${Number(j.progress || 0).toFixed(0)}%${j.plan_name ? ` · ${j.plan_name}` : ''}`,
    badge: j.state,
    badgeClass: stateBadgeClass(j.state),
    group: j.state,
    searchText: `${j.id || ''} ${j.source_hostname || ''} ${j.plan_name || ''} ${j.state || ''} ${j.current_step || ''}`,
  }))
)
const currentLiveTransfer = computed(() => {
  const j = currentJobObj.value
  if (!j || (j.state !== 'RUNNING' && j.state !== 'CUTOVER_RUNNING')) return null
  const lt = j.metrics?.live_transfer
  if (!lt || !lt.step) return null
  return lt
})

function formatLiveTransferStage(stage) {
  const map = {
    preparing_disk2vhd: 'Disk2vhd 자동 배치 확인 중',
    capturing_vhdx: 'Windows Disk2vhd VHDX 캡처 및 원격 해시 계산 중',
    verifying_sha256: 'Staging SHA-256 무결성 검증 중',
    transferring: 'Staging 실시간 전송 중',
    syncing_delta: '증분 블록 동기화 중',
    syncing_final_generation: '최종 세대 복제 및 동기화 중',
    hashing_source: '원본 세대 SHA-256 사전 검증 중',
    copying_work_image: '격리 작업 이미지 복제 중',
    adapting_guest: 'Guest OS 어댑테이션 규칙 적용 중',
    verifying_adaptation_hash: '어댑테이션 무결성 SHA-256 검증 중',
    converting_qcow2: 'QCOW2 포맷 변환 중 (qemu-img convert)',
    checking_qcow2: 'QCOW2 무결성 구조 검사 중 (qemu-img check)',
    comparing_qcow2: '원본↔QCOW2 논리 블록 비교 중 (qemu-img compare)',
    hashing_qcow2: '최종 QCOW2 SHA-256 체크섬 계산 중',
    preparing_harvester_image: 'Infinitystack 이미지 리소스 준비 중',
    uploading_image: 'Infinitystack QCOW2 직접 업로드 중',
    polling_harvester_import: 'Infinitystack 이미지 Import 완료 대기 중',
    creating_vm: 'Infinitystack KubeVirt VM 프로비저닝 중',
  }
  return map[stage] || '단계 실시간 처리 중'
}
const cutoverChecklistRows = computed(() =>
  Object.entries(cutoverStatus.value?.cutover_checklist || {}).map(([key, val]) => ({ key, val }))
)

function showNotice(msg, type = 'success') {
  banner.value = { message: msg, type }
}

function onChildNotify({ message, type }) {
  showNotice(message, type || 'success')
}

async function onLoggedIn(user) {
  activeTab.value = 'dashboard'
  loadUserSkin(user.username)
  showNotice(`'${user.display_name || user.username} (${user.username})' 계정으로 로그인되었습니다.`)
  await refreshAllData()
}

async function handleLogout() {
  await logoutUser()
  applySkin('blue')
  banner.value = { message: '', type: 'success' }
}

async function selectTab(tabId) {
  if (tabId === 'scripts') {
    scriptCategoryFilter.value = 'ALL'
  }
  activeTab.value = tabId
  await refreshAllData()
}

function openScripts(category = 'ALL') {
  scriptCategoryFilter.value = category
  activeTab.value = 'scripts'
}

async function refreshAllData() {
  try {
    const [dash, srcList, planList, jobList, imgList, vmList, valList, setRes, obxList] = await Promise.all([
      apiRequest('/dashboard/metrics'),
      apiRequest('/sources'),
      apiRequest('/migration-plans'),
      apiRequest('/jobs'),
      apiRequest('/targets/images'),
      apiRequest('/targets/vms'),
      apiRequest('/validations'),
      apiRequest('/settings'),
      apiRequest('/outbox-events'),
    ])
    dashboard.value = dash
    sources.value = srcList
    plans.value = planList
    jobs.value = jobList
    diskImages.value = imgList
    targetVms.value = vmList
    validations.value = valList
    settingsData.value = setRes
    settingsForm.value = {
      ...setRes,
      dns_servers_text: (setRes.dns_servers || ['8.8.8.8', '8.8.4.4']).join(', '),
      retry_backoff_seconds_text: (setRes.retry_backoff_seconds || [5, 15, 45, 120]).join(', '),
      harvester_api_token: '',
    }
    outboxEvents.value = obxList

    if (srcList.length && !srcList.find(s => s.id === selectedSourceId.value)) {
      selectedSourceId.value = srcList[0].id
    }
    if (jobList.length && !jobList.find(j => j.id === selectedJobId.value)) {
      selectedJobId.value = jobList[0].id
    }

    await loadSourceDisksAndPrecheck()
    await loadJobDetails()
    await loadCutoverStatus()

    if (activeTab.value === 'audit') {
      auditLogs.value = await apiRequest('/audit-logs')
    }
    if (activeTab.value === 'settings' || activeTab.value === 'dashboard') {
      workerData.value = await apiRequest('/workers')
    }
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function loadSourceDisksAndPrecheck() {
  if (!selectedSourceId.value) return
  pageMap.sourceDisks = 1
  pageMap.precheckChecks = 1
  const [dskRes, preRes] = await Promise.allSettled([
    apiRequest(`/sources/${selectedSourceId.value}/disks`),
    apiRequest(`/sources/${selectedSourceId.value}/precheck`),
  ])
  if (dskRes.status === 'fulfilled') {
    sourceDisks.value = dskRes.value
  } else {
    sourceDisks.value = []
  }
  if (preRes.status === 'fulfilled') {
    precheckData.value = preRes.value
  } else {
    precheckData.value = { precheck_report: { checks: [] } }
    if (activeTab.value === 'discovery' || activeTab.value === 'precheck') {
      showNotice(preRes.reason?.message || '사전검증/Discovery 조회 실패', 'error')
    }
  }
}

async function loadJobDetails() {
  if (!selectedJobId.value) return
  pageMap.jobSnapshots = 1
  pageMap.jobCheckpoints = 1
  pageMap.jobLogs = 1
  try {
    const [steps, logs, chks] = await Promise.all([
      apiRequest(`/jobs/${selectedJobId.value}/steps`),
      apiRequest(`/jobs/${selectedJobId.value}/logs`),
      apiRequest(`/jobs/${selectedJobId.value}/checkpoints`),
    ])
    jobSteps.value = steps
    jobLogs.value = logs
    jobCheckpoints.value = chks
  } catch (_) {}
}

async function loadCutoverStatus() {
  if (!selectedJobId.value) return
  pageMap.cutoverChecklist = 1
  try {
    cutoverStatus.value = await apiRequest(`/jobs/${selectedJobId.value}/cutover/status`)
  } catch (_) {}
}

async function registerSource() {
  if (isRegisteringSource.value) return
  pemFileError.value = ''
  const secretVal = (newSource.value.secret_payload || '').trim()
  const isEdit = Boolean(editingSourceId.value)
  if (!isEdit && !secretVal) {
    showNotice(
      isPemAuthMode.value
        ? 'SSH 개인키(.pem) 파일을 등록하거나 키 내용을 입력해 주세요.'
        : '접속 패스워드를 입력해 주세요.',
      'error',
    )
    return
  }
  if (secretVal && isPemAuthMode.value && !hasValidPemHeader.value) {
    pemFileError.value = "유효한 PEM 개인키(-----BEGIN ... PRIVATE KEY-----) 형식이 아닙니다. 패스워드 인증은 '패스워드 입력'을 선택하세요."
    showNotice(pemFileError.value, 'error')
    return
  }
  isRegisteringSource.value = true
  try {
    if (isEdit) {
      const targetId = editingSourceId.value
      const patchBody = {
        hostname: newSource.value.hostname,
        os_type: newSource.value.os_type,
        address: newSource.value.address,
        port: Number(newSource.value.port),
        connection_method: newSource.value.connection_method,
        os_version: newSource.value.os_version_hint,
        auth_type: newSource.value.auth_type,
        username: newSource.value.username,
        simulation_profile: newSource.value.simulation_profile,
      }
      if (secretVal) {
        patchBody.secret_payload = newSource.value.secret_payload
      }
      const updated = await apiRequest(`/sources/${targetId}`, {
        method: 'PATCH',
        body: JSON.stringify(patchBody),
      })
      showCreateSourceModal.value = false
      editingSourceId.value = null
      resetSourceCredentialState()
      newSource.value.secret_payload = ''
      showNotice(`원본 서버 '${updated.hostname}' (${updated.id}) 정보가 수정되었습니다.`)
    } else {
      const created = await apiRequest('/sources', {
        method: 'POST',
        body: JSON.stringify(newSource.value),
      })
      showCreateSourceModal.value = false
      resetSourceCredentialState()
      newSource.value.secret_payload = ''
      try {
        await apiRequest(`/sources/${created.id}/discovery`, { method: 'POST' })
        showNotice(`원본 서버 '${created.hostname}' 등록 및 자동 Discovery 완료`)
      } catch (discErr) {
        showNotice(`원본 서버 '${created.hostname}' 등록 완료 (자동 Discovery 실패: ${discErr.message})`, 'error')
      }
    }
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  } finally {
    isRegisteringSource.value = false
  }
}

async function testSourceConnection(sourceId) {
  try {
    const res = await apiRequest(`/sources/${sourceId}/test-connection`, { method: 'POST' })
    showNotice(`[${res.protocol}] 연결 성공 — 계정: ${res.identity}, 권한: ${res.privilege_note}`)
  } catch (err) {
    showNotice(`연결 테스트 실패: ${err.message}`, 'error')
  }
}

async function runHarvesterPreflight(endpoint = null) {
  const targetEp = endpoint || defaultHarvesterEndpoint.value
  const cid = targetEp?.id || ''
  const ns = targetEp?.namespace || settingsForm.value.harvester_namespace || 'default'
  preflightingEndpointId.value = cid
  try {
    const params = new URLSearchParams({ namespace: ns })
    if (cid) params.set('cluster_id', cid)
    harvesterPreflight.value = await apiRequest(`/targets/harvester/preflight?${params.toString()}`)
    const label = targetEp?.name ? `[${targetEp.name}] ` : ''
    showNotice(`${label}Infinitystack Preflight: ${harvesterPreflight.value.message}`, harvesterPreflight.value.reachable ? 'success' : 'error')
  } catch (err) {
    showNotice(err.message, 'error')
  } finally {
    preflightingEndpointId.value = ''
  }
}

function openCreateEndpointModal() {
  editingEndpointId.value = null
  endpointForm.value = {
    name: '',
    api_url: '',
    namespace: 'default',
    api_token: '',
    clear_api_token: false,
    token_configured: false,
    verify_ssl: true,
    description: '',
    is_default: harvesterEndpoints.value.length === 0,
    was_default: false,
  }
  showEndpointModal.value = true
}

function openEditEndpointModal(ep) {
  editingEndpointId.value = ep.id
  endpointForm.value = {
    name: ep.name || '',
    api_url: ep.api_url || '',
    namespace: ep.namespace || 'default',
    api_token: '',
    clear_api_token: false,
    token_configured: Boolean(ep.token_configured),
    verify_ssl: Boolean(ep.verify_ssl),
    description: ep.description || '',
    is_default: Boolean(ep.is_default),
    was_default: Boolean(ep.is_default),
  }
  showEndpointModal.value = true
}

function closeEndpointModal() {
  if (isSavingEndpoint.value) return
  showEndpointModal.value = false
  editingEndpointId.value = null
}

async function saveInfinitystackEndpoint() {
  if (isSavingEndpoint.value) return
  const name = (endpointForm.value.name || '').trim()
  const apiUrl = (endpointForm.value.api_url || '').trim()
  const namespace = (endpointForm.value.namespace || 'default').trim() || 'default'
  if (!name) {
    showNotice('Infinitystack API 이름을 입력해 주세요.', 'error')
    return
  }
  if (!/^https?:\/\//i.test(apiUrl)) {
    showNotice("Infinitystack API URL은 'http://' 또는 'https://'로 시작해야 합니다.", 'error')
    return
  }

  isSavingEndpoint.value = true
  try {
    const payload = {
      name,
      api_url: apiUrl,
      namespace,
      verify_ssl: Boolean(endpointForm.value.verify_ssl),
      description: (endpointForm.value.description || '').trim(),
      is_default: Boolean(endpointForm.value.is_default),
    }
    if (editingEndpointId.value) {
      if (endpointForm.value.clear_api_token) {
        payload.clear_api_token = true
      } else if ((endpointForm.value.api_token || '').trim()) {
        payload.api_token = endpointForm.value.api_token.trim()
      }
      await apiRequest(`/settings/infinitystack-apis/${editingEndpointId.value}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
      showNotice(`Infinitystack API '${name}' 설정이 수정되었습니다.`)
    } else {
      payload.api_token = (endpointForm.value.api_token || '').trim()
      await apiRequest('/settings/infinitystack-apis', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      showNotice(`Infinitystack API '${name}'이(가) 등록되었습니다.`)
    }
    showEndpointModal.value = false
    editingEndpointId.value = null
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  } finally {
    isSavingEndpoint.value = false
  }
}

async function setDefaultInfinitystackEndpoint(ep) {
  try {
    await apiRequest(`/settings/infinitystack-apis/${ep.id}/set-default`, { method: 'POST' })
    showNotice(`'${ep.name}'이(가) 기본 Infinitystack API로 지정되었습니다.`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

function requestDeleteEndpoint(ep) {
  if (harvesterEndpoints.value.length <= 1) {
    showNotice('최소 1개 이상의 Infinitystack API가 등록되어 있어야 합니다.', 'error')
    return
  }
  deletingEndpoint.value = ep
}

async function confirmDeleteEndpoint() {
  const target = deletingEndpoint.value
  if (!target || isDeletingEndpoint.value) return
  isDeletingEndpoint.value = true
  try {
    const res = await apiRequest(`/settings/infinitystack-apis/${target.id}`, { method: 'DELETE' })
    deletingEndpoint.value = null
    const promoted = res?.promoted_default?.name ? ` (새 기본 API: ${res.promoted_default.name})` : ''
    showNotice(`Infinitystack API '${target.name}'이(가) 삭제되었습니다.${promoted}`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  } finally {
    isDeletingEndpoint.value = false
  }
}

async function onPlanClusterChange() {
  const ep = harvesterEndpoints.value.find(e => e.id === newPlan.value.cluster_id)
  if (ep?.namespace) {
    newPlan.value.namespace = ep.namespace
  }
  await loadHarvesterResources()
}

async function triggerDiscovery(sourceId) {
  try {
    await apiRequest(`/sources/${sourceId}/discovery`, { method: 'POST' })
    showNotice(`서버 (${sourceId}) Discovery 및 호환성 검증이 갱신되었습니다.`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function inspectDiscovery(sourceId) {
  selectedSourceId.value = sourceId
  activeTab.value = 'discovery'
  await loadSourceDisksAndPrecheck()
}

async function confirmRemoveSource() {
  const s = deletingSource.value
  if (!s) return
  try {
    await apiRequest(`/sources/${s.id}`, { method: 'DELETE' })
    deletingSource.value = null
    showNotice(`서버 '${s.hostname}' (${s.id})가 삭제되었습니다.`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function openCreatePlanModal() {
  editingPlanId.value = null
  newPlan.value.idempotency_key = `p2v-plan-${Date.now()}`
  newPlan.value.cluster_id = defaultHarvesterEndpoint.value?.id || 'infinitystack-local'
  newPlan.value.namespace = defaultHarvesterEndpoint.value?.namespace || 'default'
  newPlan.value.nic_model = 'virtio'
  newPlan.value.ssh_key_names = []
  newPlan.value.cutover_mode = 'direct'
  newPlan.value.virtio_container_disk_image = DEFAULT_WINDOWS_VIRTIO_IMAGE
  if (sources.value.length && !sources.value.find(s => s.id === newPlan.value.source_id)) {
    newPlan.value.source_id = sources.value[0].id
  }
  onPlanSourceChange()
  showCreatePlanModal.value = true
  await loadHarvesterResources()
}

async function openEditPlanModal(plan) {
  editingPlanId.value = plan.id
  const t = plan.target || {}
  const dp = plan.disk_policy || {}
  const c = plan.consistency_policy || {}
  const r = plan.replication_policy || {}
  newPlan.value = {
    name: plan.name || '',
    source_id: plan.source_id || '',
    cluster_id: t.cluster_id || defaultHarvesterEndpoint.value?.id || 'infinitystack-local',
    vm_name: t.vm_name || '',
    namespace: t.namespace || 'default',
    storage_class: t.storage_class || 'harvester-longhorn',
    network_name: t.network_name || 'management',
    nic_model: t.nic_model || 'virtio',
    ssh_key_names: Array.isArray(t.ssh_key_names) ? [...t.ssh_key_names] : [],
    cpu: Number(t.cpu || 4),
    memory_gib: Number(t.memory_gib || 8),
    disk_bus: t.disk_bus || 'virtio',
    virtio_container_disk_image:
      t.virtio_container_disk_image !== undefined && t.virtio_container_disk_image !== null
        ? t.virtio_container_disk_image
        : DEFAULT_WINDOWS_VIRTIO_IMAGE,
    required_level: c.required_level || 'filesystem-consistent',
    allow_crash_consistent: Boolean(c.allow_crash_consistent),
    incremental_copy: r.incremental_copy || 'optional',
    replication_mode: r.replication_mode || 'auto',
    cutover_mode: r.cutover_mode === 'two_stage' ? 'two_stage' : 'direct',
    max_downtime_seconds: Number(r.max_downtime_seconds || 900),
    rollback_policy: r.rollback_policy || 'READ_ONLY_UNTIL_VALIDATED',
    selected_disk_ids: Array.isArray(dp.selected_disk_ids) ? [...dp.selected_disk_ids] : [],
    target_volume_sizes_gib: dp.target_volume_sizes_gib ? { ...dp.target_volume_sizes_gib } : {},
    per_disk_streaming: Boolean(dp.per_disk_streaming),
    auto_shrink_enabled: dp.auto_shrink_enabled !== false,
    auto_shrink_threshold_gib: Number(dp.auto_shrink_threshold_gib || 300),
    auto_shrink_headroom_pct: Number(dp.auto_shrink_headroom_pct || 30),
    auto_shrink_drop_trailing_recovery: dp.auto_shrink_drop_trailing_recovery !== false,
    shrink_failure_policy: dp.shrink_failure_policy || 'fail_fast',
    idempotency_key: `p2v-plan-${Date.now()}`,
  }
  showCreatePlanModal.value = true
  await Promise.all([loadHarvesterResources(), loadPlanSourceDisks(plan.source_id)])
}

function closePlanModal() {
  if (isSavingPlan.value) return
  showCreatePlanModal.value = false
  editingPlanId.value = null
}

function openSettingsModal() {
  settingsForm.value = {
    ...settingsData.value,
    dns_servers_text: (settingsData.value.dns_servers || ['8.8.8.8', '8.8.4.4']).join(', '),
    retry_backoff_seconds_text: (settingsData.value.retry_backoff_seconds || [5, 15, 45, 120]).join(', '),
    harvester_api_token: '',
    windows_staging_smb_password: '',
    clear_windows_smb_password: false,
    qcow2_compression_enabled: settingsData.value.qcow2_compression_enabled !== false,
    staging_auto_cleanup_intermediates: settingsData.value.staging_auto_cleanup_intermediates !== false,
    harvester_image_import_mode: settingsData.value.harvester_image_import_mode || 'auto',
    max_backup_image_gib: Number(settingsData.value.max_backup_image_gib || 300),
    max_vm_volume_gib: Number(settingsData.value.max_vm_volume_gib || 500),
    disk_auto_shrink_enabled: settingsData.value.disk_auto_shrink_enabled !== false,
    disk_auto_shrink_threshold_gib: Number(settingsData.value.disk_auto_shrink_threshold_gib || 300),
    disk_auto_shrink_headroom_pct: Number(settingsData.value.disk_auto_shrink_headroom_pct || 30),
    disk_auto_shrink_drop_trailing_recovery: settingsData.value.disk_auto_shrink_drop_trailing_recovery !== false,
    disk_auto_shrink_failure_policy: settingsData.value.disk_auto_shrink_failure_policy || 'fail_fast',
    windows_disk2vhd_auto_install: settingsData.value.windows_disk2vhd_auto_install !== false,
    windows_cleanup_remote_temp_vhdx: settingsData.value.windows_cleanup_remote_temp_vhdx !== false,
    disk2vhd_poll_interval_seconds: Number(settingsData.value.disk2vhd_poll_interval_seconds || 15),
    disk2vhd_startup_grace_seconds: Number(settingsData.value.disk2vhd_startup_grace_seconds || 300),
    disk2vhd_stall_warning_seconds: Number(settingsData.value.disk2vhd_stall_warning_seconds || 900),
    disk2vhd_stall_timeout_seconds: Number(settingsData.value.disk2vhd_stall_timeout_seconds || 3600),
    disk2vhd_final_recheck_seconds: Number(settingsData.value.disk2vhd_final_recheck_seconds || 120),
    disk2vhd_preserve_partial_on_failure: Boolean(settingsData.value.disk2vhd_preserve_partial_on_failure),
    windows_powershell_policy_mode: settingsData.value.windows_powershell_policy_mode || 'strict',
    windows_powershell_poc_bypass_approved: Boolean(settingsData.value.windows_powershell_poc_bypass_approved),
  }
  showSettingsModal.value = true
}

async function submitMigrationPlan() {
  if (isSavingPlan.value) return
  const vmNameClean = (newPlan.value.vm_name || '').trim()
  if (!K8S_DNS_LABEL_RE.test(vmNameClean)) {
    showNotice(
      `대상 VM 이름 '${vmNameClean}'은 RFC 1123 규칙에 맞지 않습니다. 권장 이름 '${suggestedPlanVmName.value}'로 변환 후 다시 시도해 주세요.`,
      'error',
    )
    return
  }

  isSavingPlan.value = true
  try {
    const commonBody = {
      name: newPlan.value.name,
      target: {
        platform: 'harvester',
        cluster_id: newPlan.value.cluster_id || defaultHarvesterEndpoint.value?.id || 'infinitystack-local',
        namespace: newPlan.value.namespace,
        storage_class: newPlan.value.storage_class || 'harvester-longhorn',
        vm_name: vmNameClean,
        network_name: newPlan.value.network_name || 'management',
        nic_model: newPlan.value.nic_model || 'virtio',
        ssh_key_names: Array.isArray(newPlan.value.ssh_key_names) ? newPlan.value.ssh_key_names : [],
        cpu: newPlan.value.cpu,
        memory_gib: newPlan.value.memory_gib,
        disk_bus: newPlan.value.disk_bus,
        ...((selectedPlanSource.value?.os_type || '').toLowerCase() === 'windows'
          ? { virtio_container_disk_image: (newPlan.value.virtio_container_disk_image || '').trim() }
          : {}),
      },
      disk_policy: {
        include_internal_disks: true,
        selected_disk_ids:
          Array.isArray(newPlan.value.selected_disk_ids) && newPlan.value.selected_disk_ids.length > 0
            ? newPlan.value.selected_disk_ids
            : null,
        target_volume_sizes_gib:
          newPlan.value.target_volume_sizes_gib && Object.keys(newPlan.value.target_volume_sizes_gib).length > 0
            ? newPlan.value.target_volume_sizes_gib
            : null,
        per_disk_streaming: Boolean(newPlan.value.per_disk_streaming),
        auto_shrink_enabled: newPlan.value.auto_shrink_enabled !== false,
        auto_shrink_threshold_gib: Math.max(20, Number(newPlan.value.auto_shrink_threshold_gib || 300)),
        auto_shrink_headroom_pct: Math.max(10, Math.min(100, Number(newPlan.value.auto_shrink_headroom_pct || 30))),
        auto_shrink_drop_trailing_recovery: newPlan.value.auto_shrink_drop_trailing_recovery !== false,
        shrink_failure_policy: newPlan.value.shrink_failure_policy || 'fail_fast',
        format: 'qcow2',
      },
      consistency_policy: {
        required_level: newPlan.value.required_level,
        allow_crash_consistent: Boolean(
          newPlan.value.allow_crash_consistent || newPlan.value.required_level === 'crash-consistent'
        ),
      },
      replication_policy: {
        initial_copy: true,
        incremental_copy: newPlan.value.incremental_copy,
        replication_mode: newPlan.value.replication_mode || 'auto',
        cutover_mode: newPlan.value.cutover_mode === 'two_stage' ? 'two_stage' : 'direct',
        max_downtime_seconds: Number(newPlan.value.max_downtime_seconds || 900),
        cutover_required: true,
        rollback_policy: newPlan.value.rollback_policy,
      },
    }

    if (editingPlanId.value) {
      const targetId = editingPlanId.value
      const updated = await apiRequest(`/migration-plans/${targetId}`, {
        method: 'PATCH',
        body: JSON.stringify(commonBody),
      })
      const preRes = await apiRequest(`/migration-plans/${targetId}/precheck`, { method: 'POST' })
      showCreatePlanModal.value = false
      editingPlanId.value = null
      showNotice(`Migration Plan '${updated.name}' (v${updated.version}) 수정 및 사전검증 완료: ${preRes.precheck_status}`)
    } else {
      const created = await apiRequest('/migration-plans', {
        method: 'POST',
        headers: { 'Idempotency-Key': newPlan.value.idempotency_key },
        body: JSON.stringify({ ...commonBody, source_id: newPlan.value.source_id }),
      })
      const preRes = await apiRequest(`/migration-plans/${created.id}/precheck`, { method: 'POST' })
      newPlan.value.idempotency_key = `p2v-plan-${Date.now()}`
      showCreatePlanModal.value = false
      showNotice(`Migration Plan '${created.name}' (${created.id}) 생성 및 사전검증 완료: ${preRes.precheck_status}`)
    }
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  } finally {
    isSavingPlan.value = false
  }
}

async function confirmDeletePlan() {
  if (!deletingPlan.value) return
  const target = deletingPlan.value
  try {
    await apiRequest(`/migration-plans/${target.id}`, { method: 'DELETE' })
    deletingPlan.value = null
    showNotice(`Migration Plan '${target.name}' (${target.id}) 삭제 완료`)
    await refreshAllData()
  } catch (err) {
    deletingPlan.value = null
    showNotice(err.message, 'error')
  }
}

async function runPlanPrecheck(planId) {
  try {
    const res = await apiRequest(`/migration-plans/${planId}/precheck`, { method: 'POST' })
    showNotice(`Plan (${planId}) Precheck 결과: ${res.precheck_status}`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function executeMigrationPlan(planId) {
  if (executingPlanId.value) return
  const planObj = plans.value.find(p => p.id === planId)
  const existingActive = activeJobForPlan(planObj)
  if (existingActive) {
    selectedJobId.value = existingActive.id
    activeTab.value = 'jobs'
    showNotice(
      `이미 진행 중인 작업(${existingActive.id}, 상태: ${existingActive.state})이 있어 새로 실행하지 않고 해당 작업 화면으로 이동했습니다.`,
      'error',
    )
    return
  }

  executingPlanId.value = planId
  try {
    const res = await apiRequest(`/migration-plans/${planId}/execute`, {
      method: 'POST',
      headers: { 'Idempotency-Key': `exec-${planId}-${Date.now()}` },
    })
    selectedJobId.value = res.job_id
    activeTab.value = 'jobs'
    showNotice(`Migration Job '${res.job_id}' 생성 및 실행 시작 (현재 상태: ${res.state})`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
    await refreshAllData()
  } finally {
    executingPlanId.value = null
  }
}

async function jobAction(action) {
  if (!selectedJobId.value) return
  try {
    const res = await apiRequest(`/jobs/${selectedJobId.value}/${action}`, { method: 'POST' })
    showNotice(`Job ${selectedJobId.value} '${action.toUpperCase()}' 처리 완료 → 상태: ${res.state}`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

function openDeleteJobModal(jobObj) {
  if (!jobObj) return
  deleteJobOpts.value = { cleanup_harvester: true, cleanup_staging: true }
  deletingJob.value = jobObj
}

async function confirmDeleteJob() {
  if (!deletingJob.value || isDeletingJob.value) return
  isDeletingJob.value = true
  const target = deletingJob.value
  try {
    const qs = new URLSearchParams({
      cleanup_harvester: String(Boolean(deleteJobOpts.value.cleanup_harvester)),
      cleanup_staging: String(Boolean(deleteJobOpts.value.cleanup_staging)),
    }).toString()
    const res = await apiRequest(`/jobs/${target.id}?${qs}`, { method: 'DELETE' })
    deletingJob.value = null
    if (selectedJobId.value === target.id) {
      selectedJobId.value = ''
    }
    const cleanedCount = (res.harvester_cleanup || []).filter(c => c.deleted).length
    showNotice(
      `작업 '${target.id}' 삭제 완료 (Harvester 리소스 정리: ${cleanedCount}건, Staging 정리: ${res.staging_cleaned ? '완료' : '없음'})`,
    )
    await refreshAllData()
  } catch (err) {
    deletingJob.value = null
    showNotice(err.message, 'error')
  } finally {
    isDeletingJob.value = false
  }
}

async function resolveJobOwnershipConflict(mode) {
  if (!selectedJobId.value || isResolvingConflict.value) return
  isResolvingConflict.value = true
  try {
    const res = await apiRequest(`/jobs/${selectedJobId.value}/resolve-ownership-conflict`, {
      method: 'POST',
      body: JSON.stringify({ mode }),
    })
    const modeLabel =
      mode === 'delete_conflicting'
        ? '충돌 Harvester 리소스 삭제 후 재개'
        : '고유 이미지 이름으로 변경 후 재개'
    showNotice(`소유권 충돌 해소 완료 (${modeLabel}) → 상태: ${res.state} (${res.current_step})`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  } finally {
    isResolvingConflict.value = false
  }
}

async function triggerVmValidation(vmId) {
  try {
    const res = await apiRequest(`/targets/vms/${vmId}/validate`, { method: 'POST' })
    showNotice(`대상 VM '${res.vm.vm_name}' 부팅 및 무결성 검증 통과 (${res.validations.length}개 항목)`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function runCutoverPrepare() {
  try {
    await apiRequest(`/jobs/${selectedJobId.value}/cutover/prepare`, {
      method: 'POST',
      body: JSON.stringify({ verify_cbt_continuity: true, estimated_downtime_minutes: 5 }),
    })
    showNotice(`Job ${selectedJobId.value} Cutover 사전 검증 완료`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function runCutoverApprove() {
  try {
    const res = await apiRequest(`/jobs/${selectedJobId.value}/cutover/approve`, {
      method: 'POST',
      body: JSON.stringify({
        approval_note: 'Cutover approved after isolated boot & Guest Adaptation verification',
        acknowledge_write_freeze: true,
        expected_plan_hash: cutoverStatus.value?.plan_hash || undefined,
      }),
    })
    showNotice(`Job ${selectedJobId.value} Cutover 승인 완료 (Plan Hash: ${(res.plan_hash || '').slice(0, 12)}..., 만료: ${(res.expires_at || '').slice(0, 19)})`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function runCutoverExecute() {
  try {
    const res = await apiRequest(`/jobs/${selectedJobId.value}/cutover/execute`, {
      method: 'POST',
      body: JSON.stringify({ fence_action: 'SHUTDOWN_OR_ISOLATE_NIC', switch_dns_and_vip: true }),
    })
    showNotice(`최종 동기화 및 Cutover 전환 완료! Job 상태: ${res.state}`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function runRollbackPrepare() {
  try {
    const res = await apiRequest(`/jobs/${selectedJobId.value}/rollback/prepare`, {
      method: 'POST',
      body: JSON.stringify({ reason: 'Operator requested rollback readiness evaluation' }),
    })
    showNotice(`Rollback 사전 평가 완료: ${res.warning}`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function runRollbackExecute() {
  try {
    const res = await apiRequest(`/jobs/${selectedJobId.value}/rollback/execute`, {
      method: 'POST',
      body: JSON.stringify(rollbackForm.value),
    })
    showRollbackModal.value = false
    showNotice(`원본 서버 복귀(Rollback) 완료: ${res.rollback_state}`)
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

async function saveRuntimeSettings() {
  try {
    const body = { ...settingsForm.value }
    if (body.dns_servers_text !== undefined) {
      body.dns_servers = body.dns_servers_text
        .split(',')
        .map(s => s.trim())
        .filter(Boolean)
      delete body.dns_servers_text
    }
    if (body.retry_backoff_seconds_text !== undefined) {
      const parsedBackoff = String(body.retry_backoff_seconds_text)
        .split(',')
        .map(s => parseInt(s.trim(), 10))
        .filter(n => Number.isFinite(n) && n > 0)
      if (parsedBackoff.length) {
        body.retry_backoff_seconds = parsedBackoff
      }
      delete body.retry_backoff_seconds_text
    }
    delete body.harvester_endpoints
    delete body.harvester_api_url
    delete body.harvester_namespace
    delete body.harvester_api_token
    delete body.harvester_verify_ssl
    delete body.harvester_token_configured
    delete body.windows_staging_smb_password_configured
    if (!body.windows_staging_smb_password) {
      delete body.windows_staging_smb_password
    }
    await apiRequest('/settings', {
      method: 'PATCH',
      body: JSON.stringify(body),
    })
    showSettingsModal.value = false
    showNotice('플랫폼 설정이 업데이트되었습니다.')
    await refreshAllData()
  } catch (err) {
    showNotice(err.message, 'error')
  }
}

function stateBadgeClass(st) {
  if (st === 'COMPLETED') return 'badge-success'
  if (st === 'CUTOVER_PENDING' || st === 'PAUSED' || st === 'RETRY_WAIT') return 'badge-warn'
  if (st === 'FAILED' || st === 'NEEDS_ATTENTION' || st === 'CANCELLED') return 'badge-danger'
  return 'badge-info'
}

function statusBadgeClass(st) {
  if (['PASSED', 'COMPLETED', 'VALIDATED', 'ACTIVE', 'VERIFIED'].includes(st)) return 'badge-success'
  if (st === 'SKIPPED') return 'badge-secondary'
  if (['WARNING', 'PENDING', 'PENDING_APPROVAL'].includes(st)) return 'badge-warn'
  if (['BLOCKED', 'FAILED', 'OVERFLOW'].includes(st)) return 'badge-danger'
  return 'badge-info'
}

function gradeBadgeClass(gr) {
  if (gr === 'Supported') return 'badge-success'
  if (gr === 'Conditional') return 'badge-info'
  if (gr === 'Experimental') return 'badge-warn'
  return 'badge-danger'
}

let jobPollTimer = null
let elapsedClockTimer = null

onMounted(async () => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onDocumentKeydown)
  if (authState.token) {
    const valid = await verifySession()
    if (valid) {
      loadUserSkin(authState.username)
      await refreshAllData()
    }
  }
  elapsedClockTimer = setInterval(() => {
    if (jobs.value.some(j => LIVE_ELAPSED_JOB_STATES.has(j.state))) {
      nowTick.value = Date.now()
    }
  }, 1000)
  jobPollTimer = setInterval(async () => {
    if (!authState.token || !['jobs', 'wizard', 'dashboard'].includes(activeTab.value)) return
    const hasActive = jobs.value.some(j => ['QUEUED', 'PREFLIGHT', 'RUNNING', 'CUTOVER_RUNNING'].includes(j.state))
    if (hasActive) {
      await refreshAllData()
    }
  }, 4000)
})

onUnmounted(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onDocumentKeydown)
  if (elapsedClockTimer) {
    clearInterval(elapsedClockTimer)
    elapsedClockTimer = null
  }
  if (jobPollTimer) {
    clearInterval(jobPollTimer)
    jobPollTimer = null
  }
})
</script>

