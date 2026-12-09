<template>
  <div style="display: flex; flex-direction: column; gap: 1.25rem;">
    <!-- OS Certification & Support Matrix (PRD v1.2 Section 14 & Detailed Design v1.1 Section 15) -->
    <div class="card">
      <div class="card-header">
        <span class="card-title">OS 지원 및 인증 매트릭스 (PRD v1.2 Section 14 • P0/P1/P2 개별 기능 인증 상태)</span>
        <button type="button" class="btn btn-sm btn-secondary" @click="loadAll">새로고침</button>
      </div>

      <p style="font-size: 0.84rem; color: var(--text-secondary); margin-bottom: 0.9rem;">
        {{ matrixData.policy_note }}
      </p>

      <div class="grid-4" style="margin-bottom: 1rem;">
        <div class="card" style="background: var(--box-bg-color); padding: 0.85rem;">
          <div style="font-size: 0.78rem; color: var(--text-secondary);">P0 상용 출시 후보</div>
          <div class="ui-num" style="font-size: 1.45rem; font-weight: 700;">{{ matrixData.summary?.p0_candidates || 0 }}</div>
        </div>
        <div class="card" style="background: var(--box-bg-color); padding: 0.85rem;">
          <div style="font-size: 0.78rem; color: var(--text-secondary);">P1 후속 확장 후보</div>
          <div class="ui-num" style="font-size: 1.45rem; font-weight: 700;">{{ matrixData.summary?.p1_candidates || 0 }}</div>
        </div>
        <div class="card" style="background: var(--box-bg-color); padding: 0.85rem;">
          <div style="font-size: 0.78rem; color: var(--text-secondary);">P2 레거시 수동 검토</div>
          <div class="ui-num" style="font-size: 1.45rem; font-weight: 700;">{{ matrixData.summary?.p2_candidates || 0 }}</div>
        </div>
        <div class="card" style="background: var(--box-bg-color); padding: 0.85rem;">
          <div style="font-size: 0.78rem; color: var(--text-secondary);">EOL 보안 격리 주의</div>
          <div class="ui-num" style="font-size: 1.45rem; font-weight: 700; color: var(--alert-danger-color);">{{ matrixData.summary?.eol_profiles || 0 }}</div>
        </div>
      </div>

      <TableFilterBar
        id-prefix="compat-matrix"
        v-model:query="filterQuery"
        v-model:filter-value="priorityFilter"
        :filter-options="priorityOptions"
        filter-label="우선순위 필터"
        placeholder="OS 이름, Ruleset, Capture, Driver, Bus 검색..."
        label="OS 호환성 매트릭스 필터 검색"
        :total-count="matrixRows.length"
        :filtered-count="filteredRows.length"
        @change="currentPage = 1"
      />

      <table class="ui-table-list" aria-label="OS 지원 및 인증 매트릭스">
        <caption class="sr-only">P0/P1/P2 후보 OS별 Capture, Snapshot, Delta, Driver, Firmware, Boot, Rollback 인증 현황</caption>
        <thead>
          <tr>
            <SortableTh label="우선순위" field="priority" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="OS 후보 / Ruleset" field="os_name" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="권장 Bus / 인증 상태" field="certification_status" :sort-state="sortState" @sort="onSort" />
            <th scope="col">Capture / Snapshot / Delta</th>
            <th scope="col">Driver / Firmware / Boot</th>
            <th scope="col">EOL / 보안 고지</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in pagedRows" :key="row.id">
            <td>
              <span class="badge" :class="row.priority === 'P0' ? 'badge-success' : row.priority === 'P1' ? 'badge-info' : 'badge-warn'">
                {{ row.priority }}
              </span>
            </td>
            <td>
              <div><strong>{{ row.os_name }}</strong> ({{ row.os_family }})</div>
              <div style="font-size: 0.75rem; color: var(--text-secondary);">
                Ruleset: <code>{{ row.ruleset_id }}</code> • {{ row.architecture }}
              </div>
            </td>
            <td>
              <div>Bus: <code>{{ row.recommended_bus }}</code></div>
              <span class="badge" :class="row.certification_status === 'PoC_CANDIDATE' ? 'badge-info' : 'badge-warn'">
                {{ row.certification_status }}
              </span>
            </td>
            <td style="font-size: 0.78rem;">
              <div><strong>Capture:</strong> {{ row.capabilities?.capture }}</div>
              <div><strong>Snapshot:</strong> {{ row.capabilities?.snapshot }}</div>
              <div><strong>Delta:</strong> {{ row.capabilities?.delta }}</div>
            </td>
            <td style="font-size: 0.78rem;">
              <div><strong>Driver:</strong> {{ row.capabilities?.driver }}</div>
              <div><strong>Firmware:</strong> {{ row.capabilities?.firmware }}</div>
              <div><strong>Boot:</strong> {{ row.capabilities?.boot }}</div>
            </td>
            <td style="font-size: 0.78rem;">
              <span v-if="row.eol" class="badge badge-danger" style="margin-bottom: 0.25rem;">EOL 격리 주의</span>
              <span v-else class="badge badge-success">Active Support</span>
              <div v-if="row.eol_notice" style="color: var(--text-secondary); margin-top: 0.2rem;">{{ row.eol_notice }}</div>
            </td>
          </tr>
          <tr v-if="filteredRows.length === 0">
            <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 OS 항목이 없습니다.</td>
          </tr>
        </tbody>
      </table>

      <PaginationBar
        v-model="currentPage"
        :total-items="filteredRows.length"
        :page-size="15"
        label="OS 호환성 매트릭스 페이지 이동"
      />
    </div>

    <!-- Infinitystack v1.8.2 Cluster Capability Profile (Detailed Design v1.1 Section 10.1) -->
    <div class="card">
      <div class="card-header">
        <span class="card-title">Infinitystack v1.8.2 Cluster Capability Profile (CRD / StorageClass / Network 계약)</span>
        <span class="badge badge-info">{{ capabilityProfile.mode || 'simulation' }}</span>
      </div>

      <div class="grid-2" style="gap: 1rem;">
        <div>
          <h3 style="font-size: 0.88rem; font-weight: 700; margin-bottom: 0.45rem;">지원 GVK (CRD 계약)</h3>
          <table class="ui-table-list" aria-label="Infinitystack 지원 GVK 목록">
            <caption class="sr-only">지원 Kubernetes/Harvester/KubeVirt GVK 목록</caption>
            <thead>
              <tr>
                <th scope="col">API Group / Version</th>
                <th scope="col">Kind</th>
                <th scope="col">검증 상태</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(g, idx) in capabilityProfile.supported_gvks || []" :key="idx">
                <td><code>{{ g.group }}/{{ g.version }}</code></td>
                <td><strong>{{ g.kind }}</strong></td>
                <td><span class="badge" :class="g.verified ? 'badge-success' : 'badge-danger'">{{ g.verified ? 'VERIFIED' : 'UNVERIFIED' }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>

        <div>
          <h3 style="font-size: 0.88rem; font-weight: 700; margin-bottom: 0.45rem;">StorageClass 정책 (P0 Longhorn / P1 외부 CSI)</h3>
          <table class="ui-table-list" aria-label="Infinitystack StorageClass 목록">
            <caption class="sr-only">StorageClass별 우선순위 및 VM Import 지원 여부</caption>
            <thead>
              <tr>
                <th scope="col">StorageClass</th>
                <th scope="col">우선순위</th>
                <th scope="col">Import 지원</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="sc in capabilityProfile.storage_classes || []" :key="sc.name">
                <td>
                  <strong>{{ sc.name }}</strong>
                  <div style="font-size: 0.74rem; color: var(--text-secondary);">{{ sc.provisioner }}</div>
                </td>
                <td><span class="badge" :class="sc.priority === 'P0' ? 'badge-success' : 'badge-warn'">{{ sc.priority }}</span></td>
                <td>
                  <span class="badge" :class="sc.import_supported ? 'badge-success' : 'badge-warn'">
                    {{ sc.import_supported ? 'P0 Ready' : 'P1 Verification Needed' }}
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { apiRequest } from '../api'
import PaginationBar from './PaginationBar.vue'
import SortableTh from './SortableTh.vue'
import TableFilterBar from './TableFilterBar.vue'
import { filterItems, sortItems, toggleSort } from '../utils/tableSort'

const emit = defineEmits(['notify'])

const matrixData = ref({ summary: {}, policy_note: '', matrix: [] })
const capabilityProfile = ref({})
const filterQuery = ref('')
const priorityFilter = ref('ALL')
const currentPage = ref(1)
const sortState = reactive({ field: '', dir: '' })

const priorityOptions = [
  { value: 'ALL', label: '전체 우선순위' },
  { value: 'P0', label: 'P0 (상용 출시)' },
  { value: 'P1', label: 'P1 (후속 확장)' },
  { value: 'P2', label: 'P2 (레거시)' },
]

const matrixRows = computed(() => matrixData.value.matrix || [])
const filteredRows = computed(() => filterItems(matrixRows.value, filterQuery.value, priorityFilter.value, 'priority'))
const pagedRows = computed(() => {
  const sorted = sortItems(filteredRows.value, sortState.field, sortState.dir)
  const start = (currentPage.value - 1) * 15
  return sorted.slice(start, start + 15)
})

function onSort(field) {
  toggleSort(sortState, field)
  currentPage.value = 1
}

async function loadAll() {
  try {
    const [mx, cap] = await Promise.all([
      apiRequest('/compatibility-matrix'),
      apiRequest('/targets/harvester/capabilities'),
    ])
    matrixData.value = mx
    capabilityProfile.value = cap
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

onMounted(loadAll)
</script>
