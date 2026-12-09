<template>
  <article class="card pie-card">
    <div class="pie-card-header">
      <h3 class="pie-card-title">{{ title }}</h3>
      <span v-if="badge" class="badge" :class="badgeClass">{{ badge }}</span>
    </div>

    <div class="pie-card-body">
      <div class="pie-svg-wrap" role="img" :aria-label="accessibleSummary">
        <svg class="pie-svg" viewBox="0 0 120 120" focusable="false" aria-hidden="true">
          <circle class="pie-track" cx="60" cy="60" :r="RADIUS" />
          <g transform="rotate(-90 60 60)">
            <circle
              v-for="seg in renderedSegments"
              :key="seg.key"
              class="pie-slice"
              :class="[`pie-color-${seg.color}`, { 'is-hovered': hoveredKey === seg.key }]"
              cx="60"
              cy="60"
              :r="RADIUS"
              :stroke-dasharray="`${seg.dashLen} ${CIRCUMFERENCE}`"
              :stroke-dashoffset="seg.dashOffset"
              @mouseenter="hoveredKey = seg.key"
              @mouseleave="hoveredKey = null"
            />
          </g>
        </svg>

        <div class="pie-center">
          <div class="pie-center-value ui-num">{{ activeCenterValue }}</div>
          <div class="pie-center-label">{{ activeCenterLabel }}</div>
        </div>
      </div>

      <ul class="pie-legend">
        <li
          v-for="item in legendItems"
          :key="item.key"
          class="pie-legend-item"
          :class="{ 'is-hovered': hoveredKey === item.key }"
          @mouseenter="hoveredKey = item.key"
          @mouseleave="hoveredKey = null"
        >
          <span class="pie-legend-left">
            <span class="pie-legend-dot" :class="`pie-dot-${item.color}`" aria-hidden="true"></span>
            <span class="pie-legend-name">{{ item.label }}</span>
          </span>
          <span class="pie-legend-right ui-num">
            <strong>{{ item.displayValue }}</strong>
            <span v-if="showPercent" class="pie-legend-pct">{{ item.percentText }}</span>
          </span>
        </li>
      </ul>
    </div>

    <div v-if="footerText" class="pie-card-footer">{{ footerText }}</div>
  </article>
</template>

<script setup>
import { computed, ref } from 'vue'

const RADIUS = 44
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

const props = defineProps({
  title: {
    type: String,
    required: true,
  },
  centerValue: {
    type: [String, Number],
    required: true,
  },
  centerLabel: {
    type: String,
    default: '',
  },
  segments: {
    type: Array,
    required: true,
    // [{ key, label, value, displayValue?, color }]
  },
  showPercent: {
    type: Boolean,
    default: true,
  },
  footerText: {
    type: String,
    default: '',
  },
  badge: {
    type: String,
    default: '',
  },
  badgeClass: {
    type: String,
    default: 'badge-info',
  },
})

const hoveredKey = ref(null)

const totalValue = computed(() =>
  props.segments.reduce((sum, s) => sum + Math.max(0, Number(s.value) || 0), 0)
)

const legendItems = computed(() => {
  const total = totalValue.value
  return props.segments.map((seg, idx) => {
    const val = Math.max(0, Number(seg.value) || 0)
    const pct = total > 0 ? (val / total) * 100 : 0
    return {
      key: seg.key || `seg-${idx}`,
      label: seg.label,
      value: val,
      displayValue: seg.displayValue !== undefined ? seg.displayValue : String(val),
      color: seg.color || 'blue',
      pct,
      percentText: `${pct.toFixed(pct > 0 && pct < 10 ? 1 : 0)}%`,
    }
  })
})

const renderedSegments = computed(() => {
  const total = totalValue.value
  if (total <= 0) return []
  const positive = legendItems.value.filter((item) => item.value > 0)
  let acc = 0
  return positive.map((item) => {
    const dashLen = positive.length === 1 ? CIRCUMFERENCE : (item.value / total) * CIRCUMFERENCE
    const dashOffset = -acc
    acc += dashLen
    return {
      ...item,
      dashLen,
      dashOffset,
    }
  })
})

const hoveredItem = computed(() =>
  hoveredKey.value ? legendItems.value.find((i) => i.key === hoveredKey.value) || null : null
)

const activeCenterValue = computed(() =>
  hoveredItem.value ? hoveredItem.value.displayValue : String(props.centerValue)
)

const activeCenterLabel = computed(() =>
  hoveredItem.value
    ? `${hoveredItem.value.label} (${hoveredItem.value.percentText})`
    : props.centerLabel
)

const accessibleSummary = computed(() => {
  const parts = legendItems.value.map((i) => `${i.label} ${i.displayValue} (${i.percentText})`)
  return `${props.title}: ${props.centerValue} ${props.centerLabel}. ${parts.join(', ')}`
})
</script>
