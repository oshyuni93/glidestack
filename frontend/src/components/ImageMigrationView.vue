<template>
  <section style="display: flex; flex-direction: column; gap: 1.25rem;">
    <!-- KPI Summary Row -->
    <div class="grid-4">
      <div class="card">
        <div class="metric-label">전체 이미지 마이그레이션</div>
        <div class="metric-value ui-num">{{ jobs.length }}</div>
        <div class="metric-sub">VHDX · VMDK · OVA · QCOW2</div>
      </div>
      <div class="card">
        <div class="metric-label">진행 중 (변환 · 등록 · VM 생성)</div>
        <div class="metric-value ui-num" style="color: var(--default-color);">{{ runningCount }}</div>
        <div class="metric-sub">실시간 4초 자동 갱신</div>
      </div>
      <div class="card">
        <div class="metric-label">완료 (VM 자동 생성 포함)</div>
        <div class="metric-value ui-num" style="color: var(--success);">{{ completedCount }}</div>
        <div class="metric-sub">Infinitystack 이미지·VM 배포 완료</div>
      </div>
      <div class="card">
        <div class="metric-label">실패 (조치/재시도 필요)</div>
        <div class="metric-value ui-num" style="color: var(--danger);">{{ failedCount }}</div>
        <div class="metric-sub">백업 상한 {{ maxBackupGib }} GiB / VM ≤ {{ maxVmVolGib }} GiB</div>
      </div>
    </div>

    <!-- Main List Card -->
    <div class="card">
      <div class="card-header">
        <div>
          <span class="card-title">이미지 파일 마이그레이션 (VHDX · VMDK · OVA → QCOW2 → Infinitystack VM 자동 생성)</span>
          <div style="font-size: 0.78rem; color: var(--font-desc-color); margin-top: 0.2rem;">
            업로드 또는 Staging 파일(<code>/var/lib/p2v/staging/uploads/</code>)을 QCOW2로 변환한 뒤 Infinitystack 이미지 등록 및 가상머신을 자동 생성합니다.
          </div>
        </div>
        <div style="display: flex; gap: 0.5rem; align-items: center;">
          <button type="button" class="btn btn-sm btn-secondary" @click="loadJobs">새로고침</button>
          <button
            v-if="canOperate"
            type="button"
            class="btn btn-sm"
            @click="openCreateDrawer"
          >
            + 이미지 파일 마이그레이션
          </button>
        </div>
      </div>

      <TableFilterBar
        id-prefix="img-mig"
        v-model:query="searchQuery"
        v-model:filter-value="stateFilter"
        :filter-options="[
          { value: 'ALL', label: '전체 상태' },
          { value: 'RUNNING', label: 'RUNNING' },
          { value: 'COMPLETED', label: 'COMPLETED' },
          { value: 'FAILED', label: 'FAILED' },
        ]"
        placeholder="작업명, 파일명, VM 이름, 포맷 검색..."
        label="이미지 마이그레이션 목록 검색"
        :total-count="filteredJobs.length"
      />

      <div style="overflow-x: auto;">
        <table class="ui-table-list" aria-label="이미지 파일 마이그레이션 작업 목록">
          <caption class="sr-only">VHDX, VMDK, OVA 이미지 파일 마이그레이션 작업 목록</caption>
          <thead>
            <tr>
              <th scope="col">작업 ID / 파일</th>
              <th scope="col">포맷 / 크기</th>
              <th scope="col">대상 Infinitystack VM</th>
              <th scope="col">진행 단계 및 진행률</th>
              <th scope="col">생성된 리소스</th>
              <th scope="col">상태</th>
              <th scope="col" class="ui-col-actions">작업</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="j in filteredJobs" :key="j.id">
              <td>
                <div><strong>{{ j.name }}</strong></div>
                <div style="font-size: 0.75rem; color: var(--font-desc-color);">
                  <code>{{ j.id }}</code> · {{ j.source_filename }}
                </div>
              </td>
              <td>
                <span class="badge badge-info">{{ (j.source_format || '').toUpperCase() }}</span>
                <div style="font-size: 0.75rem; color: var(--font-desc-color); margin-top: 0.2rem;">
                  {{ formatBytes(j.source_size_bytes) }}
                </div>
              </td>
              <td>
                <div><code>{{ j.vm_name }}</code> ({{ j.cpu }}C / {{ j.memory_gib }}GiB)</div>
                <div style="font-size: 0.73rem; color: var(--font-desc-color);">
                  {{ j.os_type }} · {{ j.firmware }} · NS: <code>{{ j.namespace }}</code> · SC: <code>{{ j.storage_class }}</code>
                </div>
                <div style="font-size: 0.72rem; color: var(--font-desc-color);">
                  {{ j.auto_create_vm ? '이미지 등록 + VM 자동 생성' : '이미지 등록만 수행' }}
                  <span v-if="j.target_volume_gib > 0"> · 볼륨 {{ j.target_volume_gib }} GiB</span>
                  <span v-if="j.metrics?.guest_os_key"> · OS키: <code>{{ j.metrics.guest_os_key }}</code></span>
                </div>
              </td>
              <td style="min-width: 240px;">
                <div style="display: flex; justify-content: space-between; font-size: 0.74rem; margin-bottom: 0.2rem;">
                  <strong>{{ j.current_stage }}</strong>
                  <span class="ui-num">{{ Number(j.progress || 0).toFixed(1) }}%</span>
                </div>
                <div class="live-progress-track is-mini" style="margin-bottom: 0.25rem;">
                  <div class="live-progress-fill" :style="{ width: `${Math.min(100, Math.max(0, Number(j.progress || 0)))}%` }" />
                </div>
                <div style="font-size: 0.73rem; color: var(--font-desc-color);">
                  {{ j.stage_message || '-' }}
                </div>
                <div v-if="j.error_message" style="font-size: 0.73rem; color: var(--alert-danger-color); margin-top: 0.2rem;">
                  {{ j.error_message }}
                </div>
              </td>
              <td>
                <div v-if="(j.harvester_image_names || []).length" style="font-size: 0.74rem;">
                  Image: <code>{{ j.harvester_image_names.join(', ') }}</code>
                </div>
                <div v-if="j.harvester_vm_name" style="font-size: 0.74rem; margin-top: 0.15rem;">
                  VM: <code>{{ j.harvester_vm_name }}</code>
                </div>
                <span v-if="!(j.harvester_image_names || []).length && !j.harvester_vm_name" style="font-size: 0.75rem; color: var(--font-desc-color);">—</span>
              </td>
              <td>
                <span class="badge" :class="badgeClass(j.state)">{{ j.state }}</span>
              </td>
              <td class="ui-col-actions">
                <div class="ui-action-icons">
                  <ActionIconButton
                    v-if="j.metrics?.validation_report?.length"
                    icon="verify"
                    variant="secondary"
                    tooltip="검증 리포트 (validation-report.json)"
                    :aria-label="`${j.vm_name} 검증 리포트 보기`"
                    @click="openValidationReport(j)"
                  />
                  <ActionIconButton
                    v-if="j.vm_manifest_yaml"
                    icon="code"
                    variant="secondary"
                    tooltip="VM Manifest 보기"
                    :aria-label="`${j.vm_name} Manifest 보기`"
                    @click="viewingManifest = j.vm_manifest_yaml"
                  />
                  <ActionIconButton
                    v-if="canOperate && j.state === 'FAILED'"
                    icon="play"
                    variant="success"
                    tooltip="재시도 (Retry)"
                    :aria-label="`${j.name} 재시도`"
                    @click="retryJob(j.id)"
                  />
                  <ActionIconButton
                    v-if="canOperate && j.state !== 'RUNNING'"
                    icon="delete"
                    variant="danger"
                    tooltip="작업 삭제"
                    :aria-label="`${j.name} 삭제`"
                    @click="deleteJob(j)"
                  />
                </div>
              </td>
            </tr>
            <tr v-if="filteredJobs.length === 0">
              <td colspan="7" class="ui-empty-row">등록된 이미지 파일 마이그레이션 작업이 없습니다.</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Slide-over Drawer: Create Image File Migration -->
    <ModalPopup
      :open="showCreateDrawer"
      size="lg"
      title="이미지 파일 마이그레이션 (VHDX · VMDK · OVA → Infinitystack VM)"
      @close="closeCreateDrawer"
    >
      <form id="image-migration-form" class="ui-form-rows" @submit.prevent="submitImageMigration">
        <!-- Input Mode Switch -->
        <div class="ui-form-row">
          <span class="ui-form-label"><span class="ui-required-mark">*</span>이미지 입력 방식</span>
          <div class="ui-form-control credential-control">
            <div class="cred-mode-tabs" role="tablist" aria-label="이미지 입력 방식 선택">
              <button
                type="button"
                class="cred-mode-btn"
                :class="{ active: form.input_mode === 'upload' }"
                @click="form.input_mode = 'upload'"
              >
                브라우저 파일 업로드 (8 MiB 청크)
              </button>
              <button
                type="button"
                class="cred-mode-btn"
                :class="{ active: form.input_mode === 'staging_file' }"
                @click="switchToStagingMode"
              >
                서버 Staging 파일 선택 (대용량 고속)
              </button>
            </div>
          </div>
        </div>

        <!-- Mode A: Browser File Upload -->
        <div v-if="form.input_mode === 'upload'" class="ui-form-row">
          <label for="img-mig-file" class="ui-form-label"><span class="ui-required-mark">*</span>이미지 파일 선택</label>
          <div class="ui-form-control credential-control">
            <input
              id="img-mig-file"
              type="file"
              accept=".vhdx,.vhd,.vmdk,.ova,.qcow2,.raw"
              :disabled="isSubmitting"
              @change="onFileSelected"
            />
            <div v-if="selectedFile" class="pem-upload-hint">
              선택된 파일: <strong>{{ selectedFile.name }}</strong> ({{ formatBytes(selectedFile.size) }})
            </div>
            <div v-if="uploadProgress.active" style="margin-top: 0.35rem;">
              <div style="display: flex; justify-content: space-between; font-size: 0.76rem; margin-bottom: 0.2rem;">
                <span>청크 업로드 중... ({{ formatBytes(uploadProgress.loaded) }} / {{ formatBytes(uploadProgress.total) }})</span>
                <strong class="ui-num">{{ uploadProgress.pct.toFixed(1) }}% · {{ uploadProgress.speedMbps.toFixed(1) }} MB/s</strong>
              </div>
              <div class="live-progress-track">
                <div class="live-progress-fill" :style="{ width: `${uploadProgress.pct}%` }" />
              </div>
            </div>
            <div class="pem-upload-hint">
              지원 형식: <code>.vhdx</code>, <code>.vhd</code>, <code>.vmdk</code>, <code>.ova</code>, <code>.qcow2</code>, <code>.raw</code> (최대 {{ maxBackupGib }} GiB). 100 GiB 이상 초대용량 파일은 <code>/var/lib/p2v/staging/uploads/</code>에 배치 후 "서버 Staging 파일 선택"을 권장합니다.
            </div>
          </div>
        </div>

        <!-- Mode B: Server Staging File Picker -->
        <div v-else class="ui-form-row">
          <label for="img-mig-staging-file" class="ui-form-label"><span class="ui-required-mark">*</span>Staging 파일 선택</label>
          <div class="ui-form-control credential-control">
            <div style="display: flex; gap: 0.5rem; width: 100%;">
              <select
                id="img-mig-staging-file"
                v-model="form.staging_filename"
                :disabled="isSubmitting"
                style="flex: 1;"
                @change="onStagingFileChanged"
              >
                <option value="">-- /var/lib/p2v/staging/uploads/ 파일 선택 --</option>
                <option v-for="sf in stagingFiles" :key="sf.filename" :value="sf.filename">
                  {{ sf.filename }} ({{ sf.format.toUpperCase() }} · {{ formatBytes(sf.size_bytes) }})
                </option>
              </select>
              <button
                type="button"
                class="btn btn-sm btn-secondary"
                :disabled="!form.staging_filename || isInspecting"
                @click="runStagingInspect"
              >
                {{ isInspecting ? '검사 중...' : '사전 검사' }}
              </button>
              <button type="button" class="btn btn-sm btn-secondary" @click="loadStagingFiles">목록 갱신</button>
            </div>
            <div class="pem-upload-hint">
              서버 경로 <code>{{ stagingUploadsDir }}</code>에 SCP/SMB로 복사해 둔 <code>.vhdx</code> / <code>.vmdk</code> / <code>.ova</code> 파일을 즉시 변환·등록할 수 있습니다.
            </div>
            <!-- Pre-Inspect Result Summary Box -->
            <div v-if="inspectResult" class="img-inspect-summary">
              <div class="img-inspect-header">
                <strong>사전 검사 결과 ({{ inspectResult.filename }})</strong>
                <span
                  class="badge"
                  :class="inspectResult.has_sufficient_space ? 'badge-success' : 'badge-danger'"
                >
                  {{ inspectResult.has_sufficient_space ? '여유 공간 충분' : 'Staging 공간 부족 주의' }}
                </span>
              </div>
              <div class="img-inspect-grid">
                <div>디스크: <strong>{{ (inspectResult.disks || []).length }}개</strong> ({{ (inspectResult.disks || []).map(d => d.name).join(', ') || '-' }})</div>
                <div>OS 자동 감지: <code>{{ inspectResult.ovf_metadata?.guest_os_key || '-' }}</code> <span v-if="inspectResult.ovf_metadata?.os_description">({{ inspectResult.ovf_metadata.os_description }})</span></div>
                <div>펌웨어 / 스펙: <strong>{{ inspectResult.ovf_metadata?.firmware || 'UEFI' }}</strong><span v-if="inspectResult.ovf_metadata?.ovf_cpu"> · {{ inspectResult.ovf_metadata.ovf_cpu }}C / {{ inspectResult.ovf_metadata.ovf_memory_gib }}GiB</span></div>
                <div>OVA .mf 체크섬: <strong>{{ inspectResult.has_manifest ? `${inspectResult.manifest_entries.length}개 항목 검증 예정` : '없음' }}</strong></div>
                <div v-if="inspectResult.measure?.required_bytes">
                  예상 필요 공간 (<code>qemu-img measure</code>): <strong>{{ formatBytes(inspectResult.measure.required_bytes) }}</strong> / 여유 {{ formatBytes(inspectResult.staging_free_bytes) }}
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-cluster" class="ui-form-label"><span class="ui-required-mark">*</span>대상 Infinitystack 클러스터</label>
          <div class="ui-form-control">
            <select id="img-mig-cluster" v-model="form.cluster_id" @change="loadClusterResources">
              <option v-for="ep in harvesterEndpoints" :key="ep.id" :value="ep.id">
                {{ ep.name }} ({{ ep.api_url }})
              </option>
              <option v-if="harvesterEndpoints.length === 0" value="infinitystack-local">기본 Infinitystack 클러스터</option>
            </select>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-vm-name" class="ui-form-label"><span class="ui-required-mark">*</span>생성할 VM 이름</label>
          <div class="ui-form-control credential-control">
            <input
              id="img-mig-vm-name"
              v-model="form.vm_name"
              :class="{ 'is-error': isVmNameInvalid }"
              placeholder="migrated-win-server-01 (소문자, 숫자, 하이픈만 허용)"
              required
            />
            <div v-if="isVmNameInvalid" class="pem-upload-bar" role="alert">
              <span class="ui-error-msg">RFC 1123 규칙 위반: 영문 소문자(a-z), 숫자(0-9), 하이픈(-)만 허용됩니다.</span>
              <button type="button" class="btn btn-sm btn-secondary" @click="form.vm_name = suggestedVmName">
                권장 이름으로 변환 ({{ suggestedVmName }})
              </button>
            </div>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-ns" class="ui-form-label"><span class="ui-required-mark">*</span>Namespace</label>
          <div class="ui-form-control">
            <select id="img-mig-ns" v-model="form.namespace">
              <option v-for="ns in clusterNamespaces" :key="ns" :value="ns">{{ ns }}</option>
              <option v-if="!clusterNamespaces.includes(form.namespace)" :value="form.namespace">{{ form.namespace }}</option>
            </select>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-sc" class="ui-form-label"><span class="ui-required-mark">*</span>StorageClass</label>
          <div class="ui-form-control">
            <select id="img-mig-sc" v-model="form.storage_class">
              <option v-for="sc in clusterStorageClasses" :key="sc.name" :value="sc.name">
                {{ sc.name }}{{ sc.is_default ? ' (기본)' : '' }}
              </option>
              <option v-if="!clusterStorageClasses.some(s => s.name === form.storage_class)" :value="form.storage_class">
                {{ form.storage_class }}
              </option>
            </select>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-net" class="ui-form-label"><span class="ui-required-mark">*</span>대상 네트워크</label>
          <div class="ui-form-control">
            <select id="img-mig-net" v-model="form.network_name">
              <option value="management">management (기본 Pod 네트워크)</option>
              <option v-for="n in clusterNetworks" :key="n.id || n.name" :value="n.id || n.name">
                {{ n.display_name || n.name }}
              </option>
            </select>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-os" class="ui-form-label">게스트 OS 유형</label>
          <div class="ui-form-control">
            <select id="img-mig-os" v-model="form.os_type" @change="onOsTypeChanged">
              <option value="Linux">Linux</option>
              <option value="Windows">Windows</option>
            </select>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-os-key" class="ui-form-label">Infinitystack OS 라벨</label>
          <div class="ui-form-control credential-control">
            <select id="img-mig-os-key" v-model="form.guest_os_key" @change="onGuestOsKeyChanged">
              <option v-for="opt in guestOsOptions" :key="opt.key" :value="opt.key">
                {{ opt.label }} ({{ opt.key }})
              </option>
            </select>
            <div class="pem-upload-hint">
              생성되는 VM 매니페스트의 <code>harvesterhci.io/os</code> 및 <code>harvesterhci.io/guestOS</code> 라벨에 자동 반영됩니다.
            </div>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-fw" class="ui-form-label">펌웨어 (Firmware)</label>
          <div class="ui-form-control">
            <select id="img-mig-fw" v-model="form.firmware">
              <option value="UEFI">UEFI</option>
              <option value="BIOS">BIOS</option>
            </select>
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-cpu" class="ui-form-label">vCPU 코어</label>
          <div class="ui-form-control">
            <input id="img-mig-cpu" v-model.number="form.cpu" type="number" min="1" max="128" />
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-mem" class="ui-form-label">메모리 (GiB)</label>
          <div class="ui-form-control">
            <input id="img-mig-mem" v-model.number="form.memory_gib" type="number" min="1" max="1024" />
          </div>
        </div>

        <div class="ui-form-row">
          <label for="img-mig-vol" class="ui-form-label">목표 VM 볼륨 크기 (GiB)</label>
          <div class="ui-form-control credential-control">
            <input id="img-mig-vol" v-model.number="form.target_volume_gib" type="number" min="0" :max="maxVmVolGib" />
            <div class="pem-upload-hint">
              <code>0</code> 입력 시 변환된 이미지 크기에 맞춰 자동 산정하며, 최대 <strong>{{ maxVmVolGib }} GiB</strong>를 초과하지 않도록 자동 제한됩니다.
            </div>
          </div>
        </div>

        <div v-if="form.os_type === 'Windows'" class="ui-form-row">
          <label for="img-mig-virtio" class="ui-form-label">Windows VirtIO 이미지</label>
          <div class="ui-form-control credential-control">
            <input
              id="img-mig-virtio"
              v-model="form.virtio_container_disk_image"
              placeholder="registry.suse.com/suse/vmdp/vmdp:2.5.5 (비우면 CD-ROM 미장착)"
            />
          </div>
        </div>

        <div class="ui-form-row">
          <span class="ui-form-label">가상 부팅 테스트 (QEMU)</span>
          <div class="ui-form-control credential-control">
            <label for="img-mig-test-boot" class="ui-form-check-inline">
              <input id="img-mig-test-boot" v-model="form.test_boot" type="checkbox" />
              <span>등록 전 headless QEMU({{ form.firmware }}) 읽기 전용 스냅샷 부팅 검증 수행 (실패 시 등록 차단)</span>
            </label>
            <div v-if="form.test_boot" style="display: flex; align-items: center; gap: 0.5rem; margin-top: 0.35rem;">
              <label for="img-mig-boot-timeout" style="font-size: 0.8rem; color: var(--font-desc-color);">판정 타임아웃(초):</label>
              <input
                id="img-mig-boot-timeout"
                v-model.number="form.test_boot_timeout"
                type="number"
                min="10"
                max="180"
                style="width: 96px;"
              />
            </div>
          </div>
        </div>

        <div class="ui-form-row">
          <span class="ui-form-label">OVA .mf 체크섬 검증</span>
          <div class="ui-form-control">
            <label for="img-mig-skip-mf" class="ui-form-check-inline">
              <input id="img-mig-skip-mf" v-model="form.skip_manifest_verify" type="checkbox" />
              <span>OVA 내부 <code>.mf</code> 체크섬 검증 건너뛰기 (기본: 자동 검증 · 손상 파일 차단)</span>
            </label>
          </div>
        </div>

        <div class="ui-form-row">
          <span class="ui-form-label">가상머신 자동 생성</span>
          <div class="ui-form-control">
            <label for="img-mig-auto-vm" class="ui-form-check-inline">
              <input id="img-mig-auto-vm" v-model="form.auto_create_vm" type="checkbox" />
              <span>QCOW2 이미지 등록 완료 후 Infinitystack 가상머신 자동 생성</span>
            </label>
          </div>
        </div>
      </form>

      <template #footer>
        <button type="button" class="ui-btn ui-btn-gray" :disabled="isSubmitting" @click="closeCreateDrawer">취소</button>
        <button type="submit" form="image-migration-form" class="ui-btn" :disabled="isSubmitting || isVmNameInvalid">
          {{ isSubmitting ? '업로드 및 등록 중...' : '변환 · 등록 · VM 생성 시작' }}
        </button>
      </template>
    </ModalPopup>

    <!-- Manifest Modal -->
    <ModalPopup
      :open="Boolean(viewingManifest)"
      size="lg"
      title="생성된 Infinitystack VM Manifest"
      @close="viewingManifest = ''"
    >
      <pre class="code-block">{{ viewingManifest }}</pre>
      <template #footer>
        <button type="button" class="ui-btn" @click="viewingManifest = ''">닫기</button>
      </template>
    </ModalPopup>

    <!-- Validation Report Modal -->
    <ModalPopup
      :open="Boolean(viewingReport)"
      size="lg"
      :title="viewingReport ? `검증 리포트 — ${viewingReport.jobId} (validation-report.json)` : '검증 리포트'"
      @close="viewingReport = null"
    >
      <pre v-if="viewingReport" class="code-block">{{ viewingReport.jsonText }}</pre>
      <template #footer>
        <button
          v-if="viewingReport"
          type="button"
          class="ui-btn ui-btn-gray"
          @click="downloadValidationReportFile(viewingReport)"
        >
          JSON 다운로드
        </button>
        <button type="button" class="ui-btn" @click="viewingReport = null">닫기</button>
      </template>
    </ModalPopup>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { apiRequest, authState, formatBytes, hasRole } from '../api'
