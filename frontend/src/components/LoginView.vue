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
        <svg
          class="gs-hero-img gs-hero-svg"
          viewBox="0 0 835 651"
          fill="none"
          role="img"
          aria-label="GlideStack 종이비행기 CI와 소버린 HCI 클라우드 인프라 마이그레이션 일러스트레이션"
        >
          <defs>
            <linearGradient id="gs-hero-trail" x1="290" y1="265" x2="615" y2="75" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stop-color="#2b84f0" stop-opacity="0.05" />
              <stop offset="45%" stop-color="#38bdf8" stop-opacity="0.78" />
              <stop offset="100%" stop-color="#2ee6c5" stop-opacity="0.98" />
            </linearGradient>
            <linearGradient id="gs-hero-plane-fold" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stop-color="#7dd3fc" />
              <stop offset="100%" stop-color="#2ee6c5" />
            </linearGradient>
            <linearGradient id="gs-hero-shield-bg" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#2b84f0" />
              <stop offset="55%" stop-color="#1e6ecf" />
              <stop offset="100%" stop-color="#0d3b82" />
            </linearGradient>
            <linearGradient id="gs-hero-shield-stroke" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stop-color="#a5f3fc" />
              <stop offset="100%" stop-color="#2ee6c5" />
            </linearGradient>
            <radialGradient id="gs-hero-plane-glow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stop-color="#2ee6c5" stop-opacity="0.45" />
              <stop offset="60%" stop-color="#2b84f0" stop-opacity="0.16" />
              <stop offset="100%" stop-color="#2b84f0" stop-opacity="0" />
            </radialGradient>
            <filter id="gs-hero-shadow" x="-20%" y="-20%" width="140%" height="140%">
              <feDropShadow dx="0" dy="10" stdDeviation="10" flood-color="#041029" flood-opacity="0.48" />
            </filter>
          </defs>

          <!-- Base Cloud & Server Stack Illustration -->
          <image
            :href="heroCloudImg"
            x="0"
            y="26"
            width="835"
            height="625"
            preserveAspectRatio="xMidYMid meet"
          />

          <!-- Sovereign HCI Interconnect Nodes (Compute / Storage / Network) -->
          <g opacity="0.88">
            <path
              d="M244 432 C310 478, 468 486, 545 438"
              stroke="url(#gs-hero-shield-stroke)"
              stroke-width="2.2"
              stroke-dasharray="5 6"
              stroke-linecap="round"
            />
            <circle cx="315" cy="462" r="4.5" fill="#7dd3fc" />
            <circle cx="412" cy="472" r="4.5" fill="#2ee6c5" />
            <circle cx="498" cy="458" r="4.5" fill="#7dd3fc" />
          </g>

          <!-- Sovereign HCI Security Shield Emblem -->
          <g transform="translate(184, 372)" filter="url(#gs-hero-shadow)">
            <path
              d="M44 4 L80 18 V48 C80 73 64 92 44 102 C24 92 8 73 8 48 V18 L44 4 Z"
              fill="url(#gs-hero-shield-bg)"
              stroke="url(#gs-hero-shield-stroke)"
              stroke-width="2.6"
            />
            <path
              d="M44 12 L72 23 V47 C72 67 59 83 44 92 C29 83 16 67 16 47 V23 L44 12 Z"
              fill="rgba(255, 255, 255, 0.08)"
            />
            <!-- Sovereign Lock Icon -->
            <rect x="31" y="48" width="26" height="21" rx="4" fill="#ffffff" />
            <path
              d="M36 48 V40 C36 35.6 39.6 32 44 32 C48.4 32 52 35.6 52 40 V48"
              stroke="#ffffff"
              stroke-width="3.4"
              stroke-linecap="round"
              fill="none"
            />
            <circle cx="44" cy="57" r="2.6" fill="#0d4699" />
            <path d="M44 59 V63.5" stroke="#0d4699" stroke-width="2.2" stroke-linecap="round" />
          </g>

          <!-- Luminous Glide Trajectory from Server Stack toward Cloud Sky -->
          <path
            d="M315 248 C372 178, 466 122, 578 88"
            stroke="url(#gs-hero-trail)"
            stroke-width="5"
            stroke-linecap="round"
            opacity="0.32"
          />
          <path
            d="M315 248 C372 178, 466 122, 578 88"
            stroke="url(#gs-hero-trail)"
            stroke-width="2.6"
            stroke-dasharray="9 7"
            stroke-linecap="round"
          />

          <!-- Soft Glow Aura behind GlideStack Paper Airplane -->
          <circle cx="628" cy="74" r="68" fill="url(#gs-hero-plane-glow)" />

          <!-- GlideStack CI Paper Airplane (Exact BrandLogo Geometry) -->
          <g transform="translate(556, 8) scale(3.4)" filter="url(#gs-hero-shadow)">
            <!-- Glide Trail Accent -->
            <path
              d="M8.6 30.2 L13.2 26.0"
              stroke="url(#gs-hero-plane-fold)"
              stroke-opacity="0.92"
              stroke-width="2"
              stroke-linecap="round"
            />
            <!-- Upper Wing -->
            <path d="M32.4 8.8 L7.2 17.6 L16.2 21.2 Z" fill="#ffffff" />
            <!-- Center Fold -->
            <path d="M32.4 8.8 L16.2 21.2 L17.2 29.6 L20.0 24.4 Z" fill="url(#gs-hero-plane-fold)" />
            <!-- Keel Depth Fold -->
            <path d="M17.2 29.6 L22.2 26.4 L20.0 24.4 Z" fill="#0ea5e9" fill-opacity="0.82" />
            <!-- Lower Right Wing -->
            <path d="M32.4 8.8 L20.0 24.4 L26.8 30.6 Z" fill="#ffffff" fill-opacity="0.96" />
          </g>

          <!-- Sovereign HCI Glass Pill Badge -->
          <g transform="translate(292, 556)" filter="url(#gs-hero-shadow)">
            <rect
              x="0"
              y="0"
              width="252"
              height="40"
              rx="20"
              fill="rgba(13, 30, 66, 0.86)"
              stroke="url(#gs-hero-shield-stroke)"
              stroke-width="1.5"
            />
            <circle cx="24" cy="20" r="5" fill="#2ee6c5" />
            <text
              x="40"
              y="25"
              fill="#e2f2ff"
              font-family="Roboto, 'Noto Sans KR', sans-serif"
              font-size="13.5"
              font-weight="700"
              letter-spacing="1.4"
            >
              SOVEREIGN HCI CLOUD
            </text>
          </g>
        </svg>
      </div>

      <div class="gs-hero-copy">
        <p class="gs-hero-eyebrow">INFINITYSTACK (SOVEREIGN HCI) · AGENTLESS P2V MIGRATION</p>
        <h1 class="gs-hero-title">
          Infinitystack(소버린 HCI)로<br />
          모든 서버를 안전하게 전환하세요.
        </h1>
        <p class="gs-hero-desc">
          데이터 주권과 폐쇄망 보안을 지키는 Infinitystack(소버린 HCI) 환경으로 물리·가상 서버의 검색, 복제, QCOW2 최적화와 Cutover까지 통합 관리합니다.
        </p>
      </div>
    </aside>

    <!-- Right Clean White Login Panel -->
    <main id="login-main" class="gs-login-panel">
      <section class="gs-login-box" aria-labelledby="login-heading">
        <div class="gs-brand-row">
          <BrandLogo variant="login" subtitle="SOVEREIGN HCI MIGRATION PORTAL" />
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
