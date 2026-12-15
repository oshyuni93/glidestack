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
          <linearGradient :id="`gs-glide-${uid}`" x1="14" y1="14" x2="26" y2="30" gradientUnits="userSpaceOnUse">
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
        <!-- Glide Trail -->
        <path
          d="M8.6 30.2 L13.2 26.0"
          :stroke="variant === 'sidebar' ? '#ffffff' : `url(#gs-glide-${uid})`"
          :stroke-opacity="variant === 'sidebar' ? '0.58' : '0.85'"
          stroke-width="2"
          stroke-linecap="round"
        />
        <!-- Paper Airplane: Upper Wing -->
        <path
          d="M32.4 8.8 L7.2 17.6 L16.2 21.2 Z"
          fill="#ffffff"
        />
        <!-- Paper Airplane: Center Fold -->
        <path
          d="M32.4 8.8 L16.2 21.2 L17.2 29.6 L20.0 24.4 Z"
          :fill="variant === 'sidebar' ? '#ffffff' : `url(#gs-glide-${uid})`"
          :fill-opacity="variant === 'sidebar' ? '0.68' : '1'"
        />
        <!-- Paper Airplane: Keel Depth Fold -->
        <path
          d="M17.2 29.6 L22.2 26.4 L20.0 24.4 Z"
          :fill="variant === 'sidebar' ? '#ffffff' : '#0ea5e9'"
          :fill-opacity="variant === 'sidebar' ? '0.42' : '0.72'"
        />
        <!-- Paper Airplane: Lower Right Wing -->
        <path
          d="M32.4 8.8 L20.0 24.4 L26.8 30.6 Z"
          fill="#ffffff"
          :fill-opacity="variant === 'sidebar' ? '0.92' : '0.94'"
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
