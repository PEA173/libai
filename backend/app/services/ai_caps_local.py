"""ai-caps 域的本地实现直连点（B6）。

`AI_CAPS` 就是唯一实现 `AICapsService`：本文件不复制任何一条业务逻辑
（版本控制 / 评测 / 发布回滚 / 审计的分支全在 `services/prompt_versioning.py` 与
`services/prompt_evaluation.py`，`AICapsService.__init__` 只是把这两个模块挂成
`versioning` / `evaluation` 两个属性）。

B6 之前 api/prompt_ops.py 的 18 个调用点都经过一层 _caps() 包装：
它先问内核、未 boot 时回退本地 AICapsService()——也就是说这 18 处
**一直在跑本地实现**，内核分支从未被走到。B6 起调用点直连本模块，Step 5（T-290）
又删掉了那个询问点：ai-caps 的行为与任何内核状态无关。

为什么是**类**而不是实例：调用点原来的未 boot 分支是 `return AICapsService()`，
每次都现构一个新实例；`AICapsService` 无状态，这里保持同一语义（`AI_CAPS()`）。
构造失败（`prompt_versioning` / `prompt_evaluation` 的 import 炸掉）仍由
`api/prompt_ops.py::_caps_local()` 转成中性 503，绝不外泄堆栈。

Step 5（T-290）之后本文件就是 ai-caps 域唯一入口；T-250 的中性 503 止血断言现在挂在
api/prompt_ops.py::_caps_local() 上（注入点改成 ai_caps_local 本身）。"""
from __future__ import annotations

from app.services.domain_services import AICapsService

#: ai-caps 域唯一实现（类本身：`AICapsService` 无状态，每次调用现构实例）。
AI_CAPS = AICapsService

__all__ = ["AI_CAPS", "AICapsService"]
