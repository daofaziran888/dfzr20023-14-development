"""业务路由汇总：所有模块共用一套资源路由，外加跨模块与派修 API 路由。"""
from __future__ import annotations

from app.routers import resource
from app.routers import cross_module
from app.routers import patrol_dispatch

# Fixed派修路径必须先于资源路由注册：/api/patrol/dispatchable 不能被
# /api/{module}/{entry_id} 抢先匹配。
ROUTERS = [patrol_dispatch, resource, cross_module]

# Export resource router for backward compatibility
router = resource.router
