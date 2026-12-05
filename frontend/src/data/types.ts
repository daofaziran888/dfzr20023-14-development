/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

/** 巡塘异常项：派修以异常为单位，同一设备可有多个独立来源。 */
export type PatrolAnomaly = {
  id: number | null
  '巡塘记录ID': number
  来源异常序号: number
  '巡塘日期': string
  '巡塘区域': string
  设备编号: string
  设备名称: string
  异常现象: string
  异常类别: string
  派修单号: string
  工单号: string
  派修状态: string
  复核状态: string
  复核记录: string
  要求隔离?: boolean
  dispatch_count?: number
  in_flight: boolean
  can_dispatch: boolean
  in_flight_order: string
  in_flight_status: string
  blocked_reason: string
  requires_isolation: boolean
  recheck_ready: boolean
  work_order_no?: string
}

export type PatrolDispatchGroup = {
  patrol_id: number
  '巡塘记录ID': number
  '巡塘日期': string
  '巡塘区域': string
  巡塘员: string
  status: string
  anomalies: PatrolAnomaly[]
  dispatchable_ids: number[]
  dispatchable_count: number
  total: number
}

export type PatrolDispatchBoard = {
  ok: boolean
  groups: PatrolDispatchGroup[]
  records: PatrolDispatchGroup[]
  items: PatrolAnomaly[]
  total: number
  dispatchable_count: number
}

export type DispatchItemResult = {
  ok: boolean
  anomaly_id: number | null
  anomaly_no?: number
  device?: string
  device_name?: string
  phenomenon?: string
  work_order_no?: string
  dispatch_no?: string
  status?: string
  requires_isolation?: boolean
  maint_todo_no?: string
  message: string
  reason?: string
}

export type DispatchBatchResult = {
  ok: boolean
  message: string
  dispatch_key: string
  patrol_id?: number
  items: DispatchItemResult[]
  results: DispatchItemResult[]
  success_count: number
  failed_count: number
  partial: boolean
  all_dispatched?: boolean
  replayed: boolean
}

export type WorkOrderBriefItem = {
  id: number
  工单号: string
  设备编号: string
  设备名称: string
  维修项目: string
  派修单号: string
  施工班组: string
  工单状态: string
  已到场: boolean
  安全隔离完成: boolean
  要求隔离: boolean
  完工回执: string
  handling_crew: string
  handler_person: string
  permit_no: string
  permit_status: string
  isolation_no: string
  isolation_signed: boolean
  receipt_no: string
  receipt_status: string
  maint_todo_no: string
}

export type DeviceBrief = {
  ok: boolean
  message?: string
  device: string
  device_name: string
  coexist: boolean
  handling: string
  guidance: string[]
  reports: {
    ingress_owner: string
    ingress_person: string
    ingress_work_order: string
    ingress_todo: string
    method: string
    warning: string
  }
  items: WorkOrderBriefItem[]
  work_orders: WorkOrderBriefItem[]
  isolation: Record<string, string> | null
  crew: { 班组名称: string; 负责人: string; 已到场: boolean; 具备隔离资格: boolean }[]
}
