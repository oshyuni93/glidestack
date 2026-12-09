# GlideStack Frontend — SysMaster UI Standard v3.0 & KRDS Rules

본 규칙은 `glidestack/frontend/` 하위 모든 UI 설계·수정·리팩토링 작업에 항상 적용된다.

## 1. SysMaster SaaS Center UI 표준 v3.0 (2024.05.31) & KRDS / 전자정부 UI 표준
- 모든 화면과 컴포넌트는 **`frontend/src/styles/ui-standard.css`** (SysMaster SaaS Center UI 표준 v3.0)와 **KRDS (`krds-uiux`)** 디자인 토큰을 함께 준수한다.
- 임의의 HEX/RGB 색상을 인라인 스타일에 하드코딩하지 않고, 공식 테마 변수(`--default-color`, `--default-hover-color`, `--box-bg-color`, `--th-color`, `--table-color`, `--font-title-color`, `--font-color`, `--font-desc-color`, `--alert-danger-color` 등) 및 KRDS 시맨틱 토큰(`--krds-*`)을 사용한다.
- **테마**: **Blue** (`#1E6ECF`, 라이트 모드)를 기본 테마로 하며, `data-theme="orange"` / `data-theme="black"` 전환 호환성을 유지한다.
- **타이포그래피**: 국문/영문 `Noto Sans CJK KR` (`--ui-font-sans`), 숫자 `Roboto` (`--ui-font-num`), PC 5단계 스케일(`30px Bold` / `20px SemiBold` / `16px` / `15px` / `14px`).
- **레이아웃 (Side Type — 관리자 포털 기본)**:
  1. **Left Navigation (LNB)**: `220px` 펼침 / `60px` 접힘, 테마 컬러 배경
  2. **Header**: 서비스 타이틀, 실행 모드 배지, 사용자 이름(`display_name (username)`), RBAC 역할, 새로고침/로그아웃
  3. **Main Content**: `min 1191px ~ max 1620px` 기준, 반응형 브레이크포인트 PC(`>=1200px`), Tablet(`<=1199px`), Mobile(`<=767px`)
  4. **컴포넌트 규격**: 직선형 목록/상세 테이블(`2px solid var(--table-color)` 상단선), **모든 조회 목록 기본 15행(row) 페이징(`PaginationBar.vue` / `.ui-pagination`)**, **조회 기본 화면 + 등록·수정 우측→좌측 슬라이드 드로어(`ModalPopup.vue` 동적 크기 `sm`/`md`/`lg` + `height: auto`, `.ui-form-rows` 1행 1항목·좌측 타이틀/우측 입력객체 정렬) 및 삭제 확인 팝업(`480×300`)**, `2px` 라운드 기본 버튼(`min-width: 120px`), 5열 서비스 카드(`20px` 라운드) 및 확장형 카드(`4px` 라운드)
- **로그인 화면**: 별도 스플릿 스크린(`LoginView.vue`, `.gs-login-*`) 디자인과 초기 빈칸 입력 정책을 유지한다.

## 2. 폐쇄망(Air-gapped) 배포 제약
- 외부 CDN URL(`cdn.jsdelivr.net`, `unpkg.com`, `fonts.googleapis.com`, `cdnjs.cloudflare.com` 등)을 절대 추가하지 않는다.
- `krds-uiux` CSS/JS, 폰트(Pretendard GOV 또는 로컬 시스템 폰트 폴백), SVG 아이콘은 반드시 `frontend/` 내부 정적 자산 또는 Vite 번들로 포함해 오프라인 환경에서 100% 동작하도록 유지한다.

## 3. 웹 접근성 (KWCAG 2.2 / WCAG 2.1 AA)
- 모든 `<input>`, `<select>`, `<textarea>`에는 고유 `id`와 연결된 `<label for="...">` 또는 `aria-label`을 반드시 제공한다.
- 아이콘 전용 버튼에는 `aria-label`을 명시하고, 상태 배지는 색상만으로 의미를 전달하지 않고 명확한 한글/영문 텍스트를 함께 표기한다.
- 모든 데이터 테이블(`<table>`)에는 `<caption>`(시각적 숨김 `.sr-only` 허용) 또는 `aria-label`과 `<th scope="col">`을 필수 적용한다.
- 키보드(`Tab`, `Shift+Tab`, `Enter`, `Space`, `Escape`)로 모든 주요 기능을 조작할 수 있어야 하며, 대체 포커스 스타일 없이 `outline: none`을 사용하지 않는다.
- 일반 텍스트 명도 대비 4.5:1 이상(대형 텍스트·UI 컴포넌트 3:1 이상)을 유지한다.

## 4. GlideStack API 및 기능 호환성
- UI 개편 시 기존 `/api/v1/*` API 호출 경로, 요청/응답 스키마, `X-User-Role`/`X-User-Name` RBAC 헤더, `Idempotency-Key` 헤더를 변경하거나 손상시키지 않는다.
- 프론트엔드 수정 후 반드시 아래 검증을 모두 수행한다:
  1. `python3 /home/ubuntu/glidestack/.agents/skills/krds-a11y-audit/scripts/check_krds.py`
  2. `cd /home/ubuntu/glidestack/frontend && npm run build`
