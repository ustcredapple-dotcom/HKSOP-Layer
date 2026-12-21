# HKSOP/0.7 graph reference

For the mathematics of composition, robust design and recursive verification, see [HKsop Language](../../../hksop/language/README.md) · [中文教程](../../../hksop/language/README.zh-CN.md) · [光学映射词典](../../../hksop/language/maps.zh-CN.md). This reference describes the executable JSON format.

Supply a UTF-8 JSON `document`. Choose `mode` from `intent`, `candidate`, `record`. Set `root` to one map ID. Vector, map and factor IDs share a case-sensitive namespace matching `[A-Za-z_][A-Za-z0-9_]*`.

## Runnable example

Two directions share an incoming drift and respond oppositely to one actuator. This graph needs no external models.

```json
{
  "format": "HKSOP/0.7", "id": "Steering", "mode": "candidate", "root": "Pair",
  "units": {"da": "urad"},
  "vectors": {"I": {"v": {"da": "@e"}}, "A": {}, "B": {}},
  "factors": {
    "u": {"role": "control", "unit": "urad", "value": 0, "range": [-2, 2]},
    "e": {"role": "noise", "unit": "urad", "value": 0, "range": [-1, 1]}
  },
  "maps": {
    "Pair": {
      "op": "expr", "in": ["I"], "out": ["A", "B"],
      "expr": {"A.da": ["+", "I.da", ["*", 2, "@u"]],
               "B.da": ["-", "I.da", ["*", 2, "@u"]]}
    }
  },
  "constraints": [
    {"use": "target", "lhs": "A.da", "cmp": "==", "rhs": 4},
    {"use": "target", "lhs": "B.da", "cmp": "==", "rhs": -4},
    {"use": "accept", "lhs": ["-", "A.da", "B.da"], "cmp": "==", "rhs": 8},
    {"use": "accept", "lhs": ["+", "A.da", "B.da"], "cmp": "==", "rhs": 0, "tol": 2}
  ]
}
```

Expect rank 1 and a joint nominal witness `{"u":2}`. At the declared setting `u=0`, the first acceptance test fails. Set `factors.u.value` to 2 and rerun. The difference stays at 8 and the sum spans [−2, 2] µrad. Both tests pass at this setting.

## Build vectors V and maps F

- A vector records fields at a reference plane. Connect stages by reusing its ID. Root input `v` sets initial values. Other `v` entries assert locked equality against predictions. Omit unconstrained fields. Use `null` for unknowns and `"*"` for design choices outside records.
- Maps read ordered `in` ports and write ordered `out` ports. Keep every level acyclic. Each internal vector has one producer and one consumer. Reserve `"shared":true` for read-only shared state. When tracking power, write an explicit splitting law.
- Set `"op":"group"` and list direct `children`. Attach every non-root map once. Child boundary ports must match the group. For recursive search, supply `rules` alongside `document`. Map each abstract operation to a list of complete subdocuments. Preserve parent constraints, port counts and order. A replacement may introduce more named operations. Resolve all leaves before solving.
- With `"op":"expr"`, assign every output field in `expr` using only inputs and factors. For a registered operation, put model arguments in `params`. Use prefix arrays with binary `+ - * /` or unary `neg abs sin cos sqrt`. Declare `units` per field. Use `rad` for trigonometry, `"1"` for dimensionless values, `["scale",0.001,"um","mm","I.dx"]` for conversion and `{"$q":[2,3]}` for exact fractions. Align frames explicitly.

## Share physical factors

Use one `@ID` per physical cause. Every reference shares its value across branches. Give a repeated pass a new map and reuse the device’s factors. Give independent devices distinct IDs.

Each factor declares `unit`, current `value` and `role`. Use closed `range` for continuous nonfixed factors or `choices` for discrete settings.

| Role | Meaning |
| --- | --- |
| `fixed` | Known constant, no travel |
| `design` | Chosen once for the design |
| `install` | Fixed after assembly |
| `control` | Adjustable setpoint |
| `noise` | Disturbance after locking |
| `goal` | Externally requested value for a coverage contract |

## Apply constraints C

Compare `lhs` to `rhs` with `cmp` of `==`, `<=` or `>=`. Nonnegative absolute `tol` defaults to zero. Residuals use left minus right. Set objectives in the parent document. The diagnostic `targets` list only selects rows.

| `use` | Question |
| --- | --- |
| `domain` | Which joint states are physically possible? |
| `window` | Which measured or positioning conditions must hold? Report conclusions as conditional. |
| `target` | Can one control setting meet every nominal goal simultaneously? |
| `accept` | With current controls locked, do all allowed disturbances pass? Acceptance never trims predictions. |

For linear polarization, declare `"phi":{"unit":"deg","period":180}` in `units`. Propagate unwrapped coordinates and respect mechanical stops. Direct equality uses the shortest signed residual in [−P/2, P/2). Specify `period` on compound comparisons involving periodic fields. Use `"period":null` for unwrapped inequalities. Check `reach_parts` and `locked_parts` for gaps.

## Report evidence

The exact solver handles static affine expressions, numeric constants, bounded continuous controls and noise, and periodic equalities. Separate the nominal `witness`, current `accept` and any rechecked robust setting. Rank alone cannot prove reachability.

Return `unknown` for missing data, unresolved models, unsupported proofs, solver budget exhaustion or acceptance over an empty locked domain. A nonlinear working point and local Jacobian cannot certify an interval. Discrete optimization and full `contract` coverage across installations and goals are unsupported. Use `fail` for a demonstrated violation or infeasibility and `invalid` for malformed input.

## Tunability belongs to the map

A vector describes a beam at one setting. Reuse `power`, `freqShift`, `da` and `db` across all visits. The factors that a map references carry the control domains. The [tuning contract](tuning.md) attaches requirements to named components of an existing graph. Its `mapping.fields` result describes their response to the same physical controls. Never add a separate tunability coordinate to the vector.
