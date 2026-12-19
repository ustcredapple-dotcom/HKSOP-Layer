# Optical realization · 光路实物化

Run one graph through **logic → plan → assembly**. The agent selects the optical topology, settings, reviewed hardware and port planes. Layer checks that these decisions describe the same scene. Start with the [lens pair](../realization/relay.json) or read `hksop://realization/relay` from MCP.

## Request

- `document` is an HKSOP graph. Use `models` (default `["bench@1"]`), `catalogs` and `standards` as in `trace`. Express each nonzero propagation distance as a `bench_space` map in mm. Use `hardware` for repeated visits to a single kit.
- `through` is `logic`, `plan` or `assembly` (default). Each run starts from the input and can only advance after the preceding check passes. A pass is local to the requested prefix.
- `placement.board` gives `size_mm` [width, height, thickness], `pitch_mm`, `origin_mm` [first x, first y] and `hole_diameter_mm`. Use equal opposite margins. The origin of the world frame is the lower left corner of the top face. +Z points up. A 300 × 200 mm board with 12.5 mm margins and pitch has 23 × 15 holes.
- `placement.ports` binds every root input and output to `point_mm` [x,y,z] and a unit `dir` [x,y,z] in the direction of propagation. Propagate `qRe`, `qIm` and `lambda` through the graph for local Gaussian spot sizes. For legs without q, provide a conservative path-wide `placement.beam_radius_mm`. The [projected aperture rule](engineering/aperture.md) applies to every finite stop, even with a fallback radius.
- `placement.stations` maps each hardware ID (otherwise its map ID) to a kit `record`, optional `yaw_deg` about +Z and optional fixed `anchor_mm` [x,y]. If omitted, Layer infers the anchor from the incoming ray hit and the rotated optical center offset. Use `components` to inspect the kit, BOM holds and available datums. No host paths are accepted.

Use `{"auto":true}` at a station to match a complete registered BOM and STEP. Constrain eligible poses with `candidates` and mechanical needs with `requirements`. Add `placement.search` to enumerate permitted changes in propagation distances. Each attempt repeats the trace and all requested stages. Inspect `selection.json`, including failed trials. An exhausted search is inconclusive. Only a passing `assembly` run verifies static geometry.

For a lens or PBS, provide one matching entry in the kit's `physics.opticalSlots`. Its `replacesComponentId` must resolve to the actual BOM line. Layer checks the registered model and working wavelength against the optical catalog. Lens maps must use that SKU's nominal focal length. The example uses the [BCX10613-A](https://www.lbtek.com/product/17) at 532 nm and a nominal 100 mm focal length, with propagation legs of 100, 200 and 100 mm. It assumes ideal thin lenses and does not compensate dispersion. Splitters require `openPortsLocalDeg` in addition to the diagonal. Other supported geometries do not imply a catalog match. Inspect `catalog_checks` per station.

## Optical solids

A kit needs review status, placement permission, registered optical datums, mounting offsets and one assembly STEP. For each kit identify the optical solids by inspecting the exact STEP revision. Prefer `interfaces.opticalRegistration` in the kit record. With older packs supply the same object under the station's `optical`. A request cannot override the library's registration. For example, the lens-pair fixture uses

```json
{
  "step_sha256": "acdfacb02a0cd6d6af8a9a76ae41af0597c2da9b50e0cd8c920797ee860ba932",
  "members": [6],
  "clear_radius_mm": 3
}
```

Indices start at zero in Open CASCADE's solid traversal order on import. Record only the interacting glass or mirror substrate. The declared clear radius is an engineering assumption unless substantiated by the part record. Reinspect after any asset or traversal change. A matching digest and bounding box cannot identify optical material on their own. Never suppress a housing, support or fastener to clear a ray. The exemptions apply only on incident and outgoing legs for this station. Keep them in the report for review. Unregistered kits cannot pass assembly verification.

## Run and inspect

Install `python -m pip install '.[cad]'` from the repository root with the same Python as the agent, then attach the local pack with `hksop attach-library /absolute/path/to/pack`. Alternatively set `HKSOP_LIBRARY` to the absolute pack directory. Keep each review directory together.

```sh
hksop realize --example relay --through logic --bundle graph
hksop realize request.json --through plan --bundle layout
hksop realize request.json --bundle complete
```

| Stage | Output and acceptance |
| --- | --- |
| 01 | `01-logic.svg` and `01-trace.json` show the topology and working-point checks. For a graph still under development, `schematic` draws it independently. |
| 02 | `02-apertures.json` gives each incident beam, projected clear diameter, signed margin and clipping bound. `02-scene.json` and `02-board.svg` use the kit assets, board grid and pose matrices. Check actual seating, hole alignment, unique hole ownership, part extents, ray hits and output directions. The earlier proposal's `board.svg` is an envelope. |
| 03 | `03-assembly.step`, `03-preview.png`, `03-viewer.html` and `03-verification.json` share the scene. The viewer uses a display mesh. The tests run on solids read back from the exported STEP. Inspect solid counts, validity, changes in bounds and volume, internal and external overlaps, beam obstructions and exemptions. |

Open `index.html` locally. `request.json` preserves reproducible inputs and `manifest.json` records per-stage state, artifact sizes and SHA-256 hashes. CLI exit codes are 0 for a passing prefix, 1 for a failed or unresolved review and 2 for invalid invocation. Re-run into a fresh directory after edits. `hksop verify` is for earlier proposal bundles.

For MCP, call `realize` with the same JSON. A document may reference `{"$result":"ID","pointer":"/design/document"}`. If that graph uses abstract operations, first expand it into supported maps and propagation legs. Read `manifest.json` or listed filenames with `read_artifact` using `{"id":"BUNDLE_ID","name":"01-logic.svg","offset":0}`. Append decoded bytes and follow `next_offset` until null. Only the last three review directories survive within one server process. Files can contain private model data.

## Verification limits · 验证边界

The current scene resolves nominal centered rays with static poses. Supported interactions include through-axis lenses and waveplates, mirror reflection and splitter transmission/reflection when the matching interface exists. The assembly models cylindrical board holes at the declared diameter. Thread form, screw engagement, motion sweeps, access, optical efficiency, alignment stability and fabrication need separate evidence. Use `adjustment` and `place_mirror` for candidate presets. A moving or tilted block requires registered geometry at the selected pose and a compatible ray law. Leave unsupported mappings unresolved.

先审逻辑图和工作点，再核对真实套件、孔位、板边与出射方向，最后回读装配 STEP 检查相交和挡光。无法绑定实物、缺失姿态或资料不足时保留已有成果，说明缺口。用户提交的通光半径和光学实体编号需要复核。静态通过不等同于动态行程验证、实物试装或加工放行。
