---
name: krds-a11y-audit
description: >-
  Use this skill after creating or modifying Vue.js 3 UI files in glidestack
  to audit KRDS compliance, KWCAG 2.2 accessibility, and air-gapped constraints.
---

# KRDS & 웹 접근성(KWCAG 2.2) 자동 감사 스킬

UI 코드를 수정한 뒤 반드시 실행하여 KRDS 규칙 위반, 외부 CDN 혼입, 접근성 누락을 사전 차단한다.

## 검증 절차

1. **자동 감사 스크립트 실행**
   ```bash
   python3 /home/ubuntu/glidestack/.agents/skills/krds-a11y-audit/scripts/check_krds.py /home/ubuntu/glidestack/frontend
   ```
2. **검사 항목 및 통과 기준**
   - **[ERROR] 외부 CDN 금지**: `cdn.jsdelivr.net`, `unpkg.com`, `fonts.googleapis.com`, `cdnjs.cloudflare.com` 참조가 0건이어야 한다.
   - **[ERROR] 포커스 제거 금지**: 대체 포커스 스타일 없는 `outline: none` / `outline: 0` 사용이 0건이어야 한다.
   - **[WARN] 테이블 접근성**: 모든 `<table>`에 `<caption>` 또는 `aria-label`, 모든 `<th>`에 `scope=` 속성 적용을 권장한다.
   - **[WARN] 폼 레이블 연결**: 모든 `<input>`/`<select>`/`<textarea>`에 `id` 또는 `aria-label` 적용을 권장한다.
   - **[WARN] 하드코딩 색상**: `.vue` 템플릿 인라인 스타일의 임의 HEX 색상 대신 `--krds-*` 토큰 사용을 권장한다.
3. **수정 및 재검증 루프**
   - `ERROR`가 1건 이상이면 즉시 수정하고 스크립트를 재실행해 `ERROR: 0`을 확인한다.
   - `cd /home/ubuntu/glidestack/frontend && npm run build`가 정상 완료되는지 최종 확인한다.
