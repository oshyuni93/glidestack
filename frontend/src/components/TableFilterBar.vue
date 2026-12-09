<template>
  <div class="ui-filter-bar" role="search" :aria-label="label || '목록 필터 및 검색'">
    <div class="ui-filter-controls">
      <div v-if="filterOptions.length > 0" class="ui-filter-select-wrap">
        <label :for="`${idPrefix}-select`" class="sr-only">{{ filterLabel }}</label>
        <select
          :id="`${idPrefix}-select`"
          class="ui-filter-select"
          :value="filterValue"
          @change="onSelectChange($event.target.value)"
        >
          <option v-for="opt in filterOptions" :key="opt.value" :value="opt.value">
            {{ opt.label }}
          </option>
        </select>
      </div>

      <div class="ui-filter-input-wrap">
        <svg
          class="ui-filter-search-icon"
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
          focusable="false"
        >
          <circle cx="9" cy="9" r="5.5" />
          <path d="m13.3 13.3 3.4 3.4" />
        </svg>
        <label :for="`${idPrefix}-search`" class="sr-only">{{ placeholder }}</label>
        <input
          :id="`${idPrefix}-search`"
          type="text"
          class="ui-filter-input"
          :value="query"
          :placeholder="placeholder"
          @input="onQueryInput($event.target.value)"
        />
        <button
          v-if="query"
          type="button"
          class="ui-filter-clear-btn"
          aria-label="검색어 지우기"
          @click="onQueryInput('')"
        >
          ×
        </button>
      </div>

      <button
        v-if="isFiltered"
        type="button"
        class="btn btn-sm btn-secondary ui-filter-reset-btn"
        @click="resetAll"
      >
        필터 초기화
      </button>
    </div>

    <div class="ui-filter-meta">
      <template v-if="isFiltered">
        검색 <strong class="ui-num">{{ filteredCount }}</strong> / 전체 <span class="ui-num">{{ totalCount }}</span>건
      </template>
      <template v-else>
        전체 <strong class="ui-num">{{ totalCount }}</strong>건
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  idPrefix: {
    type: String,
    required: true,
  },
  query: {
    type: String,
    default: '',
  },
  filterValue: {
    type: String,
    default: 'ALL',
  },
  filterOptions: {
    type: Array,
    default: () => [],
  },
  filterLabel: {
    type: String,
    default: '항목 필터',
  },
  placeholder: {
    type: String,
    default: '키워드 검색...',
  },
  label: {
    type: String,
    default: '목록 필터 검색',
  },
  totalCount: {
    type: Number,
    default: 0,
  },
  filteredCount: {
    type: Number,
    default: 0,
  },
})

const emit = defineEmits(['update:query', 'update:filterValue', 'change'])

const isFiltered = computed(
  () =>
    Boolean(String(props.query || '').trim()) ||
    (props.filterOptions.length > 0 && props.filterValue !== 'ALL')
)

function onQueryInput(val) {
  emit('update:query', val)
  emit('change')
}

function onSelectChange(val) {
  emit('update:filterValue', val)
  emit('change')
}

function resetAll() {
  emit('update:query', '')
  emit('update:filterValue', 'ALL')
  emit('change')
}
</script>
