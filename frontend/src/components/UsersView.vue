<template>
  <div class="krds-users-wrap">
    <!-- Primary Inquiry Screen: Registered User Accounts List (Admin) -->
    <template v-if="isAdmin">
      <section class="card" aria-labelledby="users-list-title">
        <div class="card-header">
          <h3 id="users-list-title" class="card-title">등록된 사용자 계정 목록 ({{ users.length }}명)</h3>
          <div class="krds-action-row">
            <button type="button" class="btn btn-sm btn-secondary" @click="openOwnPwdModal">
              내 비밀번호 변경
            </button>
            <button type="button" class="btn btn-sm btn-secondary" @click="loadUsers">
              목록 새로고침
            </button>
            <button type="button" class="btn btn-sm" @click="openCreateModal">
              + 사용자 계정 등록
            </button>
          </div>
        </div>

        <TableFilterBar
          id-prefix="users"
          v-model:query="userSearch"
          v-model:filter-value="userStatusFilter"
          :filter-options="userStatusOptions"
          filter-label="계정 상태 필터"
          placeholder="로그인 아이디, 사용자 이름, RBAC 역할 검색..."
          label="사용자 계정 필터 및 검색"
          :total-count="users.length"
          :filtered-count="filteredUsers.length"
          @change="usersPage = 1"
        />

        <table aria-label="등록된 사용자 계정 목록">
          <caption class="sr-only">
            로그인 아이디, 사용자 이름, 할당된 RBAC 역할, 계정 상태, 생성 시각 및 관리 작업 목록
          </caption>
          <thead>
            <tr>
              <SortableTh label="로그인 아이디 (ID)" field="username" :sort-state="userSort" @sort="onSortUsers" />
              <SortableTh label="사용자 이름" field="display_name" :sort-state="userSort" @sort="onSortUsers" />
              <SortableTh label="할당 역할 (RBAC)" field="roles" :sort-state="userSort" @sort="onSortUsers" />
              <SortableTh label="상태" field="status" :sort-state="userSort" @sort="onSortUsers" />
              <SortableTh label="생성 시각" field="created_at" :sort-state="userSort" @sort="onSortUsers" />
              <th scope="col" class="ui-col-actions">작업</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in pagedUsers" :key="u.id">
              <td>
                <code>{{ u.username }}</code>
                <span v-if="u.username === 'admin'" class="badge badge-info">기본 관리자</span>
              </td>
              <td>
                <strong>{{ u.display_name || u.username }}</strong>
              </td>
              <td>
                <div class="krds-badge-list">
                  <span v-for="r in u.roles" :key="`${u.id}-${r}`" class="badge badge-purple">{{ r }}</span>
                </div>
              </td>
              <td>
                <span class="badge" :class="u.status === 'ACTIVE' ? 'badge-success' : 'badge-danger'">
                  {{ u.status }}
                </span>
              </td>
              <td><code>{{ (u.created_at || '').slice(0, 19) }}</code></td>
              <td class="ui-col-actions">
                <div class="ui-action-icons">
                  <ActionIconButton
                    icon="edit"
                    variant="secondary"
                    tooltip="수정 / 비밀번호 초기화"
                    :aria-label="`${u.display_name || u.username} (${u.username}) 계정 수정 및 비밀번호 초기화`"
                    @click="startEditUser(u)"
                  />
                  <ActionIconButton
                    icon="delete"
                    variant="danger"
                    :disabled="u.username === 'admin' || u.id === authState.userId"
                    :tooltip="u.username === 'admin' || u.id === authState.userId ? '기본 관리자 및 본인 계정은 삭제 불가' : '계정 삭제'"
                    :aria-label="`${u.display_name || u.username} (${u.username}) 계정 삭제`"
                    @click="deletingUser = u"
                  />
                </div>
              </td>
            </tr>
            <tr v-if="pagedUsers.length === 0">
              <td colspan="6" class="ui-empty-row">검색 조건에 일치하는 사용자 계정이 없습니다.</td>
            </tr>
          </tbody>
        </table>
        <PaginationBar
          v-model="usersPage"
          :total-items="filteredUsers.length"
          :page-size="PAGE_SIZE"
          label="사용자 계정 목록 페이지 이동"
        />
      </section>
    </template>

    <!-- Non-Admin View: Account Summary + Own Password Change Button -->
    <section v-else class="card" aria-labelledby="my-account-title">
      <div class="card-header">
        <h3 id="my-account-title" class="card-title">내 계정 정보</h3>
        <button type="button" class="btn btn-sm" @click="openOwnPwdModal">내 비밀번호 변경</button>
      </div>
      <table class="ui-table-detail" aria-label="내 계정 상세 정보">
        <caption class="sr-only">현재 로그인한 사용자의 아이디, 이름, 권한 정보</caption>
        <tbody>
          <tr>
            <th scope="row">로그인 아이디 (ID)</th>
            <td><code>{{ authState.username }}</code></td>
          </tr>
          <tr>
            <th scope="row">사용자 이름</th>
            <td><strong>{{ authState.displayName || authState.username }}</strong></td>
          </tr>
          <tr>
            <th scope="row">할당 역할 (RBAC)</th>
            <td>
              <div class="krds-badge-list">
                <span v-for="r in authState.roles" :key="r" class="badge badge-purple">{{ r }}</span>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <p class="metric-sub" style="margin-top: 0.75rem;">
        전체 사용자 계정 조회 및 등록/수정 기능은 <strong>Administrator</strong> 권한이 필요합니다.
      </p>
    </section>

    <!-- Pop-up 1: Own Password Change (Dynamic Size: sm — 2 items) -->
    <ModalPopup
      :open="showOwnPwdModal"
      size="sm"
      :title="`내 비밀번호 변경 (${authState.displayName || authState.username} · ${authState.username})`"
      @close="showOwnPwdModal = false"
    >
      <form id="own-pwd-form" class="ui-form-rows" @submit.prevent="handleChangeOwnPassword">
        <div class="ui-form-row">
          <label for="self-current-pwd" class="ui-form-label"><span class="ui-required-mark">*</span>현재 비밀번호</label>
          <div class="ui-form-control">
            <input
              id="self-current-pwd"
              v-model="selfPwd.current_password"
              type="password"
              placeholder="현재 비밀번호 입력"
              required
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="self-new-pwd" class="ui-form-label"><span class="ui-required-mark">*</span>새 비밀번호 (6자 이상)</label>
          <div class="ui-form-control">
            <input
              id="self-new-pwd"
              v-model="selfPwd.new_password"
              type="password"
              minlength="6"
              placeholder="새 비밀번호 입력"
              required
            />
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showOwnPwdModal = false">취소</button>
        <button type="submit" form="own-pwd-form" class="ui-btn">비밀번호 변경</button>
      </template>
    </ModalPopup>

    <!-- Pop-up 2: Create User Account (Dynamic Size: md — 5 items) -->
    <ModalPopup
      :open="showCreateModal"
      size="md"
      title="신규 사용자 계정 등록 (RBAC 권한 부여)"
      @close="showCreateModal = false"
    >
      <form id="create-user-form" class="ui-form-rows" @submit.prevent="handleCreateUser">
        <div class="ui-form-row">
          <label for="new-user-username" class="ui-form-label"><span class="ui-required-mark">*</span>로그인 아이디 (ID)</label>
          <div class="ui-form-control">
            <input
              id="new-user-username"
              v-model="newUser.username"
              type="text"
              minlength="2"
              placeholder="예: mig_ops_01"
              required
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-user-display-name" class="ui-form-label"><span class="ui-required-mark">*</span>사용자 이름</label>
          <div class="ui-form-control">
            <input
              id="new-user-display-name"
              v-model="newUser.display_name"
              type="text"
              minlength="1"
              placeholder="예: 홍길동 / 운영 담당자"
              required
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-user-password" class="ui-form-label"><span class="ui-required-mark">*</span>초기 비밀번호 (6자 이상)</label>
          <div class="ui-form-control">
            <input
              id="new-user-password"
              v-model="newUser.password"
              type="password"
              minlength="6"
              placeholder="초기 비밀번호 입력"
              required
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="new-user-status" class="ui-form-label">계정 상태</label>
          <div class="ui-form-control">
            <select id="new-user-status" v-model="newUser.status">
              <option value="ACTIVE">ACTIVE (정상)</option>
              <option value="DISABLED">DISABLED (비활성)</option>
              <option value="LOCKED">LOCKED (잠금)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label"><span class="ui-required-mark">*</span>할당 역할 (RBAC)</span>
          <div class="ui-form-control">
            <div class="krds-role-checks" role="group" aria-label="할당 역할 선택">
              <label
                v-for="roleName in availableRoles"
                :key="`create-${roleName}`"
                :for="`new-role-${roleName}`"
                class="krds-check-chip"
              >
                <input
                  :id="`new-role-${roleName}`"
                  v-model="newUser.roles"
                  type="checkbox"
                  :value="roleName"
                />
                <span>{{ roleName }}</span>
              </label>
            </div>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="showCreateModal = false">취소</button>
        <button type="submit" form="create-user-form" class="ui-btn">사용자 계정 생성</button>
      </template>
    </ModalPopup>

    <!-- Pop-up 3: Edit User Account (Dynamic Size: md — 4 items) -->
    <ModalPopup
      :open="Boolean(editingUser)"
      size="md"
      :title="editingUser ? `사용자 계정 수정 — ${editingUser.display_name || editingUser.username} (${editingUser.username})` : '사용자 계정 수정'"
      @close="editingUser = null"
    >
      <form v-if="editingUser" id="edit-user-form" class="ui-form-rows" @submit.prevent="handleSaveEditUser">
        <div class="ui-form-row">
          <label for="edit-user-display-name" class="ui-form-label"><span class="ui-required-mark">*</span>사용자 이름</label>
          <div class="ui-form-control">
            <input
              id="edit-user-display-name"
              v-model="editForm.display_name"
              type="text"
              minlength="1"
              placeholder="사용자 이름 입력"
              required
            />
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-user-status" class="ui-form-label">계정 상태</label>
          <div class="ui-form-control">
            <select
              id="edit-user-status"
              v-model="editForm.status"
              :disabled="editingUser.username === 'admin'"
            >
              <option value="ACTIVE">ACTIVE (정상)</option>
              <option value="DISABLED">DISABLED (비활성)</option>
              <option value="LOCKED">LOCKED (잠금)</option>
            </select>
          </div>
        </div>
        <div class="ui-form-row">
          <label for="edit-user-password" class="ui-form-label">비밀번호 초기화</label>
          <div class="ui-form-control">
            <input
              id="edit-user-password"
              v-model="editForm.password"
              type="password"
              minlength="6"
              placeholder="변경 시에만 입력 (6자 이상, 미입력 시 유지)"
            />
          </div>
        </div>
        <div class="ui-form-row">
          <span class="ui-form-label"><span class="ui-required-mark">*</span>할당 역할 (RBAC)</span>
          <div class="ui-form-control">
            <div class="krds-role-checks" role="group" aria-label="할당 역할 수정">
              <label
                v-for="roleName in availableRoles"
                :key="`edit-${roleName}`"
                :for="`edit-role-${roleName}`"
                class="krds-check-chip"
              >
                <input
                  :id="`edit-role-${roleName}`"
                  v-model="editForm.roles"
                  type="checkbox"
                  :value="roleName"
                />
                <span>{{ roleName }}</span>
              </label>
            </div>
          </div>
        </div>
      </form>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="editingUser = null">취소</button>
        <button type="submit" form="edit-user-form" class="ui-btn">변경사항 저장</button>
      </template>
    </ModalPopup>

    <!-- Pop-up 4: Delete User Confirmation (Delete Pop-up 480x300) -->
    <ModalPopup
      :open="Boolean(deletingUser)"
      title="사용자 계정 삭제"
      variant="delete"
      @close="deletingUser = null"
    >
      <p v-if="deletingUser">
        <strong>{{ deletingUser.display_name || deletingUser.username }}</strong>
        (<code>{{ deletingUser.username }}</code>) 계정을 삭제하시겠습니까?<br />
        삭제된 계정은 복구할 수 없습니다.
      </p>
      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" @click="deletingUser = null">취소</button>
        <button type="button" class="ui-btn btn-danger" @click="confirmDeleteUser">삭제 확인</button>
      </template>
    </ModalPopup>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ALL_RBAC_ROLES, apiRequest, authState, hasRole, setAuthSession } from '../api'