import ModalPopup from './ModalPopup.vue'
import ActionIconButton from './ActionIconButton.vue'
import TableFilterBar from './TableFilterBar.vue'

const props = defineProps({
  harvesterEndpoints: { type: Array, default: () => [] },
  maxBackupGib: { type: Number, default: 300 },
  maxVmVolGib: { type: Number, default: 500 },
})

const emit = defineEmits(['notify'])

const canOperate = computed(() => hasRole('Migration Operator'))
const jobs = ref([])
const stagingFiles = ref([])
const stagingUploadsDir = ref('/var/lib/p2v/staging/uploads')
const searchQuery = ref('')
const stateFilter = ref('ALL')
const showCreateDrawer = ref(false)
const isSubmitting = ref(false)
const isInspecting = ref(false)
const inspectResult = ref(null)
const selectedFile = ref(null)
const viewingManifest = ref('')
const viewingReport = ref(null)

const guestOsOptions = ref([
  { key: 'linux', label: 'Linux (Rocky / AlmaLinux)', os_type: 'Linux' },
  { key: 'ubuntu', label: 'Ubuntu (20.04 / 22.04 / 24.04)', os_type: 'Linux' },
  { key: 'redhat', label: 'Red Hat Enterprise Linux (RHEL)', os_type: 'Linux' },
  { key: 'debian', label: 'Debian (11 / 12)', os_type: 'Linux' },
  { key: 'oracle', label: 'Oracle Linux (8 / 9)', os_type: 'Linux' },
  { key: 'fedora', label: 'Fedora', os_type: 'Linux' },
  { key: 'SLEs', label: 'SUSE Linux Enterprise (SLES)', os_type: 'Linux' },
  { key: 'openSUSE', label: 'openSUSE Leap / Tumbleweed', os_type: 'Linux' },
  { key: 'otherLinux', label: 'Other Linux (CentOS 등)', os_type: 'Linux' },
  { key: 'windows', label: 'Windows (10 / 11 / Server)', os_type: 'Windows' },
])

