<template>
  <th
    scope="col"
    class="ui-sortable-th"
    :class="{ 'is-sorted': isSorted }"
    :aria-sort="ariaSort"
  >
    <button
      type="button"
      class="ui-sort-btn"
      :aria-label="`${label} ${nextHint}`"
      @click="$emit('sort', field)"
    >
      <span class="ui-sort-label">{{ label }}</span>
      <span class="ui-sort-arrows" aria-hidden="true">
        <svg class="ui-sort-svg" viewBox="0 0 12 16" fill="currentColor" focusable="false">
          <path
            class="ui-sort-arrow"
            :class="{ 'is-active': activeDir === 'asc' }"
            d="M6 1.8L10.4 6.6H1.6L6 1.8Z"
          />
          <path
            class="ui-sort-arrow"
            :class="{ 'is-active': activeDir === 'desc' }"
            d="M6 14.2L1.6 9.4H10.4L6 14.2Z"
          />
        </svg>
      </span>
    </button>
  </th>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  label: {
    type: String,
    required: true,
  },
  field: {
    type: String,
    required: true,
  },
  sortState: {
    type: Object,
    required: true,
  },
})

defineEmits(['sort'])

const activeDir = computed(() =>
  props.sortState?.field === props.field ? props.sortState?.dir || '' : ''
)

const isSorted = computed(() => activeDir.value === 'asc' || activeDir.value === 'desc')

const ariaSort = computed(() => {
  if (activeDir.value === 'asc') return 'ascending'
  if (activeDir.value === 'desc') return 'descending'
  return 'none'
})

const nextHint = computed(() => {
  if (activeDir.value === 'asc') return '내림차순 정렬'
  if (activeDir.value === 'desc') return '정렬 해제'
  return '오름차순 정렬'
})
</script>
