# Character Asset Validation Pipeline

独立的 PySide6 桌面工具，用于管理角色资产清单、批量调用 Blender 验证并导出 JSON 报告。权重扫描和姿势评分直接沿用 [Blender Skin Deformation Validator](validators/skin_deformation.py) 的分析函数，原工具的 MIT 许可随代码保留。

## 快速开始

需要 Python 3.10+、PySide6 和本机安装的 Blender。当前流程使用 Blender 4.0.2 验证。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

1. 用 **Configure Blender** 指向 Blender 可执行文件。
2. 用 **Import Assets** 添加一个或多个 `.blend` 文件。桌面端会记住资产路径和 Blender 配置。选中条目后可用 **Remove Selected** 从清单移除。
3. 勾选需要的规则，点击 **Validate All**。工具按顺序在独立 Blender 后台进程中检查清单中的每个资产。单个资产打不开时，批次会记录错误并继续。
4. 在 **Validation Results** 选择一行查看顶点索引等详情，使用 **Export JSON Report** 导出整个批次。

## 检查范围

每个文件以保存时的活动视图层为检查范围，源文件只读。变形检查比较静止状态与保存帧的姿势，沿用原工具的 0.20 阈值。

| 规则 | 检查内容 |
| --- | --- |
| Skin Weights | 未赋权顶点、权重和偏差、过多有效骨骼影响和微小残余权重 |
| Deformation | 保存帧的变形问题评分、超过阈值的顶点及各评分模式峰值 |
| Geometry | 网格是否存在、是否有顶点和面，以及对应数量 |
| Skeleton | 骨架、变形骨及网格与骨架的绑定情况 |
| Naming Convention | 网格和骨架对象名可使用 ASCII 字母、数字和下划线，首字符不能是数字 |

报告包含格式版本、运行时间、启用规则、各状态计数、每个资产的场景和帧、资产统计及逐条检查结果。检查状态包括 `PASS`、`WARN`、`FAIL`、`SKIP` 和 `ERROR`。未绑定的网格会跳过权重和变形两项。原算法要求求值后的网格保留顶点数量，数量发生变化时会记录跳过原因。

## 代码结构

- `app/main_window.py` 管理资产、批次队列和结果展示。
- `adapters/blender_adapter.py` 通过异步 QProcess 启动 Blender，并读取每次检查的临时 JSON。
- `validators/asset_inspector.py` 枚举 Blender 对象并运行规则，`validators/skin_deformation.py` 提供原有分析算法。
- `core/rules.py` 提供桌面端规则标识和名称，`core/report.py` 汇总并保存批次报告。

新增规则时，在 `core/rules.py` 添加标识和显示名称，在 Blender 检查程序里登记对应函数。规则输出可以携带对象名、状态、描述和结构化详情。
