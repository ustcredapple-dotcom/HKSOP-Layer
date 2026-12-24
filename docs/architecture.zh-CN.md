# 从物理目标到光学台俯视图

**Layer 把物理需求变成一张有依据的俯视图，并把不满足的工程条件送回选型和摆放。** 输入是命名矢量、映射要求、约束和台面边界。输出是可追溯的候选图、设定、工程检查和俯视布局。用户直接给出这些边界时，无需额外空间规划。

## 只有目标矢量和机架 STEP 时

从 [Layer 的整机设计入口](bench.zh-CN.md) 开始。对有原始输出目标和机架 STEP 的装置，在新目录运行 `hksop bench outputs.hksop.json --frame frame.step --bundle review`，然后 `hksop verify review`。命令中的文件名换成用户给出的两份输入。有工作区启动器时照常使用该启动器。此入口保留全部输入，联合排布标准件、转交缺口并把原件装回三维复核层。运行需要 CAD 扩展和本地原件依赖。

打开 `review/index.html` 和 `review/view.html`，逐项核对光学目标、安装和抽装证据。缺件或超差保留在报告中。此流程已调用整机 `assemble`。有现成物理设计或需采用其他拓扑时可直接走下述显式接口。

## 四个项目怎样分工

| 项目 | 它负责回答的问题 | 交给下游的内容 |
| --- | --- | --- |
| [Language](https://github.com/ustcredapple-dotcom/HKSOP-Language) | 给定的输入、输出和约束能否同时成立？ | 带单位的 V/F/C、组合、正算、反求与证据 |
| [Library](https://github.com/ustcredapple-dotcom/HKSOP-Library) | 有什么器件？它暴露什么端口和可调能力？ | 型号、模型、工作范围、证据等级、模块读取接口 |
| [Creator](https://github.com/ustcredapple-dotcom/HKSOP-Creator) | 如何把一个新器件交付成可复用模块？ | 一份完整 STEP 和一份与之绑定的映射 JSON |
| [Layer](https://github.com/ustcredapple-dotcom/HKSOP-Layer) | 如何把需求变成能检查的俯视布局？ | 候选选择、光路连接、工程规范、摆放、复核和图纸 |

[Planner](https://github.com/ustcredapple-dotcom/HKSOP-Planner) 独立处理上游空间规划，给出台面和接口条件。已有明确边界时，直接从 Layer 开始。现有模块足够时，无需重新运行 Creator。

Language 定义数学语义。Library 依赖 Language，提供器件、原件定义和交接合同。Creator 和 Layer 都使用这两库。安装 Layer 时装入固定版本的 Creator。Layer 通过本机进程和受检的 JSON、STEP 文件调用 Creator，两者不互相导入实现。

## 整机必须逐站闭合

搭建整套装置时，先按[工程规范](../plugins/hksop-optics/hksop/standards/engineering/assembly.md)拆分模块、核对光学目标，再把**所有实物工位**、参考端口、实际光段和各板世界变换写入同一份[整机工位表](assembly.zh-CN.md)。多板、外部底架和自行编写的三维脚本同样适用。不能把待制器件改成参考面来跳过交接。

```sh
hksop assemble machine.json --bundle checked --render model
hksop verify checked --model model
```

`machine.json` 的字段见[可运行样例](examples/assembly.json)。先查 `checked/result.json` 的 `handoff` 和 `components`。每个缺口由 Layer 直接提交至 Creator，回执应和申请逐项一致。原件模型回填至原工位，模型可见与安装合格分别判定。总装读取 `model/assembly.step`、`model/registration.json` 和 `model/view.html`。另行渲染时保留返回对象及变换，并核对最终场景。局部 `layout`、单束追迹、示意图与回放成功只能说明各自的检查范围。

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

单板 `layout` 默认逐站检查并自动交接。用 `adjustments` 补充预留行程、指定原件或机械零位。显式指定部分工位不缩小检查范围。Creator 先组合登记的 LX7、AI21、L50，读回 STEP 和映射。Layer 重算锚点、目标和限制。见[自动回装算例](adjustable-modules.zh-CN.md)。

## 一个贯穿四库的例子

先安装本仓库与 Creator。以下命令从 Layer 仓库根目录运行，使用 Python 3.12、Git 和一个新的虚拟环境。Creator 的 STEP 功能需要 Open CASCADE。后续重跑时请用新的输出目录。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install '.[cad]'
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

外来封装由 CLI 的 `--module` 读取和校验。MCP 和 Python API 的 `modules` 接收已读取的数据。外来封装的原 STEP 需另行核验。自动交接产生的评审 STEP 与映射成对保存在回放包内。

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

## 从排板结果整理工程资料

[HX1 和装配五金](kits.zh-CN.md)的改件及名义安装表由 Library 按版次提供。Creator 按安装基准重建，Layer 按原件摘要、安装实例、覆盖数量和 STEP 交付物验收。

[按装配关系还原套件](kits.zh-CN.md)时，Library 管理原件下载、摘要和实例表，Creator 负责生成、读回 STEP，Layer 核对交付记录和覆盖范围。

在 Layer 仓库根目录运行，旁边需有与当前依赖匹配的 [Library 工作树](https://github.com/ustcredapple-dotcom/HKSOP-Library/tree/main/engineering)。安装包中只含轻量目录。已安装的命令使用以下参数，有工作区启动器时在命令前加启动器并调整输入路径。

```sh
hksop propose docs/examples/standard-fiber.json --bundle optical
hksop verify optical
hksop-library engineering --root ../HKSOP-Library/engineering --bundle optical --export mechanical
hksop audit-library mechanical
```

保留光学包和工程包。后者按工位统计机械用量，另列光学候选、厂家资料、缺图、工艺冲突和待核控制板数量。参考几何只用于占位，实际三维检查需要匹配原件。任何复核都不签发制造许可。

## 维护位置

- 修改 V/F/C、约束语义、矩阵降为表达式或通用求解器，进入 Language。
- 补器件物理规律、型号、端口、条件算例和已核实的设备能力，进入 Library。
- 生成装配、建立数据包、做 STEP 读回和包级一致性检查，进入 Creator。
- 改设计流程、工程规范、候选排序、联合对准判定、台面排布、反馈重排、俯视出图与装配验证，留在 Layer。
- 在样品端与后勤端之间确定空间边界、板面分配与朝向，进入 Planner。它向 Layer 提供接口条件。

Layer 中 `hksop.language` 和 `hksop.library` 仍兼容原有导入路径。其实现由独立包提供。`pyproject.toml` 固定依赖提交，升级时同步跑调用链回归。
