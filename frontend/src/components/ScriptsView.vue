<template>
  <div class="krds-users-wrap">
    <!-- Primary Inquiry Screen: Editable Automation Scripts Catalog -->
    <section class="card" aria-labelledby="scripts-list-title">
      <div class="card-header">
        <div>
          <h3 id="scripts-list-title" class="card-title">
            Discovery · Precheck · Migration 자동화 스크립트 ({{ filteredScripts.length }}건)
          </h3>
          <p class="metric-sub" style="margin-top: 0.2rem;">
            원본 서버 OS·스토리지·DB 환경에 맞춰 실행 스크립트를 직접 조회·수정하고 언제든 기본값으로 복원할 수 있습니다.
          </p>
        </div>
        <div class="krds-action-row">
          <button type="button" class="btn btn-sm btn-secondary" @click="loadScripts">목록 새로고침</button>
          <button v-if="canEdit" type="button" class="btn btn-sm" @click="openCreateDrawer">
            + 커스텀 스크립트 등록
          </button>
        </div>
      </div>

      <!-- Category Tabs (UI Standard Section 6-5) -->
      <div class="scripts-toolbar">
        <div class="ui-tabs" role="tablist" aria-label="스크립트 카테고리 필터">
          <button
            v-for="cat in categoryTabs"
            :key="cat.id"
            type="button"
            role="tab"
            class="ui-tab-btn"
            :class="{ 'is-active': selectedCategory === cat.id }"
            :aria-selected="selectedCategory === cat.id"
            @click="selectCategory(cat.id)"
          >
            <span>{{ cat.label }}</span>
            <span class="ui-num">({{ countByCategory(cat.id) }})</span>
          </button>
        </div>
      </div>

      <TableFilterBar
        id-prefix="scripts"
        v-model:query="scriptSearch"
        v-model:filter-value="selectedOs"
        :filter-options="osFilterOptions"
        filter-label="OS 유형 필터"
        placeholder="Script Key, 이름, 실행 단계, 설명, 코드 검색..."
        label="자동화 스크립트 필터 및 검색"
        :total-count="categoryScripts.length"
        :filtered-count="filteredScripts.length"
        @change="scriptsPage = 1"
      />

      <table aria-label="자동화 스크립트 목록">
        <caption class="sr-only">
          스크립트 키, 카테고리, OS, 실행 단계, 이름, 인터프리터, 버전 및 상태, 관리 작업 목록
        </caption>
        <thead>
          <tr>
            <SortableTh label="Script Key" field="script_key" :sort-state="scriptSort" @sort="onSortScripts" />
            <SortableTh label="카테고리" field="category" :sort-state="scriptSort" @sort="onSortScripts" />
            <SortableTh label="OS" field="os_type" :sort-state="scriptSort" @sort="onSortScripts" />
            <SortableTh label="실행 단계 (Stage)" field="stage" :sort-state="scriptSort" @sort="onSortScripts" />
            <SortableTh label="스크립트 이름" field="name" :sort-state="scriptSort" @sort="onSortScripts" />
            <SortableTh label="언어" field="interpreter" :sort-state="scriptSort" @sort="onSortScripts" />
            <SortableTh label="버전 / 상태" field="version" :sort-state="scriptSort" @sort="onSortScripts" />
            <th scope="col" class="ui-col-actions">작업</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in pagedScripts" :key="s.id">
            <td><code>{{ s.script_key }}</code></td>
            <td>
              <span class="badge" :class="categoryBadgeClass(s.category)">{{ s.category }}</span>
            </td>
            <td><strong>{{ s.os_type }}</strong></td>
            <td>{{ s.stage }}</td>
            <td>
              <strong>{{ s.name }}</strong>
              <div class="metric-sub">{{ s.description }}</div>
            </td>
            <td><code>{{ s.interpreter }}</code></td>
            <td>
              <div class="krds-badge-list">
                <span class="badge badge-info">v{{ s.version }}</span>
                <span v-if="s.is_customized" class="badge badge-warn">수정됨</span>
                <span v-else class="badge badge-success">기본값</span>
                <span v-if="!s.enabled" class="badge badge-danger">비활성</span>
              </div>
            </td>
            <td class="ui-col-actions">
              <div class="ui-action-icons">
                <ActionIconButton
                  :icon="canEdit ? 'edit' : 'view'"
                  variant="primary"
                  :tooltip="canEdit ? '코드 보기 / 수정' : '코드 보기'"
                  :aria-label="`${s.name} ${canEdit ? '코드 보기 및 수정' : '코드 보기'}`"
                  @click="openEditDrawer(s)"
                />
                <ActionIconButton
                  v-if="canEdit && s.is_builtin && s.is_customized"
                  icon="restore"
                  variant="secondary"
                  tooltip="기본값 복원"
                  :aria-label="`${s.name} 기본값 복원`"
                  @click="resettingScript = s"
                />
                <ActionIconButton
                  v-if="canEdit && !s.is_builtin"
                  icon="delete"
                  variant="danger"
                  tooltip="커스텀 스크립트 삭제"
                  :aria-label="`${s.name} 삭제`"
                  @click="deletingScript = s"
                />
              </div>
            </td>
          </tr>
          <tr v-if="pagedScripts.length === 0">
            <td colspan="8" class="ui-empty-row">검색 조건에 일치하는 자동화 스크립트가 없습니다.</td>
          </tr>
        </tbody>
      </table>

      <PaginationBar
        v-model="scriptsPage"
        :total-items="filteredScripts.length"
        :page-size="PAGE_SIZE"
        label="자동화 스크립트 목록 페이지 이동"
      />
    </section>

    <!-- Drawer 1: Inspect / Edit Script (Right-to-Left Slide Drawer, size="lg", 1 row = 1 item) -->
    <ModalPopup
      :open="Boolean(editingScript)"
      size="lg"
      :title="editingScript ? `자동화 스크립트 ${canEdit ? '편집' : '조회'} — ${editingScript.name}` : '자동화 스크립트'"
      @close="editingScript = null"
    >
      <form v-if="editingScript" id="edit-script-form" class="ui-form-rows" @submit.prevent="handleSaveEdit">
        <div class="ui-form-row">
          <span class="ui-form-label">Script Key</span>
          <div class="ui-form-control">
            <input id="edit-script-key" :value="editingScript.script_key" type="text" readonly />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-category" class="ui-form-label">카테고리</label>
          <div class="ui-form-control">
            <select id="edit-script-category" v-model="editForm.category" :disabled="!canEdit || editingScript.is_builtin">
              <option value="DISCOVERY">DISCOVERY</option>
              <option value="PRECHECK">PRECHECK</option>
              <option value="MIGRATION">MIGRATION</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-os" class="ui-form-label">대상 OS</label>
          <div class="ui-form-control">
            <select id="edit-script-os" v-model="editForm.os_type" :disabled="!canEdit || editingScript.is_builtin">
              <option value="Linux">Linux</option>
              <option value="Windows">Windows</option>
              <option value="Common">Common</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-stage" class="ui-form-label"><span class="ui-required-mark">*</span>실행 단계 (Stage)</label>
          <div class="ui-form-control">
            <input id="edit-script-stage" v-model="editForm.stage" type="text" :readonly="!canEdit" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-name" class="ui-form-label"><span class="ui-required-mark">*</span>스크립트 이름</label>
          <div class="ui-form-control">
            <input id="edit-script-name" v-model="editForm.name" type="text" :readonly="!canEdit" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-interpreter" class="ui-form-label">인터프리터</label>
          <div class="ui-form-control">
            <select id="edit-script-interpreter" v-model="editForm.interpreter" :disabled="!canEdit">
              <option value="bash">bash</option>
              <option value="powershell">powershell</option>
              <option value="sh">sh</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label">실행 활성화</span>
          <div class="ui-form-control">
            <label for="edit-script-enabled" class="ui-form-check-inline">
              <input id="edit-script-enabled" v-model="editForm.enabled" type="checkbox" :disabled="!canEdit" />
              <span>{{ editForm.enabled ? '활성 (Production 실행 시 본 스크립트 사용)' : '비활성 (내장 기본 폴백 사용)' }}</span>
            </label>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-desc" class="ui-form-label">설명 및 치환 변수</label>
          <div class="ui-form-control">
            <input id="edit-script-desc" v-model="editForm.description" type="text" :readonly="!canEdit" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-script-content" class="ui-form-label"><span class="ui-required-mark">*</span>실행 스크립트 코드</label>
          <div class="ui-form-control">
            <textarea
              id="edit-script-content"
              v-model="editForm.content"
              class="ui-code-editor"
              rows="16"
              spellcheck="false"
              :readonly="!canEdit"
              required
            ></textarea>
          </div>
        </div>
      </form>
      <template #footer>
        <button
          v-if="canEdit && editingScript && editingScript.is_builtin"
          type="button"
          class="ui-btn ui-btn-outline"
          @click="loadDefaultIntoEditor"
        >
          기본 코드 불러오기
        </button>
        <button type="button" class="ui-btn ui-btn-gray" @click="editingScript = null">닫기</button>
        <button v-if="canEdit" type="submit" form="edit-script-form" class="ui-btn">스크립트 저장</button>
      </template>
    </ModalPopup>

    <!-- Drawer 2: Create Custom Script (Right-to-Left Slide Drawer, size="lg", 1 row = 1 item) -->
    <ModalPopup
      :open="showCreateDrawer"
      size="lg"
      title="커스텀 자동화 스크립트 등록"
      @close="showCreateDrawer = false"
    >
      <form id="create-script-form" class="ui-form-rows" @submit.prevent="handleCreateScript">
        <div class="ui-form-row">
          <label for="new-script-key" class="ui-form-label"><span class="ui-required-mark">*</span>Script Key</label>
          <div class="ui-form-control">
            <input id="new-script-key" v-model="createForm.script_key" type="text" placeholder="예: custom_rhel7_oracle_quiesce" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-category" class="ui-form-label"><span class="ui-required-mark">*</span>카테고리</label>
          <div class="ui-form-control">
            <select id="new-script-category" v-model="createForm.category">
              <option value="DISCOVERY">DISCOVERY</option>
              <option value="PRECHECK">PRECHECK</option>
              <option value="MIGRATION">MIGRATION</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-os" class="ui-form-label">대상 OS</label>
          <div class="ui-form-control">
            <select id="new-script-os" v-model="createForm.os_type">
              <option value="Linux">Linux</option>
              <option value="Windows">Windows</option>
              <option value="Common">Common</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-stage" class="ui-form-label"><span class="ui-required-mark">*</span>실행 단계 (Stage)</label>
          <div class="ui-form-control">
            <input id="new-script-stage" v-model="createForm.stage" type="text" placeholder="예: DB Quiesce Hook / Custom Precheck" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-name" class="ui-form-label"><span class="ui-required-mark">*</span>스크립트 이름</label>
          <div class="ui-form-control">
            <input id="new-script-name" v-model="createForm.name" type="text" placeholder="예: Oracle DB 스냅샷 전 백업 모드 전환" required />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-interpreter" class="ui-form-label">인터프리터</label>
          <div class="ui-form-control">
            <select id="new-script-interpreter" v-model="createForm.interpreter">
              <option value="bash">bash</option>
              <option value="powershell">powershell</option>
              <option value="sh">sh</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-desc" class="ui-form-label">설명 및 치환 변수</label>
          <div class="ui-form-control">
            <input id="new-script-desc" v-model="createForm.description" type="text" placeholder="적용 대상 환경 및 사용 변수를 입력하세요" />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-script-content" class="ui-form-label"><span class="ui-required-mark">*</span>실행 스크립트 코드</label>
          <div class="ui-form-control">
            <textarea
              id="new-script-content"
              v-model="createForm.content"
              class="ui-code-editor"
              rows="12"
              spellcheck="false"
              placeholder="#!/usr/bin/env bash"
              required
            ></textarea>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showCreateDrawer = false">취소</button>
        <button type="submit" form="create-script-form" class="ui-btn">스크립트 등록</button>
      </template>
    </ModalPopup>

    <!-- Confirm Pop-up: Reset to Factory Default -->
    <ModalPopup
      :open="Boolean(resettingScript)"
      title="기본 스크립트 복원"
      variant="delete"
      @close="resettingScript = null"
    >
      <p v-if="resettingScript">
        <strong>{{ resettingScript.name }}</strong> (<code>{{ resettingScript.script_key }}</code>)을(를) 기본 내장 스크립트로 복원하시겠습니까?
      </p>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="resettingScript = null">취소</button>
        <button type="button" class="ui-btn" @click="confirmResetScript">기본값 복원</button>
      </template>
    </ModalPopup>

    <!-- Confirm Pop-up: Delete Custom Script -->
    <ModalPopup
      :open="Boolean(deletingScript)"
      title="커스텀 스크립트 삭제"
      variant="delete"
      @close="deletingScript = null"
    >
      <p v-if="deletingScript">
        커스텀 스크립트 <strong>{{ deletingScript.name }}</strong> (<code>{{ deletingScript.script_key }}</code>)을(를) 삭제하시겠습니까?
      </p>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="deletingScript = null">취소</button>
        <button type="button" class="ui-btn btn-danger" @click="confirmDeleteScript">삭제 확인</button>
      </template>
    </ModalPopup>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { apiRequest, hasRole } from '../api'
