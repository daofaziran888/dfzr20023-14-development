<template>
  <section class="page" data-module="equip_maint_brief">
    <header class="page-head">
      <div>
        <h2>设备维修处置</h2>
        <p class="page-desc">
          设备维护按巡塘维修派单领工。同一设备同时出现接线盒进水与原维修时，这里说明由谁处理进水以及如何上报结果。
        </p>
      </div>
      <div class="page-actions">
        <label class="inline-field">
          <span>设备编号</span>
          <input v-model="deviceInput" data-testid="device-input" placeholder="如 E8" @keyup.enter="reload" />
        </label>
        <button class="btn" data-testid="load-device" type="button" @click="reload">查询设备</button>
        <RouterLink class="btn" to="/patrol_dispatch">去集中派修</RouterLink>
      </div>
    </header>

    <p v-if="loading" role="status" class="page-desc">正在读取设备维修说明…</p>
    <p v-else-if="errorMessage" class="error-text" role="alert" data-testid="brief-error">{{ errorMessage }}</p>

    <template v-if="brief && !errorMessage">
      <div class="brief-summary" data-testid="brief-handling" :data-coexist="String(brief.coexist)">
        <h3>{{ brief.device }} · {{ brief.device_name }}</h3>
        <p><strong>由谁处理接线盒进水：</strong>{{ brief.handling }}</p>
        <p class="page-desc">{{ brief.reports.method }}</p>
        <p class="warn-text">{{ brief.reports.warning }}</p>
      </div>

      <ul class="guidance-list">
        <li v-for="(line, index) in brief.guidance" :key="index">{{ line }}</li>
      </ul>

      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th>工单</th><th>维修项目</th><th>派修单</th><th>工单状态</th>
            <th>处理班组</th><th>领工许可</th><th>安全隔离</th><th>完工回执</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in brief.items" :key="item['工单号']" :data-testid="`brief-order-${item.id}`">
            <td>{{ item['工单号'] }}</td>
            <td>{{ item['维修项目'] }}{{ item['要求隔离'] ? '（需隔离）' : '' }}</td>
            <td>{{ item['派修单号'] }}</td>
            <td :data-status="item['工单状态']">{{ item['工单状态'] }}</td>
            <td>{{ item.handling_crew || '待领工' }}{{ item.handler_person ? ` / ${item.handler_person}` : '' }}</td>
            <td>{{ item.permit_no || '未领工' }}</td>
            <td>
              {{ item.isolation_signed ? item.isolation_no : '未隔离' }}
              <button
                v-if="item['要求隔离'] && !item.isolation_signed"
                class="link"
                type="button"
                :data-testid="`isolation-${item.id}`"
                @click="signIsolationFor(item)"
              >
                签认隔离
              </button>
            </td>
            <td>{{ item.receipt_no || '未回执' }}</td>
            <td class="row-actions">
              <button
                v-if="!item.permit_no && item['工单状态'] !== '已复核'"
                class="link"
                type="button"
                :data-testid="`permit-${item.id}`"
                @click="claimFor(item)"
              >
                办理领工
              </button>
              <button
                v-if="item.permit_no && !item.receipt_no && item['工单状态'] !== '已复核'"
                class="link"
                type="button"
                :data-testid="`complete-${item.id}`"
                @click="completeFor(item)"
              >
                提交回执
              </button>
              <span v-if="item.receipt_no" class="ok-reason">已回执</span>
            </td>
          </tr>
          <tr v-if="!brief.items.length">
            <td colspan="9" class="empty-state">该设备暂无巡塘维修派单</td>
          </tr>
        </tbody>
      </table></div>

      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">本设备有效隔离</span>
          <strong class="stat-value">{{ brief.isolation?.['隔离号'] || '—' }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">隔离签认班组</span>
          <strong class="stat-value" style="font-size:16px">{{ brief.isolation?.['施工班组'] || '—' }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">维修待办</span>
          <strong class="stat-value" style="font-size:16px">
            {{ brief.items.map((item) => item.maint_todo_no).filter(Boolean).join('、') || '—' }}
          </strong>
        </article>
      </div>

      <p class="page-desc">结果上报：{{ brief.reports.ingress_owner || '维修班组' }} 在工单
        {{ brief.reports.ingress_work_order || '—' }} 提交回执，巡塘员在进水异常项填写独立核实记录后复核。</p>
    </template>

    <footer class="page-foot">
      <span v-if="actionMessage" data-testid="action-message">{{ actionMessage }}</span>
      <span v-if="actionError" class="error-text" data-testid="action-error">{{ actionError }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  claimPermit,
  completeWorkOrder,
  loadDeviceBrief,
  signIsolation,
} from '@/api/backend-service'
import type { DeviceBrief, WorkOrderBriefItem } from '@/data/types'

const props = defineProps<{ device?: string }>()

const deviceInput = ref(props.device ?? 'E8')
const brief = ref<DeviceBrief | null>(null)
const loading = ref(false)
const errorMessage = ref('')
const actionMessage = ref('')
const actionError = ref('')

async function reload() {
  loading.value = true
  errorMessage.value = ''
  actionError.value = ''
  try {
    brief.value = await loadDeviceBrief(deviceInput.value.trim() || 'E8')
    if (!brief.value.ok) {
      errorMessage.value = brief.value.message ?? '未找到该设备的维修派单'
      brief.value = null
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '设备维修说明读取失败'
    brief.value = null
  } finally {
    loading.value = false
  }
}

async function runAction(task: () => Promise<{ ok: boolean; message: string }>) {
  actionMessage.value = ''
  actionError.value = ''
  try {
    const result = await task()
    if (!result.ok) throw new Error(result.message)
    actionMessage.value = result.message
    await reload()
  } catch (error) {
    actionError.value = error instanceof Error ? error.message : '操作失败'
  }
}

function claimFor(item: WorkOrderBriefItem) {
  // 由当前设备说明指派的代理班组签领；跳闸维修人已到场且具备隔离资格。
  void runAction(() => claimPermit(item.id, {
    crew: brief.value?.reports.ingress_owner || '',
    person: brief.value?.reports.ingress_person || '',
    isolate: true,
  }))
}

function signIsolationFor(item: WorkOrderBriefItem) {
  void runAction(() => signIsolation(item.id, {
    crew: brief.value?.reports.ingress_owner || '',
    person: brief.value?.reports.ingress_person || '',
  }))
}

function completeFor(item: WorkOrderBriefItem) {
  void runAction(() => completeWorkOrder(item.id, {
    crew: brief.value?.reports.ingress_owner || '',
    person: brief.value?.reports.ingress_person || '',
  }))
}

onMounted(reload)
</script>

<style scoped>
.inline-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.inline-field input { padding: 8px 10px; border: 1px solid var(--border); border-radius: 6px; width: 120px; }
.brief-summary { background: #fff; border: 1px solid var(--border); border-left: 4px solid var(--brand); border-radius: 8px; padding: 14px 16px; margin-bottom: 12px; }
.brief-summary h3 { margin: 0 0 8px; }
.warn-text { color: #b45309; font-size: 13px; }
.guidance-list { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 12px 18px 12px 30px; margin: 0 0 14px; font-size: 13px; line-height: 1.9; }
.ok-reason { color: #2f7a4f; font-size: 12px; }
</style>
