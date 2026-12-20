# HKSOP standard kit maps

Use `select` with `kind: "kit"` and a null wavelength for the bundled poses. Each pose has a fixed local frame, a specific STEP digest and a matching record ID in a separate HKSOP-Library. The map remains usable without CAD.

| Kit SKU | Installed hardware | Output order | Reference aperture |
| --- | --- | --- | --- |
| `XYC1-XY50`, `XYC1-XY800` | H25, XYC1 and CS30-XY1D | T | 50 µm or 800 µm |
| `FM-IN`, `FM-OUT` | H12.5, FM01-R2 and TMF-90 | R in, T out | 22 mm on the inserted mirror |
| `AC-0`, `AC-N13`, `AC-N2`, `AC-LP` | H12.5, AI21C, DC1F_R4 and MT-FLF1S | T, R | 11 mm or 18 mm for LP |
| `LL-UMA1-N13`, `LL-UMA1-N2`, `LL-UMA1-LP` | H12.5, AI21C, UMA1-R10 S5 and LOUC1-LL | T, R | 11 mm or 18 mm for LP |

These four families have a nominal 62.5 mm beam height and four 6.4 mm bores on a 25 mm square. The hole coordinates, datum and envelope use the center of the post at the seating plane as origin. The LL reference face sits 0.093406 mm forward along its normal and 0.0038 mm to the side. Use `datum_mm` for each installed pose. N13 and N2 preset the stage at −9.217474° and +9.217474°. LP uses −1.8° on a −90° base. Coordinate transforms already include those rotations.

## FM01 flip mount

Both poses use the same `FM01_Plate` at revision `R2`. Seat the back face of the fixed TMF-90 base against the integral 8 × 2 × 2 mm shoulder and secure the M4 screw at hole B. The seating face is 6.35 mm from the screw axis. The dowel indexes the plate to H12.5. Check seating and optical alignment after tightening.

The plate sets a nominal 45° azimuth in the local frame (`indexed_yaw_deg`). The optical normal already includes this angle. Use `yaw_deg` only for rotation of the whole station on the board. The mount's own detents select `flip_deg` of 0° (`FM-IN`) or 90° (`FM-OUT`). The shoulder stays fixed in both poses.

Check `plate_sha256` against the standalone adapter and `step_sha256` against the selected complete assembly. Rebind older maps and replace both M1 assemblies together. Keep the post location, hole pattern, optical datum and swept envelope unchanged.

## Additional poses

| SKU | Nominal path and reference | Mounting detail |
| --- | --- | --- |
| `CT20` | +X into the 20 mm inlet, no output | Balanced CT20C_L. Inlet 18.3 mm upstream of the post. |
| `ND` | +X, T. 18 mm test region | NDFR-100C-4M-A with ND09. Post at (25, −25) relative to the optical origin. |
| `CH-OPEN`, `CH-CLOSED`, `CH-OUT` | +X, respectively T, no output and T with head removed | One CH01 footprint. Eight holes. 0° or 18° blade pose, or bypass. |
| `PEM` | +X, T. 12 mm test region | II/FS50 envelope on PEM_B1. Nominal effective diameter 22 mm. |
| `DMT` | +Y in, T along +Y and R along +X | CM-3TR, DMT8 square 25 × 25 × 8 mm adapter with a 3 mm stop. |
| `WPC2-S4` | −Z, T. Midplane at 112.5 mm | Shortened 25-S4 underneath the board. Plate centers at 123.6 and 101.4 mm. |
| `OBJ-P3` | −Z, T. Reference center at 45 mm | Side mount. Three-point piezo conversion, with holes specified in YZ. |
| `VB6-F45` | +X in, R along −Z | Two VB6-R4 brackets, vertical board and fixed mirror at 112.5 mm. |

CT20 and CH-CLOSED consume their input. Their maps have an empty output list. The closed blade's 12 mm region describes coverage at the tested phase. The removed head keeps a conservative 6 mm radius around the bypass. A stationary phase cannot predict a spinning wheel's transmission.

For ND, supply calibrated power transmission as `eta`. For PEM with Stokes fields, supply `axis` and the instantaneous slow-axis phase `retardance_deg`, both in degrees. For WPC2 with Stokes fields, supply axes `hwp`, `qwp` and propagation order `QWP_HWP` or `HWP_QWP`. This ideal common-plane model omits propagation between plates. For OBJ-P3, supply `focal` in mm for ideal thin-lens action. Without it the reference plane only transports chief-ray fields. A Gaussian q requires a focal length. The objective clear aperture remains unknown without additional evidence.

```python
from hksop.tools import run

fold = run("kit_map", {"sku": "VB6-F45"})
assert fold["record"]["directions"] == {"R": [0, 0, -1]}
bracket = run("support_map", {"sku": "VB6-R4", "values": {"offset_mm": [25, 12.5, 0]}})
assert len(bracket["placement"]["faces"]["base"]["selected_mm"]) == 4
target = run("piezo_target", {"sku": "OBJ-P3", "values": {"z_um": 30, "rx_deg": 0, "ry_deg": 0}})
assert target["delta_um"] == {"A": 30, "B": 30, "C": 30}
```

### Mounting frames and limits

Find both mechanical records using `select` with `kind="support"` and `wavelength_nm=None`. Each VB6-R4 wing has two columns and rows at 25, 37.5 and 50 mm from the intersecting mounting plane. All twelve 6.4 mm bores have 11.25 mm counterbores 6 mm deep. On the 25 mm grid, use the outer rows on each face and reserve the middle two holes. A board lifted 12.5 mm matches the vertical pattern in the reference assembly.

For VB6-F45 the bracket origins are (25, 12.5, 0) and (175, 12.5, 0) mm. The reference beam turns at (100, 75, 112.5) and reaches (100, 75, 62.5) after a 50 mm drop. Stop above the main board. No through-board passage is assumed. The aperture model uses an assumed 22 mm clear diameter on a 25.4 mm mirror and a 15 mm perpendicular CAD gauge. The mounted example in the tests checks direction and both hole patterns.

The original STEP represents the M4 screw and tapped pilot as overlapping solids (8.194 mm³ after export). The registered fit model simplifies only the engaged shank to 3.28 mm in the 3.3 mm pilot. Its digest and the source digest are separate. Use this model only for assembly checks. The standard screw specification stays M4.

`support_map` for `OBJ-P3-S4` gives the assembled under-board footprint, including the waveplate support. Count this footprint once. Its two individual `kit_map` entries share the same coordinate frame. The horizontal board solver deliberately defers side and underside mounts. `piezo_target` returns small-angle displacements in µm relative to the assembled zero, including no extra hardware steps. The reviewed window is ±50 µm and ±0.1° per tilt axis. Check C preload, objective retention and independent fall protection. A single PAC04 cannot drive all three channels simultaneously.

All new poses are design reviews. Static geometry can still report internal intersections in supplier assemblies, including ND, DMT and the installed chopper. Check the full stage report before accepting a placement. No load, timing, heat or coating qualification follows from the calculated ports.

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
