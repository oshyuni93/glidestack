<template>
  <div
    ref="rootRef"
    class="gs-combobox"
    :class="{ 'is-open': isOpen, 'is-disabled': disabled }"
    :style="width ? { width } : undefined"
  >
    <button
      :id="id || undefined"
      ref="triggerRef"
      type="button"
      class="gs-combobox-trigger"
      role="combobox"
      :aria-label="ariaLabel || placeholder"
      :aria-expanded="String(isOpen)"
      :aria-controls="listboxId"
      aria-haspopup="listbox"
      :disabled="disabled"
      @click="toggleOpen"
      @keydown="onTriggerKeydown"
    >
      <span class="gs-combobox-value">
        <template v-if="selectedOption">
          <span class="gs-combobox-value-main">{{ selectedOption.label }}</span>
          <span v-if="selectedOption.badge" class="badge gs-combobox-inline-badge" :class="selectedOption.badgeClass || 'badge-info'">
            {{ selectedOption.badge }}
          </span>
        </template>
        <span v-else class="gs-combobox-placeholder">{{ placeholder }}</span>
      </span>
      <span class="gs-combobox-meta-right">
        <span v-if="options.length > 0" class="gs-combobox-count-pill ui-num">{{ options.length }}</span>
        <svg class="gs-combobox-chevron" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </span>
    </button>

    <div
      v-if="isOpen"
      class="gs-combobox-panel"
      role="region"
      :aria-label="`${ariaLabel || placeholder} 검색 패널`"
    >
      <div class="gs-combobox-search-wrap">
        <svg class="gs-combobox-search-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <circle cx="11" cy="11" r="7" />
          <line x1="16.65" y1="16.65" x2="21" y2="21" />
        </svg>
        <input
          ref="searchInputRef"
          v-model="query"
          type="text"
          class="gs-combobox-search-input"
          :placeholder="searchPlaceholder"
          :aria-label="searchPlaceholder"
          :aria-activedescendant="activeOptionDomId"
          autocomplete="off"
          @keydown="onSearchKeydown"
        />
        <button
          v-if="query"
          type="button"
          class="gs-combobox-clear"
          aria-label="검색어 지우기"
          @click="clearQuery"
        >
          ×
        </button>
      </div>

      <div v-if="quickFilters.length > 0" class="gs-combobox-filters" role="group" aria-label="빠른 필터">
        <button
          v-for="qf in quickFilters"
          :key="qf.value"
          type="button"
          class="gs-combobox-filter-chip"
          :class="{ 'is-active': activeFilter === qf.value }"
          @click="setQuickFilter(qf.value)"
        >
          <span>{{ qf.label }}</span>
          <span class="ui-num gs-combobox-chip-num">{{ countByFilter(qf.value) }}</span>
        </button>
      </div>

      <div class="gs-combobox-status-bar">
        <span>
          검색 결과 <strong class="ui-num">{{ filteredOptions.length }}</strong> / <span class="ui-num">{{ options.length }}</span>건
        </span>
        <span class="gs-combobox-kbd-hint">↑↓ 이동 · Enter 선택 · Esc 닫기</span>
      </div>

      <ul
        :id="listboxId"
        ref="listRef"
        class="gs-combobox-list"
        role="listbox"
        :aria-label="ariaLabel || placeholder"
      >
        <li
          v-for="(opt, idx) in visibleOptions"
          :id="`${listboxId}-opt-${idx}`"
          :key="opt.value"
          role="option"
          class="gs-combobox-option"
          :class="{
            'is-selected': opt.value === modelValue,
            'is-active': idx === activeIndex,
          }"
          :aria-selected="String(opt.value === modelValue)"
          @mouseenter="activeIndex = idx"
          @mousedown.prevent="selectOption(opt)"
        >
          <div class="gs-combobox-opt-top">
            <span class="gs-combobox-opt-label">{{ opt.label }}</span>
            <span v-if="opt.badge" class="badge gs-combobox-opt-badge" :class="opt.badgeClass || 'badge-info'">
              {{ opt.badge }}
            </span>
          </div>
          <div v-if="opt.sublabel" class="gs-combobox-opt-sub">
            {{ opt.sublabel }}
          </div>
        </li>

        <li v-if="visibleOptions.length === 0" class="gs-combobox-empty" role="status">
          {{ emptyText }}
        </li>

        <li v-if="remainingCount > 0" class="gs-combobox-more-hint" aria-live="polite">
          외 <strong class="ui-num">{{ remainingCount }}</strong>건 더 있음 — 검색어를 입력해 좁혀주세요.
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

