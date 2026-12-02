"""guard 域的本地实现直连点（B4）。

`GUARDS` 就是唯一实现 `GuardService`：6 个 staticmethod 全部薄转发到
`app.services.guards` 下的真实规则实现，本文件不复制任何一条业务规则
（规则、评分、报告结构仍在 `guards/guard_registry.py` 与 `guards/*_guard.py`）。

B4 之前调用点写的是 `_svc.run_guards if _svc is not None else run_guards`，
`_svc` 来自内核 `guards` 服务、内核未 boot 时恒为 `None`。B4 起调用点直接
`from app.services.guards_local import GUARDS`：guard 行为与内核 boot 与否无关。

Step 5（T-290）之后 guards 域一个 getter 都不剩：本文件就是 guard 域唯一入口。
"""
from __future__ import annotations

from app.services.domain_services import GuardService

#: guard 域唯一实现（类本身：6 个方法全 staticmethod，可直接在类上调用）。
GUARDS = GuardService

__all__ = ["GUARDS", "GuardService"]
