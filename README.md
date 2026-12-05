# 海洋牧场监测管理平台

养殖企业登记养殖区、记录水质检测与投喂数据，追踪鱼苗投放到收获的全周期。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 养殖区登记 | `aquafarm` | 养殖区 | 海域编号、养殖品种、投放密度 |
| 水质检测 | `water_test` | 水质记录 | 监测点位、pH值、溶解氧 |
| 投喂记录 | `feed_log` | 投喂批次 | 饲料类型、投喂量、投喂时间 |
| 鱼苗投放 | `fry_batch` | 鱼苗批次 | 鱼苗品种、投放数量、来源苗场 |
| 收获批次 | `harvest` | 收获批次 | 收获日期、养殖区、出塘规格 |
| 设备维护 | `equip_maint` | 养殖设备 | 设备名称、安装位置、型号 |
| 疫病防治 | `disease_ctrl` | 防治记录 | 养殖区、病症描述、用药名称 |
| 环境观测 | `env_observe` | 环境数据 | 观测日期、气温、海风等级 |
| 人员排班 | `schedule` | 值班记录 | 值班日期、值班人员、负责区域 |
| 销售合同 | `sale_contract` | 销售合同 | 合同编号、收购商、品种 |
| 船只调度 | `ship_schedule` | 作业船只 | 船名、船号、作业类型 |
| 环境评估 | `env_assess` | 评估报告 | 评估日期、评估区域、评估指标 |
| 溯源链 | `trace_link` | 溯源码 | 产品批次、溯源码、养殖区 |
| 巡塘记录 | `patrol` | 巡塘日志 | 巡塘日期、巡塘区域、异常现象 |
| 饲料采购 | `feed_purchase` | 采购记录 | 采购日期、供应商、饲料类型 |
| 质量检测 | `quality` | 质检报告 | 检测日期、检测批次、检测项目 |
| 证照管理 | `certificate` | 资质证照 | 证照名称、发证机关、有效期 |
| 亲本管理 | `parent_fish` | 亲本档案 | 亲本编号、品种、来源 |
| 成本核算 | `cost_calc` | 成本科目 | 科目名称、费用类型、金额 |
| 合规检查 | `audit_check` | 检查记录 | 检查日期、检查部门、检查内容 |

### 巡塘异常集中派修

巡塘记录里的「异常现象」按 `；` 拆成独立的异常项（`patrol_anomaly`）。
同一设备可以有多个异常来源（例如 E8 跳闸与 E8 接线盒进水各自成项），派修以异常项为单位，
维修工单（`work_order`）以设备办理，绝不因为两笔来源都指向 E8 就合并或抹掉原巡塘记录。

| 模块 | 目录 | 业务对象 | 说明 |
| --- | --- | --- | --- |
| 巡塘异常项 | `patrol_anomaly` | 可派修单元 | 每项记录派修单、工单、复核状态 |
| 维修工单 | `work_order` | 维修工单 | 按设备办理，关联唯一异常来源 |
| 领工许可 | `work_permit` | 领工许可 | 同一工单同一时刻只有一张有效许可 |
| 安全隔离 | `equipment_isolation` | 隔离签认 | 设备 + 隔离部位唯一，同一接线盒只签一次 |
| 完工回执 | `completion_receipt` | 完工回执 | 每项维修单独回执，不能跨异常复用 |
| 维修待办 | `maint_todo` | 维修待办 | 派修结果同步到此，按设备跟踪到完成 |
| 施工班组 | `crew` | 施工班组 | 到场状态、负责设备与隔离资格 |
| 派修批次 | `dispatch_batch` | 幂等批次 | 同一 `dispatch_key` 重试返回原结果 |

界面：`/patrol_dispatch`（巡塘集中派修）与 `/equip_maint/brief`（设备维修处置）。
关键接口：

```text
GET  /api/patrol/dispatchable?date=YYYY-MM-DD     可派修异常项与在途标记
POST /api/patrol/dispatch                         { patrol_id, anomaly_ids[], dispatch_key }
POST /api/work_order/{id}/permit                  领工许可（同工单只发一份）
POST /api/work_order/{id}/isolation               安全隔离（设备唯一签认）
POST /api/work_order/{id}/complete                完工回执（按工单独立）
POST /api/patrol/anomalies/{id}/recheck           巡塘逐项复核（须独立核实记录）
GET  /api/equip_maint/{设备}/brief                维修页面处置说明与上报路径
```

业务规则：

- 同一原异常已有在途工单时拒绝重复派单，其余异常项照常派修（部分成功会明确返回）。
- 派修用 `dispatch_key` 幂等，断线重试保留第一次结果。
- 接线盒进水须先完成安全隔离才能领工；跳闸维修人已到场且具备隔离资格时可签领，也可由另一支具备资格的维修队领取。
- 同一设备接线盒隔离只能签认一次；跳闸与进水须分别取得完工回执。
- 巡塘复核必须凭本项自身回执并填写独立核实记录，跳闸回执不能结掉进水。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
