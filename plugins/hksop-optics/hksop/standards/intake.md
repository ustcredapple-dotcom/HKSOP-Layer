# 器件入库规范

本规范用于编制独立器件库。长期维护的对象有三类，采购件或自制件用 `part`，有装配关系和用料的套件用 `kit`，调试时使用、成品中移走的工具用 `tool`。型号、修订、左右手、角度基准和安装界面不同的实物分别登记。

## 1. 先核实来源

先查需要复用的工程版本、原生位号、厂家料号和图号。原图、实物测量、装配仿真、等效代理、理想模型分开记录。主选与备选装配、过渡版本、历史快照、重复导出和双程光路共用的实物不能重复计入使用频率。设计中用过不等于已经采购或实测。

- 查重使用稳定 ID 及 SHA-256。一个物件在多个装配中引用同一 ID。多个版本并存时用不同 ID，冻结旧工程依赖。禁止将另一种光学镀膜、尺寸或参考型号改名冒充实物。
- 投产级资产须有真实单件 STEP 及对应图纸。暂缺时标为 `reference` 或 `blocked` 并在 limitations 说明。原厂规格图用 reference，套件的 assembly 不能填成单件 STEP。
- 只收录确认有权使用的资源。未经授权的团队图纸、项目证据及厂商 CAD 保持私有。Library 的 engineering 目录可随库附上明确获准公开的自制件、审阅图、装配记录、采购链接与自建占位。占位模型只能作为 reference。

## 2. 按职责建立目录

```text
library.json       器件、接口、几何、BOM 和资产指针
assets/            <64 位小写 SHA-256>.<小写扩展名>
priorities.json    可选，目录分级、用途和使用证据
evidence/          可选，冻结设计的统计依据和缺项
```

以下是最小可校验的 `library.json`。示例为未核实零件，不会被默认推荐。

```json
{
  "format":"HKSOP-Library/1",
  "revision":"demo-1",
  "records":[{
    "id":"sample-base-r1","name":"示例底座","type":"part","kind":"adapter",
    "brand":"Custom","model":"Sample-Base","revision":"R1",
    "source":{"id":"sample-drawing-r1"},
    "physics":{},"interfaces":{},"geometry":{},"manufacturing":{},
    "bom":[],"assets":[],"status":"reference",
    "limitations":["待补 STEP、加工图、安装孔基准和配合验证"],
    "manufacturing_released":false
  }]
}
```

| 字段 | 应填写的内容 |
| --- | --- |
| id、name、type、kind | 英文稳定 ID，以字母或数字开头，可用 `_.-`。name 是显示名，kind 是可查询的功能类别 |
| brand、model、revision | 厂商、完整型号及真实修订。无修订时注明 unversioned，不推断厂家版本 |
| source | 至少有非空 id，另列厂家直达页、测量记录、版次、来源日期、证据范围。不同来源冲突须写出 |
| physics | 有精确对应时填 catalog_sku。代理再列 proxy_sku 及未标定状态。opticalSlots 写光学件种类、数量和口径，model 与 candidate_operations 仅记录待核模型 |
| interfaces | 安装孔偏移、螺纹公母和有效深度、对接基准、光心、光高、端口、方向和调整轴。明确毫米、角度、局部坐标系、正方向和参考面 |
| geometry | 实体外形、基准、安装底面、投影包络、运动扫掠、碰撞区和工具接近条件。俯视图从实模正投影生成 |
| manufacturing | 材料、表面处理、图纸修订、尺寸与工艺状态。参阅[制图](engineering/drawing.md)、[装配](engineering/assembly.md)和[加工包](engineering/manufacturing.md) |
| bom | 组件数组，例如 `[{"id":"sample-base-r1","quantity":2}]`。ID 必须存在，数量为正整数，相同件先合并，不得循环引用。核对采购和紧固件清单 |
| assets | 每项填 role、sha256、extension、bytes。按文件原始字节计算，不递归引用外部路径，不允许符号链接 |
| status、limitations | review 是可供审阅的候选，reference 仅供查阅，blocked 必须说明阻止原因。标明缺图、缺数据、干涉、未标定、未装配或未核实的证据 |
| manufacturing_released | 只允许 false。入库核验不签发生产许可 |

