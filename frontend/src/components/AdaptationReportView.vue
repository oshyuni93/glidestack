<template>
  <div style="display: flex; flex-direction: column; gap: 1.25rem;">
    <div class="card">
      <div class="card-header">
        <span class="card-title">Guest Adaptation Engine 보고서 (FR-101~104 • 원본 세대 불변 보장 / Test·Final 분리)</span>
        <button type="button" class="btn btn-sm btn-secondary" @click="loadAdaptations">새로고침</button>
      </div>

      <TableFilterBar
        id-prefix="adaptation-reports"
        v-model:query="filterQuery"
        v-model:filter-value="stageFilter"
        :filter-options="stageOptions"
        filter-label="단계 필터"
        placeholder="Job ID, Disk ID, Ruleset, OS, Firmware, Bus, SHA-256 검색..."
        label="Guest Adaptation 보고서 필터 검색"
        :total-count="adaptations.length"
        :filtered-count="filteredList.length"
        @change="currentPage = 1"
      />

      <table class="ui-table-list" aria-label="Guest Adaptation Engine 실행 보고서 목록">
        <caption class="sr-only">Guest Adaptation 규칙 적용 결과, 원본 불변 검증, 부팅 검증 상태 목록</caption>
        <thead>
          <tr>
            <SortableTh label="Report ID / Job" field="job_id" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="단계 / 세대" field="stage" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="OS / Ruleset" field="ruleset_id" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="Firmware / Bus / NIC" field="disk_bus" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="원본 불변 검증 (SHA-256)" field="source_immutable_verified" :sort-state="sortState" @sort="onSort" />
            <SortableTh label="상태 / 부팅 검증" field="status" :sort-state="sortState" @sort="onSort" />
            <th scope="col" class="ui-col-actions">상세</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in pagedList" :key="item.id">
            <td>
              <div><code>{{ item.id }}</code></div>
              <div style="font-size: 0.75rem; color: var(--text-secondary);">
                Job: <code>{{ item.job_id }}</code> • Disk: <code>{{ item.disk_id }}</code>
              </div>
            </td>
            <td>
              <span class="badge" :class="item.stage === 'final' ? 'badge-purple' : 'badge-info'">
                {{ item.stage.toUpperCase() }}
              </span>
              <span style="margin-left: 0.35rem; font-size: 0.78rem;">Gen #{{ item.generation }}</span>
            </td>
            <td>
              <div><strong>{{ item.os_family }}</strong> — {{ item.os_version }}</div>
              <div style="font-size: 0.75rem; color: var(--text-secondary);">Ruleset: <code>{{ item.ruleset_id }}</code></div>
            </td>
            <td>
              <code>{{ item.firmware }}</code> / <code>{{ item.disk_bus }}</code> / <code>{{ item.nic_model }}</code>
            </td>
            <td>
              <div>
                <span class="badge" :class="item.source_immutable_verified ? 'badge-success' : 'badge-danger'">
                  {{ item.source_immutable_verified ? 'IMMUTABLE OK' : 'MUTATED' }}
                </span>
              </div>
              <div style="font-size: 0.72rem; color: var(--text-secondary); margin-top: 0.2rem;">
                SRC: <code>{{ (item.source_sha256 || '').slice(0, 16) }}...</code>
              </div>
            </td>
            <td>
              <div style="display: flex; gap: 0.35rem; flex-wrap: wrap;">
                <span class="badge" :class="item.status === 'PASSED' ? 'badge-success' : item.status === 'WARNING' ? 'badge-warn' : 'badge-danger'">
                  {{ item.status }}
                </span>
                <span class="badge" :class="item.boot_validation === 'passed' ? 'badge-success' : 'badge-info'">
                  Boot: {{ item.boot_validation }}
                </span>
              </div>
            </td>
            <td class="ui-col-actions">
              <div class="ui-action-icons">
                <ActionIconButton
                  icon="code"
                  variant="secondary"
                  tooltip="변경 Manifest 상세 보기"
                  :aria-label="`${item.id} 변경 Manifest 상세 보기`"
                  @click="selectedReport = item"
                />
              </div>
            </td>
          </tr>
          <tr v-if="filteredList.length === 0">
            <td colspan="7" class="ui-empty-row">조회된 Guest Adaptation 보고서가 없습니다.</td>
          </tr>
        </tbody>
      </table>

      <PaginationBar
        v-model="currentPage"
        :total-items="filteredList.length"
        :page-size="15"
        label="Guest Adaptation 보고서 페이지 이동"
      />
    </div>

    <!-- Slide Drawer: Adaptation Change Manifest Detail -->
    <ModalPopup
      :open="Boolean(selectedReport)"
      size="lg"
      title="Guest Adaptation 변경 이력 및 Manifest 상세"
      @close="selectedReport = null"
    >
      <div v-if="selectedReport" style="display: flex; flex-direction: column; gap: 1rem;">
        <table class="ui-table-detail" aria-label="Guest Adaptation 요약 정보">
          <caption class="sr-only">선택된 Guest Adaptation 보고서 요약</caption>
          <tbody>
            <tr>
              <th scope="row">Report ID / Stage</th>
              <td><code>{{ selectedReport.id }}</code> ({{ selectedReport.stage.toUpperCase() }} / Gen #{{ selectedReport.generation }})</td>
              <th scope="row">Ruleset</th>
              <td><code>{{ selectedReport.ruleset_id }}</code></td>
            </tr>
            <tr>
              <th scope="row">Source SHA-256 (불변)</th>
              <td colspan="3"><code>{{ selectedReport.source_sha256 }}</code></td>
            </tr>
            <tr>
              <th scope="row">Adapted Output SHA-256</th>
              <td colspan="3"><code>{{ selectedReport.output_sha256 }}</code></td>
            </tr>
            <tr>
              <th scope="row">독립 작업 이미지 경로</th>
              <td colspan="3"><code>{{ selectedReport.work_image_path }}</code></td>
            </tr>
          </tbody>
        </table>

        <div>
          <h3 style="font-size: 0.9rem; font-weight: 700; margin-bottom: 0.45rem;">적용 규칙 및 검증 항목 ({{ (selectedReport.changes || []).length }})</h3>
          <table class="ui-table-list" aria-label="적용된 Adaptation 규칙 목록">
            <caption class="sr-only">적용된 Guest Adaptation 규칙과 검증 결과</caption>
            <thead>
              <tr>
                <th scope="col">Rule</th>
                <th scope="col">Result</th>
                <th scope="col">Detail</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(ch, idx) in selectedReport.changes || []" :key="idx">
                <td><code>{{ ch.rule }}</code></td>
                <td><span class="badge badge-success">{{ ch.result }}</span></td>
                <td>{{ ch.detail }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="(selectedReport.warnings || []).length > 0">
          <h3 style="font-size: 0.9rem; font-weight: 700; margin-bottom: 0.45rem; color: var(--alert-danger-color);">주의 및 사전 점검 사항</h3>
          <ul style="padding-left: 1.25rem; font-size: 0.84rem; display: flex; flex-direction: column; gap: 0.3rem;">
            <li v-for="(w, idx) in selectedReport.warnings" :key="idx">{{ w }}</li>
          </ul>
        </div>

        <div>
          <h3 style="font-size: 0.9rem; font-weight: 700; margin-bottom: 0.45rem;">JSON Manifest</h3>
          <pre class="code-box">{{ JSON.stringify(selectedReport.manifest, null, 2) }}</pre>
        </div>
      </div>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="selectedReport = null">닫기</button>
      </template>
    </ModalPopup>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { apiRequest } from '../api'
import ActionIconButton from './ActionIconButton.vue'
import ModalPopup from './ModalPopup.vue'
import PaginationBar from './PaginationBar.vue'
import SortableTh from './SortableTh.vue'
import TableFilterBar from './TableFilterBar.vue'
import { filterItems, sortItems, toggleSort } from '../utils/tableSort'

const emit = defineEmits(['notify'])

const adaptations = ref([])
const selectedReport = ref(null)
const filterQuery = ref('')
const stageFilter = ref('ALL')
const currentPage = ref(1)
const sortState = reactive({ field: 'created_at', dir: 'desc' })

const stageOptions = [
  { value: 'ALL', label: '전체 단계' },
  { value: 'test', label: 'TEST (격리 검증)' },
  { value: 'final', label: 'FINAL (최종 전환)' },
]

function onSort(field) {
  toggleSort(sortState, field)
  currentPage.value = 1
}

const filteredList = computed(() => filterItems(adaptations.value, filterQuery.value, stageFilter.value, 'stage'))
const pagedList = computed(() => {
  const sorted = sortItems(filteredList.value, sortState.field, sortState.dir)
  const start = (currentPage.value - 1) * 15
  return sorted.slice(start, start + 15)
})

async function loadAdaptations() {
  try {
    adaptations.value = await apiRequest('/adaptations')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

onMounted(loadAdaptations)
</script>
