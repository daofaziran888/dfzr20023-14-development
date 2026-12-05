import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult, DeviceBrief, DispatchBatchResult, EntryRow, OverviewResult,
  PageResult, PatrolDispatchBoard,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ==================== 巡塘集中派修 ====================

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const result = (await response.json()) as T & { detail?: unknown }
  if (!response.ok) throw new Error(`接口返回 ${response.status}，操作未生效`)
  return result
}

export async function loadDispatchBoard(patrolId?: number): Promise<PatrolDispatchBoard> {
  const query = new URLSearchParams()
  if (patrolId !== undefined) query.set('patrol_id', String(patrolId))
  const suffix = query.toString() ? `?${query}` : ''
  const response = await request(`/api/patrol/dispatchable${suffix}`)
  if (!response.ok) throw new Error('巡塘派修数据读取失败')
  return (await response.json()) as PatrolDispatchBoard
}

export async function dispatchAnomalies(params: {
  patrolId: number
  anomalyIds: number[]
  dispatchKey: string
  operator?: string
  crew?: string
}): Promise<DispatchBatchResult> {
  return await postJson<DispatchBatchResult>('/api/patrol/dispatch', {
    patrol_id: params.patrolId,
    anomaly_ids: params.anomalyIds,
    dispatch_key: params.dispatchKey,
    operator: params.operator ?? '',
    crew: params.crew ?? '',
  })
}

export async function claimPermit(workOrderId: number, params: {
  crew: string
  person?: string
  onSite?: boolean
  qualified?: boolean
  isolate?: boolean
}): Promise<{ ok: boolean; message: string; permit?: Record<string, string> }> {
  return await postJson('/api/work_order/' + workOrderId + '/permit', {
    crew: params.crew,
    person: params.person ?? '',
    on_site: params.onSite,
    qualified: params.qualified,
    isolate: params.isolate ?? false,
  })
}

export async function signIsolation(workOrderId: number, params: {
  crew: string
  person?: string
}): Promise<{ ok: boolean; message: string }> {
  return await postJson('/api/work_order/' + workOrderId + '/isolation', {
    crew: params.crew,
    person: params.person ?? '',
  })
}

export async function completeWorkOrder(workOrderId: number, params: {
  person?: string
  crew?: string
  receiptNo?: string
}): Promise<{ ok: boolean; message: string }> {
  return await postJson('/api/work_order/' + workOrderId + '/complete', {
    person: params.person ?? '',
    crew: params.crew ?? '',
    receipt_no: params.receiptNo ?? '',
  })
}

export async function recheckAnomaly(anomalyId: number, params: {
  record: string
  operator?: string
  result?: string
}): Promise<{ ok: boolean; message: string }> {
  return await postJson('/api/patrol/anomalies/' + anomalyId + '/recheck', {
    record: params.record,
    operator: params.operator ?? '',
    result: params.result ?? '',
  })
}

export async function loadDeviceBrief(device: string): Promise<DeviceBrief> {
  const response = await request(`/api/equip_maint/${encodeURIComponent(device)}/brief`)
  if (!response.ok) throw new Error('设备维修说明读取失败')
  return (await response.json()) as DeviceBrief
}
