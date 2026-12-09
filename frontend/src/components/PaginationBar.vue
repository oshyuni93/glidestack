<template>
  <div class="ui-paging-bar">
    <div class="ui-paging-summary">
      <template v-if="totalItems > 0">
        총 <strong class="ui-num">{{ totalItems }}</strong>건
        <span class="ui-paging-range">
          (<span class="ui-num">{{ startItem }}</span>–<span class="ui-num">{{ endItem }}</span> / 페이지당
          <span class="ui-num">{{ pageSize }}</span>건)
        </span>
      </template>
      <template v-else>
        총 <strong class="ui-num">0</strong>건 (페이지당 <span class="ui-num">{{ pageSize }}</span>건)
      </template>
    </div>

    <nav class="ui-pagination" :aria-label="label">
      <button
        type="button"
        class="ui-page-btn"
        :disabled="safePage <= 1"
        aria-label="첫 페이지"
        title="첫 페이지"
        @click="goTo(1)"
      >
        «
      </button>
      <button
        type="button"
        class="ui-page-btn"
        :disabled="safePage <= 1"
        aria-label="이전 페이지"
        title="이전 페이지"
        @click="goTo(safePage - 1)"
      >
        ‹
      </button>

      <button
        v-for="p in visiblePages"
        :key="p"
        type="button"
        class="ui-page-btn"
        :class="{ 'is-active': p === safePage }"
        :aria-current="p === safePage ? 'page' : undefined"
        :aria-label="`${p} 페이지`"
        @click="goTo(p)"
      >
        {{ p }}
      </button>

      <button
        type="button"
        class="ui-page-btn"
        :disabled="safePage >= totalPages"
        aria-label="다음 페이지"
        title="다음 페이지"
        @click="goTo(safePage + 1)"
      >
        ›
      </button>
      <button
        type="button"
        class="ui-page-btn"
        :disabled="safePage >= totalPages"
        aria-label="마지막 페이지"
        title="마지막 페이지"
        @click="goTo(totalPages)"
      >
        »
      </button>
    </nav>
  </div>
</template>

<script setup>
import { computed, watch } from 'vue'

const props = defineProps({
  totalItems: {
    type: Number,
    default: 0,
  },
  pageSize: {
    type: Number,
    default: 15,
  },
  modelValue: {
    type: Number,
    default: 1,
  },
  label: {
    type: String,
    default: '목록 페이지 이동',
  },
})

const emit = defineEmits(['update:modelValue'])

const totalPages = computed(() => Math.max(1, Math.ceil((props.totalItems || 0) / props.pageSize)))
const safePage = computed(() => Math.min(Math.max(1, props.modelValue || 1), totalPages.value))

const startItem = computed(() => (props.totalItems > 0 ? (safePage.value - 1) * props.pageSize + 1 : 0))
const endItem = computed(() => Math.min(safePage.value * props.pageSize, props.totalItems || 0))

const visiblePages = computed(() => {
  const maxVisible = 5
  const total = totalPages.value
  let start = Math.max(1, safePage.value - Math.floor(maxVisible / 2))
  let end = Math.min(total, start + maxVisible - 1)
  if (end - start + 1 < maxVisible) {
    start = Math.max(1, end - maxVisible + 1)
  }
  const pages = []
  for (let i = start; i <= end; i += 1) {
    pages.push(i)
  }
  return pages
})

function goTo(page) {
  const clamped = Math.min(Math.max(1, page), totalPages.value)
  if (clamped !== props.modelValue) {
    emit('update:modelValue', clamped)
  }
}

watch(totalPages, (tp) => {
  if (props.modelValue > tp) {
    emit('update:modelValue', tp)
  }
})
</script>
