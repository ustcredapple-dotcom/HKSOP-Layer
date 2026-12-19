# Optical maps and component checks

Choose model IDs in `models`. For each map, declare all port IDs in `vectors`. Use one input and one distinct output unless specified. An output contains all fields propagated by the map. A repeated physical pass needs a new map ID and new vector IDs.

## Compact models

| Model | Operation | Parameters and result |
|---|---|---|
| `ray1@2` | `identity` | Omit `params`. Copy `dx` in µm and `da` in µrad. |
| `ray1@2` | `space` | Numeric `length` L ≥ 0 mm. x′ = x + Lα/1000. |
| `ray1@2` | `lens` | Numeric, nonzero `focal` f in mm. α′ = α − 1000x/f. |
| `ray1@2` | `mirror` | Required `turn` list, optional `sign` s = ±1, default +1. x′ = sx, α′ = sα + 2Σgᵢuᵢ. |
| `ray1@2` | `split` | Two or more outputs. Give one ±1 per output in `signs`. Multiply both ray coordinates by that sign. Geometry only. |
| `gaussian@1` | `q_space` | Numeric `length` L ≥ 0 mm. q′ = q + L for q = `qRe` + i`qIm` in mm. |
| `polarization@2` | `hwp` | `axis` in degrees or `@ID`. Linear azimuth `phi` in degrees follows φ′ = 2·axis − φ. Compare modulo 180° while propagating unwrapped angles. |

Use `"op":"space+q_space"` with both models and a shared `length` to carry ray and q together. For mirror terms use `"turn":["@tip",{"factor":"@bias","gain":-1}]`. Each mechanical angle u is in `urad`. Gain is dimensionless and defaults to 1. Use each factor once per axis. The local coordinate sign applies only to incoming deviations.

## Multichannel model `bench@1`

Give `params.fields` as a nonempty list of distinct input fields. Include every channel that must survive. Unaffected fields pass through. Numeric parameters accept literals or unit-matched `@ID` references, except signs, gains and orders, which are literals.

- `lambda` in `nm` must be positive. `freqShift` in `MHz` tracks offset separately.
- Supply complete pairs `dx,da` and/or `dh,db` in `um,urad`. For a Gaussian beam use both `qRe,qIm` in `mm` with `qIm > 0`.
- `power` P in `mW` must be nonnegative. Polarization requires `power,s1,s2,s3`, all in `mW`, with ‖s‖ ≤ P. Pure P and S inputs have s₁ = +P and −P respectively, with s₂ = s₃ = 0.
- Any bench operation can apply scalar `eta` in [0,1] to power and all Stokes components. Supplying it requires `power`. Default efficiency is 1 where optional.

| Operation | Parameters beyond `fields` | Effect |
|---|---|---|
| `bench_space` | `length` ≥ 0 mm | Apply the drift above to each ray plane and q. |
| `bench_lens` | `focal` ≠ 0 mm | Requires a ray or q. Apply the thin-lens slope change and q′ = q/(1−q/f). |
| `bench_mirror` | Optional `turn,sign` for dx/da and `tilt,sign_y` for dh/db | Same mirror law per plane. Lists also accept literal mechanical angles. |
| `bench_hwp` | `axis` θ in `deg` | Ideal half-wave plate. P input gives s₁′ = P cos(4θ), s₂′ = P sin(4θ). |
| `bench_qwp` | `axis` θ in `deg` | Ideal quarter-wave plate. P input at 45° gives s₃′ = −P using s₃ = 2 Im(conj(Ep) Es). |
| `bench_dual` | `qwp` and `hwp` in `deg` | Apply both axes in `order`, either `QWP_HWP` (default) or `HWP_QWP`. |
| `bench_pbs` | Full Stokes vector | Two outputs in order. Transmitted P power (P+s₁)/2, reflected S power (P−s₁)/2. |
| `bench_sampler` | `reflectance` r in [0,1], requires `power` | Two outputs in order. Transmit fraction 1−r, reflect fraction r. |
| `bench_aom` | `rf` ≥ 0 MHz, `order` −1, 0 or +1 | Add order × rf to `freqShift`. One selected order. Require `eta` if tracking power. |
| `bench_aom_rf` | `device`, `rf` in MHz, `drive` in W, signed `order` and [calibration](tuning.md) | One selected first order. Couples power, Stokes, frequency and pointing in the local frame. Share both factors across visits. |
| `bench_isolator` | `eta`, optional `axis` in `deg` | Forward attenuation. With axis, first project the Stokes vector through a linear analyzer. |
| `bench_coupler` | `eta` | Apply the supplied coupling efficiency. |

