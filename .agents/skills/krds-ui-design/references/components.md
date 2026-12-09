# KRDS 공식 컴포넌트 매핑 가이드 (GlideStack P2V)

`glidestack`의 12개 화면 요소를 KRDS (`krds-uiux`) 표준 컴포넌트 및 시맨틱 HTML 구조에 매핑하는 기준표다.

## 1. 레이아웃 구조 (전자정부표준프레임워크 + KRDS)

```html
<!-- 1. Masthead (공식/내부 운영 식별 바) -->
<div id="krds-masthead" class="krds-masthead" role="region" aria-label="서비스 식별 안내">
  <div class="inner">
    <p class="txt">Infinitystack P2V 마이그레이션 플랫폼 — 전자정부 UI/UX(KRDS) 표준 적용</p>
  </div>
</div>

<!-- 2. Header -->
<header id="krds-header" class="krds-header">
  <!-- 로고/서비스명 + 실행 모드 배지 + RBAC 전환 + 새로고침 -->
</header>

<!-- 3. Container (LNB + Main) -->
<div class="krds-in-page-layout">
  <nav class="krds-side-navigation" aria-label="주 메뉴">...</nav>
  <main id="main-content" class="krds-main">
    <nav class="krds-breadcrumb-wrap" aria-label="현재 위치">...</nav>
    <h1>화면 제목</h1>
    <!-- 화면 본문 -->
  </main>
</div>
```

## 2. GlideStack UI → KRDS 컴포넌트 매핑

| GlideStack 기능 | KRDS 컴포넌트 / 클래스 | 필수 접근성 속성 |
|---|---|---|
| KPI 요약 카드 (Dashboard) | `krds-structured-list` / Summary Card | `<section aria-label="주요 지표">` |
| 원본 서버 / Job / VM / 감사 테이블 | `krds-table-wrap` + `<table class="tbl">` | `<caption class="sr-only">`, `<th scope="col">` |
| 상태 배지 (`COMPLETED`, `BLOCKED` 등) | `krds-badge` (`bg-light-success`, `bg-light-danger`, `bg-light-warning`, `bg-light-information`) | 색상 외 텍스트 필수 표기 |
| 서버 등록 / Migration Plan / Settings 폼 | `form-group` + `form-tit` + `form-conts` + `krds-input` / `krds-form-select` | `<label for="field-id">` + `<input id="field-id">` |
| 13단계 Job 파이프라인 / Migration Wizard | `krds-step-wrap` (`<ol class="step-list">`) | `aria-current="step"` |
| 작업 버튼 (Discovery, 연결 테스트, 실행, 삭제) | `krds-btn` (`primary`, `secondary`, `tertiary`, `danger`, `small`) | `type="button"`, 아이콘 버튼 `aria-label` |
| 알림 배너 / Precheck 오류·경고 | `krds-critical-alerts` / `krds-info-area` | `role="status"` 또는 `role="alert"` |
| Manifest / YAML 상세 보기 | `krds-modal` 또는 `krds-disclosure` (`<details>` / `aria-expanded`) | `aria-modal="true"`, `Escape` 닫기 |
| 롤백 분기 확인 동의 | `krds-form-check` | `<input type="checkbox" id="...">` + `<label for="...">` |

## 3. `krds-uiux` CSS/JS 로컬 Import 방식 (Vue 3)

`frontend/src/main.js`에서 로컬 설치된 `krds-uiux` 스타일을 직접 불러와 Vite가 오프라인 번들에 포함하도록 구성한다:

```js
import 'krds-uiux/resources/cdn/krds.min.css'
import './style.css'
```
> 외부 CDN `<link>`는 폐쇄망 정책 위반이므로 절대 사용하지 않는다.
