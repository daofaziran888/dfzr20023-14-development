<template>
  <section class="page" data-module="patrol_dispatch">
    <header class="page-head">
      <div>
        <h2>巡塘集中派修</h2>
        <p class="page-desc">
          按当班巡塘记录的异常现象多选设备异常，批量生成巡塘维修派单；维修按设备办理，巡塘按异常逐项复核。
        </p>
      </div>
      <div class="page-actions">
        <label class="inline-field">
          <span>施工班组</span>
          <select v-model="crew" data-testid="dispatch-crew">
            <option value="">按设备自动分配</option>
            <option v-for="name in crewOptions" :key="name" :value="name">{{ name }}</option>
          </select>
        </label>
        <button
          class="btn primary"
          data-testid="dispatch-selected"
          type="button"
          :disabled="!selectedIds.length || dispatching"
          @click="dispatchSelected"
        >
          {{ dispatching ? '派修中…' : `批量派修（${selectedIds.length}）` }}
        </button>
        <button class="btn" data-testid="reload" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <p v-if="loading" class="page-desc" role="status">正在读取巡塘异常…</p>
    <p v-else-if="loadError" class="error-text" role="alert">{{ loadError }}</p>
    <p v-if="lastMessage" class="dispatch-result" :class="{ 'is-warn': lastPartial }" data-testid="dispatch-result">
      {{ lastMessage }}
    </p>

    <article v-for="group in groups" :key="group.patrol_id" class="dispatch-group" :data-patrol="group.patrol_id">
      <div class="dispatch-group-head">
        <div>
          <h3>{{ group['巡塘日期'] }} {{ group['巡塘区域'] }} 巡塘记录 #{{ group.patrol_id }}</h3>
          <p class="page-desc">
            巡塘员 {{ group['巡塘员'] || '—' }} · 共 {{ group.total }} 项异常 · 可派修 {{ group.dispatchable_count }} 项
          </p>
        </div>
        <button
          class="btn"
          type="button"
          :data-testid="'select-all-' + group.patrol_id"
          @click="selectAll(group)"
        >
          全选可派修项
        </button>
      </div>

      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th><input type="checkbox" :checked="allGroupSelected(group)" @change="toggleAll(group)" /></th>
            <th>异常项</th>
            <th>设备</th>
            <th>类别</th>
            <th>派修状态</th>
            <th>是否在途</th>
            <th>复核</th>
            <th>说明 / 操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="item in group.anomalies"
            :key="String(item.id ?? item['来源异常序号'])"
            :data-testid="`anomaly-${item.id ?? 'new-' + item['来源异常序号']}`"
            :data-in-flight="item.in_flight ? 'yes' : 'no'"
          >
            <td>
              <input
                type="checkbox"
                :data-testid="`select-${item.id ?? 'new-' + item['来源异常序号']}`"
                :disabled="!item.can_dispatch"
                :checked="selectedIds.includes(Number(item.id))"
                @change="toggleSelect(item)"
              />
            </td>
            <td>{{ item['异常现象'] }}</td>
            <td>{{ item['设备名称'] || item['设备编号'] || '—' }}</td>
            <td>{{ item['异常类别'] }}{{ item.requires_isolation ? ' · 需隔离' : '' }}</td>
            <td :data-status="item['派修状态']">{{ item['派修状态'] }}</td>
            <td>{{ item.in_flight ? `在途 ${item.in_flight_order}` : '无在途维修' }}</td>
            <td>{{ item['复核状态'] }}</td>
            <td class="row-actions">
              <span v-if="item.blocked_reason" class="blocked-reason">{{ item.blocked_reason }}</span>
              <template v-else>
                <span class="ok-reason">可派修</span>
                <button class="link" type="button" @click="dispatchOne(group, item)">派修此项</button>
              </template>
              <button
                v-if="item.id && item['复核状态'] !== '已复核' && item['派修状态'] !== '待派修'"
                class="link"
                type="button"
                :data-testid="`recheck-${item.id}`"
                @click="openRecheck(item)"
              >
                逐项复核
              </button>
            </td>
          </tr>
          <tr v-if="!group.anomalies.length">
            <td colspan="8" class="empty-state">该巡塘记录没有需要派修的设备异常</td>
          </tr>
        </tbody>
      </table></div>
    </article>

    <p v-if="!loading && !groups.length" class="empty-state">暂无待派修的巡塘记录</p>

    <div v-if="recheckTarget" class="modal-backdrop" data-testid="recheck-modal">
      <form class="modal" @submit.prevent="submitRecheck">
        <h3>逐项复核：{{ recheckTarget['异常现象'] }}</h3>
        <p class="page-desc">
          本项必须凭自身完工回执复核，同一设备其他维修项目的回执不能用于结掉本项。
        </p>
        <label class="create-field">
          <span>独立核实记录</span>
          <textarea
            v-model="recheckRecord"
            data-testid="recheck-record"
            rows="3"
            placeholder="例如：接线盒已干燥、更换密封圈，绝缘测试合格"
          />
        </label>
        <label class="create-field">
          <span>复核人</span>
          <input v-model="recheckOperator" data-testid="recheck-operator" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="recheckTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-recheck" type="submit" :disabled="!recheckRecord.trim()">
            提交复核
          </button>
        </div>
        <p v-if="recheckError" class="error-text">{{ recheckError }}</p>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ totalItems }} 项巡塘异常，{{ totalDispatchable }} 项可派修</span>
      <span v-if="errorMessage" class="error-text" data-testid="error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  dispatchAnomalies,
  loadDeviceBrief,
  loadDispatchBoard,
  recheckAnomaly,
} from '@/api/backend-service'
import type { DeviceBrief, PatrolAnomaly, PatrolDispatchGroup } from '@/data/types'

