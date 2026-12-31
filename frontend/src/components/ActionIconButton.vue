<template>
  <span class="ui-icon-action-wrap">
    <button
      type="button"
      class="ui-icon-btn"
      :class="`ui-icon-btn--${variant}`"
      :disabled="disabled"
      :aria-label="ariaLabel || tooltip"
      @click="$emit('click', $event)"
    >
      <svg
        class="ui-action-svg"
        viewBox="0 0 20 20"
        fill="none"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
        focusable="false"
      >
        <!-- Create (+) -->
        <template v-if="icon === 'create'">
          <path d="M10 4.5v11M4.5 10h11" />
        </template>

        <!-- Read / Detail View (Eye) -->
        <template v-else-if="icon === 'view'">
          <path d="M2.2 10s2.8-5 7.8-5 7.8 5 7.8 5-2.8 5-7.8 5-7.8-5-7.8-5Z" />
          <circle cx="10" cy="10" r="2.3" />
        </template>

        <!-- Read / Code or Manifest View (Document Code) -->
        <template v-else-if="icon === 'code' || icon === 'yaml'">
          <path d="M7 6.5 3.5 10 7 13.5" />
          <path d="M13 6.5 16.5 10 13 13.5" />
          <path d="m11.3 4.5-2.6 11" />
        </template>

        <!-- Update / Edit (Pencil in Square) -->
        <template v-else-if="icon === 'edit'">
          <path d="M11.5 3.5H5A1.5 1.5 0 0 0 3.5 5v10A1.5 1.5 0 0 0 5 16.5h10a1.5 1.5 0 0 0 1.5-1.5V8.5" />
          <path d="M14.7 3.3a1.45 1.45 0 0 1 2.05 2.05L10.2 11.9l-2.8.75.75-2.8 6.55-6.55Z" />
        </template>

        <!-- Delete (Trash Bin) -->
        <template v-else-if="icon === 'delete'">
          <path d="M3.5 5.5h13" />
          <path d="M8 5.5V4a1 1 0 0 1 1-1h2a1 1 0 0 1 1 1v1.5" />
          <path d="M5.5 5.5 6.3 16a1.3 1.3 0 0 0 1.3 1.2h4.8a1.3 1.3 0 0 0 1.3-1.2l.8-10.5" />
          <path d="M8.5 8.8v5.2M11.5 8.8v5.2" />
        </template>

        <!-- Execute / Run Job (Play) -->
        <template v-else-if="icon === 'play'">
          <polygon points="6.2,4.2 16.2,10 6.2,15.8" fill="currentColor" stroke="none" />
        </template>

        <!-- Connection Test (Link / Plug) -->
        <template v-else-if="icon === 'connect'">
          <path d="M8.5 11.5 11.5 8.5" />
          <path d="M6.8 9.2 5 11a2.8 2.8 0 0 0 4 4l1.8-1.8" />
          <path d="M13.2 10.8 15 9a2.8 2.8 0 0 0-4-4L9.2 6.8" />
        </template>

        <!-- Discovery Scan (Search / Magnifier) -->
        <template v-else-if="icon === 'scan'">
          <circle cx="9" cy="9" r="5.3" />
          <path d="m13.2 13.2 3.3 3.3" />
        </template>

        <!-- Precheck (Shield Check) -->
        <template v-else-if="icon === 'precheck'">
          <path d="M10 2.5 4 4.8v4.7c0 3.7 2.5 6.8 6 7.8 3.5-1 6-4.1 6-7.8V4.8L10 2.5Z" />
          <path d="m7.5 10 1.7 1.7 3.4-3.4" />
        </template>

        <!-- Re-validate / Verify (Check Circle) -->
        <template v-else-if="icon === 'verify' || icon === 'check'">
          <circle cx="10" cy="10" r="7" />
          <path d="m7.2 10.1 2 2 3.8-4" />
        </template>

        <!-- Restore Default (Counter-Clockwise Undo) -->
        <template v-else-if="icon === 'restore'">
          <path d="M4.5 7.5V3.8h3.7" />
          <path d="M4.8 7.2A6.2 6.2 0 1 1 5.5 14" />
        </template>

        <!-- Refresh / Re-Probe (Clockwise Sync Arrows) -->
        <template v-else-if="icon === 'refresh'">
          <path d="M15.8 4.2v4h-4" />
          <path d="M15.4 8.2A6 6 0 1 0 16 12" />
        </template>
      </svg>
    </button>
    <span class="ui-balloon-tooltip" role="tooltip" aria-hidden="true">{{ tooltip }}</span>
  </span>
</template>

<script setup>
defineProps({
  icon: {
    type: String,
    required: true,
  },
  tooltip: {
    type: String,
    required: true,
  },
  ariaLabel: {
    type: String,
    default: '',
  },
  variant: {
    type: String,
    default: 'secondary', // primary | secondary | success | danger
  },
  disabled: {
    type: Boolean,
    default: false,
  },
})

defineEmits(['click'])
</script>
