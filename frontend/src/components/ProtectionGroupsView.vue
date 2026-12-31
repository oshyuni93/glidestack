<template>
  <section style="display: flex; flex-direction: column; gap: 1.25rem;">
    <!-- KPI Row -->
    <div class="grid-4">
      <div class="card">
        <div class="metric-label">전체 보호그룹 (Wave)</div>
        <div class="metric-value ui-num">{{ groups.length }}</div>
        <div class="metric-sub">매핑 프로파일 {{ profiles.length }}개 등록</div>
      </div>
      <div class="card">
        <div class="metric-label">실행 중 Wave</div>
        <div class="metric-value ui-num" style="color: var(--default-color);">{{ runningGroupsCount }}</div>
        <div class="metric-sub">동시성 제한(기본 2) · Staging 보호</div>
      </div>
      <div class="card">
        <div class="metric-label">전환 대기 (CUTOVER_PENDING)</div>
        <div class="metric-value ui-num" style="color: var(--warning);">{{ cutoverPendingCount }}</div>
        <div class="metric-sub">모의(Test) 검증 또는 Cutover 대기</div>
      </div>
      <div class="card">
        <div class="metric-label">완료된 보호그룹</div>
        <div class="metric-value ui-num" style="color: var(--success);">{{ completedGroupsCount }}</div>
        <div class="metric-sub">Tier 순서 기반 무손실 전환 완료</div>
      </div>
    </div>

    <!-- Action Bar & Groups List -->
    <div class="card">
      <div class="card-header">
        <div>
          <span class="card-title">보호그룹 (Protection Group / Wave) 및 대량 일괄 Plan 생성</span>
          <div style="font-size: 0.78rem; color: var(--font-desc-color); margin-top: 0.2rem;">
            연관 서버를 Tier(1: DB → 2: WAS → 3: WEB) 순서로 묶어 동시 실행 제한(기본 2대)으로 안전하게 순차 마이그레이션합니다.
          </div>
        </div>
        <div style="display: flex; gap: 0.5rem; flex-wrap: wrap;">
          <button type="button" class="btn btn-sm btn-secondary" @click="loadAll">새로고침</button>
          <button v-if="canOperate" type="button" class="btn btn-sm btn-secondary" @click="openProfileDrawer">
            매핑 프로파일 ({{ profiles.length }})
          </button>
          <button v-if="canOperate" type="button" class="btn btn-sm btn-secondary" @click="openBulkPlanDrawer">
            + 일괄 Plan 생성 (Bulk)
          </button>
          <button v-if="canOperate" type="button" class="btn btn-sm" @click="openCreateGroupDrawer">
            + 보호그룹 등록
          </button>
        </div>
      </div>

      <div style="overflow-x: auto;">
        <table class="ui-table-list" aria-label="보호그룹 목록">
          <caption class="sr-only">보호그룹 Wave 목록 및 진행 상태</caption>
          <thead>
            <tr>
              <th scope="col">보호그룹명</th>
              <th scope="col">멤버 수 / 동시 실행</th>
              <th scope="col">실패 정책</th>
              <th scope="col">전체 진행률</th>
              <th scope="col">상태</th>
              <th scope="col" class="ui-col-actions">제어</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="g in groups"
              :key="g.id"
              :style="selectedGroupId === g.id ? 'background: var(--table-row-hover-color);' : ''"
              style="cursor: pointer;"
              @click="selectedGroupId = g.id"
            >
              <td>
                <div><strong>{{ g.name }}</strong></div>
                <div style="font-size: 0.75rem; color: var(--font-desc-color);">{{ g.description || g.id }}</div>
              </td>
              <td>
                <span class="badge badge-info">{{ g.member_count }}대</span>
                <span class="badge badge-purple" style="margin-left: 0.3rem;">동시 {{ g.max_concurrency }}대</span>
              </td>
              <td>
                <span class="badge" :class="g.on_failure_policy === 'PAUSE_ON_FAILURE' ? 'badge-warn' : 'badge-info'">
                  {{ g.on_failure_policy === 'PAUSE_ON_FAILURE' ? '실패 시 일시중지' : '독립 서버 계속' }}
                </span>
              </td>
              <td style="min-width: 170px;">
                <div style="display: flex; justify-content: space-between; font-size: 0.74rem; margin-bottom: 0.2rem;">
                  <span>진행률</span>
                  <strong class="ui-num">{{ Number(g.progress || 0).toFixed(1) }}%</strong>
                </div>
                <div class="live-progress-track is-mini">
                  <div class="live-progress-fill" :style="{ width: `${Math.min(100, Math.max(0, Number(g.progress || 0)))}%` }" />
                </div>
              </td>
              <td>
                <span class="badge" :class="groupStateBadge(g.state)">{{ g.state }}</span>
              </td>
              <td class="ui-col-actions" @click.stop>
                <div class="ui-action-icons">
                  <ActionIconButton
                    v-if="canOperate"
                    icon="precheck"
                    variant="secondary"
                    tooltip="일괄 사전검증"
                    :aria-label="`${g.name} 일괄 사전검증`"
                    @click="runGroupPrecheck(g.id)"
                  />
                  <ActionIconButton
                    v-if="canOperate && g.state !== 'RUNNING'"
                    icon="play"
                    variant="success"
                    tooltip="보호그룹 순차 실행"
                    :aria-label="`${g.name} 실행`"
                    @click="executeGroup(g.id)"
                  />
                  <ActionIconButton
                    v-if="canOperate"
                    icon="edit"
                    variant="secondary"
                    tooltip="보호그룹 수정"
                    :aria-label="`${g.name} 수정`"
                    @click="openEditGroupDrawer(g)"
                  />
                  <ActionIconButton
                    v-if="canOperate && g.state !== 'RUNNING'"
                    icon="delete"
                    variant="danger"
                    tooltip="보호그룹 삭제"
                    :aria-label="`${g.name} 삭제`"
                    @click="deleteGroup(g)"
                  />
                </div>
              </td>
            </tr>
            <tr v-if="groups.length === 0">
              <td colspan="6" class="ui-empty-row">
                등록된 보호그룹이 없습니다. <strong>+ 일괄 Plan 생성</strong> 또는 <strong>+ 보호그룹 등록</strong>으로 Wave를 생성하세요.
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Selected Group Detail & Member Tier Table -->
    <div v-if="selectedGroup" class="card">
      <div class="card-header">
        <div>
          <span class="card-title">보호그룹 상세 — {{ selectedGroup.name }} ({{ selectedGroup.member_count }}대)</span>
          <div style="font-size: 0.78rem; color: var(--font-desc-color); margin-top: 0.2rem;">
            동시 실행 제한: <strong>{{ selectedGroup.max_concurrency }}대</strong> · 실패 정책: <strong>{{ selectedGroup.on_failure_policy }}</strong>
          </div>
        </div>
        <div v-if="canOperate" style="display: flex; gap: 0.45rem; flex-wrap: wrap;">
          <button type="button" class="btn btn-sm btn-secondary" @click="runGroupPrecheck(selectedGroup.id)">일괄 사전검증</button>
          <button
            v-if="selectedGroup.state !== 'RUNNING'"
            type="button"
            class="btn btn-sm btn-success"
            @click="executeGroup(selectedGroup.id)"
          >
            그룹 순차 실행
          </button>
          <button
            v-if="selectedGroup.state === 'RUNNING'"
            type="button"
            class="btn btn-sm btn-warning"
            @click="pauseGroup(selectedGroup.id)"
          >
            일시 중지
          </button>
          <button
            v-if="selectedGroup.state === 'PAUSED'"
            type="button"
            class="btn btn-sm btn-success"
            @click="resumeGroup(selectedGroup.id)"
          >
            재개 (Resume)
          </button>
          <button
            type="button"
            class="btn btn-sm btn-danger"
            @click="cleanupTestVms(selectedGroup.id)"
          >
            모의(Test) VM 일괄 정리
          </button>
        </div>
      </div>

      <div style="overflow-x: auto;">
        <table class="ui-table-list" aria-label="보호그룹 멤버 목록">
          <caption class="sr-only">보호그룹 멤버 서버 및 Tier 실행 순서</caption>
          <thead>
            <tr>
              <th scope="col">Tier (순서)</th>
              <th scope="col">원본 서버</th>
              <th scope="col">Migration Plan / 대상 VM</th>
              <th scope="col">Precheck</th>
              <th scope="col">멤버 상태</th>
              <th scope="col">최신 Job 및 진행률</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="m in selectedGroup.members" :key="m.id">
              <td><span class="badge badge-purple">Tier {{ m.boot_order }}</span></td>
              <td>
                <div><strong>{{ m.hostname }}</strong></div>
                <div style="font-size: 0.74rem; color: var(--font-desc-color);">{{ m.os_type }} · {{ m.address }}</div>
              </td>
              <td>
                <div>{{ m.plan_name }}</div>
                <div style="font-size: 0.74rem; color: var(--font-desc-color);">VM: <code>{{ m.vm_name || '-' }}</code></div>
              </td>
              <td>
                <span class="badge" :class="precheckBadge(m.precheck_status)">{{ m.precheck_status }}</span>
              </td>
              <td>
                <span class="badge" :class="groupStateBadge(m.member_state)">{{ m.member_state }}</span>
                <div v-if="m.error_summary" style="font-size: 0.72rem; color: var(--alert-danger-color); margin-top: 0.2rem;">
                  {{ m.error_summary }}
                </div>
              </td>
              <td>
                <template v-if="m.latest_job_id">
                  <button
                    type="button"
                    class="btn btn-sm btn-secondary"
                    style="padding: 0.1rem 0.45rem; font-size: 0.73rem;"
                    @click="emit('open-job', m.latest_job_id)"
                  >
                    <code>{{ m.latest_job_id }}</code>
                  </button>
                  <span style="font-size: 0.75rem; margin-left: 0.35rem;">
                    {{ m.job_step }} ({{ Number(m.job_progress || 0).toFixed(0) }}%)
                  </span>
                </template>
                <span v-else style="font-size: 0.76rem; color: var(--font-desc-color);">대기 중</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Drawer 1: Mapping Profiles CRUD -->
    <ModalPopup
      :open="showProfileDrawer"
      size="lg"
      title="자동 매핑 프로파일 관리 (네트워크 · 스토리지 · 정책 템플릿)"
      @close="showProfileDrawer = false"
    >
      <div style="display: flex; flex-direction: column; gap: 1rem;">
        <form id="mapping-profile-form" class="ui-form-rows" @submit.prevent="saveProfile">
          <div class="ui-form-row">
            <label for="mp-name" class="ui-form-label"><span class="ui-required-mark">*</span>프로파일 이름</label>
            <div class="ui-form-control">
              <input id="mp-name" v-model="profileForm.name" placeholder="예: 운영-Direct-500G-기본" required />
            </div>
          </div>
          <div class="ui-form-row">
            <label for="mp-cluster" class="ui-form-label">대상 클러스터</label>
            <div class="ui-form-control">
              <select id="mp-cluster" v-model="profileForm.cluster_id" @change="loadClusterResources(profileForm.cluster_id)">
                <option v-for="ep in harvesterEndpoints" :key="ep.id" :value="ep.id">{{ ep.name }}</option>
                <option v-if="harvesterEndpoints.length === 0" value="infinitystack-local">기본 Infinitystack 클러스터</option>
              </select>
            </div>
          </div>
          <div class="ui-form-row">
            <label for="mp-ns" class="ui-form-label">Namespace / StorageClass</label>
            <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
              <select id="mp-ns" v-model="profileForm.namespace" aria-label="매핑 Namespace">
                <option v-for="ns in clusterNamespaces" :key="ns" :value="ns">{{ ns }}</option>
                <option v-if="!clusterNamespaces.includes(profileForm.namespace)" :value="profileForm.namespace">{{ profileForm.namespace }}</option>
              </select>
              <select id="mp-sc" v-model="profileForm.storage_class" aria-label="매핑 StorageClass">
                <option v-for="sc in clusterStorageClasses" :key="sc.name" :value="sc.name">{{ sc.name }}</option>
                <option v-if="!clusterStorageClasses.some(s => s.name === profileForm.storage_class)" :value="profileForm.storage_class">{{ profileForm.storage_class }}</option>
              </select>
            </div>
          </div>
          <div class="ui-form-row">
            <label for="mp-net" class="ui-form-label">기본 대상 네트워크</label>
            <div class="ui-form-control">
              <select id="mp-net" v-model="profileForm.network_name">
                <option value="management">management</option>
                <option v-for="n in clusterNetworks" :key="n.id || n.name" :value="n.id || n.name">
                  {{ n.display_name || n.name }}
                </option>
              </select>
            </div>
          </div>
          <div class="ui-form-row">
            <label for="mp-cutover" class="ui-form-label">전환 / 증분 정책</label>
            <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
              <select id="mp-cutover" v-model="profileForm.cutover_mode" aria-label="전환 방식">
                <option value="direct">Direct 1-Pass (권장)</option>
                <option value="two_stage">2-Stage (Test + Final)</option>
              </select>
              <select id="mp-inc" v-model="profileForm.incremental_copy" aria-label="증분 정책">
                <option value="disabled">증분 Disabled (초기 전체 · 고속)</option>
                <option value="optional">증분 Optional</option>
              </select>
            </div>
          </div>
          <div class="ui-form-row">
            <label for="mp-vol-cap" class="ui-form-label">VM 볼륨 상한(GiB) / 접미사</label>
            <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
              <input id="mp-vol-cap" v-model.number="profileForm.max_vm_volume_gib" type="number" min="20" max="4096" style="width: 120px;" />
              <input id="mp-suffix" v-model="profileForm.vm_name_suffix" placeholder="VM 접미사 (예: -vm)" aria-label="VM 이름 접미사" />
            </div>
          </div>
        </form>

        <div v-if="profiles.length > 0">
          <div style="font-weight: 600; font-size: 0.85rem; margin-bottom: 0.4rem;">등록된 매핑 프로파일 ({{ profiles.length }})</div>
          <table class="ui-table-list" aria-label="매핑 프로파일 목록">
            <caption class="sr-only">등록된 매핑 프로파일 목록</caption>
            <thead>
              <tr>
                <th scope="col">이름</th>
                <th scope="col">NS / SC / Net</th>
                <th scope="col">정책</th>
                <th scope="col" class="ui-col-actions">삭제</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in profiles" :key="p.id">
                <td><strong>{{ p.name }}</strong></td>
                <td><code>{{ p.namespace }}</code> / <code>{{ p.storage_class }}</code> / <code>{{ p.network_name }}</code></td>
                <td>{{ p.cutover_mode }} · inc:{{ p.incremental_copy }} · ≤{{ p.max_vm_volume_gib }}GiB</td>
                <td class="ui-col-actions">
                  <ActionIconButton icon="delete" variant="danger" tooltip="삭제" :aria-label="`${p.name} 삭제`" @click="deleteProfile(p.id)" />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showProfileDrawer = false">닫기</button>
        <button type="submit" form="mapping-profile-form" class="ui-btn">프로파일 저장</button>
      </template>
    </ModalPopup>

    <!-- Drawer 2: Bulk Plan Generation (100~200 servers) -->
    <ModalPopup
      :open="showBulkDrawer"
      size="lg"
      title="일괄 Migration Plan 생성 (매핑 프로파일 기반 · 최대 250대)"
      @close="showBulkDrawer = false"
    >
      <form id="bulk-plan-form" class="ui-form-rows" @submit.prevent="submitBulkPlans">
        <div class="ui-form-row">
          <label for="bulk-profile" class="ui-form-label"><span class="ui-required-mark">*</span>매핑 프로파일</label>
          <div class="ui-form-control">
            <select id="bulk-profile" v-model="bulkForm.profile_id" required>
              <option value="">-- 매핑 프로파일 선택 --</option>
              <option v-for="p in profiles" :key="p.id" :value="p.id">
                {{ p.name }} ({{ p.namespace }} / {{ p.storage_class }} / {{ p.network_name }} / ≤{{ p.max_vm_volume_gib }}GiB)
              </option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="bulk-group-name" class="ui-form-label">보호그룹 자동 등록 (선택)</label>
          <div class="ui-form-control" style="display: flex; gap: 0.5rem;">
            <input
              id="bulk-group-name"
              v-model="bulkForm.new_protection_group_name"
              placeholder="신규 보호그룹명 (예: Wave-01-업무서버) — 비우면 Plan만 생성"
              style="flex: 1;"
            />
            <input
              id="bulk-tier"
              v-model.number="bulkForm.boot_order"
              type="number"
              min="1"
              max="99"
              aria-label="Tier 순서"
              style="width: 85px;"
              title="Tier 순서 (1=DB, 2=WAS, 3=WEB)"
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="bulk-src-search" class="ui-form-label"><span class="ui-required-mark">*</span>대상 서버 선택 ({{ bulkForm.source_ids.length }}대)</label>
          <div class="ui-form-control credential-control">
            <div style="display: flex; gap: 0.5rem; width: 100%; margin-bottom: 0.4rem;">
              <input id="bulk-src-search" v-model="bulkSourceQuery" placeholder="호스트명, IP, OS 검색..." style="flex: 1;" />
              <button type="button" class="btn btn-sm btn-secondary" @click="selectAllFilteredSources">표시 전체 선택</button>
              <button type="button" class="btn btn-sm btn-secondary" @click="bulkForm.source_ids = []">선택 해제</button>
            </div>
            <div style="max-height: 260px; overflow-y: auto; border: 1px solid var(--default-border-color); border-radius: 3px; padding: 0.4rem; display: flex; flex-direction: column; gap: 0.3rem;">
              <label
                v-for="s in filteredBulkSources"
                :key="s.id"
                :for="`bulk-s-${s.id}`"
                class="ui-form-check-inline"
                style="justify-content: space-between; padding: 0.25rem 0.4rem; border-radius: 2px;"
              >
                <span style="display: flex; align-items: center; gap: 0.45rem;">
                  <input :id="`bulk-s-${s.id}`" v-model="bulkForm.source_ids" type="checkbox" :value="s.id" />
                  <strong>{{ s.hostname }}</strong>
                  <span style="font-size: 0.74rem; color: var(--font-desc-color);">{{ s.address }} · {{ s.os_type }} · {{ s.firmware_type }}</span>
                </span>
                <span class="badge" :class="precheckBadge(s.precheck_status)">{{ s.precheck_status }}</span>
              </label>
            </div>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showBulkDrawer = false">취소</button>
        <button type="submit" form="bulk-plan-form" class="ui-btn" :disabled="!bulkForm.profile_id || bulkForm.source_ids.length === 0 || isSubmitting">
          {{ isSubmitting ? '일괄 생성 중...' : `${bulkForm.source_ids.length}대 Plan 일괄 생성 및 사전검증` }}
        </button>
      </template>
    </ModalPopup>

    <!-- Drawer 3: Create / Edit Protection Group -->
    <ModalPopup
      :open="showGroupDrawer"
      size="lg"
      :title="editingGroupId ? '보호그룹 수정' : '보호그룹 (Wave) 신규 등록'"
      @close="showGroupDrawer = false"
    >
      <form id="pg-form" class="ui-form-rows" @submit.prevent="saveGroup">
        <div class="ui-form-row">
          <label for="pg-name" class="ui-form-label"><span class="ui-required-mark">*</span>보호그룹명</label>
          <div class="ui-form-control">
            <input id="pg-name" v-model="groupForm.name" placeholder="예: Wave-01-주문서비스" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="pg-desc" class="ui-form-label">설명</label>
          <div class="ui-form-control">
            <input id="pg-desc" v-model="groupForm.description" placeholder="예: DB(Tier1) → WAS(Tier2) → WEB(Tier3) 순차 전환" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="pg-conc" class="ui-form-label">동시 실행 수 (Staging 보호)</label>
          <div class="ui-form-control">
            <select id="pg-conc" v-model.number="groupForm.max_concurrency">
              <option :value="1">1대씩 순차 실행 (가장 보수적)</option>
              <option :value="2">2대 동시 실행 (권장 · 678 GB Staging 기준)</option>
              <option :value="3">3대 동시 실행</option>
              <option :value="4">4대 동시 실행</option>
              <option :value="5">5대 동시 실행</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="pg-fail-pol" class="ui-form-label">실패 시 정책</label>
          <div class="ui-form-control">
            <select id="pg-fail-pol" v-model="groupForm.on_failure_policy">
              <option value="PAUSE_ON_FAILURE">실패 시 자동 일시 중지 (권장 · 의존 서비스 보호)</option>
              <option value="CONTINUE_OTHERS">독립 서버 계속 진행</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">멤버 Plan 및 Tier 순서</span>
          <div class="ui-form-control credential-control">
            <div style="max-height: 260px; overflow-y: auto; border: 1px solid var(--default-border-color); border-radius: 3px; padding: 0.4rem; display: flex; flex-direction: column; gap: 0.35rem; width: 100%;">
              <div
                v-for="p in plans"
                :key="p.id"
                style="display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; padding: 0.25rem 0.4rem;"
              >
                <label :for="`pg-pln-${p.id}`" class="ui-form-check-inline" style="margin: 0; gap: 0.45rem; flex: 1;">
                  <input
                    :id="`pg-pln-${p.id}`"
                    type="checkbox"
                    :checked="isPlanInGroupForm(p.id)"
                    @change="toggleGroupPlan(p.id, $event.target.checked)"
                  />
                  <span>
                    <strong>{{ p.name }}</strong>
                    <span style="font-size: 0.74rem; color: var(--font-desc-color); margin-left: 0.3rem;">({{ p.target?.vm_name }})</span>
                  </span>
                </label>
                <div style="display: flex; align-items: center; gap: 0.3rem;">
                  <span style="font-size: 0.72rem; color: var(--font-desc-color);">Tier:</span>
                  <input
                    :aria-label="`${p.name} Tier 순서`"
                    type="number"
                    min="1"
                    max="99"
                    :disabled="!isPlanInGroupForm(p.id)"
                    :value="getGroupPlanOrder(p.id)"
                    style="width: 68px; padding: 0.2rem 0.35rem;"
                    @input="setGroupPlanOrder(p.id, $event.target.value)"
                  />
                </div>
              </div>
              <div v-if="plans.length === 0" style="font-size: 0.78rem; color: var(--font-desc-color); padding: 0.5rem;">
                등록된 Migration Plan이 없습니다. 먼저 Plan을 생성하세요.
              </div>
            </div>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showGroupDrawer = false">취소</button>
        <button type="submit" form="pg-form" class="ui-btn" :disabled="isSubmitting">
          {{ editingGroupId ? '보호그룹 저장' : '보호그룹 생성' }}
        </button>
      </template>
    </ModalPopup>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { apiRequest, hasRole } from '../api'
