# 从物理目标到光学台俯视图

**Layer 把物理需求变成一张有依据的俯视图，并把不满足的工程条件送回选型和摆放。** 输入是命名矢量、映射要求、约束和台面边界。输出是可追溯的候选图、设定、工程检查和俯视布局。用户直接给出这些边界时，无需额外空间规划。

## 四个项目怎样分工

| 项目 | 它负责回答的问题 | 交给下游的内容 |
| --- | --- | --- |
| [Language](https://github.com/ustcredapple-dotcom/HKSOP-Language) | 给定的输入、输出和约束能否同时成立？ | 带单位的 V/F/C、组合、正算、反求与证据 |
| [Library](https://github.com/ustcredapple-dotcom/HKSOP-Library) | 有什么器件？它暴露什么端口和可调能力？ | 型号、模型、工作范围、证据等级、模块读取接口 |
| [Creator](https://github.com/ustcredapple-dotcom/HKSOP-Creator) | 如何把一个新器件交付成可复用模块？ | 一份完整 STEP 和一份与之绑定的映射 JSON |
| [Layer](https://github.com/ustcredapple-dotcom/HKSOP-Layer) | 如何把需求变成能检查的俯视布局？ | 候选选择、光路连接、工程规范、摆放、复核和图纸 |

[Planner](https://github.com/ustcredapple-dotcom/HKSOP-Planner) 独立处理上游空间规划，给出台面和接口条件。已有明确边界时，直接从 Layer 开始。现有模块足够时，无需重新运行 Creator。

依赖方向为 `Library → Language`、`Creator → Library + Language`、`Layer → Library + Language`。Creator 与 Layer 通过模块文件交接，Layer 调用已封装的模块，内部旋钮需要追查时沿原始图展开。

## 从库中选件，再解安装位置

默认执行[标准排板规范](../plugins/hksop-optics/hksop/standards/engineering/assembly.md)。Language 保持原来的变量、映射和约束。Library 给出每种套件的安装数据。Creator 交付新模块时一并给出安装基准、孔位、光学端口和包络。Layer 按具体板面决定哪些姿态可用，并回算实际传播长度。

安装后在 Layer 仓库根目录运行以下例子。

```sh
hksop-library show adjustable-1-45
hksop layout docs/examples/standard-mirror.json --bundle mirror-board
hksop verify mirror-board
hksop propose docs/examples/standard-fiber.json --bundle fiber-board
hksop verify fiber-board
```

- [一面镜](examples/standard-mirror.json)的输入沿 +Y，输出沿 +X。这个固定转向只需手动装调。给出柱轴 (100, 100) 和朝向。程序从套件登记算出光心、四个安装孔和旋转后的包络。沿 +X 入射会打到背面，即使孔位不变也淘汰该摆法。
- [逐次扫描分光比](examples/ratio-scan.json)给出每次实验希望送到各端口的相对权重。[算例与检验](operating-points.zh-CN.md)分开装调可达性与运行时的动作，后者沿用同一组锁定值。这个输入只扩展 Layer 的板级需求，不改变 Language 的变量、映射或约束。
- [三路分纤](examples/standard-fiber.json)只给物理输入、输出目标和板面要求。900 × 600 mm 的例子自动尝试标准分光、弃光、双镜、耦合头组合，共 24 个工位、96 个安装孔。`placement` 通过只说明名义二维安装成立。MFT 的镜片、尾纤、实物净径、控制行程及锁后稳定性仍需证据。
- `propose` 当前自动生成被动光纤分配。常规套件阵列容纳不下或需求超出这组阵型，可能只给 `placement = unknown` 的包络图。小板例子保留作功率计算。其他实验由设计者或 AI 选择拓扑，用同一份 HKSOP 图执行 `trace`、`solve` 等计算，再交 `layout` 核实工位。`verify` 核对文件与重新计算的一致性。

## 把余下的偏移交回 Creator

用 `layout` 的 `adjustments` 保留需要预调的工位。Library 根据原器件定义选件。Creator 读取核验过的原件 STEP 生成评审模型和映射，Layer 在原锚点复核。原件缺失或不兼容的工位保留待解，已受阻模型禁止转为可安装。见[原件回装算例](adjustable-modules.zh-CN.md)。

## 一个贯穿四库的例子

先安装本仓库与 Creator。以下命令从 Layer 仓库根目录运行，使用 Python 3.12、Git 和一个新的虚拟环境。Creator 的 STEP 功能需要 Open CASCADE。后续重跑时请用新的输出目录。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install '.[cad]' "hksop-creator[cad] @ git+https://github.com/ustcredapple-dotcom/HKSOP-Creator.git@dd79b4fcc58ad87f4704c665dadc0a2a58caf71b"
hksop-creator demo Pair625
hksop-creator demo Pair750 --height 75
hksop-library read Pair625 | hksop trace
hksop module_layout docs/examples/pair-design.json --module Pair750 --module Pair625 --bundle paired
hksop verify paired
```

打开 `paired/board.svg` 看安装位置，`paired/result.json` 看候选取舍和回放。源图见[输入文件](examples/pair-design.json)。命名矩阵中的位置是相对于名义光轴的微米偏差，台面端口的位置以毫米计。二者不混用。

| 步骤 | 此例的结果 |
| --- | --- |
| 找模块 | 排除 75 mm 版本，选 62.5 mm。末端驱动按模块能力单独比较 |
| 查映射 | 比较全部输入列、共享控制列、常数项、单位和端口顺序。零输入下碰巧相等的输出仍可能对应错误矩阵 |
| 解工作点 | 两镜的水平角为 −50、50 µrad，竖直角为 20、−20 µrad。联合回放四个轴线残差均为 0 |
| 放到板上 | 模块中心 (150, 100) mm，两个端口 (100, 100) 与 (200, 100) mm。四个孔是 {125, 175} × {87.5, 112.5} mm |
| 核对范围 | 该次检查限于已提供的模块、给定方向、安装格点、矩形避让和名义光学目标。出图与实物验收分开 |

也可以提供 HKSOP/0.7 的单个 `unknown` 映射和端口目标。这种输入只要求目标可达。显式提供矩阵时，要求整张仿射映射相符。多模块和整机可用 `group` 递归封装；在 `module_layout` 中每个候选包作为一个完整器件参与筛选，显式给定 `placement.motorized` 时按该值筛选。省略时先试无电机候选，再试电动候选，各组内保持提交顺序，取首个通过当前检查的模块。先按[实验要求](../plugins/hksop-optics/hksop/standards/engineering/operation.md)检查两轮之间的漂移复准和逐次动作。具体工位在 `layout` 中用 `placement.stations.M.motorized` 约束，值为 1 或 0。模块标记只说明配置，不能证明某个轴可达或及时到位。现阶段没有用这条入口自动枚举任意整机拓扑。

CLI 的 `--module` 只读本地目录并校验两份文件的绑定。MCP 和 Python API 的 `modules` 接受已读入的数据，不接收任意文件路径。回放包保存映射与 STEP 摘要，不复制 CAD。要复核外部 CAD，应再对原件运行 `hksop-creator verify`。实际光学面、全行程、光阑与装调须另验。

## 一分多路的工程规范

```sh
hksop propose --example fiber --bundle three-heads
hksop verify three-heads
hksop coupling_audit docs/examples/shared-pair.json
hksop coupling_audit docs/examples/same-offsets.json
hksop coupling_audit docs/examples/reference-and-branches.json
```

[联合对准规范](../plugins/hksop-optics/hksop/standards/engineering/coupling.md)要求逐头比较光束与接收基准。示例的三个功率控制和十二个空间方向是两组问题。后者涉及每个头的横、竖位置和两个角度。

| 案例 | 每路分别看 | 三路同时看 | 结论 |
| --- | --- | --- | --- |
| 三路共用同一对镜 | 每路秩 4 | 联合秩 4，每路保持另外两路不动时秩 0 | 给定 ±1 µm 容差和互相冲突的偏差，无共同解 |
| 同一组偏差，B、C 各增加一对镜 | 每路秩 4 | 联合秩 12 | A 用共路 +10 µm，B 和 C 各补 −20、−10 µm，十二项残差同时归零 |
| 共路镜负责 A，B、C 各有一对，另引入安装区间 | 每路秩 4 | 联合秩 12，每路仍独立保留 4 维 | 合成的安装与锁后区间有共同调节策略 |
| `propose --example fiber` 默认三个独立末段 | 每路秩 4 | 联合秩 12 | 功率工作点通过，缺安装偏差和锁后预算，实际对准待验 |

默认的分光候选及镜架使用 LBTEK。历史工程可用 `sku_order` 点名代理镜架，清单会标注代理关系和未核实状态。

这些例子不提供实物公差。若只计算甲路、再用另一组共路设定计算乙路，不能拿两次结果担保同时工作。没有测得的安装量不自动置零。已知被背面挡住时，没有可交付的那束光。缺模型、缺标定、命中背面和数学无解要分别报告。

## 维护位置

- 修改 V/F/C、约束语义、矩阵降为表达式或通用求解器，进入 Language。
- 补器件物理规律、型号、端口、条件算例和已核实的设备能力，进入 Library。
- 生成装配、建立数据包、做 STEP 读回和包级一致性检查，进入 Creator。
- 改设计流程、工程规范、候选排序、联合对准判定、台面排布、反馈重排、俯视出图与装配验证，留在 Layer。
- 在样品端与后勤端之间确定空间边界、板面分配与朝向，进入 Planner。它向 Layer 提供接口条件。

Layer 中 `hksop.language` 和 `hksop.library` 仍兼容原有导入路径。其实现由独立包提供。`pyproject.toml` 固定依赖提交，升级时同步跑调用链回归。
