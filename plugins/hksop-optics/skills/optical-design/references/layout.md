# Plan a board or synthesize a fiber splitter

Use `layout` for specified parts and connections. Use `propose` to generate a passive fiber distribution from output power requirements. Send one JSON object to the chosen tool. Give lengths in mm and angles in degrees. The origin is the lower left. Positive angles run counterclockwise from +x.

## Place parts with `layout`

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

Required settings are `board_mm`, `spacing_mm` and boolean `independent_power`. Spacing fixes the Euclidean distance between the **last two** output centers. Optional `output_positions_mm` supplies one center per output in order. Choose `+x`, `-x`, `+y` or `-y` for `direction`. Set `steering` to require or exclude mirror pairs, or omit it to try both. Override `sizes` by kind or instance ID before rotation. Default gap, margin and beam radius are 3, 5 and 1 mm. Both tools default to a budget of 4096. The synthesis budget covers all layout trials together.

Contradictory power bounds or insufficient available power return `fail`. Exhausting the candidate family returns `unknown`. A returned `design` with `nominal: "pass"` satisfies the modeled working point. Overall `state` stays `unknown`. Inspect `output_mw`, `angles_deg`, `power_balance`, `trials` and `unresolved`. Rank applies locally. Confirm optical losses, mounting, internal gate clearance, adjustment range and proxy data before use. Neither tool releases manufacturing.