For an ideal 100 mW P input, the following `maps` entries produce 50 mW per output. Declare vectors `I,W,T,R` and connect the maps inside a group.

```json
{
  "H": {"op":"bench_hwp","in":["I"],"out":["W"],
        "params":{"fields":["power","s1","s2","s3"],"axis":22.5}},
  "P": {"op":"bench_pbs","in":["W"],"out":["T","R"],
        "params":{"fields":["power","s1","s2","s3"]}}
}
```

## Discover and verify hardware

Tool inputs for a 399 nm design

| Tool | JSON arguments |
|---|---|
| `query` | `{"field":"da","wavelength_nm":399}` |
| `select` | `{"kind":"mirror","wavelength_nm":399,"filters":{"diameter_mm":25.4}}` |
| `check_part` | `{"sku":"AOM10-399-100","kind":"aom","wavelength_nm":399,"filters":{"rf_mhz":100,"min_clear_mm":1}}` |

Use `query` for bench operations affecting a field. Select from `mirror,lens,hwp,qwp,pbs,sampler,aom,isolator,coupler,dump,mount`. Optical parts are LBTEK. Bands include both endpoints. Single lines match exactly. Numeric `min_` and `max_` filters are inclusive. Unknown values cannot satisfy a filter. An empty result means no catalog match. For example the 532 ± 20 nm AOMs exclude 556 nm.

Use `check_part` on each proposed SKU. A `pass` covers requested fields only. A contradiction gives `fail`. Missing data or an unverified proxy gives `unknown` unless a contradiction exists. Retain manufacturer `source` links and unresolved checks.

## Bind a steering mirror and a lens

Use `models=["ray1@2"]` for this document. The two `bind` requests below supply the missing `turn` and `focal` parameters.

```json
{
  "format":"HKSOP/0.7","id":"Steering","mode":"candidate","root":"Arm",
  "vectors":{"I":{"v":{"dx":0,"da":0}},"R":{},"B":{},"O":{}},
  "maps":{
    "Arm":{"op":"group","in":["I"],"out":["O"],"children":["M","D","L"]},
    "M":{"op":"mirror","in":["I"],"out":["R"]},
    "D":{"op":"space","in":["R"],"out":["B"],"params":{"length":100}},
    "L":{"op":"lens","in":["B"],"out":["O"]}
  }
}
```

1. `{"kind":"mount","sku":"LOUC1-DR","maps":["M"],"wavelength_nm":null,"instance":"holderA","axis":"tipA","turns":0.001,"limit_urad":100}`
2. `{"kind":"lens","sku":"CX10613","maps":["L"],"wavelength_nm":399,"instance":"objectiveA"}`

Pass the two returned component libraries in `catalogs`. Leave bound parameters and `hardware` unset. For bench maps keep `params.fields`. Use one instance with all map IDs for repeated passes, separate instances and factor IDs for independent controls.

The mount binds one screw axis. Check its mirror optic separately, e.g. `BDM1-UVA`. For the generic mount proxy only, Kungshu `LOUC1-DR` and `LOUC1-LL` use LBTEK `MT-AM1S5` reference data, `LOUC2-DL` uses `MT-AM2S5`. At 0.40° per turn the example gives 6.981 µrad mechanical tilt, 13.963 µrad reflected deflection and 1.396 µm offset at the lens. With nominal f = 100 mm, output slope is zero. The focal length is specified at 587.6 nm. Verify dispersion at the operating wavelength.

These laws assume paraxial rays and ideal polarization optics. Verify clear apertures, mounting geometry, actual losses, fiber mode overlap, reverse isolation, actuator calibration, backlash and lock drift separately. A nominal solution or local Jacobian cannot certify these quantities or authorize manufacture.

See [standard kit maps](kits.md) for the installed LL on UMA1. Use the kit datum and supply the mechanical trim directly in µrad.