import ModalPopup from './ModalPopup.vue'
import ActionIconButton from './ActionIconButton.vue'

const props = defineProps({
  sources: { type: Array, default: () => [] },
  plans: { type: Array, default: () => [] },
  harvesterEndpoints: { type: Array, default: () => [] },
})

const emit = defineEmits(['notify', 'updated', 'open-job'])

const canOperate = computed(() => hasRole('Migration Operator'))
const groups = ref([])
const profiles = ref([])
const selectedGroupId = ref('')
const isSubmitting = ref(false)

const showProfileDrawer = ref(false)
const showBulkDrawer = ref(false)
const showGroupDrawer = ref(false)
const editingGroupId = ref(null)

const clusterNamespaces = ref(['default'])
const clusterStorageClasses = ref([])
const clusterNetworks = ref([])

const profileForm = reactive({
  name: '',
  cluster_id: 'infinitystack-local',
  namespace: 'default',
  storage_class: 'harvester-longhorn',
  network_name: 'management',
  cutover_mode: 'direct',
  incremental_copy: 'disabled',
  replication_mode: 'auto',
  per_disk_streaming: true,
  max_vm_volume_gib: 500,
  vm_name_suffix: '-vm',
})

const bulkSourceQuery = ref('')
const bulkForm = reactive({
  profile_id: '',
  source_ids: [],
  new_protection_group_name: '',
  boot_order: 1,
})