import PaginationBar from './PaginationBar.vue'
import ModalPopup from './ModalPopup.vue'
import ActionIconButton from './ActionIconButton.vue'
import SortableTh from './SortableTh.vue'
import TableFilterBar from './TableFilterBar.vue'
import { filterItems, sortItems, toggleSort } from '../utils/tableSort'

const emit = defineEmits(['notify'])

const PAGE_SIZE = 15
const usersPage = ref(1)
const availableRoles = ALL_RBAC_ROLES
const isAdmin = computed(() => hasRole('Administrator'))
const users = ref([])
const userSearch = ref('')
const userStatusFilter = ref('ALL')
const userStatusOptions = [
  { value: 'ALL', label: '전체 상태' },
  { value: 'ACTIVE', label: 'ACTIVE (활성)' },
  { value: 'DISABLED', label: 'DISABLED (비활성)' },
]
const userSort = reactive({ field: 'created_at', dir: 'desc' })

function onSortUsers(field) {
  toggleSort(userSort, field)
  usersPage.value = 1
}

const filteredUsers = computed(() =>
  filterItems(users.value, userSearch.value, userStatusFilter.value, 'status')
)

const pagedUsers = computed(() => {
  const sorted = sortItems(filteredUsers.value, userSort.field, userSort.dir)
  const start = (usersPage.value - 1) * PAGE_SIZE
  return sorted.slice(start, start + PAGE_SIZE)
})