import PaginationBar from './PaginationBar.vue'
import ModalPopup from './ModalPopup.vue'
import ActionIconButton from './ActionIconButton.vue'
import SortableTh from './SortableTh.vue'
import TableFilterBar from './TableFilterBar.vue'
import { filterItems, sortItems, toggleSort } from '../utils/tableSort'

const props = defineProps({
  initialCategory: {
    type: String,
    default: 'ALL',
  },
})

const emit = defineEmits(['notify'])

const PAGE_SIZE = 15
const scripts = ref([])
const selectedCategory = ref(props.initialCategory || 'ALL')
const selectedOs = ref('ALL')
const scriptSearch = ref('')
const scriptsPage = ref(1)
const scriptSort = reactive({ field: 'updated_at', dir: 'desc' })

const osFilterOptions = [
  { value: 'ALL', label: '전체 OS (Linux / Windows / Common)' },
  { value: 'Linux', label: 'Linux' },
  { value: 'Windows', label: 'Windows' },
  { value: 'Common', label: 'Common (Worker / qemu-img)' },
]

function onSortScripts(field) {
  toggleSort(scriptSort, field)
  scriptsPage.value = 1
}

const editingScript = ref(null)
const showCreateDrawer = ref(false)
const resettingScript = ref(null)
const deletingScript = ref(null)

