"""creative 域的本地实现直连点（B5 切片 1：memos / world_settings / foreshadowings）。

```CREATIVE``` 就是唯一实现 ```CreativeService```：本文件不复制任何一条业务逻辑
（SQL、world_model.db 同步、错误语义都还在 ```services/domain_services.py``` 的
```CreativeService``` 与其基类 ```services/creative_service.CreativeLongTailService``` 里）。

B5 之前调用点是「域服务解析点 + 非空判断 + else 内联 SQL」三段式：
```_svc``` 来自内核 ```creative``` 服务、内核未 boot 时恒为 ```None```。B5 起这三族的
调用点直接 ```from app.services.creative_local import CREATIVE```：服务行为与内核 boot 与否无关。

为什么是**实例**而不是类名：删除族 7 个方法（delete_memo / delete_world_setting /
delete_foreshadowing …）是继承自 CreativeLongTailService 的**实例方法**，类名直连会缺
self。这里持有一个无状态单例（该服务不持有任何实例状态）。

Step 5（T-290）之后那个解析点只剩恒 None 的本地空壳；S8（T-311）连空壳与
内联 SQL 回退一起删净 —— 本文件就是 creative 域唯一实现，所有族直连 CREATIVE，
不再有任何解析点，也不再问内核 boot 与否。"""
from __future__ import annotations

from app.services.domain_services import CreativeService

#: creative 域唯一实现实例（薄转发：14 个已直连方法全在 CreativeService 上）。
CREATIVE = CreativeService()

__all__ = ["CREATIVE", "CreativeService"]