const groupForm = reactive({
  name: '',
  description: '',
  max_concurrency: 2,
  on_failure_policy: 'PAUSE_ON_FAILURE',
  members: [], // [{ plan_id, boot_order }]
})

const selectedGroup = computed(() => groups.value.find(g => g.id === selectedGroupId.value) || groups.value[0] || null)
const runningGroupsCount = computed(() => groups.value.filter(g => g.state === 'RUNNING').length)
const cutoverPendingCount = computed(() => groups.value.filter(g => g.state === 'CUTOVER_PENDING').length)
const completedGroupsCount = computed(() => groups.value.filter(g => g.state === 'COMPLETED').length)

const filteredBulkSources = computed(() => {
  const q = bulkSourceQuery.value.trim().toLowerCase()
  return (props.sources || []).filter(s => {
    if (!q) return true
    return `${s.hostname} ${s.address} ${s.os_type} ${s.precheck_status}`.toLowerCase().includes(q)
  })
})

function groupStateBadge(st) {
  if (st === 'COMPLETED' || st === 'READY') return 'badge-success'
  if (st === 'RUNNING') return 'badge-info'
  if (st === 'CUTOVER_PENDING' || st === 'PAUSED') return 'badge-warn'
  if (st === 'FAILED' || st === 'PARTIAL_FAILED') return 'badge-danger'
  return 'badge-secondary'
}

