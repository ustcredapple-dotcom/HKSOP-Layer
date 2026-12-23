# 整机逐站交接与三维回填

一台装置只建一张总工位表。先按 [Library 标准件规范](../plugins/hksop-optics/hksop/standards/engineering/assembly.md) 选件，把每个实物放在它的安装坐标中。已验证的局部板面可以重复实例化，整机仍要检查板外、跨板和往返共用的工位。所有板共用同一世界坐标和单位 mm。安装或调程未知时可以生成复核图，不能据此批准安装。

## 运行

在安装有 `hksop-optics[cad]` 的环境里挂接原件库，使用新的输出目录。已有持久挂接时可省略第一行。下面的[示例](examples/assembly.json)含一块旋转的板、一面待调镜和一台缺少安装数据的探测器。

```sh
export HKSOP_LIBRARY=/absolute/path/to/attached-library
hksop assemble docs/examples/assembly.json --bundle review --render model
hksop verify review --model model
```

- `review/result.json` 中的 `components` 是三维模型来源及世界变换，`handoff` 是逐站回执。工程摘要覆盖全部输入。工位或目标变化后重新提交，不挪用旧件。
- `review/creator-request.json` 与 `review/creator-receipt.json` 记录全部工单和回执。每个可建模的原件组合带两份 `review-<摘要>` 文件，一份映射和一份 STEP。没有缺口时不调用 Creator。
- `model/view.html` 离线查看，选择工位可单独旋转检查。`assembly.step` 汇总已绑定的器件与板件。`registration.json` 逐项记录导出重读后的坐标、实体数、模型来源和未建模原因。光线是显示层。无模型工位不会生成占位实体。
- 采用外部底架 STEP 或另有整机渲染器时，仍先运行 `assemble`。使用返回的 `matrix` 和已核对的 STEP 逐项装入。按工位核对最终场景和 `components`。不得跳过 `review_blocked` 的复核层或把 `needs_design` 改名为参考端口。
- `verify` 重新计算原请求，核对工单、回执、原件定义及 STEP 实体。加 `--model` 时还会用同版 CAD 内核从原件重建总装，忽略生成时间和 CAD 内核的进程内编号偏移后逐字节比对 STEP，重读各工位的模型和回填件的镜面与孔位，重生并核对网页和 `registration.json`。不带此选项时 `model_checked` 为假，仅验证回放包。实际载荷、动态行程、孔系加工、光学性能以及整机干涉必须分别验证。

## 输入约定

| 字段 | 含义 |
| --- | --- |
| `stations` | 工位 ID 到物理要求的表。至少写 `kind`。保留所有未知、暂存、无座和自定义工位，共用实物只占一项 |
| `ports` | 只有参考面或无实物边界才列在此处。值为世界坐标三元组。不能与工位重名 |
| `beams` | 每段含 `from` 和 `to`，用工位或端口 ID。可按段给出唯一 `id`、`radius_mm`、`start_mm` 和 `end_mm`。省略端点时取光心或端口。未登记端点自动成为缺口 |
| `beam_radius_mm` | 未分段提供时的保守光束半径。先按所需口径与损耗约束确定。缺少数据时保持未解 |
| `boards` | 板 ID 到固定板面的表。局部顶面左下角的世界位置 `world_mm`，绕 +Z 的 `yaw_deg`，长宽厚 `size_mm`，孔距 `pitch_mm`，局部首孔 `origin_mm`，孔径 `hole_diameter_mm`。可列 `occupied_holes_mm`。仅支持等距、对称的水平板面 |

工位的 `center_mm` 是不可随意移动的世界光学作用点。已有完整原件时填 `record` 和安装朝向 `yaw_deg`。允许其他型号时按优先级给出 `candidates` 数组。没有指定型号或替代范围的平面反射镜，如果给了 `diameter_mm`，会优先试用附库中光学基准已核准的同口径成套件。给了 `board` 时朝向和二维 `anchor_mm` 都以板面为基准。无板面时朝向相对世界，已有支承的 `anchor_mm` 必须给世界 XYZ。光学中心和锚点是两处基准，禁止混用。未绑定板面或支承的自由工位只建立临时复核基准，局部零面在目标下方 62.5 mm，必须另解真实支撑。

根据实物填 `diameter_mm`、`motorized`、具体缺口 `reason`。需要指定轴、余量、原块、动态调节或仅采购标准件时，在工位的 `adjustments` 中写 `axes`、`reserve`、`blocks`、`live`、`stock_only`。新座可用 `normal_az_deg` 指定零位，已有器件沿用原法向。缺镜径时最多按 S5 的 25.4 mm 名义镜片试装。大口径、非反射载荷、去心多次入射和超程继续待解。同一反射面多次使用须有相容的光斑位置和共同法向。

## 怎样读回填结果

`handoff.standard` 和 `handoff.jobs` 互斥，合计覆盖全部实体工位。要求 `requested == acknowledged`、`undelivered` 为空，且所有返回模型均在 `components` 和最终装配里有对应实例。仅有名义 CAD、缺实测基准的原件可以作为 `stock_under_review` 保留，同时向 Creator 交单。无法组合时保留 `needs_design`。缺少原件或 CAD 能力时保留 `model_unavailable`。Creator 无回执时标为 `undelivered` 并拒绝完整复验。

`from_stock` 给出相对于原安装的局部位移和光学法向修正。原件挡位和读数见工单的 `controls`、`settings` 以及返回映射内的 `solution.blocks`。它们使用各自机构的机械零位。Layer 仅按锚点放回模型。高度误差留在 `residual_mm`。回填件的模型面中心及法向另从总装 STEP 量取。所有 `review_blocked` 仍在 `unresolved` 内，不进入可安装物料清单。

## 接口范围

`layout` 和 `module_layout` 处理局部板或封装模块。纯包络的 `layout`、`propose` 仍会提交缺少实物依据的工位。单板 `realize` 在选定方案后登记缺口，逻辑失败只登记待解信息，不据此制作模型。单独的 `trace`、`solve`、选型检索和显式 `through=logic` 只回答各自的问题。整机物理复测使用 `assemble` 和总工位表。

Python 用 `hksop.tools.run("assemble", request)`，结果的 `.artifacts` 保存二进制附件。MCP 用 `assemble`，通过 `bundle_id` 和 `read_artifact` 分块读取。命令行未给 `--bundle` 时，有交接附件的结果返回 `review_bundle`，指向本机 HKSOP 工作目录下的新目录。
