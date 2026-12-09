---
name: sysmaster-ui-standard
description: >-
  Use this skill when designing, styling, or updating glidestack frontend screens
  according to the SysMaster SaaS Center UI Standard v3.0 (2024.05.31) covering
  Blue/Orange/Black CSS theme variables, Noto Sans CJK KR + Roboto font scale,
  Header/Side Type layouts, Pop-ups, straight-line Tables, Inputs/Selects/Buttons,
  Tabs, Progress, Steps, and 5-column/Expandable Cards.
---

# SysMaster SaaS Center UI 표준 스킬 (Version 3.0 _ 20240531)

**정보통신기획평가원(IITP) / ICTWORKS.COM / INFRANICS**의 *SysMaster SaaS Center 서비스 포털 UI 표준 정의서 v3.0 (2024.05.31)*을 `glidestack/frontend`에 일관되게 적용하기 위한 스킬이다.

## 스타일시트 및 참고 문서
- 표준 CSS 구현 파일: `frontend/src/styles/ui-standard.css` (`frontend/src/style.css`에서 자동 `@import`)
- 3종 테마 컬러 토큰 및 아이콘 필터 상세: [color-themes.md](./references/color-themes.md)
- 레이아웃·팝업·테이블·컴포넌트·카드 규격: [layout-and-components.md](./references/layout-and-components.md)

## 핵심 적용 규칙

1. **테마 컬러 시스템 (CSS `var()` 필수)**
   - 기본 테마는 **Blue**(`:root`, `[data-theme="blue"]`, 메인 컬러 `#1E6ECF`), 추가 테마로 **Orange**(`[data-theme="orange"]`, `#ED893F`)와 **Black**(`[data-theme="black"]`, `#434649` / `#E37D27`)을 지원한다.
   - 컴포넌트 스타일 작성 시 색상을 하드코딩하지 않고 `ui-standard.css`의 공식 변수(`--default-color`, `--default-hover-color`, `--box-bg-color`, `--th-color`, `--table-color`, `--font-title-color`, `--font-color`, `--font-desc-color`, `--step-on-color` 등)를 사용한다.
   - 경고·오류·필수 강조 텍스트는 `--alert-danger-color` (`#FF5E52`)를 사용한다.

2. **타이포그래피 & 5단계 폰트 스케일 (폐쇄망 준수)**
   - 국문/영문 기본 폰트: `Noto Sans CJK KR` (`var(--ui-font-sans)`), 숫자/지표 폰트: `Roboto` (`var(--ui-font-num)`, `.ui-num`).
   - 외부 Google Fonts CDN `<link>`는 폐쇄망 정책에 따라 금지하며 로컬/시스템 폰트 폴백을 유지한다.
   - PC 5단계 스케일: 타이틀 `30px Bold`(`.ui-title`), Sub 타이틀 `20px SemiBold`(`.ui-subtitle`), 내용1 `16px Regular`(`.ui-body-1`), 내용2 `15px Regular`(`.ui-body-2`), 내용3 `14px Regular`(`.ui-body-3`).

3. **공통 레이아웃 & 반응형 해상도**
   - **관리자 포털 / 제공자 포털(GlideStack 기본)**은 **Side Type**(`220px` 펼침 / `60px` 접힘 좌측 테마 LNB + 흰색 Header + Contents Area `1191px~1620px`)을 사용한다.
   - **사용자 포털 / 온보딩 / 배포파이프라인**은 **Header Type**(`.ui-header-layout`, `.ui-top-header`)을 사용한다.
   - 반응형 브레이크포인트: PC `1920×1080` (`>=1200px`), Tablet `1199×768` (`<=1199px`), Mobile `767×1024` (`<=767px`).

4. **표준 UI 컴포넌트 클래스 매핑**
   - **Pop-up / Slide Drawer & 1-Row Input Layout**: 대시보드를 제외한 모든 기능 화면은 **조회(목록/상세)를 기본 화면**으로 두고, 등록·수정·설정은 **우측→좌측 슬라이드 드로어(`ModalPopup.vue`, 입력 항목 규모에 따라 `size="sm|md|lg"` 및 `height: auto` 동적 크기, `fade-in`/`fade-out`)**로 처리한다. 드로어 내부 입력 폼은 **`.ui-form-rows` / `.ui-form-row`(1행 1항목, 좌측 타이틀 `.ui-form-label` / 우측 입력 객체 `.ui-form-control`)** 구조를 강제하며, 삭제 확인은 중앙 모달(`.ui-modal.ui-modal-delete`, `480×300`)로 처리한다.
   - **Table**: 목록형 `.ui-table-list` (직선 모서리, 상단 `2px solid var(--table-color)`, 헤더 `var(--th-color)`), 상세형 `.ui-table-detail` (좌측 `<th scope="row">`).
   - **Button**: 기본 `.ui-btn` (`min-width: 120px`, `border-radius: 2px`, `padding: 7px 12px`, `font-size: 14px`), 삭제/회색 `.ui-btn-gray`, 정사각형 아이콘 `.ui-btn-square`.
   - **Input / Select**: `.ui-input`, `.ui-select`, 에러 시 `.is-error` + `.ui-error-msg`, 필수 입력 좌측 `*`(`.ui-required-mark`).
   - **Tab / Progress / Step / Card**: `.ui-tabs`, `.ui-subtabs-a`/`b`, `.ui-progress-circle`/`.ui-progress-track`, `.ui-step-line`/`.ui-step-card`, `.ui-card-grid`(5열→3열→1열) + `.ui-service-card`(`radius: 20px`) / `.ui-expand-card`(`radius: 4px`, `min-height: 175px`).

5. **KRDS / KWCAG 2.2 통합 검증**
   - UI 수정 후 반드시 `check_krds.py` (`ERRORS: 0`)와 `cd frontend && npm run build`를 실행해 폐쇄망·접근성·빌드 무결성을 검증한다.
