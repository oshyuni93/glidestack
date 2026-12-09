<template>
  <Teleport to="body">
    <Transition :name="isDelete ? 'ui-modal-fade' : 'ui-drawer-fade'" appear>
      <div
        v-if="open"
        :class="isDelete ? 'ui-modal-backdrop' : 'ui-drawer-backdrop'"
        role="presentation"
        @click.self="emit('close')"
      >
        <div
          :class="panelClass"
          role="dialog"
          aria-modal="true"
          :aria-labelledby="titleId"
        >
          <header :class="isDelete ? 'ui-modal-header' : 'ui-drawer-header'">
            <h3 :id="titleId" :class="isDelete ? 'ui-modal-title' : 'ui-drawer-title'">{{ title }}</h3>
            <button
              type="button"
              :class="isDelete ? 'ui-modal-close' : 'ui-drawer-close'"
              :aria-label="closeLabel"
              @click="emit('close')"
            >
              ×
            </button>
          </header>

          <div :class="isDelete ? 'ui-modal-body' : 'ui-drawer-body'">
            <slot />
          </div>

          <footer v-if="$slots.footer" :class="isDelete ? 'ui-modal-footer' : 'ui-drawer-footer'">
            <slot name="footer" />
          </footer>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, watch } from 'vue'

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  title: {
    type: String,
    required: true,
  },
  variant: {
    type: String,
    default: 'general', // 'general' (right-to-left slide drawer) | 'delete' (centered 480x300 confirm)
  },
  size: {
    type: String,
    default: 'md', // 'sm' (520px) | 'md' (640px) | 'lg' (780px)
  },
  closeLabel: {
    type: String,
    default: '창 닫기',
  },
})

const emit = defineEmits(['close'])

const isDelete = computed(() => props.variant === 'delete')
const panelClass = computed(() =>
  isDelete.value ? ['ui-modal', 'ui-modal-delete'] : ['ui-drawer-panel', `ui-drawer-${props.size}`]
)
const uid = Math.random().toString(36).slice(2, 8)
const titleId = computed(() => `ui-modal-title-${uid}`)

function onKeydown(e) {
  if (e.key === 'Escape' && props.open) {
    emit('close')
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (typeof window === 'undefined') return
    if (isOpen) {
      window.addEventListener('keydown', onKeydown)
    } else {
      window.removeEventListener('keydown', onKeydown)
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', onKeydown)
  }
})
</script>