const clusterNamespaces = ref(['default'])
const clusterStorageClasses = ref([])
const clusterNetworks = ref([])

const uploadProgress = reactive({
  active: false,
  loaded: 0,
  total: 0,
  pct: 0,
  speedMbps: 0,
})

const form = reactive({
  input_mode: 'upload',
  staging_filename: '',
  cluster_id: 'infinitystack-local',
  vm_name: '',
  namespace: 'default',
  storage_class: 'harvester-longhorn',
  network_name: 'management',
  nic_model: 'virtio',
  disk_bus: 'virtio',
  os_type: 'Linux',
  guest_os_key: 'linux',
  firmware: 'UEFI',
  cpu: 4,
  memory_gib: 8,
  target_volume_gib: 0,
  auto_create_vm: true,
  test_boot: false,
  test_boot_timeout: 30,
  skip_manifest_verify: false,
  virtio_container_disk_image: 'registry.suse.com/suse/vmdp/vmdp:2.5.5',
})

const K8S_RE = /^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$/

function sanitizeVmName(raw) {
  const cleaned = String(raw || '')
    .toLowerCase()
    .replace(/\.(vhdx|vhd|vmdk|ova|qcow2|raw)$/i, '')
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/-+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 60)
  return cleaned || 'migrated-vm'
}