function precheckBadge(st) {
  if (st === 'PASSED') return 'badge-success'
  if (st === 'WARNING') return 'badge-warn'
  if (st === 'FAILED' || st === 'BLOCKED') return 'badge-danger'
  return 'badge-info'
}

async function loadAll() {
  try {
    const [gList, pList] = await Promise.all([
      apiRequest('/protection-groups'),
      apiRequest('/mapping-profiles'),
    ])
    groups.value = Array.isArray(gList) ? gList : []
    profiles.value = Array.isArray(pList) ? pList : []
    if (!selectedGroupId.value && groups.value.length) {
      selectedGroupId.value = groups.value[0].id
    }
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function loadClusterResources(clusterId) {
  try {
    const q = clusterId ? `?cluster_id=${encodeURIComponent(clusterId)}` : ''
    const [nsList, scList, netList] = await Promise.all([
      apiRequest(`/targets/harvester/namespaces${q}`),
      apiRequest(`/targets/harvester/storage-classes${q}`),
      apiRequest(`/targets/harvester/networks${q}`),
    ])
    const normalizedNs = (Array.isArray(nsList) ? nsList : [])
      .map(n => (typeof n === 'string' ? n : n?.name))
      .filter(Boolean)
    clusterNamespaces.value = normalizedNs.length ? normalizedNs : ['default']
    clusterStorageClasses.value = Array.isArray(scList) ? scList : []
    clusterNetworks.value = Array.isArray(netList) ? netList : []
    if (!clusterNamespaces.value.includes(profileForm.namespace)) {
      profileForm.namespace = clusterNamespaces.value.includes('default') ? 'default' : clusterNamespaces.value[0]
    }
  } catch {
    // keep defaults
  }
}

async function openProfileDrawer() {
  const defEp = props.harvesterEndpoints.find(e => e.is_default) || props.harvesterEndpoints[0]
  if (defEp) {
    profileForm.cluster_id = defEp.id
    profileForm.namespace = defEp.namespace || 'default'
  }
  showProfileDrawer.value = true
  await loadClusterResources(profileForm.cluster_id)
}

async function saveProfile() {
  try {
    await apiRequest('/mapping-profiles', {
      method: 'POST',
      body: JSON.stringify({ ...profileForm }),
    })
    profileForm.name = ''
    emit('notify', { message: '매핑 프로파일이 저장되었습니다.', type: 'success' })
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function deleteProfile(pid) {
  try {
    await apiRequest(`/mapping-profiles/${pid}`, { method: 'DELETE' })
    emit('notify', { message: '매핑 프로파일이 삭제되었습니다.', type: 'success' })
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

function openBulkPlanDrawer() {
  if (!bulkForm.profile_id && profiles.value.length) {
    bulkForm.profile_id = profiles.value[0].id
  }
  bulkSourceQuery.value = ''
  showBulkDrawer.value = true
}

function selectAllFilteredSources() {
  bulkForm.source_ids = filteredBulkSources.value.map(s => s.id)
}

async function submitBulkPlans() {
  isSubmitting.value = true
  try {
    const res = await apiRequest('/mapping-profiles/bulk-plans', {
      method: 'POST',
      body: JSON.stringify({
        profile_id: bulkForm.profile_id,
        source_ids: bulkForm.source_ids,
        auto_precheck: true,
        skip_existing_source: true,
        new_protection_group_name: bulkForm.new_protection_group_name.trim() || null,
        boot_order: bulkForm.boot_order,
      }),
    })
    const sm = res.summary || {}
    showBulkDrawer.value = false
    bulkForm.source_ids = []
    bulkForm.new_protection_group_name = ''
    emit('notify', {
      message: `일괄 Plan 생성 완료: 생성 ${sm.created || 0}건 (검증통과 ${sm.validated || 0}, 차단 ${sm.blocked || 0}, 기존스킵 ${sm.skipped || 0})`,
      type: 'success',
    })
    emit('updated')
    await loadAll()
    if (res.protection_group_id) selectedGroupId.value = res.protection_group_id
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    isSubmitting.value = false
  }
}

function openCreateGroupDrawer() {
  editingGroupId.value = null
  groupForm.name = ''
  groupForm.description = ''
  groupForm.max_concurrency = 2
  groupForm.on_failure_policy = 'PAUSE_ON_FAILURE'
  groupForm.members = []
  showGroupDrawer.value = true
}

function openEditGroupDrawer(g) {
  editingGroupId.value = g.id
  groupForm.name = g.name
  groupForm.description = g.description || ''
  groupForm.max_concurrency = g.max_concurrency || 2
  groupForm.on_failure_policy = g.on_failure_policy || 'PAUSE_ON_FAILURE'
  groupForm.members = (g.members || []).map(m => ({ plan_id: m.plan_id, boot_order: m.boot_order || 1 }))
  showGroupDrawer.value = true
}

function isPlanInGroupForm(planId) {
  return groupForm.members.some(m => m.plan_id === planId)
}

function toggleGroupPlan(planId, checked) {
  if (checked) {
    if (!isPlanInGroupForm(planId)) groupForm.members.push({ plan_id: planId, boot_order: 1 })
  } else {
    groupForm.members = groupForm.members.filter(m => m.plan_id !== planId)
  }
}

function getGroupPlanOrder(planId) {
  const m = groupForm.members.find(x => x.plan_id === planId)
  return m ? m.boot_order : 1
}

function setGroupPlanOrder(planId, val) {
  const m = groupForm.members.find(x => x.plan_id === planId)
  if (m) m.boot_order = Math.max(1, Math.min(99, Number(val) || 1))
}

async function saveGroup() {
  isSubmitting.value = true
  try {
    const payload = {
      name: groupForm.name.trim(),
      description: groupForm.description.trim(),
      max_concurrency: groupForm.max_concurrency,
      on_failure_policy: groupForm.on_failure_policy,
      members: groupForm.members,
    }
    if (editingGroupId.value) {
      await apiRequest(`/protection-groups/${editingGroupId.value}`, {
        method: 'PATCH',
        body: JSON.stringify(payload),
      })
      emit('notify', { message: `보호그룹 '${payload.name}'이(가) 수정되었습니다.`, type: 'success' })
    } else {
      const created = await apiRequest('/protection-groups', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      selectedGroupId.value = created.id
      emit('notify', { message: `보호그룹 '${payload.name}'이(가) 생성되었습니다.`, type: 'success' })
    }
    showGroupDrawer.value = false
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    isSubmitting.value = false
  }
}

async function deleteGroup(g) {
  try {
    await apiRequest(`/protection-groups/${g.id}`, { method: 'DELETE' })
    emit('notify', { message: `보호그룹 '${g.name}'이(가) 삭제되었습니다.`, type: 'success' })
    if (selectedGroupId.value === g.id) selectedGroupId.value = ''
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function runGroupPrecheck(gid) {
  try {
    const res = await apiRequest(`/protection-groups/${gid}/precheck`, { method: 'POST' })
    const s = res.summary || {}
    emit('notify', {
      message: `일괄 사전검증 완료: 총 ${s.total || 0}건 (통과 ${s.validated || 0}, 경고 ${s.warnings || 0}, 차단 ${s.blocked || 0})`,
      type: s.blocked > 0 ? 'error' : 'success',
    })
    emit('updated')
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function executeGroup(gid) {
  try {
    const res = await apiRequest(`/protection-groups/${gid}/execute`, { method: 'POST' })
    const cnt = (res.dispatch?.dispatched || []).length
    emit('notify', { message: `보호그룹 실행 시작 (${cnt}개 Job 동시 발행됨)`, type: 'success' })
    emit('updated')
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function pauseGroup(gid) {
  try {
    await apiRequest(`/protection-groups/${gid}/pause`, { method: 'POST' })
    emit('notify', { message: '보호그룹 자동 발행을 일시 중지했습니다.', type: 'success' })
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function resumeGroup(gid) {
  try {
    await apiRequest(`/protection-groups/${gid}/resume`, { method: 'POST' })
    emit('notify', { message: '보호그룹 순차 실행을 재개했습니다.', type: 'success' })
    emit('updated')
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function cleanupTestVms(gid) {
  try {
    const res = await apiRequest(`/protection-groups/${gid}/test-cleanup`, { method: 'POST' })
    emit('notify', {
      message: `모의(Test) 리소스 일괄 정리 완료: VM ${(res.cleaned_vms || []).length}개, 이미지 ${(res.cleaned_images || []).length}개 정리됨`,
      type: 'success',
    })
    emit('updated')
    await loadAll()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

let pollTimer = null
onMounted(async () => {
  await loadAll()
  pollTimer = setInterval(() => {
    if (groups.value.some(g => g.state === 'RUNNING')) {
      loadAll()
    }
  }, 4000)
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
})
</script>
