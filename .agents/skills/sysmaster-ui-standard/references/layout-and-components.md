# SysMaster SaaS Center UI 표준 v3.0 — 레이아웃 및 컴포넌트 규격

기준 문서: **SysMaster SaaS Center Version 3.0 _ 20240531 (Sections 1-2 ~ 7-3)**

## 1. 폰트 및 스케일 (Section 1-2, 1-3)
- **기본 폰트**: `Noto Sans CJK KR` (폐쇄망 로컬 폴백 포함 `var(--ui-font-sans)`)
- **숫자 폰트**: `Roboto` (`var(--ui-font-num)`, `.ui-num`)
- **PC 5단계 폰트 스케일**:
  - 타이틀 (`.ui-title`): `30px`, `Bold (700)`
  - Sub 타이틀 (`.ui-subtitle`): `20px`, `SemiBold (600)`
  - 내용1 (`.ui-body-1`): `16px`, `Regular (400)`
  - 내용2 (`.ui-body-2`): `15px`, `Regular (400)`
  - 내용3 (`.ui-body-3`): `14px`, `Regular (400)`

## 2. 사용자 환경 및 반응형 브레이크포인트 (Section 2-1)
- 권장 OS / 브라우저: Windows 10 / Chrome, Edge, Safari
- 해상도 기준:
  - **PC**: `1920 × 1080` (`>= 1200px`)
  - **Tablet**: `1199 × 768` (`768px ~ 1199px`)
  - **Mobile**: `767 × 1024` (`<= 767px`)

## 3. 공통 레이아웃 (Section 3)
- **Header Type** (사용자 포털, 온보딩 포털, 배포파이프라인 포털):
  - 상단 Header(로고 + GNB + User/Alarm) + Contents Area(`Min 1191px ~ Max 1620px`, 좌우 여백 `60~89px`)
  - 메뉴 hover 시 메가 네비게이션 확장 또는 하위 메뉴 소수일 때 Drop-down Popup
- **Side Type** (관리자 포털, 제공자 포털 — GlideStack 기본):
  - 좌측 GNB(`220px` 펼침 / `60px` 접힘, 하단 원형 토글 버튼) + 상단 Header(Alarm, 사용자명) + Contents Area(`Min 1191px ~ Max 1620px`)

## 4. POP-UP 정의 (Section 4)
- 공통 Backdrop: `#000000` Opacity `50%` (`.ui-modal-backdrop`)
- **1. General pop-up** (`.ui-modal-general`): `800px × auto`, 타이틀 중앙 정렬, 닫기(`×`) 우측 상단, 버튼 하단 중앙 정렬
- **2. Delete pop-up** (`.ui-modal-delete`): `480px × 300px`, 좌우/상하 중앙 정렬, 본문 중앙 정렬, 버튼 하단 중앙 정렬

## 5. Table 유형 (Section 5)
- **5-1. 목록유형 (`.ui-table-list`)**:
  - 라운드 없이 직선(`border-radius: 0`), 상단 테마 라인(`2px solid var(--table-color)`), 헤더 `var(--th-color)`, 셀 보더 `var(--table-border-color)`, hover 하이라이트 지원
- **5-2. 상세유형 (`.ui-table-detail`)**:
  - 좌측 `<th scope="row">` (`background: var(--th-color)`) + 우측 `<td>` Key-Value 구조

## 6. Component 규격 (Section 6)
- **6-1. Input (Type A / B)**: 기본 힌트 텍스트 제공, 필수 입력 좌측 `*` 표시(`.ui-required-mark`), Read-only / Focus(`var(--default-color)`) / Error(`#ff5e52` + 에러메시지), 우측 버튼 결합형(`.ui-input-with-btn`), 검색창
- **6-2. Select**: Normal / Selected / Error + 항목 과다 시 카탈로그 팝업 대체
- **6-3. Button**:
  - 기본 버튼(`.ui-btn`): `min-width: 120px; border-radius: 2px; background-color: var(--default-color); border-color: var(--default-color); color: #FFFFFF; padding: 7px 12px; font-size: 14px;`
  - 삭제/보조 버튼(`.ui-btn-gray`), 아웃라인 버튼(`.ui-btn-outline`), 정사각형 아이콘 버튼(`.ui-btn-square`, `radius: 2px`)
- **6-4. Radio, Check, Toggle, Paging**: 기본 조회 목록은 **페이지당 15행(15 rows)** 기준으로 페이징(`PaginationBar.vue`)하며, 첫/끝 페이지에서 이전/다음 버튼 `disabled` 필수
- **6-5. Tab & SubTab**:
  - Main Tab (`.ui-tabs`): 활성 탭은 테마 컬러 채움 + 흰 글자, 비활성 탭은 흰 배경 + 테마 테두리, 우측 콘텐츠 개수 표시 가능
  - SubTab Type A (`.ui-subtabs-a`, 하단 언더라인) / Type B (`.ui-subtabs-b`, 박스형)
- **6-6. Progress**: Circle형(무한 회전 + 안내문구) / Bar형(Default, In Progress, Complete, Error 4상태 + 퍼센트)
- **6-7. Step**: 1) 회원가입 Step (pill), 2) 일반 Step (`.ui-step-line`), 3) Card Step (`.ui-step-card`, 좌측 상태 라인 + 단계 번호 + 실행 버튼)

## 7. Card 유형 (Section 7)
- **7-1. 그리드**: PC 5열 → Tablet 3열 → Mobile 1열 (`.ui-card-grid`)
- **7-2. 서비스 카드 (`.ui-service-card`)**: `border-radius: 20px`, `background: var(--box-bg-color)`, `border: 1px solid var(--default-border-card-color)`, `box-shadow: 0 5px 13px 0 rgba(0,0,0,0.09)`, hover 시 `var(--box-shadow-color)` + `var(--default-color)` 강조
- **7-3. 확장형 카드 (`.ui-expand-card`)**: `border-radius: 4px`, `width: 100%`, `min-height: 175px`, `border-left: 4px solid var(--default-color)`, `box-shadow: 0 5px 12px var(--box-shadow-dark-color)`