const route = useRoute()
// 从巡塘记录列表跳进来时只聚焦该条记录；否则展示全部待派修记录。
const focusPatrolId = Number(route.query.patrol ?? '') || undefined
const groups = ref<PatrolDispatchGroup[]>([])
const selectedIds = ref<number[]>([])
const loading = ref(true)
const loadError = ref('')
const errorMessage = ref('')
const lastMessage = ref('')
const lastPartial = ref(false)
const dispatching = ref(false)
const crew = ref('')
const crewOptions = ref<string[]>([])

const totalItems = computed(() => groups.value.reduce((sum, group) => sum + group.total, 0))
const totalDispatchable = computed(() =>
  groups.value.reduce((sum, group) => sum + group.dispatchable_count, 0),
)

const recheckTarget = ref<PatrolAnomaly | null>(null)
const recheckRecord = ref('')
const recheckOperator = ref('黄志强')
const recheckError = ref('')

function toggleSelect(item: PatrolAnomaly) {
  if (item.id === null) return
  const id = Number(item.id)
  selectedIds.value = selectedIds.value.includes(id)
    ? selectedIds.value.filter((value) => value !== id)
    : [...selectedIds.value, id]
}

function allGroupSelected(group: PatrolDispatchGroup) {
  const ids = group.anomalies.filter((item) => item.can_dispatch && item.id !== null).map((item) => Number(item.id))
  return ids.length > 0 && ids.every((id) => selectedIds.value.includes(id))
}

function toggleAll(group: PatrolDispatchGroup) {
  const ids = group.anomalies.filter((item) => item.can_dispatch && item.id !== null).map((item) => Number(item.id))
  const already = allGroupSelected(group)
  selectedIds.value = already
    ? selectedIds.value.filter((id) => !ids.includes(id))
    : Array.from(new Set([...selectedIds.value, ...ids]))
}

function selectAll(group: PatrolDispatchGroup) {
  const ids = group.anomalies.filter((item) => item.can_dispatch && item.id !== null).map((item) => Number(item.id))
  selectedIds.value = Array.from(new Set([...selectedIds.value, ...ids]))
}

