<template>
  <svg
    class="nav-icon"
    viewBox="0 0 20 20"
    fill="currentColor"
    aria-hidden="true"
    focusable="false"
  >
    <!-- Dashboard (4-square grid — Infinitystack Side Type) -->
    <template v-if="name === 'dashboard'">
      <rect x="2.5" y="2.5" width="6.2" height="6.2" rx="1.2" />
      <rect x="11.3" y="2.5" width="6.2" height="6.2" rx="1.2" />
      <rect x="2.5" y="11.3" width="6.2" height="6.2" rx="1.2" />
      <rect x="11.3" y="11.3" width="6.2" height="6.2" rx="1.2" />
    </template>

    <!-- Source Servers (Physical Server Rack) -->
    <template v-else-if="name === 'sources'">
      <path d="M3 3.5A1.5 1.5 0 0 1 4.5 2h11A1.5 1.5 0 0 1 17 3.5v3A1.5 1.5 0 0 1 15.5 8h-11A1.5 1.5 0 0 1 3 6.5v-3Zm2.5 1.5a.75.75 0 1 0 0 1.5h.01a.75.75 0 1 0 0-1.5H5.5Zm3 0a.75.75 0 0 0 0 1.5h6a.75.75 0 0 0 0-1.5h-6Z" />
      <path d="M3 13.5A1.5 1.5 0 0 1 4.5 12h11a1.5 1.5 0 0 1 1.5 1.5v3a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 3 16.5v-3Zm2.5 1.5a.75.75 0 1 0 0 1.5h.01a.75.75 0 1 0 0-1.5H5.5Zm3 0a.75.75 0 0 0 0 1.5h6a.75.75 0 0 0 0-1.5h-6Z" />
    </template>

    <!-- Discovery (Search / Inspection) -->
    <template v-else-if="name === 'discovery'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M8.75 2.5a6.25 6.25 0 1 0 3.84 11.18l3.72 3.72a.9.9 0 0 0 1.27-1.27l-3.72-3.72A6.25 6.25 0 0 0 8.75 2.5ZM4.3 8.75a4.45 4.45 0 1 1 8.9 0 4.45 4.45 0 0 1-8.9 0Z" />
    </template>

    <!-- Precheck (Shield Check) -->
    <template v-else-if="name === 'precheck'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M10 1.8 3.2 4.4v5.1c0 4.35 2.9 7.82 6.8 8.7 3.9-.88 6.8-4.35 6.8-8.7V4.4L10 1.8Zm3.28 6.13a.85.85 0 0 0-1.2-1.2L9.2 9.6 7.92 8.33a.85.85 0 1 0-1.2 1.2l1.88 1.88a.85.85 0 0 0 1.2 0l3.48-3.48Z" />
    </template>

    <!-- Migration Wizard (Blueprint / Plan Layers) -->
    <template v-else-if="name === 'wizard'">
      <path d="M10 2.2 2.2 6.2 10 10.2l7.8-4L10 2.2Z" />
      <path d="M2.2 10.1 10 14.1l7.8-4v1.9L10 16l-7.8-4v-1.9Z" opacity="0.9" />
      <path d="M2.2 13.8 10 17.8l7.8-4v1.8L10 19.6l-7.8-4v-1.8Z" opacity="0.75" />
    </template>

    <!-- Migration Jobs (Activity / Pipeline Execution) -->
    <template v-else-if="name === 'jobs'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M2.5 4A1.5 1.5 0 0 1 4 2.5h12A1.5 1.5 0 0 1 17.5 4v12a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 16V4Zm5.6 3.1a.8.8 0 0 0-1.2.69v4.42a.8.8 0 0 0 1.2.69l3.82-2.21a.8.8 0 0 0 0-1.38L8.1 7.1Z" />
    </template>

    <!-- Disk Images (Storage Drive) -->
    <template v-else-if="name === 'images'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M4.2 3.2A1.7 1.7 0 0 1 5.85 2h8.3a1.7 1.7 0 0 1 1.65 1.2l1.6 6.2c.07.26.1.53.1.8v5.1A1.7 1.7 0 0 1 15.8 17H4.2a1.7 1.7 0 0 1-1.7-1.7v-5.1c0-.27.03-.54.1-.8l1.6-6.2ZM5 12.2a1 1 0 1 0 0 2h10a1 1 0 1 0 0-2H5Z" />
    </template>

    <!-- Target VMs (Desktop / Virtual Machine) -->
    <template v-else-if="name === 'vms'">
      <path d="M3.5 3A1.5 1.5 0 0 0 2 4.5v8A1.5 1.5 0 0 0 3.5 14h5.6v1.8H6.5a.8.8 0 0 0 0 1.6h7a.8.8 0 0 0 0-1.6h-2.6V14h5.6a1.5 1.5 0 0 0 1.5-1.5v-8A1.5 1.5 0 0 0 16.5 3h-13Z" />
    </template>

    <!-- Cutover & Rollback (Switch Arrows) -->
    <template v-else-if="name === 'cutover'">
      <path d="M13.4 2.4a.85.85 0 0 1 1.2 0l2.9 2.9a.85.85 0 0 1 0 1.2l-2.9 2.9a.85.85 0 0 1-1.2-1.2l1.45-1.45H3.5a.85.85 0 0 1 0-1.7h11.35L13.4 3.6a.85.85 0 0 1 0-1.2Z" />
      <path d="M6.6 10.6a.85.85 0 0 1 0 1.2l-1.45 1.45H16.5a.85.85 0 0 1 0 1.7H5.15L6.6 16.4a.85.85 0 0 1-1.2 1.2l-2.9-2.9a.85.85 0 0 1 0-1.2l2.9-2.9a.85.85 0 0 1 1.2 0Z" />
    </template>

    <!-- Validation (Clipboard Check) -->
    <template v-else-if="name === 'validation'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M7.5 2A1.5 1.5 0 0 0 6 3.5H4.5A1.5 1.5 0 0 0 3 5v11.5A1.5 1.5 0 0 0 4.5 18h11a1.5 1.5 0 0 0 1.5-1.5V5a1.5 1.5 0 0 0-1.5-1.5H14A1.5 1.5 0 0 0 12.5 2h-5Zm5.58 7.58a.8.8 0 0 0-1.16-1.1l-2.7 2.86-1.14-1.14a.8.8 0 1 0-1.13 1.13l1.73 1.73a.8.8 0 0 0 1.15-.02l3.25-3.46Z" />
    </template>

    <!-- Audit & Outbox (Document Log / Security Audit) -->
    <template v-else-if="name === 'audit'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M4.5 2A1.5 1.5 0 0 0 3 3.5v13A1.5 1.5 0 0 0 4.5 18h11a1.5 1.5 0 0 0 1.5-1.5V6.62a1.5 1.5 0 0 0-.44-1.06l-3.12-3.12A1.5 1.5 0 0 0 12.38 2H4.5Zm2 6.25a.75.75 0 0 0 0 1.5h7a.75.75 0 0 0 0-1.5h-7Zm0 3.5a.75.75 0 0 0 0 1.5h5a.75.75 0 0 0 0-1.5h-5Z" />
    </template>

    <!-- Settings (Gear / Cog) -->
    <template v-else-if="name === 'settings'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M8.48 2.28a1 1 0 0 1 .98-.78h1.08a1 1 0 0 1 .98.78l.25 1.13c.45.14.88.32 1.28.54l.98-.62a1 1 0 0 1 1.24.14l.76.76a1 1 0 0 1 .14 1.24l-.62.98c.22.4.4.83.54 1.28l1.13.25a1 1 0 0 1 .78.98v1.08a1 1 0 0 1-.78.98l-1.13.25c-.14.45-.32.88-.54 1.28l.62.98a1 1 0 0 1-.14 1.24l-.76.76a1 1 0 0 1-1.24.14l-.98-.62c-.4.22-.83.4-1.28.54l-.25 1.13a1 1 0 0 1-.98.78H9.46a1 1 0 0 1-.98-.78l-.25-1.13a6.5 6.5 0 0 1-1.28-.54l-.98.62a1 1 0 0 1-1.24-.14l-.76-.76a1 1 0 0 1-.14-1.24l.62-.98a6.5 6.5 0 0 1-.54-1.28l-1.13-.25a1 1 0 0 1-.78-.98V9.46a1 1 0 0 1 .78-.98l1.13-.25c.14-.45.32-.88.54-1.28l-.62-.98a1 1 0 0 1 .14-1.24l.76-.76a1 1 0 0 1 1.24-.14l.98.62c.4-.22.83-.4 1.28-.54l.25-1.13ZM10 12.6a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2Z" />
    </template>

    <!-- User Accounts (Users Group) -->
    <template v-else-if="name === 'users'">
      <path d="M7.5 9.5a3.25 3.25 0 1 0 0-6.5 3.25 3.25 0 0 0 0 6.5Z" />
      <path d="M2 15.6C2 12.95 4.46 11 7.5 11s5.5 1.95 5.5 4.6a.9.9 0 0 1-.9.9H2.9a.9.9 0 0 1-.9-.9Z" />
      <path d="M14.2 9.2a2.45 2.45 0 1 0 0-4.9 2.45 2.45 0 0 0 0 4.9Z" opacity="0.88" />
      <path d="M13.9 11.1c2.15.22 4.1 1.66 4.1 3.9a.85.85 0 0 1-.85.85h-2.9a5.4 5.4 0 0 0-.35-4.75Z" opacity="0.88" />
    </template>

    <!-- Automation Scripts (Terminal / Code) -->
    <template v-else-if="name === 'scripts'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M3.5 3A1.5 1.5 0 0 0 2 4.5v11A1.5 1.5 0 0 0 3.5 17h13a1.5 1.5 0 0 0 1.5-1.5v-11A1.5 1.5 0 0 0 16.5 3h-13Zm2.22 4.22a.75.75 0 0 1 1.06 0l2.25 2.25a.75.75 0 0 1 0 1.06l-2.25 2.25a.75.75 0 0 1-1.06-1.06L7.44 10 5.72 8.28a.75.75 0 0 1 0-1.06Zm4.78 4.53a.75.75 0 0 0 0 1.5h3.5a.75.75 0 0 0 0-1.5h-3.5Z" />
    </template>

    <!-- Source Agents & CBT (Chip / Node) -->
    <template v-else-if="name === 'agents'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M7 2.2a.8.8 0 0 1 .8.8v1.2h1.4V3a.8.8 0 0 1 1.6 0v1.2h1.4V3a.8.8 0 0 1 1.6 0v1.2A2.2 2.2 0 0 1 16 6.4v1.4h1.2a.8.8 0 0 1 0 1.6H16v1.4h1.2a.8.8 0 0 1 0 1.6H16v1.2a2.2 2.2 0 0 1-2.2 2.2h-1.2V17a.8.8 0 0 1-1.6 0v-1.2H9.6V17A.8.8 0 0 1 8 17v-1.2H6.6A2.2 2.2 0 0 1 4.4 13.6v-1.2H3.2a.8.8 0 0 1 0-1.6h1.2V9.4H3.2a.8.8 0 0 1 0-1.6h1.2V6.4A2.2 2.2 0 0 1 6.6 4.2H7V3a.8.8 0 0 1 .8-.8H7Zm.4 5a.8.8 0 0 0-.8.8v4a.8.8 0 0 0 .8.8h5.2a.8.8 0 0 0 .8-.8V8a.8.8 0 0 0-.8-.8H7.4Z" />
    </template>

    <!-- Guest Adaptation Report (Wrench / Driver Patch) -->
    <template v-else-if="name === 'adaptation'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M12.7 2.5a4.5 4.5 0 0 0-4.26 5.95L3.1 13.79a1.8 1.8 0 1 0 2.55 2.55l5.34-5.34A4.5 4.5 0 1 0 12.7 2.5Zm.8 3.2a1.2 1.2 0 1 1 0 2.4 1.2 1.2 0 0 1 0-2.4Z" />
    </template>

    <!-- OS Compatibility Matrix (Grid Check) -->
    <template v-else-if="name === 'compatibility'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M3 4.2A1.7 1.7 0 0 1 4.7 2.5h10.6A1.7 1.7 0 0 1 17 4.2v11.6a1.7 1.7 0 0 1-1.7 1.7H4.7A1.7 1.7 0 0 1 3 15.8V4.2Zm2.2 1.8v2.5h3.8V6H5.2Zm5.8 0v2.5h3.8V6H11Zm-5.8 4.2v2.5h3.8v-2.5H5.2Zm5.8 0v2.5h3.8v-2.5H11Z" />
    </template>

    <!-- Collapse / Expand Chevron -->
    <template v-else-if="name === 'chevron-left'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M12.7 4.3a1 1 0 0 1 0 1.4L8.4 10l4.3 4.3a1 1 0 0 1-1.4 1.4l-5-5a1 1 0 0 1 0-1.4l5-5a1 1 0 0 1 1.4 0Z" />
    </template>
    <template v-else-if="name === 'chevron-right'">
      <path fill-rule="evenodd" clip-rule="evenodd" d="M7.3 15.7a1 1 0 0 1 0-1.4l4.3-4.3-4.3-4.3a1 1 0 0 1 1.4-1.4l5 5a1 1 0 0 1 0 1.4l-5 5a1 1 0 0 1-1.4 0Z" />
    </template>
  </svg>
</template>

<script setup>
defineProps({
  name: {
    type: String,
    required: true,
  },
})
</script>