let uidSeq = 0

const props = defineProps({
  modelValue: { type: String, default: '' },
  options: { type: Array, default: () => [] },
  quickFilters: { type: Array, default: () => [] },
  id: { type: String, default: '' },
  ariaLabel: { type: String, default: '' },
  placeholder: { type: String, default: '항목을 선택하세요' },
  searchPlaceholder: { type: String, default: '호스트명, IP, OS, ID로 검색...' },
  emptyText: { type: String, default: '검색 조건에 일치하는 항목이 없습니다.' },
  disabled: { type: Boolean, default: false },
  width: { type: String, default: '' },
  maxVisible: { type: Number, default: 100 },
})

const emit = defineEmits(['update:modelValue', 'change'])

uidSeq += 1
const listboxId = `gs-combobox-list-${uidSeq}`

const rootRef = ref(null)
const triggerRef = ref(null)
const searchInputRef = ref(null)
const listRef = ref(null)

const isOpen = ref(false)
const query = ref('')
const activeFilter = ref('ALL')
const activeIndex = ref(0)

const selectedOption = computed(() =>
  props.options.find(opt => opt.value === props.modelValue) || null
)

function matchesFilter(opt, filterVal) {
  if (!filterVal || filterVal === 'ALL') return true
  if (Array.isArray(opt.groups)) return opt.groups.includes(filterVal)
  return String(opt.group || '').toLowerCase() === String(filterVal).toLowerCase()
}

function countByFilter(filterVal) {
  if (!filterVal || filterVal === 'ALL') return props.options.length
  return props.options.filter(opt => matchesFilter(opt, filterVal)).length
}

const filteredOptions = computed(() => {
  const tokens = query.value
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)

  return props.options.filter(opt => {
    if (!matchesFilter(opt, activeFilter.value)) return false
    if (tokens.length === 0) return true
    const haystack = String(
      opt.searchText || `${opt.label || ''} ${opt.sublabel || ''} ${opt.badge || ''} ${opt.value || ''}`
    ).toLowerCase()
    return tokens.every(tok => haystack.includes(tok))
  })
})

const visibleOptions = computed(() => filteredOptions.value.slice(0, props.maxVisible))
const remainingCount = computed(() => Math.max(0, filteredOptions.value.length - props.maxVisible))

const activeOptionDomId = computed(() => {
  if (!isOpen.value || visibleOptions.value.length === 0) return undefined
  return `${listboxId}-opt-${activeIndex.value}`
})

watch([query, activeFilter], () => {
  activeIndex.value = 0
})

watch(isOpen, async open => {
  if (open) {
    query.value = ''
    activeFilter.value = 'ALL'
    const currentIdx = visibleOptions.value.findIndex(opt => opt.value === props.modelValue)
    activeIndex.value = currentIdx >= 0 ? currentIdx : 0
    await nextTick()
    searchInputRef.value?.focus()
    scrollActiveIntoView()
  }
})

function toggleOpen() {
  if (props.disabled) return
  isOpen.value = !isOpen.value
}

function closeDropdown(returnFocus = false) {
  isOpen.value = false
  if (returnFocus) {
    nextTick(() => triggerRef.value?.focus())
  }
}

function clearQuery() {
  query.value = ''
  nextTick(() => searchInputRef.value?.focus())
}

function setQuickFilter(val) {
  activeFilter.value = val
  nextTick(() => searchInputRef.value?.focus())
}

function selectOption(opt) {
  if (!opt) return
  const changed = opt.value !== props.modelValue
  emit('update:modelValue', opt.value)
  if (changed) {
    emit('change', opt.value)
  }
  closeDropdown(true)
}

