# 把原件预调模型放回原工位

`layout --auto-adjust` 保留能满足目标的标准器件。对剩余工位，Layer 固定板孔、光学作用点、入射和出射方向，列出 `wishes`。如果光学面尚不明确，补充原始基准后再求解。先查 `mounts` 中的偏移、角度和限制，再决定是否交给 Creator。可用原版机构与基准见 [Library](https://github.com/ustcredapple-dotcom/HKSOP-Library/blob/main/docs/mounts.zh-CN.md)。

## 本机复现

在 Layer 仓库根目录按[安装说明](architecture.zh-CN.md)装好 Layer、Creator 和 CAD。让两个工具共用已挂接的 Library，或将 `HKSOP_LIBRARY` 指向含 `library.json` 和 `assets/` 的原件库绝对路径。示例保留光学目标，故意用一组能揭示装配干涉的数据。每次执行选用新目录。

```sh
hksop layout docs/examples/original-controls.json --bundle before
hksop verify before
hksop-library mount-blocks
hksop-creator create-customize before/result.json M --station M
hksop-creator verify M
hksop-library read M
hksop layout docs/examples/original-controls.json --module M --bundle returned --review-assembly board
hksop verify returned
```

1. 原图给出板面坐标和光路。工位 M 的柱脚中心在 (150, 125) mm，目标镜心在 (145.75, 125, 87.5) mm。方向由三维光束求得，保留各边的半径。对已有套件，沿用登记的镜面方向和真实作用点偏移。新基准用 `record="custom"` 和 `adjustments.M.normal_az_deg` 给出。
2. `before/result.json` 中 `settings` 是相对工位的需求。独立微调块的实际读数看 `blocks`。本例使用 LX7-R0、AI21-C-R0 和 L50-UP-C-R1。LX7 沿一条导轨移动，反向选格另查相邻柱位。单块行程、角度、粗调销孔和预留量都要满足。不得把绝对偏航角直接当成上片读数。
3. Creator 只读库内有证据的 STEP。缺少资产时停在待解，不生成替代件。 `M/review.json` 带原图指纹、工位、原件修订、HKSOP/0.7 方向映射与文件校验值。实体证据见 `hksop-creator verify M`。公开的目录条数无法证明已挂接实际几何。
4. `--module` 复核原图和工位。`returned/board.svg` 标明 BLOCKED。`board/review-board.step` 将原件装到实际锚点，`board/review-board.json` 给出回读镜心、反射面法线、板孔、交叠和光束检查。每个未解决工位须有评审模型，其他套件须能绑定正式几何。回装路径保留所有待解项，不会把 `--review-assembly` 结果交给正式安装路径。
5. `hksop verify` 只验证回放。即便反射方向和板孔吻合，原 M4×30 仍可能与 LX7 固定件相交。名义镜片与 S5 后座也会交叠。图上目标高度与实体高度必须分别核对。若本例要求 62.5 mm，三块原件仍会叠到 87.5 mm，须修改接口设计，不能平移整套实体来掩盖这 25 mm。

## 更多工位

请求中用 `"adjustments":{"*":{}}` 打开全板检测。按站指定 `axes`、`reserve`、`blocks` 或 `radius_mm`。恢复同一个请求时，保留 `--auto-adjust` 等选项和此前的全部 `--module`。工位受阻时 `review_returned` 可为真，`installed` 仍为假，原愿望保留。回放只校验数据，实体须在本机另加 `--review-assembly` 检查。旧版 `HKSOP-Mount/1` 文件只用于旧包回放，禁止与原件评审混用。

用 `hksop layout --example adjustable` 检查[同板两个工位](../plugins/hksop-optics/hksop/examples/adjustable.json)。M 由直装偏航和横装俯仰组合，L 使用单轴横移，两套共用八个不同的板孔。[旧输入](../tests/fixtures/archived-adjustable.json)保留在回放测试中。

回装评审对包围盒相交的候选实体按两种顺序求交。交换顺序影响体积结论或属于已知不稳定的原装镜架内部零件对时，`geometry.uncertain_contacts` 记录两个读数及原因。此类结果保留待复核状态。已有明确碰撞或遮挡时仍判几何失败。