用 `step` 存 STEP/STP，`drawing` 存同修订标注 PDF，`marking` 存打标 DXF/SVG，`dxf` 存普通 DXF，`top` 存 SVG/PNG 俯视图，`mesh` 存 STL 或 GLB，仅用于预览。辅助图模用 `reference`，证据表和说明用 `evidence`（JSON、CSV、TXT、MD）。同一记录下资源按内容去重。给定真实文件，生成内容地址及可粘贴的 assets 条目：

```python
from hashlib import file_digest
from pathlib import Path
import json, shutil

source = Path("part.step")
with source.open("rb") as stream:
    digest = file_digest(stream, "sha256").hexdigest()
dest = Path("assets") / (digest + ".step")
dest.parent.mkdir(exist_ok=True)
if not dest.exists():
    shutil.copyfile(source, dest)
print(json.dumps(dict(role="step", sha256=digest, extension="step", bytes=source.stat().st_size)))
```

## 3. 运动机构与物理参数

可转动或平移时，在 interfaces 中另填 motion。下例描述需要卸载的单轴机构，仅为字段示例。

```json
{"axis":"yaw","mode":"continuous","mount":"post","range":[-10,10],
 "step":null,"live":false,"hold":false,"bases":["post-A"],"top":"plate-A",
 "stack_mm":12.5,"height_mm":null}
```

- 从板上方看绕竖直轴是 yaw，绕水平轴俯仰是 pitch，横向平移是 translation。角度用度，位移用 mm。机械角和光束偏转角分别计算。给出零位、转心和正方向。
- mode 为 continuous 或 indexed。分度用 step，连续刻线不代表精度，定位误差经验证后才可填 accuracy。mount 为 board、post 或 side。stack_mm 为机构自身叠高，height_mm 仅用于确定整套配置的光心高度。缺失不猜。不同支撑高度分别核对。
- 未证实可带载调节时不声明 live。已知干涉或禁用设 hold 为 true，并将记录标为 blocked。分别审查行程极限、锁紧件可达性、板面网格和装配顺序。双轴需求必须核验组合结构，不能把两个单轴的通过结果相加。

对接内置 AI21 和 L50 预调机构时，先用 `select` 查询 `{"kind":"adjustment","wavelength_nm":null}`。以 `record_id` 和 `revision` 登记 `type=kit`、`kind=adjustment`，将公开型号写入 `physics.adjustment_sku`。按目录填写 `interfaces.motion`，`range` 取单档工作范围。保持 `status=blocked`、`hold=true`、`live=false` 和 `geometry.placementAllowed=false`。主装配只登记一份 `step`，可选一份 `mesh`，逐一匹配 `step_sha256` 和 `mesh_sha256`。其他姿态的 STEP 及评审报告 PDF 归入 `reference`，换档表归入 `evidence`。图模和 BOM 留在独立器件库。

**要新增可以求解的光学型号**，还需在[Library 选择表](https://github.com/ustcredapple-dotcom/HKSOP-Library/blob/main/hksop_library/lbtek.json) 登记可核实的 LBTEK 参数。用厂家 SKU 作键，保留 kind、brand、source、band_nm 以及对应类别的口径、焦距、射频或透过指标，未知值用 null。波长为 nm，口径和焦距为 mm，射频为 MHz。镜架单独声明转动系数、行程和代理关系。新增物理定律需在模型层实现、登记可查询操作，并测试单位、边界、守恒、反例和共享器件。仅在档案写入名称不会注册求解器或证明兼容。

## 4. 分级、校验与接入

可选 `priorities.json` 的 revision 与库一致。entries 按已有 ID 索引，tier 取 1、2、3，uses 与 designs 分别是去重位号数和设计数，basis 说明依据。purposes 是有文件依据的用途，features 只填已核实的属性。个人偏好按[调研规则](preferences.md)单独管理。

```json
{"format":"HKSOP-Priorities/1","revision":"demo-1","entries":{
  "sample-base-r1":{"tier":3,"uses":0,"designs":0,"basis":"未完成核验","purposes":[]}
}}
```

先在独立目录补齐记录与资源，保留上一版以便恢复。执行：

```sh
hksop audit-library ./candidate
hksop attach-library ./candidate
echo '{"id":"sample-base-r1"}' | hksop components
```

第一步核验字段、重复 ID、BOM 引用和环、目录分级、文件长度和 SHA-256。第二步通过相同检查才切换本机路径。环境变量 HKSOP_LIBRARY 优先于本机路径，按返回的 active 确认。若后续几何或实际光学复验失败，重新挂接原冻结库。每个新增型号再做一次正例和一个不兼容反例，保存修订、检验回执与未决项。
