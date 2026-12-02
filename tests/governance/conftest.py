"""治理测试的局部环境。

这里只把仓库根加入 ``sys.path``，不导入 ``main``、不建产品数据库 fixture。
祖先 ``tests/conftest.py`` 的屏蔽由命令行 ``--confcutdir=tests/governance`` 完成，
本文件无法也不声称能阻止它加载。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 根 tests/conftest.py 会导入 main 并替换数据库引擎；本套件要求独立运行，
# 全量收集时统一标记跳过，避免把“被祖先 fixture 污染”误判为治理测试失败。
POLLUTED_BY_ROOT_CONFTEST = "main" in sys.modules or "qsmith.storage.database" in sys.modules


def pytest_collection_modifyitems(config, items):
    if not POLLUTED_BY_ROOT_CONFTEST:
        return
    here = Path(__file__).resolve().parent
    marker = pytest.mark.skip(
        reason="治理测试须用 --confcutdir=tests/governance 独立运行，当前已被祖先 conftest 加载"
    )
    for item in items:
        if here in Path(item.path).resolve().parents:
            item.add_marker(marker)
