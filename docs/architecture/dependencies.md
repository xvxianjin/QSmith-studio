# 依赖方向与反向禁止

## 允许的主方向

当前结构中，依赖只能从入口和装配层流向领域层：

```text
main.py（启动入口）
    ↓
qsmith/app/（装配）
    ↓
runtime / storage / curriculum / questions / ingestion / papers / rendering / exchange / ai
    ↓
路径、版本、通用数据结构等基础能力
```

`qsmith/` 各领域模块可以依赖标准库、第三方库和 `qsmith` 内的基础模块；`scripts/` 可以调用 `qsmith` 的领域能力，但不能把业务实现搬回脚本。`static/` 是独立前端，不参与 Python 包依赖。

Windows 桌面宿主（`desktop/` 下的 C# 源码）也不属于 Python 包依赖图，只通过 JSON-lines 协议调用 `scripts/desktop_service.py`；边车与 `scripts/local_lifecycle.py` 不导入业务模块，`qsmith/runtime/release_policy.py` 只依赖标准库并允许被更新器扁平复制。`scripts/build_desktop_host.py` 只由发布构建延迟导入，不进入便携包。

## 明确禁止的反向依赖

治理检查把下面几类判为明确违规：

| 方向 | 级别 | 原因 |
|---|---|---|
| `qsmith` → `main` | high | 领域模块不能反向依赖 FastAPI 入口 |
| `qsmith` → `scripts.*` | high | 运行时不能依赖运维、迁移或构建脚本 |
| `qsmith.*` → `qsmith.app` | high | 领域模块不能反向依赖装配层 |
| 顶层导入形成的循环 | high | 循环会让导入顺序、测试隔离和打包边界变脆 |

`scripts` → `main` 记为 **medium** 的 `reverse-dependency-candidate`，需要逐项复核，不能直接当成已确认的架构违规。当前工作树没有这类 finding；新增时必须单独说明用途。

## 检查的边界

- 循环只按**模块顶层导入**计算。函数内部的延迟导入仍会记录依赖，但不直接判成循环，避免把运行时的按需导入误报成结构环。
- 动态导入（`importlib`、`__import__` 等）只报 `dynamic-import` 的 info，表示“未静态验证”，不能写成“已验证无依赖”。
- 静态分析能证明导入关系，不能证明运行时一定走到哪条分支；高风险重构仍要配合测试和实际启动。

## 前端依赖

前端继续由 `static/index.html` 按顺序加载本地经典脚本，不引入 Webpack、Vite 或 Node 构建链。`static/js/desktop.js` 是唯一的桌面宿主适配层，在 `api.js` 之后、业务脚本之前加载；业务脚本只通过 `window.QSmithDesktop` / `window.QSmithAuth` 使用桌面和认证能力。脚本的加载顺序、全局对象关系和 JavaScript 兼容性要求见 [static/README.md](../../static/README.md) 的模块维护约束；治理检查会扫描静态脚本中的构建系统痕迹和正则后行断言，但不会替代浏览器回归。

检查命令和严重级别见[治理检查用法](governance.md)。迁移模块时，先读[模块职责与分包](modules.md)。
