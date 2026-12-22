# 逐面投影孔径与整套选型 · Projected aperture

所有有通光口的 `bench_*` 器件在每个入射端检查一次。双程两次计算，共用一个物理型号。自由传播段更新光斑，在三维检查中形成净空包络。纯数学表达式、群组和自由空间没有假设的器件口径。

## 统一口径

- `w` 是此处圆对称高斯束的 1/e² **强度半径**，光斑直径为 `2w`。优先用当地矢量的 `qRe, qIm`（mm）和 `lambda`（nm）。空气中 `w² = lambda × 10⁻⁶ × (qRe² + qIm²) / (π × qIm)`，要求 `qIm > 0`。同时声明的局部半径只能提高下限。
- `D` 为光学有效通光直径。目录、可信装配登记和映射同时给值时取最小值。镜片外径、套筒、螺纹和镜座标称尺寸不能代替净口径。入射角 `θ` 从表面法线量起，斜入射按投影短轴计算。方形通光口采用有依据的内接圆。
- `r = D cos(θ) / 2 − δ`，其中 `δ` 是垂直于光束平面上的径向偏心，包含光线偏移、已知中心与另给的余量。**必须满足 r > 1.5w**，即扣除偏心后的投影有效直径大于光斑直径的 1.5 倍。等号及浮点舍入内无法证明的微小正差均不通过。
- 单面允许截光功率比例 `max_loss` 取 (0, 1]。以光束中心为圆心的保守内接圆给出上界 `exp(−2 × (max(0,r) / w)²)`。上界必须不超过该比例，且仍要满足严格几何条件。0.001 表示 0.1%，要求约 1.85846w。多面总损耗需自行分配到各面。此上界不计镀膜、散射、衍射演化和模式失配。

## 落板后用实际光线复验

对每次到达已登记平面反射镜的光段，`layout` 按来光单位方向与镜面单位法向的点积绝对值反算入射角。读 `routes` 中该段的 `incidence_deg`。只适用于有正面法向的面内反射。遇到离面、折射或会动的元件，另按实际三维光线和作用面计算。光段的 `radius_mm` 可包含机械净空，选镜时另取该面真实的光束半径和偏心。

把各次的波长、入射角、光斑和偏心交给 `select` 或 `check_part`，逐次核对同一型号。图内可用 `size_optics` 对同一实体的各次访问取交集。跨工况也要取交集。姿态合格与镜片合用分别报告。角度越界不能靠放宽通光口径补救。没有确认的组合时保留缺项。

## 先筛光学件

在仓库安装后运行以下独立示例。532 nm、45°、20 mm 光斑时，所需原面净口径大于 42.426 mm。BDM2-A 的净口径 45.72 mm 可通过。加入 0.001 后需要约 52.565 mm，目录中没有可证明满足的选项。

```sh
echo '{"kind":"mirror","wavelength_nm":532,"aperture":{"radius_mm":10,"incidence_deg":45}}' | hksop select
echo '{"kind":"mirror","wavelength_nm":532,"aperture":{"radius_mm":10,"incidence_deg":45,"max_loss":0.001}}' | hksop select
```

`select`、`check_part`、`recommend` 的 `aperture` 可将 `radius_mm` 换成 `qRe` 和 `qIm`。先检查波段、用途、入射角范围和孔径，再按偏好排序。核对 `rejected` 与 `pending`，无合格型号时禁止拿最大号代替。

图输入使用 `params.aperture`，可声明 `incidence_deg`、`radius_mm`、`clear_mm`（直径）、`offset_mm` 和 `max_loss`。以下内容保存为 `mirror.json` 后分别执行 `hksop size_optics mirror.json` 和 `hksop trace mirror.json`。

```json
{
  "document": {
    "format":"HKSOP/0.7","id":"Sizing","mode":"candidate","root":"M",
    "vectors":{"I":{"v":{"lambda":532,"qRe":0,"qIm":590000}},"O":{}},
    "maps":{"M":{"op":"bench_mirror","in":["I"],"out":["O"],
      "params":{"fields":["lambda","qRe","qIm"],"aperture":{"incidence_deg":45}}}}
  }
}
```

`size_optics` 返回逐次访问的 `visits` 和按工位合并的 `selected`，支持按映射 ID 指定 `filters` 和全局 `sku_order`。当同一硬件经过多次，取所有访问可行集合的交集。此操作不改写源图。上例尚未绑定镜片，故 `trace.aperture_state` 为 `unknown`。将 `hardware` 设为 `BDM2-A/M1` 可在逻辑图中复核具体目录件。读 `trace.apertures` 确认每面余量。数学推演成功不代表已通过物理检查。

光纤分路提案的 `requirements.aperture` 接受输入 q 或保守半径，以及可选的 `max_loss`。提案检查逐段传播、入射角、尺寸和占位。检查 `aperture` 中的工位和收敛状态，再将光路落实为有实物登记的映射。

## 再匹配机械和重排

在 [realize 请求](../realization.md) 中给定板、端口和具体传播段。入射 q 由光路传播。缺少 q 时必须给 `placement.beam_radius_mm`，它需要覆盖整条光路。可用 `placement.max_loss` 对所有面设限，局部与全局取更严值。装配角度由登记姿态确定，与显式角度冲突时拒绝。

以下是已有 L1、L2 两个工位的配置片段。保留原板和端口，允许 L1 沿轴移动一个孔距。

```json
{
  "stations": {
    "L1":{"auto":true,"requirements":{"height_mm":62.5}},
    "L2":{"auto":true}
  },
  "search":{"movable":{"L1":1},"budget":32},
  "max_loss":0.001
}
```

- `auto:true` 遍历附加库中有光学登记的整套记录。也可给 `candidates` 数组，每项可限定 `record`、`yaw_deg`、`anchor_mm` 和指定版本的 `optical`。老库可把 [双透镜示例](../../realization/relay.json) 的原工位对象放进对应数组。显式固定工位保持原绑定。
- 每个自动工位接受 `filters`、`sku_order` 和 `requirements`。光学件必须与装配 BOM、槽位和有效 STEP 一致。通过 `mount`、`base`、`adjustment` 可进一步限定镜架、底座、微调块的记录 ID 或型号。需要调节时可给 `motion`，例如 `{"axis":"yaw","value":1}`。该条件筛选可用行程，角度用度，平移用 mm。静态 STEP 只验证已登记姿态，不能据此认定已转到目标角度或全行程无干涉。缺少完整配套时返回未证实。
- `movable` 调整指定单入单出器件前后的两段正长度空气间隙，等量反向变动。也可通过 `lengths_mm` 为其他传播段给出离散可选值。每次变动后重算 q、选型、孔位和端口，再检查实体及光束包络。空气段采用两端较大光斑和较严系数。默认最多试 32 组，可设为 1 到 256。没有通过项只表示本次搜索未找到合格解。
- 顺序阅读 `01-trace.json`、`02-apertures.json`、`02-board.svg`、`03-verification.json`。搜索时 `selection.json` 记录各次尝试，`resolved.json` 为所展示的具体方案。用 `request.json` 重放完整搜索。只有 `chosen_trial` 有值时才找到通过当前阶段的组合。

## Verification scope

Require the **effective projected diameter > 1.5 × the local 1/e² intensity diameter** at every finite entrance. A per-surface Gaussian loss budget can tighten this bound. Use `size_optics` for screening, then `realize` with complete registered assemblies. Missing evidence stays unresolved. Check each RF setting or locked interval separately. This model covers circular Gaussian beams in air and static registered poses. It does not establish an astigmatic beam profile, an unmeasured angular scan, dynamic clearance or manufacturing approval.
