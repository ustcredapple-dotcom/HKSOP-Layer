# Plan a board or synthesize a fiber splitter

Use `layout` for specified parts and connections. Use `propose` to generate a passive fiber distribution from output power requirements. Send one JSON object to the chosen tool. Give lengths in mm and angles in degrees. The origin is the lower left. Positive angles run counterclockwise from +x.

## Place HKsop kits with `layout`

Start with the [installation rules](../../../hksop/standards/engineering/assembly.md). A board station references one complete kit. This example uses the published mounting geometry. No guessed enclosure dimensions are needed.

```json
{
  "board_mm": [250, 200],
  "nodes": [
    {"id": "I", "kind": "port", "center_mm": [100, 0]},
    {"id": "M", "kind": "mirror"},
    {"id": "O", "kind": "port", "center_mm": [250, 100]}
  ],
  "edges": [
    {"from": "I", "to": "M", "angle_deg": 90, "radius_mm": 2},
    {"from": "M", "to": "O", "angle_deg": 0, "radius_mm": 2}
  ],
  "placement": {
    "board": {"origin_mm": [12.5, 12.5], "pitch_mm": 12.5},
    "height_mm": 62.5,
    "stations": {
      "M": {"record": "adjustable-1-45", "anchor_mm": [100, 100], "yaw_deg": 0}
    }
  }
}
```

Use `hksop-library show ID` to inspect each station. Check `entries.kits.layout`, optical slots and height. In `placement`, supply stations, the actual board grid and any `occupied_holes_mm`. Defaults are the dimensions in this example for pitch, first hole and height. A board with another hole phase needs its own `origin_mm`. The regular grid stops at the opposite edge margin. Exclude unavailable holes. Review nonuniform boards separately.

`center_mm` is the optical datum. An explicit `anchor_mm` determines it. If both are supplied they must agree. Alternatively, supply `positions_mm` or let the solver place a station from a connected edge. The first hole determines a necessary offset for the search. Every rotated hole and the full box are then checked. An optional `size_mm` adds a centered reservation. `kind: "port"` denotes a physical boundary plane without a body. A missing item requires a real reservation, remains `unknown` and must not be disguised as a port. Read `placement.stations` and `placement.missing` in the output. The SVG in a layout bundle is included in replay.

Check the actual `actuation` against setup, recovery between runs and shot commands. This example assumes no remote correction. To require a motor on M set `placement.stations.M.motorized` to 1. Use 0 to exclude a motor or omit it for either. A missing drive record for a requested check gives `unknown`. Recheck the face normal, clearance, travel and sensitivity after swapping kits. On a registered planar mirror, each incoming route gives `incidence_deg` from the solved ray and surface normal. Use that angle and the local optical beam radius with `check_part`. The route radius may include mechanical clearance. For a tilted or moving beam use the 3D ray at each setting. A layout pass covers mounting only.

## Study declared envelopes without mounting data

The following syntax remains available for geometry studies. A pure envelope result provides no mounting evidence.

This request fixes the launch and receiver. The solver must locate the turning mirror. The beam leaves the source at (30, 30), turns at (100, 30) and reaches the receiver port at (100, 70).

```json
{
  "board_mm": [160, 100],
  "gap_mm": 3,
  "margin_mm": 5,
  "budget": 128,
  "nodes": [
    {"id": "S", "kind": "source", "size_mm": [20, 20], "center_mm": [20, 30],
     "ports": {"exit": {"offset_mm": [10, 0], "angle_deg": 0}}},
    {"id": "M", "kind": "mirror", "size_mm": [12, 12], "turn_deg": 90},
    {"id": "T", "kind": "sensor", "size_mm": [20, 20], "center_mm": [100, 80],
     "ports": {"entry": {"offset_mm": [0, -10], "angle_deg": 90}}}
  ],
  "edges": [
    {"from": "S.exit", "to": "M", "length_mm": 70, "radius_mm": 1},
    {"from": "M", "to": "T.entry", "length_mm": 40, "radius_mm": 1}
  ],
  "distances": [
    {"from": "S", "to": "M", "axis": "x", "distance_mm": 80, "tol_mm": 0.1}
  ]
}
```

