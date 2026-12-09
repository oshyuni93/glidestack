# SysMaster SaaS Center UI 표준 v3.0 — 컬러 가이드 & CSS 변수 레퍼런스

기준 문서: **SysMaster SaaS Center Version 3.0 _ 20240531 (Section 1-1 & 1-4)**  
적용 파일: `frontend/src/styles/ui-standard.css`

## 1. 3종 테마 컬러 변수 (`var()`) 비교표

| 구분 | CSS 변수명 | Blue (기본 `:root`) | Orange (`[data-theme="orange"]`) | Black (`[data-theme="black"]`) |
|---|---|---|---|---|
| Default | `--default-bg-color` | `#fff` | `#fff` | `#434649` |
| Default | `--box-bg-color` | `#fff` | `#fff` | `#2a2f33` |
| Default | `--box-bg-bottom-color` | `#ebecf0` | `#ebecf0` | `#4a4a4d` |
| Default | `--box-shadow-color` | `rgba(30, 110, 207, 0.3)` | `rgba(231, 118, 34, 0.1)` | `rgba(231, 118, 34, 0.1)` |
| Default | `--box-shadow-dark-color` | `rgba(194, 196, 201, 0.541)` | `rgba(194, 196, 201, 0.541)` | `rgba(0, 0, 0, 0.438)` |
| Default | `--btn-white-bg-color` | `#fff` | `#fff` | `#33383c` |
| Default | `--default-color` | `#1e6ecf` | `#ed893f` | `#e37d27` |
| Default | `--default-hover-color` | `#165db3` | `#eea648` | `#eea648` |
| Default | `--default-border-color` | `#dde0e2` | `#dde0e2` | `#808080` |
| Default | `--default-border-card-color` | `#f1f5f8` | `#f1f5f8` | `#1b1f31` |
| Default | `--main-right-color` | `#bbd3f1` | `#ed893f` | `#ed893f` |
| Layout | `--footer-bg-color` | `#f6f6f6` | `#f6f6f6` | `#2a2f33` |
| Layout | `--modal-bg-color` | `#fefefe` | `#fefefe` | `#434649` |
| Layout | `--guage-stroke-color` | `#f7f7f7` | `#f7f7f7` | `#33383c` |
| Layout | `--header-color` | `#2177e0` | `#ed893f` | `#303235` |
| Layout | `--s-cnt-title-color` | `#004bd0` | `#df962d` | `#df962d` |
| Layout | `--user-menu-color` | `#4888d5` | `rgba(255, 255, 255, 0.2)` | `rgba(255, 255, 255, 0.2)` |
| Layout | `--menu-li-color` | `#1e6ecf` | `#e77622` | `#e77622` |
| Text | `--font-invert` | `invert(0)` | `invert(0)` | `invert(1)` |
| Text | `--font-title-color` | `#404249` | `#404249` | `#fff` |
| Text | `--font-color` | `#54555b` | `#54555b` | `#b2afac` |
| Text | `--font-desc-color` | `#767983` | `#767983` | `#fff` |
| Text | `--font-selectitem-color` | `#a0a0a0` | `#a0a0a0` | `#bbbbbb` |
| Text | `--link-hover-color` | `#5a9be9` | `#f29855` | `#f29855` |
| Alert | `--alert-danger-color` | `#ff5e52` | `#ff5e52` | `#ff5e52` |
| Table | `--table-border-color` | `#e2e2e2` | `#e2e2e2` | `#808080` |
| Table | `--table-color` | `#619ce4` | `#ed893f` | `#e37d27` |
| Table | `--th-color` | `#edf1f4` | `#f3efea` | `#2a2f33` |
| Chart | `--doughnut-chart-color` | `#186ed0` | `#e77622` | `#e37d27` |
| Chart | `--doughnut-chart-small-color` | `#73a9ff` | `#ffc743` | `#ffc743` |
| Step | `--step-line-color` | `#edf1f4` | `#f1f1f1` | `#f1f1f1` |
| Step | `--step-on-color` | `#1166d0` | `#ed893f` | `#ed893f` |
| Step | `--step-off-color` | `#d1e0ef` | `#f4e8d9` | `#f4e8d9` |
| Step | `--step-off-font-color` | `#abbdcf` | `#c0b8b0` | `#c0b8b0` |

## 2. 아이콘 컬러 필터 규칙 (Section 1-4)
- **컬러 아이콘 테마 연동**: `.ui-icon-themed` (`filter: var(--filter-color)`)
  - Blue: `invert(30%) sepia(83%) saturate(1497%) hue-rotate(195deg) brightness(93%) contrast(88%)`
  - Orange / Black: `invert(66%) sepia(77%) saturate(2577%) hue-rotate(336deg) brightness(104%) contrast(86%)`
- **Black 테마 흑백 PNG 가독성 보정**: `.ui-icon-mono` (`--filter-bright-color: brightness(2.5)`)
- **Black 테마 서비스 카드 아이콘 배경**: 배경 `#fff` 적용 + 카드 높이에 따라 `border-radius: 50%` (`.is-round`) 또는 `15%` 적용