function scrollActiveIntoView() {
  nextTick(() => {
    const listEl = listRef.value
    if (!listEl) return
    const itemEl = listEl.querySelector('.gs-combobox-option.is-active')
    if (itemEl && typeof itemEl.scrollIntoView === 'function') {
      itemEl.scrollIntoView({ block: 'nearest' })
    }
  })
}

function onTriggerKeydown(e) {
  if (props.disabled) return
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
    e.preventDefault()
    isOpen.value = true
  }
}

function onSearchKeydown(e) {
  const len = visibleOptions.value.length
  if (e.key === 'Escape') {
    e.preventDefault()
    closeDropdown(true)
    return
  }
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (len > 0) {
      activeIndex.value = (activeIndex.value + 1) % len
      scrollActiveIntoView()
    }
    return
  }
  if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (len > 0) {
      activeIndex.value = (activeIndex.value - 1 + len) % len
      scrollActiveIntoView()
    }
    return
  }
  if (e.key === 'Enter') {
    e.preventDefault()
    if (len > 0 && visibleOptions.value[activeIndex.value]) {
      selectOption(visibleOptions.value[activeIndex.value])
    }
  }
}

function onDocumentMouseDown(e) {
  if (!isOpen.value) return
  if (rootRef.value && !rootRef.value.contains(e.target)) {
    closeDropdown(false)
  }
}

onMounted(() => {
  document.addEventListener('mousedown', onDocumentMouseDown)
})

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentMouseDown)
})
</script>

<style scoped>
.gs-combobox {
  position: relative;
  width: 100%;
  min-width: 220px;
}

.gs-combobox-trigger {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  background: var(--btn-white-bg-color);
  border: 1px solid var(--default-border-color);
  border-radius: 2px;
  color: var(--font-title-color);
  padding: 0.45rem 0.68rem;
  font-family: var(--ui-font-sans);
  font-size: var(--ui-fs-body-3);
  text-align: left;
  cursor: pointer;
  min-height: 36px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.gs-combobox-trigger:hover:not(:disabled) {
  border-color: var(--default-color);
}

.gs-combobox.is-open .gs-combobox-trigger,
.gs-combobox-trigger:focus-visible {
  border-color: var(--default-color);
  box-shadow: 0 0 0 2px rgba(30, 110, 207, 0.16);
  outline: none;
}

.gs-combobox.is-disabled .gs-combobox-trigger {
  opacity: 0.62;
  cursor: not-allowed;
}

.gs-combobox-value {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  min-width: 0;
  flex: 1;
}

.gs-combobox-value-main {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}

.gs-combobox-inline-badge {
  flex-shrink: 0;
  font-size: 0.68rem;
  padding: 0.08rem 0.4rem;
}

.gs-combobox-placeholder {
  color: var(--font-desc-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gs-combobox-meta-right {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  flex-shrink: 0;
  color: var(--font-desc-color);
}

.gs-combobox-count-pill {
  font-size: 0.68rem;
  font-weight: 700;
  padding: 0.05rem 0.38rem;
  border-radius: 999px;
  background: var(--sub-surface);
  border: 1px solid var(--default-border-color);
  color: var(--font-desc-color);
}

.gs-combobox-chevron {
  transition: transform 0.15s ease;
}

.gs-combobox.is-open .gs-combobox-chevron {
  transform: rotate(180deg);
}

.gs-combobox-panel {
  position: absolute;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  min-width: 320px;
  z-index: 80;
  background: var(--box-bg-color);
  border: 1px solid var(--default-color);
  border-radius: 4px;
  box-shadow: 0 10px 28px rgba(15, 23, 42, 0.22);
  overflow: hidden;
}

.gs-combobox-search-wrap {
  position: relative;
  display: flex;
  align-items: center;
  padding: 0.5rem 0.55rem;
  border-bottom: 1px solid var(--default-border-color);
  background: var(--sub-surface);
}

.gs-combobox-search-icon {
  position: absolute;
  left: 1rem;
  color: var(--font-desc-color);
  pointer-events: none;
}

.gs-combobox-search-input {
  width: 100%;
  padding: 0.4rem 1.8rem 0.4rem 1.85rem;
  font-size: 0.82rem;
  background: var(--btn-white-bg-color);
  border: 1px solid var(--default-border-color);
  border-radius: 2px;
  color: var(--font-title-color);
}

.gs-combobox-clear {
  position: absolute;
  right: 0.85rem;
  border: none;
  background: transparent;
  color: var(--font-desc-color);
  font-size: 1rem;
  line-height: 1;
  cursor: pointer;
  padding: 0.15rem 0.3rem;
}

.gs-combobox-clear:hover {
  color: var(--font-title-color);
}

.gs-combobox-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 0.3rem;
  padding: 0.4rem 0.55rem;
  border-bottom: 1px solid var(--default-border-color);
  background: var(--box-bg-color);
}

.gs-combobox-filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 0.28rem;
  border: 1px solid var(--default-border-color);
  background: var(--sub-surface);
  color: var(--font-color);
  border-radius: 999px;
  padding: 0.15rem 0.55rem;
  font-size: 0.72rem;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.12s ease, border-color 0.12s ease, color 0.12s ease;
}

.gs-combobox-filter-chip:hover {
  border-color: var(--default-color);
  color: var(--font-title-color);
}

.gs-combobox-filter-chip.is-active {
  background: var(--default-color);
  border-color: var(--default-color);
  color: #ffffff;
}

.gs-combobox-chip-num {
  font-size: 0.68rem;
  opacity: 0.85;
}

.gs-combobox-status-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.5rem;
  padding: 0.28rem 0.65rem;
  font-size: 0.71rem;
  color: var(--font-desc-color);
  background: var(--th-color);
  border-bottom: 1px solid var(--default-border-color);
}