const canEdit = computed(() => hasRole('Migration Operator'))

const categoryTabs = [
  { id: 'ALL', label: '전체' },
  { id: 'DISCOVERY', label: 'Discovery' },
  { id: 'PRECHECK', label: 'Precheck' },
  { id: 'MIGRATION', label: 'Migration' },
]

const editForm = ref({
  category: 'DISCOVERY',
  os_type: 'Linux',
  stage: '',
  name: '',
  description: '',
  interpreter: 'bash',
  content: '',
  enabled: true,
})

const createForm = ref({
  script_key: '',
  category: 'MIGRATION',
  os_type: 'Linux',
  stage: '',
  name: '',
  description: '',
  interpreter: 'bash',
  content: '#!/usr/bin/env bash\nset -euo pipefail\n',
  enabled: true,
})

watch(
  () => props.initialCategory,
  (cat) => {
    selectedCategory.value = cat || 'ALL'
    scriptsPage.value = 1
  }
)

const categoryScripts = computed(() =>
  scripts.value.filter(
    (s) => selectedCategory.value === 'ALL' || s.category === selectedCategory.value
  )
)

const filteredScripts = computed(() =>
  filterItems(categoryScripts.value, scriptSearch.value, selectedOs.value, 'os_type')
)

const pagedScripts = computed(() => {
  const sorted = sortItems(filteredScripts.value, scriptSort.field, scriptSort.dir)
  const start = (scriptsPage.value - 1) * PAGE_SIZE
  return sorted.slice(start, start + PAGE_SIZE)
})

