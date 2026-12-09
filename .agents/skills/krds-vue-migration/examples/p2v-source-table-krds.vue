<template>
  <section class="krds-card" aria-labelledby="sources-heading">
    <div class="krds-card-head">
      <h2 id="sources-heading" class="heading-m">
        등록된 원본 물리 서버 ({{ sources.length }}대)
      </h2>
    </div>

    <div class="krds-table-wrap">
      <table class="tbl col data" aria-label="원본 물리 서버 목록">
        <caption class="sr-only">
          원본 물리 서버의 호스트명, OS 버전, 펌웨어, Snapshot/CBT 지원 여부, 사전검증 상태 및 작업 목록
        </caption>
        <thead>
          <tr>
            <th scope="col">ID</th>
            <th scope="col">Hostname / 접속 주소</th>
            <th scope="col">OS 버전 / 지원 등급</th>
            <th scope="col">Firmware / 파티션</th>
            <th scope="col">Precheck</th>
            <th scope="col">작업</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="s in sources" :key="s.id">
            <td><code>{{ s.id }}</code></td>
            <td>
              <strong>{{ s.hostname }}</strong>
              <div class="text-sub">{{ s.address }}:{{ s.port }} ({{ s.connection_method }})</div>
            </td>
            <td>
              <div>{{ s.os_version }}</div>
              <span class="krds-badge" :class="badgeVariant(s.support_grade)">
                {{ s.support_grade }}
              </span>
            </td>
            <td>{{ s.firmware_type }} / {{ s.partition_style }}</td>
            <td>
              <span class="krds-badge" :class="badgeVariant(s.precheck_status)">
                {{ s.precheck_status }}
              </span>
            </td>
            <td>
              <div class="btn-group">
                <button
                  type="button"
                  class="krds-btn small tertiary"
                  :aria-label="`${s.hostname} 연결 테스트`"
                  @click="$emit('test-connection', s.id)"
                >
                  연결 테스트
                </button>
                <button
                  type="button"
                  class="krds-btn small primary"
                  :aria-label="`${s.hostname} Discovery 실행`"
                  @click="$emit('discover', s.id)"
                >
                  Discovery
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup>
defineProps({
  sources: { type: Array, required: true },
})
defineEmits(['test-connection', 'discover'])

function badgeVariant(status) {
  if (['PASSED', 'Supported', 'COMPLETED'].includes(status)) return 'bg-light-success'
  if (['WARNING', 'Conditional', 'Experimental'].includes(status)) return 'bg-light-warning'
  if (['BLOCKED', 'FAILED', 'Unsupported'].includes(status)) return 'bg-light-danger'
  return 'bg-light-information'
}
</script>
