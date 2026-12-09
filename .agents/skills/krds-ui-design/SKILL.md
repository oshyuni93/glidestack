---
name: krds-ui-design
description: >-
  Use this skill when designing new UI screens, layouts, or components for
  glidestack using KRDS (Korea Design System) and eGovFrame UI/UX guidelines.
---

# KRDS & eGovFrame UI 설계 스킬

`glidestack`의 신규 화면을 기획하거나 기존 화면의 UX 구조를 KRDS 표준에 맞게 재설계할 때 사용한다.

## 참고 문서 (필요 시 로드)
- 디자인 토큰 규격: [tokens.md](./references/tokens.md)
- 표준 컴포넌트 마크업 매핑: [components.md](./references/components.md)
- SysMaster SaaS Center UI 표준 v3.0 (컬러·레이아웃·컴포넌트): [sysmaster-ui-standard](../sysmaster-ui-standard/SKILL.md)

## 설계 절차

1. **요구사항 → 전자정부 표준 정보구조(IA) 매핑**
   - 화면 목적(조회, 등록, 마법사, 승인/제어, 감사)을 분류한다.
   - 페이지 상단에 `Breadcrumb` + `<h1>` 제목 + 1줄 요약 설명을 배치한다.
2. **KRDS 컴포넌트 선정**
   - [components.md](./references/components.md)에서 각 기능에 대응하는 공식 KRDS 컴포넌트를 매핑한다.
   - 파괴적 작업(삭제, Cutover 실행, Rollback)은 반드시 위험 강조 버튼(`danger`)과 확인 단계(체크박스 또는 모달)를 포함한다.
3. **디자인 토큰 및 타이포그래피 적용**
   - [tokens.md](./references/tokens.md)의 시맨틱 컬러·간격·타이포 변수(`--krds-*`)만 사용한다.
   - 본문 기본 폰트 크기 `15px~17px`, 줄간격 `1.5`, 명도 대비 `4.5:1` 이상을 확보한다.
4. **접근성 및 폐쇄망 요건 점검**
   - 폼 레이블 연결, 테이블 `caption`/`scope`, 상태 배지 텍스트 병기, 외부 CDN 미사용 여부를 설계서에 명시한다.
5. **구현 연결**
   - 설계 확정 후 실제 Vue 3 코드 전환은 `krds-vue-migration` 스킬로, 최종 검증은 `krds-a11y-audit` 스킬로 이어간다.