function countByCategory(catId) {
  if (catId === 'ALL') return scripts.value.length
  return scripts.value.filter((s) => s.category === catId).length
}

function selectCategory(catId) {
  selectedCategory.value = catId
  scriptsPage.value = 1
}

function categoryBadgeClass(cat) {
  if (cat === 'DISCOVERY') return 'badge-info'
  if (cat === 'PRECHECK') return 'badge-warn'
  return 'badge-purple'
}

async function loadScripts() {
  try {
    scripts.value = await apiRequest('/scripts')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

function openEditDrawer(s) {
  editingScript.value = s
  editForm.value = {
    category: s.category,
    os_type: s.os_type,
    stage: s.stage,
    name: s.name,
    description: s.description || '',
    interpreter: s.interpreter,
    content: s.content,
    enabled: Boolean(s.enabled),
  }
}

function loadDefaultIntoEditor() {
  if (!editingScript.value) return
  editForm.value.content = editingScript.value.default_content
}

function openCreateDrawer() {
  createForm.value = {
    script_key: '',
    category: selectedCategory.value === 'ALL' ? 'MIGRATION' : selectedCategory.value,
    os_type: selectedOs.value === 'ALL' ? 'Linux' : selectedOs.value,
    stage: '',
    name: '',
    description: '',
    interpreter: selectedOs.value === 'Windows' ? 'powershell' : 'bash',
    content: selectedOs.value === 'Windows' ? "$ErrorActionPreference = 'Stop'\n" : '#!/usr/bin/env bash\nset -euo pipefail\n',
    enabled: true,
  }
  showCreateDrawer.value = true
}

async function handleSaveEdit() {
  if (!editingScript.value) return
  try {
    const updated = await apiRequest(`/scripts/${editingScript.value.id}`, {
      method: 'PATCH',
      body: JSON.stringify(editForm.value),
    })
    editingScript.value = null
    emit('notify', { message: `스크립트 '${updated.name}' (v${updated.version})가 저장되었습니다.`, type: 'success' })
    await loadScripts()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function handleCreateScript() {
  try {
    const created = await apiRequest('/scripts', {
      method: 'POST',
      body: JSON.stringify(createForm.value),
    })
    showCreateDrawer.value = false
    emit('notify', { message: `커스텀 스크립트 '${created.name}' (${created.script_key})가 등록되었습니다.`, type: 'success' })
    await loadScripts()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function confirmResetScript() {
  const s = resettingScript.value
  if (!s) return
  try {
    const updated = await apiRequest(`/scripts/${s.id}/reset`, { method: 'POST' })
    resettingScript.value = null
    emit('notify', { message: `스크립트 '${updated.name}'이 기본값으로 복원되었습니다.`, type: 'success' })
    await loadScripts()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function confirmDeleteScript() {
  const s = deletingScript.value
  if (!s) return
  try {
    await apiRequest(`/scripts/${s.id}`, { method: 'DELETE' })
    deletingScript.value = null
    emit('notify', { message: `커스텀 스크립트 '${s.name}'이 삭제되었습니다.`, type: 'success' })
    await loadScripts()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

onMounted(() => {
  loadScripts()
})
</script>
