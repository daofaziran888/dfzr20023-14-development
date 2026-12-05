"""巡塘派修相关模块的查询服务。

这 8 个模块由 PatrolDispatchService 承载业务动作，这里只提供标准列表/导出所需的
字段投影，避免通用工作台在缺少字段定义时无法展示派修链路。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class PatrolAnomalyService(BaseModuleService):
    MODULE = "patrol_anomaly"
    ENTITY = "巡塘异常项"
    LIST_FIELDS = ["巡塘日期", "设备编号", "设备名称", "异常现象", "异常类别",
                   "派修单号", "派修状态", "复核状态", "巡塘员"]
    REQUIRED_FIELDS = ["巡塘日期", "异常现象"]
    STATUS_ORDER = ["待派修", "已派修", "已复核"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class WorkOrderService(BaseModuleService):
    MODULE = "work_order"
    ENTITY = "维修工单"
    LIST_FIELDS = ["工单号", "设备编号", "设备名称", "维修项目", "派修单号",
                   "施工班组", "工单状态", "完工回执"]
    REQUIRED_FIELDS = ["工单号", "设备编号"]
    STATUS_ORDER = ["待隔离", "待领工", "维修中", "已完工", "已复核"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class WorkPermitService(BaseModuleService):
    MODULE = "work_permit"
    ENTITY = "领工许可"
    LIST_FIELDS = ["许可号", "工单号", "设备编号", "维修项目", "施工班组",
                   "领工人", "领工状态", "备注"]
    REQUIRED_FIELDS = ["许可号", "工单号"]
    STATUS_ORDER = ["有效", "已失效"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class MaintTodoService(BaseModuleService):
    MODULE = "maint_todo"
    ENTITY = "维修待办"
    LIST_FIELDS = ["待办号", "设备编号", "设备名称", "事项", "关联工单",
                   "责任班组", "待办状态", "结果"]
    REQUIRED_FIELDS = ["待办号", "设备编号"]
    STATUS_ORDER = ["待领工", "处理中", "待复核", "已完成"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class CrewService(BaseModuleService):
    MODULE = "crew"
    ENTITY = "施工班组"
    LIST_FIELDS = ["班组名称", "班组类型", "负责人", "负责设备", "已到场",
                   "在办工单", "具备隔离资格", "资质"]
    REQUIRED_FIELDS = ["班组名称"]
    STATUS_ORDER = ["已确认", "已撤回"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class EquipmentIsolationService(BaseModuleService):
    MODULE = "equipment_isolation"
    ENTITY = "安全隔离签认"
    LIST_FIELDS = ["隔离号", "工单号", "设备编号", "隔离部位", "施工班组",
                   "签认人", "隔离状态", "备注"]
    REQUIRED_FIELDS = ["隔离号", "设备编号"]
    STATUS_ORDER = ["已隔离"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class CompletionReceiptService(BaseModuleService):
    MODULE = "completion_receipt"
    ENTITY = "完工回执"
    LIST_FIELDS = ["回执编号", "工单号", "设备编号", "维修项目", "施工班组",
                   "维修人员", "回执状态", "完工时间"]
    REQUIRED_FIELDS = ["回执编号", "工单号"]
    STATUS_ORDER = ["已回执"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class DispatchBatchService(BaseModuleService):
    MODULE = "dispatch_batch"
    ENTITY = "派修批次"
    LIST_FIELDS = ["dispatch_key", "巡塘记录ID", "操作人", "班组",
                   "success_count", "failed_count", "created_at"]
    REQUIRED_FIELDS = ["dispatch_key"]
    STATUS_ORDER = ["已确认"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
