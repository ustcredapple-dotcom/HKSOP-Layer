# 在原光路上保留、制作和回装可调工位

当某个工位的孔位、光心或朝向不合适时，先查标准套件与可用安装姿态。固定板面基准、端口和光路目标，把剩余调节要求留在原工位。Layer 保留工位，Library 计算接口、读数和行程，Creator 制作两文件模块，Layer 再逐件放回。现有 HKSOP/0.7、普通模块和未请求调节的布局继续按原方式使用。

## 先跑两个工位

按[四库安装命令](architecture.zh-CN.md#一个贯穿四库的例子)安装带 CAD 的 Layer 与 Creator。推荐在空目录下用 Python 3.12 运行。下例从安装包读取[完整输入](../plugins/hksop-optics/hksop/examples/adjustable.json)，不需要另挂私有实物库。

```sh
hksop layout --example adjustable --bundle start
hksop verify start
hksop-creator compose start/result.json M --station M
hksop-creator verify M
hksop-library read M | hksop trace

hksop layout --example adjustable --module M --bundle partial
hksop verify partial
hksop-creator compose partial/result.json L
hksop-creator verify L

hksop layout --example adjustable --module M --module L --bundle end --assembly assembly
hksop verify end
```

| 打开文件 | 原图中的变化 | 还要解决什么 |
| --- | --- | --- |
| `start/result.json` 和 `start/board.svg` | M 和 L 各占四孔，`wishes` 给出两项需求 | 两个工位都待制 |
| `partial/result.json` | M 的 `placement.stations.M.mount.state` 为 `installed_nominal`，L 仍占原来的孔 | 只剩 L |
| `end/result.json` | 同一张图上两项映射都已回装，`wishes` 为空 | 继续复核 STEP |
| `assembly/assembly.step` 和 `assembly/verification.json` | 装上两件和板，重读实体法向、孔位和光线，核对静态干涉和下一光学点偏差 | 仍需实物、锁紧和光学性能验收 |

两次回装也可以调换顺序。每次都提交原始请求和**所有要保留的模块**。导出目录要用新名字。`--bundle` 的退出状态表示文件导出完成，`verify` 核对可重放性。设计结论看目录内的 `result.json`，有待制项时即使成功写出文件也不能交付总装。

## 求出来的数怎么用

- M 的底座在 (112.5, 100) mm，镜面中心在 (108.25, 100, 62.5) mm。出口比台面上的名义光高低约 4.5965 mm。按两条三维光线反求镜面法向，零位方位角为 −45°。结果为 X −4.25 mm、偏航 +2.5°、俯仰 −1.5°。Creator 加入 SlideX7、Turn10 和 Tilt8。角度指**镜架机械角**。
- L 的光心须沿 Y 移动 +4.75 mm。Creator 只加 SlideY7 和固定座。L 用透射坯件检查安装及主光线直通。透镜焦度和成像需要独立的光学映射。
- 打开 `mounts.M.blocks` 读取每个块的上下接口、名义读数、余量和导程。`M/mapping.json` 记录来源、设置和可重算的方向变换。`M/module.step` 保存各分件。两者须一起移动。详见 [Library 的块接口](https://github.com/ustcredapple-dotcom/HKSOP-Library/blob/main/docs/mounts.zh-CN.md)与 [Creator 的装配和圈数](https://github.com/ustcredapple-dotcom/HKSOP-Creator/blob/main/docs/compose.zh-CN.md)。

## 在自己的布局里启用

在普通 `layout` 请求加 `"adjustments": {"*": {}}`，或者每次都加 `--auto-adjust`。先用真实的 `placement.stations` 给定套件和安装基准。程序考虑库里已有的光心偏置。标准姿态能复现要求的工位保留在 `kept_standard`。还没选件的工位保留需求和缺失信息，避免猜测零位。固定光心可以用 `center_mm`，也能由两条方向已知且不平行的光线或一条方向和长度已知的线段求出。

也可以只点名要交给 Creator 的一个或多个工位。以下片段对 M 增加一个零位也需保留的滑台，并预留部分行程。完整的单镜输入见[示例](examples/adjustable-mirror.json)。

```json
{
  "adjustments": {
    "*": {},
    "M": {
      "axes": ["y"],
      "reserve": {"x": 0.5, "yaw": 1, "pitch": 1},
      "blocks": {"pitch": "Tilt8"}
    }
  }
}
```

- `anchor_mm` 是底座中心。未给定时按光心附近的网格点提出安装基准，再核对四孔、原有占孔、包络、板界和相邻光束。基准和光心允许不同。固定基准后不通过移动目标来消除误差。
- `axes`、`blocks` 和 `reserve` 的键使用 `x`、`y`、`yaw`、`pitch`，位移用 mm，角度用度。系统始终加上实际需要的轴。星号项可设公共 `stock_only`、`radius_mm`、`reserve`，点名的工位可逐项覆盖。只允许标准件时用 `stock_only: true`，要求带载调节时用 `live: true`。本版新块均无法通过这两项限制。
- `port_heights_mm` 只改边界端口的高度，单位 mm。各内部工位共用 `placement.height_mm`。板顶为 z=0，板面 +X 转向 +Y 为正偏航，镜面法向向上为正俯仰。法向零位取自已登记的朝向和安装转角。新座用 `record: "custom"` 及该工位的 `normal_az_deg` 明示零位。与库的零位冲突时要换明确定义的参考件。
- 每段光束都要有正的 `radius_mm`。工位半径覆盖值只会扩大相邻包络。总装要求 `placement.board` 给出 `size_mm`（含厚度）与 `hole_diameter_mm`，使用对称规则孔阵。可调底座占 80 × 80 mm 保留区，四孔相对中心 (±25, ±25) mm，接受 6 至 6.6 mm 的名义板孔模型。无法匹配时先解决安装接口。
- `wishes` 是发给 Creator 的原始需求，`mounts` 列出已求得的读数、组合或失败原因。可单独导出一条 `wishes.M`。若有 `missing`，请补入邻点、零位、通光半径或专用映射。调整原图后重新求解，旧绑定会失效。单改 STEP、复用别的工位、遗漏模块或修改映射都会触发复核。

## 给使用 MCP 的 AI

调用 `example`，参数为 `{"name":"adjustable"}`，或读取 `hksop://examples/adjustable`。把 `request` 交给 `layout`。大结果用 `read_result`，以 `result_id` 为 `id`，分别读取 `/wishes`、`/mounts`、`/placement`。保留 JSON 中的 `$q` 精确分数。用本地 Creator 做出并验证器件，再将 `hksop-library read` 得到的完整对象放进原请求的 `modules` 数组，重新调用 `layout`。MCP 只接收数据。STEP 文件检查和总装在本地 CLI 进行。

## 一项通过意味着什么

`candidate` 表示名义选件成立，`installed_nominal` 表示原工位已接受对应映射。`layout` 的 `pass` 覆盖设置、安装和投影复核。`--assembly` 复核 STEP 实体和静态光束。混用标准套件时，必须挂接可核对摘要、安装基准与通光成员的 Library。缺实物或专用传递不能用包络替代。

当前可制作一进一出的单次平面反射，或透镜、滤光片、窗片、波片的居中直通座。分束、多次访问、偏心通光、垂直法向和额外自由度等保留待求解。受阻型号和不同接口不能拼接。新块均为独立设计，手动空载预调。保留 `manufacturing_released=false`，不对调节中的扫掠、锁后重复性、额定载荷、实测光学性能或加工做放行。