.gs-combobox-kbd-hint {
  opacity: 0.78;
}

.gs-combobox-list {
  list-style: none;
  margin: 0;
  padding: 0.25rem 0;
  max-height: 290px;
  overflow-y: auto;
}

.gs-combobox-option {
  padding: 0.48rem 0.7rem;
  cursor: pointer;
  border-left: 3px solid transparent;
  transition: background-color 0.1s ease;
}

.gs-combobox-option.is-active {
  background: var(--table-row-hover-color);
}

.gs-combobox-option.is-selected {
  border-left-color: var(--default-color);
  background: var(--table-row-hover-color);
}

.gs-combobox-opt-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.45rem;
}

.gs-combobox-opt-label {
  font-size: 0.83rem;
  font-weight: 600;
  color: var(--font-title-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gs-combobox-opt-badge {
  flex-shrink: 0;
  font-size: 0.68rem;
  padding: 0.08rem 0.42rem;
}

.gs-combobox-opt-sub {
  margin-top: 0.14rem;
  font-size: 0.73rem;
  color: var(--font-desc-color);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.gs-combobox-empty {
  padding: 1.2rem 0.8rem;
  text-align: center;
  font-size: 0.8rem;
  color: var(--font-desc-color);
}

.gs-combobox-more-hint {
  padding: 0.45rem 0.75rem;
  text-align: center;
  font-size: 0.73rem;
  color: var(--font-desc-color);
  border-top: 1px dashed var(--default-border-color);
  background: var(--sub-surface);
}
</style>

<style>
/* Dark (Black) Theme Harmony for SearchableSelect */
[data-theme="black"] .gs-combobox-panel {
  box-shadow: 0 14px 34px rgba(0, 0, 0, 0.55);
}

[data-theme="black"] .gs-combobox-opt-sub,
[data-theme="black"] .gs-combobox-status-bar,
[data-theme="black"] .gs-combobox-placeholder {
  color: #cbd5e1;
}

[data-theme="black"] .gs-combobox-trigger:focus-visible,
[data-theme="black"] .gs-combobox.is-open .gs-combobox-trigger {
  box-shadow: 0 0 0 2px rgba(227, 125, 39, 0.28);
}

[data-theme="black"] .gs-combobox-count-pill {
  background: rgba(255, 255, 255, 0.08);
  color: #f7c485;
}
</style>
