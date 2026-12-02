"""只读仓库治理检查。

本包只读取文件与 Git 元数据，不导入 ``main``、不连接数据库、不写仓库。
入口为 ``python -m scripts.governance.check``。
"""

from __future__ import annotations

from dataclasses import dataclass

SEVERITIES = ("error", "high", "medium", "info")


@dataclass(frozen=True)
class Finding:
    """一条检查结果。``path`` 相对仓库根，``line`` 从 1 开始。"""

    path: str
    line: int
    severity: str
    category: str
    message: str
