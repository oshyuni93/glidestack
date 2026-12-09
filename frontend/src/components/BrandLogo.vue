<template>
  <div class="gs-ci" :class="[`gs-ci--${variant}`, { 'is-collapsed': collapsed }]">
    <span class="gs-ci-mark" aria-hidden="true">
      <svg class="gs-ci-svg" viewBox="0 0 40 40" fill="none" focusable="false">
        <defs>
          <linearGradient :id="`gs-bg-${uid}`" x1="4" y1="2" x2="36" y2="38" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stop-color="#2b84f0" />
            <stop offset="55%" stop-color="#1e6ecf" />
            <stop offset="100%" stop-color="#0d4699" />
          </linearGradient>
          <linearGradient :id="`gs-glide-${uid}`" x1="10" y1="18" x2="31" y2="23" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stop-color="#7dd3fc" />
            <stop offset="100%" stop-color="#2ee6c5" />
          </linearGradient>
        </defs>
        <rect
          width="40"
          height="40"
          rx="10"
          :fill="variant === 'sidebar' ? 'rgba(255, 255, 255, 0.16)' : `url(#gs-bg-${uid})`"
          :stroke="variant === 'sidebar' ? 'rgba(255, 255, 255, 0.28)' : 'none'"
          stroke-width="1.2"
        />
        <path
          d="M11.5 11.2h16.8c1.1 0 1.7 1.3.9 2.1l-2.6 2.7H10.2c-.8 0-1.4-.6-1.4-1.4v-1.2c0-1.2 1.2-2.2 2.7-2.2Z"
          fill="#ffffff"
        />
        <path
          d="M14.2 17.8h15.6c1 0 1.6 1.2.9 2l-2.5 2.7H12.8c-.8 0-1.4-.6-1.4-1.4v-1.2c0-1.2 1.2-2.1 2.8-2.1Z"
          :fill="variant === 'sidebar' ? '#ffffff' : `url(#gs-glide-${uid})`"
          :fill-opacity="variant === 'sidebar' ? '0.86' : '1'"
        />
        <path
          d="M10.2 24.4h14.8c1.1 0 1.7 1.3.9 2.1l-2.5 2.6H10.2c-.8 0-1.4-.6-1.4-1.4v-1.9c0-.8.6-1.4 1.4-1.4Z"
          fill="#ffffff"
          :fill-opacity="variant === 'sidebar' ? '0.68' : '0.92'"
        />
        <circle
          cx="29.4"
          cy="26.8"
          r="2.2"
          :fill="variant === 'sidebar' ? '#ffffff' : '#2ee6c5'"
        />
      </svg>
    </span>

    <div v-if="!collapsed" class="gs-ci-wordmark">
      <span class="gs-ci-name">
        <strong class="gs-ci-glide">Glide</strong><span class="gs-ci-stack">Stack</span>
      </span>
      <span v-if="subtitle" class="gs-ci-sub">{{ subtitle }}</span>
    </div>
  </div>
</template>

<script setup>
const uid = Math.random().toString(36).slice(2, 8)

defineProps({
  variant: {
    type: String,
    default: 'login', // login | sidebar
  },
  collapsed: {
    type: Boolean,
    default: false,
  },
  subtitle: {
    type: String,
    default: '',
  },
})
</script>
