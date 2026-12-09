# KRDS 디자인 토큰 레퍼런스 (GlideStack MVP용)

대한민국 디지털 정부서비스 디자인 시스템(KRDS)의 핵심 시맨틱 토큰 기준이다.
`krds-uiux` 패키지가 설치된 경우 `node_modules/krds-uiux/resources/cdn/krds.min.css`의 공식 변수를 우선 사용하며, 커스텀 확장 시 아래 표준 팔레트를 따른다.

## 1. 색상 토큰 (Light Mode / 공공 표준)

| 용도 | CSS 변수 예시 | 권장 값 | 사용처 |
|---|---|---|---|
| Primary (정부 대표 블루) | `--krds-color-light-primary-50` | `#256ef4` | 주요 CTA 버튼, 활성 탭, 포커스 링 |
| Primary Hover | `--krds-color-light-primary-60` | `#0b50d0` | 버튼 호버/활성 |
| Primary Surface | `--krds-color-light-primary-5` | `#ecf2fe` | 선택된 행, 정보 배너 배경 |
| Secondary (네이비) | `--krds-color-light-secondary-70` | `#063a74` | 헤더/사이드바 강조, 보조 CTA |
| Surface Background | `--krds-color-light-gray-0` | `#ffffff` | 카드·테이블 기본 배경 |
| Page Canvas | `--krds-color-light-gray-5` | `#f4f5f6` | 전체 페이지 배경 |
| Border Default | `--krds-color-light-gray-20` | `#cdd1d5` | 카드·테이블·입력창 경계선 |
| Text Primary | `--krds-color-light-gray-90` | `#1e2124` | 제목·본문 (명도 대비 >= 14:1) |
| Text Secondary | `--krds-color-light-gray-70` | `#464c53` | 보조 설명, 테이블 메타 (명도 대비 >= 7:1) |
| Success | `--krds-color-light-success-50` | `#008a1e` | `COMPLETED`, `PASSED`, `READY`, `ACTIVE` |
| Warning | `--krds-color-light-warning-50` | `#9e6700` | `WARNING`, `CUTOVER_PENDING`, `PAUSED` |
| Danger | `--krds-color-light-danger-50` | `#bd2c0f` | `FAILED`, `BLOCKED`, `OVERFLOW`, 삭제/중단 |
| Information | `--krds-color-light-information-50` | `#0b78cb` | `RUNNING`, `QUEUED`, 일반 안내 |

## 2. 타이포그래피 (Pretendard GOV + 오프라인 폴백)

```css
--krds-typo-font-family: "Pretendard GOV", "Pretendard", "Noto Sans KR", "Malgun Gothic", sans-serif;
--krds-typo-heading-l: 700 24px/1.4 var(--krds-typo-font-family);
--krds-typo-heading-m: 700 19px/1.45 var(--krds-typo-font-family);
--krds-typo-heading-s: 700 17px/1.5 var(--krds-typo-font-family);
--krds-typo-body-m: 400 15px/1.5 var(--krds-typo-font-family);
--krds-typo-body-s: 400 13px/1.5 var(--krds-typo-font-family);
```

## 3. 간격 및 모서리 (8px Grid 기반)

- `--krds-gap-1`: `4px` / `--krds-gap-2`: `8px` / `--krds-gap-3`: `12px`
- `--krds-gap-4`: `16px` / `--krds-gap-5`: `24px` / `--krds-gap-6`: `32px`
- `--krds-radius-s`: `4px` (배지, 태그)
- `--krds-radius-m`: `8px` (버튼, 입력창)
- `--krds-radius-l`: `12px` (카드, 모달)

## 4. 포커스 링 (KWCAG 2.2 필수)

```css
:focus-visible {
  outline: 2px solid var(--default-color, #1e6ecf);
  outline-offset: 2px;
}
```

## 5. SysMaster SaaS Center UI 표준 v3.0 연동 (`frontend/src/styles/ui-standard.css`)

GlideStack 프론트엔드는 KRDS 접근성 토큰과 함께 **SysMaster SaaS Center UI 표준 정의서 v3.0 (2024.05.31)**의 공식 CSS 변수를 기본 스타일시트로 사용한다:
- 기본 테마(Blue): `--default-color: #1e6ecf`, `--header-color: #2177e0`, `--th-color: #edf1f4`, `--table-color: #619ce4`, `--font-title-color: #404249`, `--alert-danger-color: #ff5e52`
- 지원 테마: `blue`(기본), `orange`(`#ed893f`), `black`(`#434649` / `#e37d27`) — `<html data-theme="blue|orange|black">` 전환
- 폰트 스케일: 국문/영문 `Noto Sans CJK KR`, 숫자 `Roboto` / PC 5단계(`30px`, `20px`, `16px`, `15px`, `14px`)
- 상세 변수 전체 목록: [color-themes.md](../../sysmaster-ui-standard/references/color-themes.md)