/** 幂等键：同一次点击重试时复用，断线重试不会重复建单。 */
function newDispatchKey() {
  const random = Math.random().toString(36).slice(2, 8)
  return `dispatch-${Date.now()}-${random}`
}

async function dispatchSelected() {
  const group = groups.value.find((entry) =>
    entry.anomalies.some((item) => item.id !== null && selectedIds.value.includes(Number(item.id))),
  )
  if (!group) return
  const ids = group.anomalies
    .filter((item) => item.id !== null && selectedIds.value.includes(Number(item.id)))
    .map((item) => Number(item.id))
  await dispatch(group, ids, newDispatchKey())
}

async function dispatchOne(group: PatrolDispatchGroup, item: PatrolAnomaly) {
  if (item.id === null) return
  await dispatch(group, [Number(item.id)], newDispatchKey())
}

async function dispatch(group: PatrolDispatchGroup, ids: number[], dispatchKey: string) {
  dispatching.value = true
  errorMessage.value = ''
  lastMessage.value = ''
  try {
    const result = await dispatchAnomalies({
      patrolId: group.patrol_id,
      anomalyIds: ids,
      dispatchKey,
      operator: '黄志强',
      crew: crew.value,
    })
    lastMessage.value = result.message
    lastPartial.value = result.partial
    if (result.success_count > 0) {
      selectedIds.value = selectedIds.value.filter((id) => !ids.includes(id))
    }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '批量派修失败'
  } finally {
    dispatching.value = false
  }
}

function openRecheck(item: PatrolAnomaly) {
  recheckTarget.value = item
  recheckRecord.value = ''
  recheckError.value = ''
}

async function submitRecheck() {
  if (!recheckTarget.value?.id) return
  recheckError.value = ''
  try {
    const result = await recheckAnomaly(Number(recheckTarget.value.id), {
      record: recheckRecord.value.trim(),
      operator: recheckOperator.value,
    })
    if (!result.ok) throw new Error(result.message)
    recheckTarget.value = null
    lastMessage.value = result.message
    await reload()
  } catch (error) {
    recheckError.value = error instanceof Error ? error.message : '复核失败'
  }
}

async function loadCrews() {
  // 维修页面按设备给出班组；派修页取 E8/E9 两份说明合并去重。
  const names = new Set<string>()
  for (const device of ['E8', 'E9']) {
    try {
      const brief: DeviceBrief = await loadDeviceBrief(device)
      for (const member of brief.crew ?? []) names.add(member['班组名称'])
    } catch {
      // 说明不可读时不影响派修主流程
    }
  }
  crewOptions.value = Array.from(names)
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  loading.value = true
  loadError.value = ''
  try {
    const board = await loadDispatchBoard(focusPatrolId)
    if (current !== requestNumber) return
    groups.value = board.groups
  } catch (error) {
    if (current === requestNumber) {
      loadError.value = error instanceof Error ? error.message : '巡塘派修数据读取失败'
    }
  } finally {
    if (current === requestNumber) loading.value = false
  }
}

onMounted(async () => {
  await loadCrews()
  await reload()
})
</script>

<style scoped>
.inline-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.inline-field select { padding: 8px 10px; border: 1px solid var(--border); border-radius: 6px; }
.dispatch-group { margin: 18px 0; }
.dispatch-group-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.dispatch-group-head h3 { margin: 0 0 4px; font-size: 16px; }
.dispatch-result { background: #eef5e8; border: 1px solid #b9d3a8; border-radius: 8px; padding: 10px 12px; font-size: 13px; }
.dispatch-result.is-warn { background: #fdf3e4; border-color: #e8c48f; }
.blocked-reason { color: #b42318; font-size: 12px; }
.ok-reason { color: #2f7a4f; font-size: 12px; }
textarea { width: 100%; font: inherit; border: 1px solid var(--border); border-radius: 6px; padding: 8px; }
</style>