- Supply `board_mm` as [width, height], a nonempty `nodes` array and an `edges` array. Each node needs a unique dot-free `id`, a `kind` and its full axis-aligned `size_mm`. Give at least one node per connected component a fixed `center_mm` or a finite list of `positions_mm`. Leave other centers open for placement.
- An endpoint is a node center or `node.port`. Port offsets are relative to the center and must lie within the envelope. Port angles describe **beam travel** at both ends. Node `in_angle_deg`, `out_angle_deg` and `turn_deg` constrain the incident direction, outgoing direction and signed change. Add a node at every bend.
- For each straight segment, specify `length_mm` or `lengths_mm`, optional inclusive `min_mm` and `max_mm`, and `angle_deg` or `angles_deg`. Unspecified lengths and angles can require sampling. Default `step_mm` is 12.5. Give `radius_mm` explicitly to check a beam with finite width against the board and third-party envelopes. It defaults to zero. Default gap and margin are 1 and 0 mm.
- `distances` constrains **centers**. Omit `axis` for Euclidean distance or use `x` or `y` for absolute separation on one axis. `tol_mm` defaults to zero.

Read `parts`, `routes`, `evaluated` and `issues`. A `pass` verifies the declared planar geometry only. A `fail` excludes all specified finite alternatives. Exhausted sampling or search budget returns `unknown`. Correct invalid fields or contradictory port definitions before retrying.

## Synthesize a fiber network with `propose`

First apply the [operating requirements](../../../hksop/standards/engineering/operation.md). Do not convert beam counts into fiber outputs or a power ratio into independent attenuation. A first family tries registered kits with or without attenuation, with local steering on a regular 12.5 mm grid. It supports four cardinal directions, a free launch and free receiver positions. The final two heads are constrained by `spacing_mm`. For three heads, try `board_mm: [900, 600]` and `spacing_mm: 100`. Read `placement` separately from power, alignment and aperture. A kit match still requires the correct optics and adapters. Custom sizes or fixed receiver positions use the general envelope planner. On a small board a nominal candidate may have `placement: "unknown"`. Bind kits with `layout` and recheck optical propagation after any move.

```json
{
  "document": {
    "format": "HKSOP/0.7", "id": "Distribution", "mode": "intent", "root": "Split",
    "units": {"lambda": "nm", "power": "mW"},
    "vectors": {"I": {"v": {"lambda": 399, "power": 100}}, "A": {}, "B": {}},
    "maps": {"Split": {"op": "unknown", "in": ["I"], "out": ["A", "B"]}},
    "constraints": [
      {"use": "target", "lhs": "A.power", "cmp": ">=", "rhs": 20},
      {"use": "target", "lhs": "B.power", "cmp": ">=", "rhs": 20}
    ],
    "meta": {"input": "fiber", "outputs": "fiber"}
  },
  "requirements": {
    "board_mm": [450, 350], "spacing_mm": 100, "direction": "+x",
    "independent_power": true, "input_efficiency": 0.9, "coupling_efficiency": 0.8
  }
}
```

Provide one unbound mapping with one input and 2–32 ordered outputs. Set delivered power bounds on each output. The rule assumes P-polarized continuous light. Both efficiencies are fractions in (0, 1] and default to 1. In the example the 90 mW launch supports at most 72 mW total delivered power. The nominal result delivers 28 mW per fiber and retains adjustment range.

Required settings are `board_mm`, `spacing_mm` and boolean `independent_power`. Spacing fixes the Euclidean distance between the **last two** output centers. Optional `output_positions_mm` supplies one center per output in order. Choose `+x`, `-x`, `+y` or `-y` for `direction`. Omit `steering` to reserve a dedicated steering pair at every receiver. Explicit false produces only a power study. Check [independent alignment](../../../hksop/standards/engineering/coupling.md) and the returned `coupling` report. Override `sizes` by kind or instance ID before rotation. Default gap, margin and beam radius are 3, 5 and 1 mm. Both tools default to a budget of 4096. The synthesis budget covers all layout trials together.

### Fixed total, scheduled ratios