const showOwnPwdModal = ref(false)
const showCreateModal = ref(false)
const editingUser = ref(null)
const deletingUser = ref(null)

const selfPwd = ref({
  current_password: '',
  new_password: '',
})

const newUser = ref({
  username: '',
  display_name: '',
  password: '',
  status: 'ACTIVE',
  roles: ['Migration Operator'],
})

const editForm = ref({
  display_name: '',
  status: 'ACTIVE',
  roles: [],
  password: '',
})

function openOwnPwdModal() {
  selfPwd.value = { current_password: '', new_password: '' }
  showOwnPwdModal.value = true
}

function openCreateModal() {
  newUser.value = { username: '', display_name: '', password: '', status: 'ACTIVE', roles: ['Migration Operator'] }
  showCreateModal.value = true
}

async function loadUsers() {
  if (!isAdmin.value) return
  try {
    users.value = await apiRequest('/users')
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function handleChangeOwnPassword() {
  try {
    await apiRequest('/auth/change-password', {
      method: 'POST',
      body: JSON.stringify(selfPwd.value),
    })
    selfPwd.value = { current_password: '', new_password: '' }
    showOwnPwdModal.value = false
    emit('notify', { message: '비밀번호가 성공적으로 변경되었습니다.', type: 'success' })
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function handleCreateUser() {
  if (!newUser.value.roles.length) {
    emit('notify', { message: '최소 1개 이상의 역할을 선택해 주세요.', type: 'error' })
    return
  }
  try {
    const created = await apiRequest('/users', {
      method: 'POST',
      body: JSON.stringify(newUser.value),
    })
    newUser.value = { username: '', display_name: '', password: '', status: 'ACTIVE', roles: ['Migration Operator'] }
    showCreateModal.value = false
    emit('notify', {
      message: `사용자 '${created.display_name} (${created.username})' 계정이 생성되었습니다.`,
      type: 'success',
    })
    await loadUsers()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

function startEditUser(u) {
  editingUser.value = u
  editForm.value = {
    display_name: u.display_name || u.username,
    status: u.status,
    roles: [...(u.roles || [])],
    password: '',
  }
}

async function handleSaveEditUser() {
  if (!editingUser.value) return
  if (!editForm.value.roles.length) {
    emit('notify', { message: '최소 1개 이상의 역할을 선택해 주세요.', type: 'error' })
    return
  }
  const payload = {
    display_name: (editForm.value.display_name || '').trim(),
    status: editForm.value.status,
    roles: editForm.value.roles,
  }
  if (editForm.value.password) {
    payload.password = editForm.value.password
  }
  try {
    const updated = await apiRequest(`/users/${editingUser.value.id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    })
    if (updated.id === authState.userId && authState.token) {
      setAuthSession(authState.token, {
        id: updated.id,
        username: updated.username,
        display_name: updated.display_name,
        roles: updated.roles || [],
      })
    }
    editingUser.value = null
    emit('notify', {
      message: `사용자 '${updated.display_name} (${updated.username})' 정보가 업데이트되었습니다.`,
      type: 'success',
    })
    await loadUsers()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function confirmDeleteUser() {
  const u = deletingUser.value
  if (!u) return
  try {
    await apiRequest(`/users/${u.id}`, { method: 'DELETE' })
    if (editingUser.value?.id === u.id) {
      editingUser.value = null
    }
    deletingUser.value = null
    emit('notify', { message: `사용자 '${u.display_name || u.username} (${u.username})' 계정이 삭제되었습니다.`, type: 'success' })
    await loadUsers()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

onMounted(() => {
  loadUsers()
})
</script>
