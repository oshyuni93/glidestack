<template>
  <div class="gs-login-shell">
    <!-- Left Visual Hero Panel -->
    <aside class="gs-login-hero" aria-label="GlideStack 플랫폼 소개">
      <div class="gs-hero-rings" aria-hidden="true">
        <span class="gs-ring gs-ring-lg"></span>
        <span class="gs-ring gs-ring-md"></span>
        <span class="gs-ring gs-ring-core"></span>
      </div>

      <div class="gs-hero-visual">
        <img
          :src="heroCloudImg"
          alt="클라우드 인프라와 물리 서버 마이그레이션 일러스트레이션"
          class="gs-hero-img"
        />
      </div>

      <div class="gs-hero-copy">
        <p class="gs-hero-eyebrow">AGENTLESS P2V MIGRATION</p>
        <h1 class="gs-hero-title">
          하나의 포털에서<br />
          모든 물리 서버를 전환하세요.
        </h1>
        <p class="gs-hero-desc">
          Infinitystack 인프라 검색부터 Snapshot 복제, QCOW2 변환과 안전한 Cutover까지 통합 관리합니다.
        </p>
      </div>
    </aside>

    <!-- Right Clean White Login Panel -->
    <main id="login-main" class="gs-login-panel">
      <section class="gs-login-box" aria-labelledby="login-heading">
        <div class="gs-brand-row">
          <BrandLogo variant="login" subtitle="P2V MIGRATION PORTAL" />
        </div>

        <div class="gs-form-head">
          <h2 id="login-heading" class="gs-form-title">관리 포털 로그인</h2>
          <p class="gs-form-sub">계속하려면 계정 정보를 입력하세요.</p>
        </div>

        <div v-if="errorMessage" class="krds-alert krds-alert-danger" role="alert">
          <strong>로그인 오류:</strong> {{ errorMessage }}
        </div>

        <form class="gs-login-form" autocomplete="off" @submit.prevent="handleSubmit">
          <div class="gs-field">
            <label for="login-username" class="gs-label">아이디 (ID)</label>
            <input
              id="login-username"
              v-model="username"
              type="text"
              class="gs-input"
              placeholder="로그인 아이디를 입력하세요"
              autocomplete="username"
              required
              :disabled="submitting"
            />
          </div>

          <div class="gs-field">
            <label for="login-password" class="gs-label">비밀번호</label>
            <input
              id="login-password"
              v-model="password"
              type="password"
              class="gs-input"
              placeholder="비밀번호를 입력하세요"
              autocomplete="current-password"
              required
              :disabled="submitting"
            />
          </div>

          <button type="submit" class="gs-submit-btn" :disabled="submitting">
            {{ submitting ? '로그인 처리 중...' : '로그인' }}
          </button>
        </form>

        <footer class="gs-login-meta">
          <span class="gs-meta-dot" aria-hidden="true"></span>
          <span>HTTPS 안전 연결 · 토큰 기반 인증</span>
        </footer>
      </section>
    </main>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { loginUser } from '../api'
import heroCloudImg from '../assets/login-hero-cloud.png'
import BrandLogo from './BrandLogo.vue'

const emit = defineEmits(['logged-in'])

// Initial login fields remain strictly empty per user requirement
const username = ref('')
const password = ref('')
const errorMessage = ref('')
const submitting = ref(false)

async function handleSubmit() {
  errorMessage.value = ''
  if (!username.value.trim() || !password.value) {
    errorMessage.value = '아이디와 비밀번호를 모두 입력해 주세요.'
    return
  }
  submitting.value = true
  try {
    const res = await loginUser(username.value.trim(), password.value)
    password.value = ''
    emit('logged-in', res.user)
  } catch (err) {
    errorMessage.value = err.message || '로그인에 실패했습니다.'
  } finally {
    submitting.value = false
  }
}
</script>