With `independent_power: false`, optionally supply `requirements.ratio_scan`, an ordered list of shots. Each row gives nonnegative relative weights for **all** named outputs and must have a positive sum. For example `[{"A":1,"B":1,"C":1},{"A":2,"B":1,"C":1}]` changes only the first tap. Output order comes from the root, not the key order in a row.

The passive cascade uses all available power, equal declared efficiencies and exact conditional ratios. It computes which angles must change and locks the remaining controls, including steering, for replay. Read `ratio_scan.axes`, `locked`, `shots` and each row's `dark` ports. A dark port has no defined polarization. All original constraints still apply at every shot. A combined independent absolute power and ratio program needs an explicit graph. If a registered placement fails, an envelope proposal does not establish installed actuation.

The ratio schedule covers power distribution only. `propose` defaults to manual holders outside those moves. Check drift recovery separately before accepting a layout. For remote realignment bind the required mounts and rerun `layout` and the optical checks. `independent_power: true` asks for local independent setup authority, not automatic changes during an experiment. Power rank includes setup controls. Bind and check any PM conditioning explicitly, including its incident states, reachable set, locked projection, errors and timing. Never use the power result as a PM certificate.

Contradictory power bounds or insufficient available power return `fail`. Exhausting the candidate family returns `unknown`. A returned `design` with `nominal: "pass"` satisfies the modeled working point. Overall `state` stays `unknown`. Inspect `output_mw`, `angles_deg`, `power_balance`, `trials` and `unresolved`. Rank applies locally. Confirm optical losses, mounting, internal gate clearance, adjustment range and proxy data before use. Neither tool releases manufacturing.

## Find a post position from port vectors

Use `place_mirror` before declaring a translation out of range for a single horizontal turn on a post. Send the original reference points and propagation directions. Do not prescribe an intermediate point, a hole group, a base angle or a reading. This example uses two unit directions at a common height.

```json
{
  "Vin":  {"p_mm": [71, 115, 62.5], "dir": [0.6, -0.8, 0]},
  "Vout": {"p_mm": [119, 99, 62.5], "dir": [0.6, 0.8, 0]},
  "C": {"board_mm": [200, 150], "pitch_mm": 12.5,
        "edge_to_first_hole_mm": 12.5, "occupied_holes_mm": []}
}
```

Run `hksop place_mirror request.json` or use the same MCP tool. The board origin is the lower left of its top face, +Z up. The service intersects the input ray and the back-projected output ray, tests a cardinal mirror normal and traces to the plane at `Vout.p_mm` normal to `Vout.dir`. The geometric checks accept `port_tol_mm`, `angular_tol_deg`, `min_height_mm`, `nominal_axis_mm` and `allowed_height_deviation_mm`. The centered carrier must fit the row directly. No transverse offset or off-center mirror hit is used to extend travel.

The model assumes a square M6 post with holes at (±pitch, ±pitch) about its axis. Set `post_width_mm` (default 35), `min_body_edge_mm`, `occupied_holes_mm` (XY pairs) and `allowed_base_yaw_deg` for the actual board. Use a matching attached library. The service checks the local grid report and the record's translation limits. Reversal also needs a symmetric interface, a linked reverse reference pose, clearance samples and two available adjacent post sites. The post, base and slide rotate together. The carrier and optical normal stay fixed. Full model hashes are checked separately by `audit-library`.

- By default the service tests both bracketing positions along the mirror tangent. Set `allow_reindex` or `allow_reverse` to false to forbid the corresponding operation. The initial site is the preceding grid point along the forward feed. Use `translational_axis` to restrict the world direction to X, Y, +X, −X, +Y or −Y (ASCII signs). Preserve explicit constraints.
- Inspect `trials` for rejected alternatives. Among feasible candidates the smallest nonnegative reading wins, then forward mounting, then record ID. The signed world motion is `displacement_mm`. Read `anchor_mm` as the post axis and `holes_mm` as the four board fasteners. At zero carrier yaw the mirror faces +Y.
- A missing library returns `unconfigured`. No supported solution returns `unknown`. A `candidate` covers the ray geometry, post placement and motion screen only. Review `unverified_fields`, installed height, locking access, actual power, aperture and full interference in the assembly. Use `adjustment` for a fixed mechanical reading or another motion axis.
