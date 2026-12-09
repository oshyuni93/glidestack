---
name: krds-vue-migration
description: >-
  Use this skill when converting or refactoring glidestack frontend Vue.js 3
  screens (frontend/src/App.vue and components) to KRDS and eGovFrame UI/UX standards.
---

# KRDS Vue 3 화면 전환 Runbook (GlideStack MVP)

`glidestack/frontend/`의 기존 다크 커스텀 UI를 전자정부표준프레임워크 호환 KRDS UI로 안전하게 전환하는 절차다.

## 사전 참조
- [KRDS 디자인 토큰](../krds-ui-design/references/tokens.md)
- [KRDS 컴포넌트 매핑](../krds-ui-design/references/components.md)
- [KRDS Vue 3 컴포넌트 예시](./examples/p2v-source-table-krds.vue)

## 단계별 전환 순서

1. **KRDS 스타일 기반 연결 확인**
   - `frontend/package.json`에 `krds-uiux`가 설치되어 있는지 확인한다.
   - `frontend/src/main.js`에서 `krds-uiux/resources/cdn/krds.min.css`를 로컬 import하고 `frontend/src/style.css`는 KRDS 변수(`--krds-*`) 기반 레이아웃 보정만 담당하도록 정리한다.
2. **전자정부 표준 쉘(Shell) 적용**
   - `App.vue` 최상단에 스킵 네비게이션(`<a href="#main-content" class="skip-link">본문 바로가기</a>`), Masthead, Header, LNB, Breadcrumb, Main, Footer 구조를 적용한다.
3. **12개 화면 점진적 분리 및 KRDS 전환**
   - 한 번에 전체를 파괴적으로 재작성하지 말고 화면 그룹별로 전환한다:
     - Group A: `Dashboard`, `Source Servers`, `Discovery`, `Precheck`
     - Group B: `Migration Wizard`, `Migration Jobs`, `Disk Images`, `Target VMs`
     - Group C: `Cutover & Rollback`, `Validation`, `Audit & Outbox`, `Settings`
   - 모든 입력 폼에 `id`와 `<label for>`를 연결하고, 모든 테이블에 `<caption>`과 `<th scope="col">`을 추가한다.
   - 모든 버튼에 `type="button"`과 KRDS 변형(`krds-btn primary/secondary/danger`)을 적용한다.
4. **기존 API 및 상태 호환성 보존**
   - `frontend/src/api.js`의 `/api/v1/*` 호출, RBAC 프리셋 전환, `Idempotency-Key`, `test-connection`, `harvester/preflight`, `workers`, `dns_servers` 설정 기능이 그대로 동작하는지 확인한다.
5. **빌드 및 자동 감사 실행**
   - `krds-a11y-audit` 스킬의 `check_krds.py` 스크립트를 실행해 위반 사항을 0건으로 만든다.
   - `cd /home/ubuntu/glidestack/frontend && npm run build`로 오프라인 프로덕션 번들이 오류 없이 빌드되는지 검증한다.
   - Docker Compose 환경이 실행 중이면 `docker compose up --build -d p2v-frontend`로 반영한다.
