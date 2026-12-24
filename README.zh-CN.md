<div align="center">

# HKSOP-Layer

**供 AI 智能体使用的光学自动设计插件**

[English](README.md) · 简体中文

[![自动验证](https://github.com/ustcredapple-dotcom/HKSOP-Layer/actions/workflows/ci.yml/badge.svg)](https://github.com/ustcredapple-dotcom/HKSOP-Layer/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-stdio-166963)](plugins/hksop-optics/mcp.json)

[安装](#安装) · [数学语言](https://github.com/ustcredapple-dotcom/HKSOP-Language/blob/main/docs/README.zh-CN.md) · [运行一次设计](#运行一次设计) · [工具目录](#工具目录) · [器件库与规范](#器件库与规范) · [软件架构](#软件架构) · [验证范围](#验证范围)

</div>

[只用四个仓库重建套件 STEP](docs/kits.zh-CN.md)

给出输入光束、期望输出和约束，AI 提出候选光路。HKSOP 计算各支路的输出，求出同时满足目标的控制量，检查空间布局，再把失败原因和误差来源交给 AI 修改设计。

**只有输出矢量和机架 STEP 时，先用 [整机设计入口](docs/bench.zh-CN.md)。** 运行 `hksop bench outputs.hksop.json --frame frame.step --bundle review` 和 `hksop verify review`。打开 `review/index.html` 检查原件、交接、光学残差和几何限制，`review/view.html` 可离线查看整机、单路和抽装。

**搭建整机时统一登记所有实物工位。** Layer 保留合用的标准件，自动把其余工位交给 Creator，优先用原 LX7、AI21、L50 组合，读回模型并放回原位。运行 `hksop assemble docs/examples/assembly.json --bundle checked --render model` 和 `hksop verify checked --model model`。见[整机交接及三维回填](docs/assembly.zh-CN.md)和[单板算例](docs/adjustable-modules.zh-CN.md)。受阻模型只供复核。

![399 nm 光纤一分三的理想模型，三个支路各有独立调功器件](docs/optical-path.svg)

> **为什么需要三个调节自由度？** 把 100 mW 无损地分成三路，确定其中两路的功率后，第三路也随之确定。为了让任意一路调功时保持另外两路不变，示例在各支路加入可调衰减，并把弃光纳入功率账。此时工作点的功率雅可比矩阵达到秩 3。

**目标不变，也可能需要电动复准。** 先算漂移后能否找回原光轴，再锁住本轮修正，重放每个 shot。三路功率一起变，有时只需一个分光轴在运行中动作。[双镜复准与锁定反例](docs/operating-points.zh-CN.md#目标不变时怎样找回光轴) · [从物理目标推导调节方式](plugins/hksop-optics/hksop/standards/engineering/operation.md) · [四个实验点与保偏验算](docs/operating-points.zh-CN.md) · [20 篇冷原子博士论文对照](docs/cold-atom-optics.zh-CN.md)

**设计止于约定位置的光场。** 实验端提出光学指标，Layer 从验收面反推可用输入。锁住装调轴，按时序复验联合输出，落板后逐次复核同一件实物。样品对光的响应由实验端判断。参见[固定折转镜](docs/examples/standard-mirror.json)和[实际入射角与选型](plugins/hksop-optics/hksop/standards/engineering/aperture.md)。

## Layer 负责光路调度和工程规范

[四库分工与完整复现](docs/architecture.zh-CN.md) · [输入矢量、矩阵和约束](docs/examples/pair-design.json) · [联合对准规范](plugins/hksop-optics/hksop/standards/engineering/coupling.md) · [递归设计与覆盖范围](docs/relations.zh-CN.md)

[Language](https://github.com/ustcredapple-dotcom/HKSOP-Language) 解释映射与约束。[Library](https://github.com/ustcredapple-dotcom/HKSOP-Library) 提供器件事实。[Creator](https://github.com/ustcredapple-dotcom/HKSOP-Creator) 用一件 STEP 和一份映射交付新模块。Layer 负责连接、选型、求解调度、布局、工程校验和出图。[Planner](https://github.com/ustcredapple-dotcom/HKSOP-Planner) 独立提供空间与台面边界。

**功率可调和轴线可调分别验收。** 默认一分三布局在每个接收头前各设一对双轴镜。功率秩为 3，空间秩为 12。PBS 透射、反射和接收头摆放分别计入误差。缺预算时，联合对准保留 `unknown`。对比[共用一对的反例](docs/examples/shared-pair.json)与[共路镜只负责一路的修正例](docs/examples/reference-and-branches.json)。

## 安装

需要 Python 3.11 或更高版本。AI 模型由宿主提供，插件通过本机标准输入输出通信。安装时需要 Git。Python 依赖锁定至 Language 和 Library 的具体提交。实物投影和三维装配需要在宿主使用的 Python 环境中安装可选 CAD 依赖。

**Codex** · 在宿主调用的 `python3` 环境中安装引擎和固定版本的依赖，再添加插件。

```sh
python3 -m pip install "git+https://github.com/ustcredapple-dotcom/HKSOP-Layer.git"
codex plugin marketplace add ustcredapple-dotcom/HKSOP-Layer
codex plugin add hksop-optics@hksop
```

**其他 MCP 客户端** · 在虚拟环境中安装计算程序。

```sh
git clone https://github.com/ustcredapple-dotcom/HKSOP-Layer.git
cd HKSOP-Layer
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

把配置中的可执行文件改为安装后的绝对路径。Windows 对应 `.venv\Scripts\hksop.exe`。

```json
{
  "mcpServers": {
    "optics": {
      "command": "/absolute/path/to/.venv/bin/hksop",
      "args": ["mcp"]
    }
  }
}
```

## 运行一次设计

安装后，可以直接把这段需求交给 AI。

> 一根 399 nm 光纤输入，功率 100 mW。输出到三根光纤，每路至少 20 mW，可独立调功。三个耦合头同向，后两个相距 100 mm，面包板不超过 450 × 350 mm。请列出功率损耗、约束冲突及仍需验证的条件。

也可以在已激活的虚拟环境中直接复算。每次导出请使用新目录。

```sh
hksop propose --example fiber --bundle review
hksop verify review
```

先看 `logic.svg` 的光路拓扑。提案同时包含估算占位的 `board.svg`、候选清单、原始输入、计算结果与复算清单。

## 从光路逻辑到装配验收

| 阶段 | 交付内容 |
| --- | --- |
| **01 · 光路逻辑图** | 从映射图生成拓扑、端口和器件复用关系，计算指定工作点 |
| **02 · 实物俯视图** | 将器件库的套件 STEP 投影到指定面包板上，标明孔阵、光轴与传播路径 |
| **03 · 三维建模与验证** | 导出带名称的 STEP 总装和离线三维查看器，回读实体，检查干涉与挡光 |

在仓库根目录激活虚拟环境后运行。第一条命令无需 CAD 数据。

```sh
hksop realize --example relay --through logic --bundle schematic
python -m pip install '.[cad]'
hksop attach-library /absolute/path/to/HKSOP-Library
hksop realize --example relay --bundle assembly
```

打开 `assembly/index.html` 按阶段查看结果。[双透镜示例](plugins/hksop-optics/hksop/realization/relay.json)使用指定版本的 `new-lens-filter` 套件，真实 CAD 由本地库提供。缺少证据返回 `unknown`，明确违反约束返回 `fail`，已完成的图和原因都会保留。自定义光路见[输入约定与验收范围](plugins/hksop-optics/hksop/standards/realization.md)。双透镜示例用于演示验收。即使光轴完全对齐，程序仍会报告检测到的压圈与镜片重叠。

| 可运行的设计问题 | 检查什么 | 预期结果 |
| --- | --- | --- |
| [光纤一分三](plugins/hksop-optics/hksop/examples/fiber.json) · `propose` | 功率守恒和独立调节 | 各路约 26.67 mW，合计弃光 20 mW，控制秩为 3 |
| [差动转向](plugins/hksop-optics/hksop/examples/steering.json) · `search` | AI 提供的两种新拓扑 | 排除分光前共用一面转向镜的结构。取 4 µrad 联动设定，两路分别偏转 +8 和 −8 µrad |
| [锁定误差](plugins/hksop-optics/hksop/examples/drift.json) · `diagnose` | 传播 230 mm 后能否达标 | 镜面角漂移 ±5 µrad 引起 ±2.3 µm 位置偏差，超过 ±0.5 µm 容差 |
| [双程 AOM](plugins/hksop-optics/hksop/examples/double_pass.json) · `tune` | 同一驱动两次衍射，扫频时保持功率与指向 | 合成标定下，+150 至 +170 MHz 内任意频移均能配合 10–40 mW 输出 |

**如何判断结果。** 第一个例子假设光学元件理想、耦合效率为 100%。固定这组调节角时，各路输出耦合效率至少要达到 75% 才能交付 20 mW。名义工作点通过，整体可行性仍为 `unknown`。以上结果均未放行制造。

运行 `hksop tune --example double_pass`，可在 `mapping.fields` 下查看原有 `O.power` 和 `O.freqShift` 的可调性、控制来源与范围。示例中 81 mW 只在部分频移下可达，全频段共同上限为 49 mW。计算采用理想回返和合成标定。详见[推导与复核方法](plugins/hksop-optics/skills/optical-design/references/tuning.md)。

## 什么时候换 2 英寸镜片？

每次入射都要求**投影有效直径严格大于当地光斑直径的 1.5 倍**。光斑取 1/e² 强度直径。Layer 根据传播后的 q 参数、实际入射角和偏心逐面检查。有截光预算时取更严条件。

以 532 nm、45° 入射的反射镜为例，目录筛选给出以下结果。

| 光斑直径 | 单面截光上限 | 入选型号 |
| --- | --- | --- |
| 10 mm | 仅几何要求 | BDM1-A · 1 英寸 |
| 10 mm | 0.1% | BDM2-A · 2 英寸 |
| 20 mm | 仅几何要求 | BDM2-A · 2 英寸 |
| 20 mm | 0.1% | 无已证实合格的型号 |

```sh
echo '{"kind":"mirror","wavelength_nm":532,"aperture":{"radius_mm":5,"incidence_deg":45,"max_loss":0.001}}' | hksop select
```

用 `size_optics` 检查整张图复用的器件。通过 `realize` 的自动工位匹配镜架、底座和所需微调块，按允许的孔距重排，重算光斑并回读 STEP。查看 [输入示例和工程规范](plugins/hksop-optics/hksop/standards/engineering/aperture.md)，了解缺失实物数据时如何处理。

## 工具目录

| AI 要做的判断 | MCP 工具 |
| --- | --- |
| 初次调研与后续偏好变更 | `interview` · `feedback` |
| 优先选型、查询器件档案、筛选预调机构 | `recommend` · `components` · `adjustment` |
| 根据机械角求粗档、微调角和镜面法向 | [`adjustment_map`](plugins/hksop-optics/skills/optical-design/references/adjustments.md) |
| 从端口矢量求单镜反射点，自动比较相邻柱位、正装与反装 | [`place_mirror`](plugins/hksop-optics/skills/optical-design/references/layout.md#find-a-post-position-from-port-vectors) |
| 描述问题，查询能改变某个矢量分量的操作 | `example` · `validate` · `query` |
| 查找候选型号，校核规格，绑定共用实物 | `size_optics` · `select` · `check_part` · `bind` |
| 保留约束，局部修改或回退光路 | `create` · `replace` · `merge` · `set_factors` · `rollback` |
| 按矩阵选取封装件并检查安装格点 | [`module_layout`](docs/architecture.zh-CN.md) |
| 检查各耦合头是否能同时对准 | [`coupling_audit`](plugins/hksop-optics/hksop/standards/engineering/coupling.md) |
| 联合可控性和受限转向设计 | `joint` · `align` |
| 比较拓扑，综合候选，安排空间布局 | `search` · `propose` · `layout` |
| 计算工作点，反求参数，分析自由度和误差 | `compile` · `trace` · `solve` · `diagnose` |
| 推导射频可调性，检查联合范围，反求各阶段设定 | [`tune`](plugins/hksop-optics/skills/optical-design/references/tuning.md) |
| 光路图、装配和文件读取 | `schematic` · `realize` · `read_artifact` |
| 按需读取长结果，提取图纸和器件清单 | `read_result` · `artifact` |

用 `hksop tools` 查看输入格式。MCP 通过会话标识读取结果和文件，接收 JSON，不监听网络端口，也不接受本机文件路径。详见 [AI 调用指南](plugins/hksop-optics/skills/optical-design/SKILL.md)。

### AI 怎样尝试一种新光路？

在[差动转向示例](plugins/hksop-optics/hksop/examples/steering.json)里，输入矢量 `I` 经过未知映射 `UserDifferential` 变成 `A` 和 `B`。约束要求两路分别偏转 +8 和 −8 µrad。AI 把映射分解为 50 mm 自由传播和另一个未知映射 `UserPair`，再为它提供两种候选。

- **先转向、后分光**。两路继承相同的偏转角，无法满足相反的目标。
- **先分光、后转向**。两面镜子反向联动，控制量为 4 µrad 时恰好满足目标。

这两种结构都由请求中的 `rules` 定义。新增候选只需修改请求，求解器沿用同一组约束。用以下代码查看选中方案的控制量。

```python
from hksop.tools import run

request = run("example", {"name": "steering"})
answer = run(**request)
assert answer["state"] == "pass"
print(answer["tried"][-1]["witness"])
```

## 器件库与规范

内置[21 种光学姿态和 2 项机械支承记录](plugins/hksop-optics/skills/optical-design/references/kits.md)。`kit_map` 返回可追迹的 HKSOP/0.7 文档和布局节点，`support_map` 返回机械安装面及孔位。VB6-F45 用两只 VB6-R4、竖直面包板和 45° 镜架，将 +X 入光折向 −Z。

```sh
echo '{"kind":"kit","wavelength_nm":null}' | hksop select
echo '{"sku":"LL-UMA1-N13"}' | hksop kit_map
echo '{"sku":"VB6-F45"}' | hksop kit_map
echo '{"sku":"VB6-R4"}' | hksop support_map
```

[AI21 与 L50 的机械预调参数](plugins/hksop-optics/skills/optical-design/references/adjustments.md)可离线查询。以安装面高 12.5 mm 的直装版为例，求机械方位角 +22.5° 的装法。

```sh
echo '{"kind":"adjustment","wavelength_nm":null}' | hksop select
echo '{"kind":"adjustment","wavelength_nm":null,"sku":"AI21-D-R1","filters":{"mount":"board"}}' | hksop check_part
echo '{"sku":"AI21-D-R1","requirements":{"axis":"yaw","value":22.5}}' | hksop adjustment_map
```

有两种装法。M4-1 对应 0° 档加 22.5°，M4-2 对应 45° 档减 22.5°。只有前者与登记的 STEP 姿态一致。三套 R1 机构均**暂停自动装配**，可在 `adjustment` 的 `withheld` 中查看原因。

光学目录随插件安装。[Library 工程资料](https://github.com/ustcredapple-dotcom/HKSOP-Library/tree/main/engineering)提供自制 STEP、图纸、装配用料和采购页。按 [设计导出示例](docs/architecture.zh-CN.md) 使用。需要原厂实体的装配复核要另取匹配原件。团队按用途设定基础顺序，个人偏好单独保存在宿主侧。首次使用由 AI 主动了解取舍，第二次只补缺项，日后出现明确变化再更新。插件不会扫描其他对话。

```sh
hksop audit-library ./candidate
hksop attach-library ./candidate
echo '{"type":"kit","kind":"mirror"}' | hksop components
echo '{"requirements":{"axis":"yaw","value":3.5,"mount":"post"}}' | hksop adjustment
```

将 `./candidate` 换成器件库目录。也可以用绝对路径 `HKSOP_LIBRARY` 挂接已核实的库。未挂接时仍可使用光学目录。要求带载调节时传入 `live: true`，分度刻线不能证明定位精度。

| 查阅任务 | 规范 |
| --- | --- |
| 填写新器件、审核图模和依赖 | [入库指南与可校验示例](plugins/hksop-optics/hksop/standards/intake.md) |
| 采集偏好、区分一次性例外、更新排序 | [调研与变更规则](plugins/hksop-optics/hksop/standards/preferences.md) |
| 逐面检查光斑、选型与重排 | [投影孔径与整套选型](plugins/hksop-optics/hksop/standards/engineering/aperture.md) |
| 推导可达范围、固定设定和扫描轴 | [实验目标与调节方式](plugins/hksop-optics/hksop/standards/engineering/operation.md) |
| 核对共路与支路补偿 | [多路光纤耦合的独立对准](plugins/hksop-optics/hksop/standards/engineering/coupling.md) |
| 复建总装、核对光轴和全行程 | [三维装配与图册](plugins/hksop-optics/hksop/standards/engineering/assembly.md) |
| 标尺寸、公差、孔、螺纹和镭雕 | [二维制图](plugins/hksop-optics/hksop/standards/engineering/drawing.md) |
| 区分工程审阅和加工交付 | [加工包与复验](plugins/hksop-optics/hksop/standards/engineering/manufacturing.md) |
| 实物建模和验收 | [Realization](plugins/hksop-optics/hksop/standards/realization.md) |

九份规范也通过 MCP 资源提供。装配检查覆盖静态几何。动态行程、加工图和生产签署需分别核验。

## 软件架构

AI 通过 [MCP](plugins/hksop-optics/hksop/mcp.py) 调用工具。[命令行](plugins/hksop-optics/hksop/cli.py) 和 Python API 的可复算操作共用 `tools.run` 入口，便于独立复算。

| 模块 | 职责 | 可以依赖的内部层 |
| --- | --- | --- |
| [`language`](https://github.com/ustcredapple-dotcom/HKSOP-Language) | 外部包，含矢量、映射、单位、约束与通用求解 | 无 |
| [`library`](https://github.com/ustcredapple-dotcom/HKSOP-Library) | 物理模型及可追溯器件参数 | `language` |
| [`engine`](plugins/hksop-optics/hksop/engine) | 传播调度、物理域、联合对准和误差分析 | `language` · `library` |
| [`design`](plugins/hksop-optics/hksop/design) | 设计修订、拓扑搜索和布局 | `language` · `library` · `engine` |
| [`tools.py`](plugins/hksop-optics/hksop/tools.py) | 统一的操作注册表与输入校验 | `language` · `library` · `engine` · `design` · `drawing` |
| [`delivery.py`](plugins/hksop-optics/hksop/delivery.py) | 审阅文件生成、核验和复算 | `language` · `library` · `engine` · `design` · `drawing` |
| [`preferences`](plugins/hksop-optics/hksop/preferences) | 调研、规则与排序 | 无 |
| [`storage`](plugins/hksop-optics/hksop/storage) | 本地档案、文件和资源校验 | `language` · `library` · `preferences` |
| [`services.py`](plugins/hksop-optics/hksop/services.py) | 连接宿主和个人配置，独立于复算入口 | `tools` · `storage` · `preferences` · `library` · `language` |
| [`drawing`](plugins/hksop-optics/hksop/drawing) | 逻辑图、投影、预览与离线审阅 | `language` |
| [`cad`](plugins/hksop-optics/hksop/cad) | Open CASCADE 几何运算和 STEP 回读 | — |
| [`realization`](plugins/hksop-optics/hksop/realization) | 阶段执行、套件绑定与证据管理 | `language` · `engine` · `library` · `storage` · `drawing` · `cad` |

[插件目录](plugins/hksop-optics)保留 Layer 的调度程序、清单和技能。旧的语言和器件导入路径通过兼容转发调用外部包。[依赖边界测试](tests/test_boundaries.py)检查循环引用与反向依赖。两项外部依赖的提交固定在 [pyproject.toml](pyproject.toml)。

- [语言规范](https://github.com/ustcredapple-dotcom/HKSOP-Language/blob/main/docs/format.md) · HKSOP/0.7 矢量、映射、约束、共享因素和周期角。
- [物理模型与器件库](plugins/hksop-optics/skills/optical-design/references/optics.md) · 86 款 LBTEK 光学件、3 款 LBTEK 镜架和 3 款 Kungshu 镜架。分光布局默认使用 LBTEK 光学件和镜架。只有在 `sku_order` 明确点名时才纳入对应的 Kungshu 代理镜架，实际安装与标定仍需核实。
- [空间布局](plugins/hksop-optics/skills/optical-design/references/layout.md) · 板面边界、端口、间隙、光束通道、搜索预算与能力范围。

## 验证范围

```sh
python -B -m unittest discover -s tests -v
```

精确求解覆盖有界仿射关系和周期等式。非线性模型给出工作点与局部灵敏度。遇到新拓扑，由 AI 提出分解规则。在给定的拓扑规则内，`search` 找到通过验证的方案就可以返回 `pass`。如果预算耗尽时还没有找到，或模型不足以作出判断，则返回 `unknown`。三维装配、实际耦合效率与锁定稳定性需要单独验证。

[使用许可](LICENSE) · 保留所有权利。
