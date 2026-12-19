# HKSOP standard kit maps

Use `select` with `kind: "kit"` and a null wavelength for the bundled poses. Each pose has a fixed local frame, a specific STEP digest and a matching record ID in a separate HKSOP-Library. The map remains usable without CAD.

| Kit SKU | Installed hardware | Output order | Reference aperture |
| --- | --- | --- | --- |
| `XYC1-XY50`, `XYC1-XY800` | H25, XYC1 and CS30-XY1D | T | 50 µm or 800 µm |
| `FM-IN`, `FM-OUT` | H12.5, FM01 and TMF-90 | R in, T out | 22 mm on the inserted mirror |
| `AC-0`, `AC-N13`, `AC-N2`, `AC-LP` | H12.5, AI21C, DC1F_R4 and MT-FLF1S | T, R | 11 mm or 18 mm for LP |
| `LL-UMA1-N13`, `LL-UMA1-N2`, `LL-UMA1-LP` | H12.5, AI21C, UMA1-R10 S5 and LOUC1-LL | T, R | 11 mm or 18 mm for LP |

All four families have a nominal 62.5 mm beam height and four 6.4 mm bores on a 25 mm square. The hole coordinates, datum and envelope use the center of the post at the seating plane as origin. The LL reference face sits 0.093406 mm forward along its normal and 0.0038 mm to the side. Use `datum_mm` for each installed pose. N13 and N2 preset the stage at −9.217474° and +9.217474°. LP uses −1.8° on a −90° base. Coordinate transforms already include those rotations.

## Trace an installed pose

```python
from hksop.tools import run

pose = run(
    "kit_map",
    {
        "sku": "LL-UMA1-N13",
        "instance": "filter1",
        "values": {"power": 10, "lambda": 532},
        "optics": {"eta": 0.8, "reflectance": 0.25, "trim_urad": 3, "beam_radius_um": 500},
    },
)
trace = run("trace", pose["request"])
assert trace["inside_domain_and_windows"]
assert trace["outputs"]["T"]["power"] == 6
assert trace["outputs"]["R"]["power"] == 2
assert trace["outputs"]["R"]["da"] == 6
```

These are illustrative inputs. The nominal directions in `record.directions` follow the front surface reflection law. Local beam deviations use the unrolled frame. The map preserves both transverse ray pairs. A small horizontal mechanical `trim_urad` adds twice its value to the reflected angle on LL. No screw pitch, calibrated range or locking precision is inferred. AC is a preset. Switching FM changes the pose and its sole output port. Reserve the full swept envelope when moving it.

For a two-port power calculation, supply the reflected fraction of surviving power as `reflectance`. The surviving fraction `eta` defaults to one. Power and all Stokes components scale together. This ideal thin interface omits plate walk-off, spectral response, phase, polarization selectivity and aperture diffraction. Supply measured coefficients for each operating point.

## Bind an existing language graph

Use `bench_kit` with one input and the ordered outputs above. Include `dx,da,dh,db` in `params.fields`, in µm and µrad. Supply the SKU in `params.kit` or inject it into a map with no existing hardware or kit parameter.

```python
doc = pose["request"]["document"]
stage = doc["maps"]["K"]
del stage["hardware"], stage["params"]["kit"]
binding = run("bind", {"kind": "kit", "sku": "LL-UMA1-N13", "maps": ["K"], "instance": "filter1"})
assert run("trace", {"document": doc, "catalogs": [binding]}) == trace
```

Use explicit shared `@ID` references for repeated passes through the same control. For XYC1, `center_um` gives two offsets in the transverse frame. The map checks the radial offset and `beam_radius_um` against the aperture. A zero radius traces the chief ray. Inspect `aperture_state` separately. A finite spot must satisfy the [projected aperture rule](../../../hksop/standards/engineering/aperture.md), including the strict 1.5× margin. Oblique incidence uses a conservative circumscribed footprint. FM also checks the on-axis distances to the retaining ring, rounded down to 5.1618 mm in and 14.9485 mm out. Inspect `inside_domain_and_windows` before using any output. Outside the window, the ideal propagated values cannot describe throughput.

## Place and review

`layout_node` is a conservative rectangle. Anchor the `post` port at the selected grid center and trace the `axis` port at the optical datum. For a mounted plan, use the matching SKU in `placement.stations[instance].record`, supply the beam, board, propagation legs and reference planes, then run `realize`. The plan checks the registered pose and STEP content. Nonzero trim or shifted XY settings require a corresponding mechanical pose.

Open STEP surfaces in XYC1 and LL are retained for the orthographic projection. Assembly stops with `unknown` before any solid export or collision approval for such a station. Verify supplier hardware, actual apertures, retention, adjustment and repeatability before use. All kit records are for review.
