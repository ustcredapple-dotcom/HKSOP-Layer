# Mechanical presets · 机械预调

## Return adjustable stations

1. Try standard Library kits and permitted poses first. For a residual X/Y offset, yaw or pitch, call `layout` with `adjustments: {"*":{}}`. See `example` with `{"name":"adjustable"}` or the [two-station input](../../../hksop/examples/adjustable.json). Preserve the physical datum, both neighboring rays, boundary port heights and beam envelopes. Name a station explicitly to retain an axis at zero or reserve travel. An unassigned station may need a registered kit or a custom zero normal.
2. Distinguish `kept_standard` from `wishes`. Use `read_result` with pointers `/wishes` and `/mounts` when needed. Keep the project fingerprint and exact fractions. Require both a complete wish and a viable plan. Resolve layout conflicts and missing data before making a part. No new block can satisfy `stock_only` or `live`. A blocked preset stays withheld.
3. Give the unchanged `result.json` or the individual wish to Creator. Locally use `hksop-creator compose start/result.json M --station M`, then `hksop-creator verify M` and `hksop-library read M`. The STEP and mapping form one package. Return the complete Library output in the original request's `modules` array. Include previously returned modules. Inspect the actual station binding, offset, controls, hole use and unresolved wishes after every return.
4. MCP checks inline data. For actual solids, use `hksop layout original.json --module M --module L --assembly board --bundle final` locally with the same adjustment options. Inspect the emitted STEP verification, aperture and exit residuals. Require registered geometry for remaining stock stations. Never release hardware from a nominal fit. See [full instructions](https://github.com/ustcredapple-dotcom/HKSOP-Layer/blob/main/docs/adjustable-modules.zh-CN.md).

## AI21 and L50 mechanical presets

Use these records to plan a single unloaded rotation. The public [catalog](https://github.com/ustcredapple-dotcom/HKSOP-Library/blob/main/hksop_library/adjustments.json) contains geometry, mounting options, limits and asset digests. The attached library supplies the actual STEP, preview mesh, BOM and review evidence.

| Public SKU | Component ID | Axis and mount | Adapter face above board | Nominal mirror height |
| --- | --- | --- | --- | --- |
| `AI21-D-R1` | `ai21d-r1` | Yaw · direct | 12.5 mm | 50 mm |
| `AI21-C-R1` | `ai21c-r1` | Yaw · post | 25 / 37.5 mm | 62.5 / 75 mm |
| `L50-UP-C-R1` | `l50-up-ai21c-r1` | Pitch · side | — | 62.5 mm |

## Inspect the catalog

```sh
echo '{"kind":"adjustment","wavelength_nm":null,"filters":{"axis":"yaw"}}' | hksop select
echo '{"kind":"adjustment","wavelength_nm":null,"sku":"L50-UP-C-R1","filters":{"axis":"pitch"}}' | hksop check_part
```

Omit `aperture` for a mechanical lookup. A `check_part` result of `pass` confirms the requested nominal fields only. Read `status` separately.

## Resolve the mechanical angle

Pass `requirements.value` in degrees from the local zero. The initial mirror normal is +Y. Yaw rotates about +Z and wraps at 360°. Pitch rotates about +X within ±22.5°. Transform the returned `normal` into the optical frame and apply the reflection law to the incident ray. A single mechanical axis alone cannot establish arbitrary output directions.

```sh
echo '{"sku":"AI21-D-R1","requirements":{"axis":"yaw","value":22.5}}' | hksop adjustment_map
echo '{"sku":"AI21-C-R1","requirements":{"axis":"yaw","value":22.5,"adapter_face_mm":25,"post_clock_deg":270}}' | hksop adjustment_map
echo '{"sku":"L50-UP-C-R1","requirements":{"axis":"pitch","value":-12,"height_mm":62.5}}' | hksop adjustment_map
```

- **D** keeps all four M6 screws fixed. At +22.5° either M4-1 (0° + 22.5°) or M4-2 (45° − 22.5°) works geometrically. Use one lock hole. Only M4-1 matches the STEP.
- **C** at the specified post clock uses the 135° top pair, giving the 45° datum and −22.5° fine setting. A fixed foot has two datums. All eight require four possible foot orientations. Set `post_clock_deg` to preserve the current orientation. Remounting requires realignment. `height_mm` filters mirror height and `adapter_face_mm` filters mounting height. The taller post has `interface_only` evidence.
- **L50** uses the dedicated top-access plate `C-U-L50`. The single datum gives a fine setting of −12° in this example. The registered STEP shows +22.5°, so `step_pose_matches` is false.

Both yaw mechanisms have ±25° nominal slots. Their 5° overlap provides margin. The working limit stays at ±22.5° per datum. Scale divisions do not establish accuracy.

## Respect the engineering hold

```sh
echo '{"requirements":{"axis":"yaw","value":22.5}}' | hksop adjustment
```

Inspect `withheld`. Without an attached library, `adjustment` returns `unconfigured` and offline previews. With the corresponding [library records](../../../hksop/standards/intake.md) attached, inspect a record by ID.

```sh
echo '{"id":"ai21d-r1"}' | hksop components
```

`geometry_state: candidate` identifies a possible setting. `state: blocked` still prevents automatic placement. The nominal mirror overlaps the rear seat by 0.547 mm³ and the screw head clearance is only 0.028 mm. Remove the holder and UMA1 before readjustment. Verify load capacity and lock drift separately. No setting releases manufacture.

**审阅边界**　输入绝对机械角，输出粗档、档内微调量和局部镜面法向。出光方向还需结合入射光计算。柱脚固定时请指定 `post_clock_deg`。孔位可达仍需复核实物干涉、承载和锁紧角漂，三套机构均禁止自动装配及加工放行。