const isVmNameInvalid = computed(() => Boolean(form.vm_name) && !K8S_RE.test(form.vm_name.trim()))
const suggestedVmName = computed(() => sanitizeVmName(form.vm_name || selectedFile.value?.name || form.staging_filename))

const runningCount = computed(() => jobs.value.filter(j => j.state === 'RUNNING' || j.state === 'QUEUED').length)
const completedCount = computed(() => jobs.value.filter(j => j.state === 'COMPLETED').length)
const failedCount = computed(() => jobs.value.filter(j => j.state === 'FAILED').length)

const filteredJobs = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return jobs.value.filter(j => {
    if (stateFilter.value !== 'ALL' && j.state !== stateFilter.value) return false
    if (!q) return true
    const hay = `${j.id} ${j.name} ${j.source_filename} ${j.source_format} ${j.vm_name} ${j.state} ${j.current_stage}`.toLowerCase()
    return hay.includes(q)
  })
})

function badgeClass(state) {
  if (state === 'COMPLETED') return 'badge-success'
  if (state === 'FAILED') return 'badge-danger'
  if (state === 'RUNNING') return 'badge-info'
  return 'badge-warn'
}

async function loadJobs() {
  try {
    const res = await apiRequest('/image-migrations')
    jobs.value = Array.isArray(res) ? res : []
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function loadStagingFiles() {
  try {
    const res = await apiRequest('/image-migrations/staging-files')
    stagingFiles.value = Array.isArray(res.files) ? res.files : []
    if (res.uploads_dir) stagingUploadsDir.value = res.uploads_dir
    if (Array.isArray(res.guest_os_options) && res.guest_os_options.length) {
      guestOsOptions.value = res.guest_os_options
    }
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function loadClusterResources() {
  try {
    const q = form.cluster_id ? `?cluster_id=${encodeURIComponent(form.cluster_id)}` : ''
    const [nsList, scList, netList] = await Promise.all([
      apiRequest(`/targets/harvester/namespaces${q}`),
      apiRequest(`/targets/harvester/storage-classes${q}`),
      apiRequest(`/targets/harvester/networks${q}`),
    ])
    const normalizedNs = (Array.isArray(nsList) ? nsList : [])
      .map(n => (typeof n === 'string' ? n : n?.name))
      .filter(Boolean)
    clusterNamespaces.value = normalizedNs.length ? normalizedNs : ['default']
    clusterStorageClasses.value = Array.isArray(scList) ? scList : []
    clusterNetworks.value = Array.isArray(netList) ? netList : []
    if (!clusterNamespaces.value.includes(form.namespace)) {
      form.namespace = clusterNamespaces.value.includes('default') ? 'default' : clusterNamespaces.value[0]
    }
    const defSc = clusterStorageClasses.value.find(s => s.is_default) || clusterStorageClasses.value[0]
    if (defSc && !clusterStorageClasses.value.some(s => s.name === form.storage_class)) {
      form.storage_class = defSc.name
    }
  } catch {
    // keep defaults
  }
}

async function openCreateDrawer() {
  const defEp = props.harvesterEndpoints.find(e => e.is_default) || props.harvesterEndpoints[0]
  if (defEp) {
    form.cluster_id = defEp.id
    form.namespace = defEp.namespace || 'default'
  }
  selectedFile.value = null
  inspectResult.value = null
  uploadProgress.active = false
  showCreateDrawer.value = true
  await Promise.all([loadClusterResources(), loadStagingFiles()])
}

function closeCreateDrawer() {
  if (isSubmitting.value) return
  showCreateDrawer.value = false
}

function switchToStagingMode() {
  form.input_mode = 'staging_file'
  loadStagingFiles()
}

function onOsTypeChanged() {
  if (form.os_type === 'Windows') {
    form.guest_os_key = 'windows'
  } else if (form.guest_os_key === 'windows') {
    form.guest_os_key = 'linux'
  }
}

function onGuestOsKeyChanged() {
  form.os_type = form.guest_os_key === 'windows' ? 'Windows' : 'Linux'
}

function onFileSelected(e) {
  const f = e.target.files?.[0] || null
  selectedFile.value = f
  inspectResult.value = null
  if (f && !form.vm_name) {
    form.vm_name = sanitizeVmName(f.name)
  }
  if (f && /\.vhdx?$/i.test(f.name)) {
    form.os_type = 'Windows'
    form.guest_os_key = 'windows'
  }
}

async function onStagingFileChanged() {
  inspectResult.value = null
  if (form.staging_filename && !form.vm_name) {
    form.vm_name = sanitizeVmName(form.staging_filename)
  }
  if (form.staging_filename && /\.vhdx?$/i.test(form.staging_filename)) {
    form.os_type = 'Windows'
    form.guest_os_key = 'windows'
  }
  if (form.staging_filename) {
    await runStagingInspect()
  }
}

async function runStagingInspect() {
  if (!form.staging_filename || isInspecting.value) return
  isInspecting.value = true
  try {
    const res = await apiRequest('/image-migrations/inspect', {
      method: 'POST',
      body: JSON.stringify({
        input_mode: 'staging_file',
        staging_filename: form.staging_filename,
      }),
    })
    inspectResult.value = res
    const ovf = res.ovf_metadata || {}
    if (ovf.guest_os_key) {
      form.guest_os_key = ovf.guest_os_key
      form.os_type = ovf.os_type || (ovf.guest_os_key === 'windows' ? 'Windows' : 'Linux')
    }
    if (ovf.firmware === 'BIOS' || ovf.firmware === 'UEFI') {
      form.firmware = ovf.firmware
    }
    if (ovf.ovf_cpu > 0) form.cpu = ovf.ovf_cpu
    if (ovf.ovf_memory_gib > 0) form.memory_gib = ovf.ovf_memory_gib
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    isInspecting.value = false
  }
}

function openValidationReport(j) {
  const report = j?.metrics?.validation_report
  if (!report) return
  viewingReport.value = {
    jobId: j.id,
    jsonText: JSON.stringify(report, null, 2),
  }
}

function downloadValidationReportFile(rep) {
  if (!rep) return
  const blob = new Blob([rep.jsonText], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${rep.jobId}-validation-report.json`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

async function uploadFileInChunks(file) {
  const initRes = await apiRequest('/image-migrations/uploads/init', {
    method: 'POST',
    body: JSON.stringify({
      filename: file.name,
      file_size_bytes: file.size,
    }),
  })
  const uploadId = initRes.upload_id
  const chunkSize = initRes.chunk_size_bytes || 8 * 1024 * 1024
  uploadProgress.active = true
  uploadProgress.loaded = 0
  uploadProgress.total = file.size
  uploadProgress.pct = 0
  uploadProgress.speedMbps = 0

  const startTs = performance.now()
  let offset = 0
  while (offset < file.size) {
    const slice = file.slice(offset, Math.min(file.size, offset + chunkSize))
    const resp = await fetch(`/api/v1/image-migrations/uploads/${encodeURIComponent(uploadId)}/chunk?offset=${offset}`, {
      method: 'PUT',
      headers: {
        Authorization: `Bearer ${authState.token}`,
        'Content-Type': 'application/octet-stream',
      },
      body: slice,
    })
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}))
      throw new Error(errData.detail || `청크 업로드 실패 (${resp.status})`)
    }
    offset += slice.size
    const elapsedSec = Math.max((performance.now() - startTs) / 1000, 0.05)
    uploadProgress.loaded = offset
    uploadProgress.pct = Math.min(100, (offset / file.size) * 100)
    uploadProgress.speedMbps = (offset / (1024 * 1024)) / elapsedSec
  }
  return uploadId
}

async function submitImageMigration() {
  if (isSubmitting.value || isVmNameInvalid.value) return
  if (form.input_mode === 'upload' && !selectedFile.value) {
    emit('notify', { message: '업로드할 VHDX / VMDK / OVA 파일을 선택하세요.', type: 'error' })
    return
  }
  if (form.input_mode === 'staging_file' && !form.staging_filename) {
    emit('notify', { message: '서버 Staging 파일을 선택하세요.', type: 'error' })
    return
  }

  isSubmitting.value = true
  try {
    let uploadId = null
    if (form.input_mode === 'upload') {
      uploadId = await uploadFileInChunks(selectedFile.value)
    }
    await apiRequest('/image-migrations', {
      method: 'POST',
      body: JSON.stringify({
        input_mode: form.input_mode,
        upload_id: uploadId,
        staging_filename: form.input_mode === 'staging_file' ? form.staging_filename : null,
        cluster_id: form.cluster_id,
        namespace: form.namespace,
        storage_class: form.storage_class,
        network_name: form.network_name,
        nic_model: form.nic_model,
        disk_bus: form.disk_bus,
        vm_name: form.vm_name.trim(),
        os_type: form.os_type,
        guest_os_key: form.guest_os_key,
        firmware: form.firmware,
        cpu: form.cpu,
        memory_gib: form.memory_gib,
        target_volume_gib: form.target_volume_gib,
        auto_create_vm: form.auto_create_vm,
        test_boot: form.test_boot,
        test_boot_timeout: Number(form.test_boot_timeout || 30),
        skip_manifest_verify: form.skip_manifest_verify,
        virtio_container_disk_image: form.os_type === 'Windows' ? form.virtio_container_disk_image : '',
      }),
    })
    showCreateDrawer.value = false
    emit('notify', { message: `이미지 마이그레이션 작업('${form.vm_name}')이 시작되었습니다.`, type: 'success' })
    await loadJobs()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  } finally {
    isSubmitting.value = false
    uploadProgress.active = false
  }
}

async function retryJob(jobId) {
  try {
    await apiRequest(`/image-migrations/${jobId}/retry`, { method: 'POST' })
    emit('notify', { message: `작업 '${jobId}' 재시도가 시작되었습니다.`, type: 'success' })
    await loadJobs()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

async function deleteJob(j) {
  try {
    await apiRequest(`/image-migrations/${j.id}`, { method: 'DELETE' })
    emit('notify', { message: `작업 '${j.name}'이 삭제되었습니다.`, type: 'success' })
    await loadJobs()
  } catch (err) {
    emit('notify', { message: err.message, type: 'error' })
  }
}

let pollTimer = null
onMounted(async () => {
  await loadJobs()
  pollTimer = setInterval(() => {
    if (jobs.value.some(j => j.state === 'RUNNING' || j.state === 'QUEUED')) {
      loadJobs()
    }
  }, 4000)
})

onUnmounted(() => {
  if (pollTimer) clearInterval(pollTimer)
})
</script>

<style scoped>
.img-inspect-summary {
  margin-top: 0.5rem;
  padding: 0.65rem 0.85rem;
  border: 1px solid var(--border-color, #d8dee9);
  border-left: 3px solid var(--default-color);
  background: var(--box-bg-color);
  font-size: 0.8rem;
}
.img-inspect-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 0.4rem;
}
.img-inspect-grid {
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
  color: var(--font-color);
}
</style>
