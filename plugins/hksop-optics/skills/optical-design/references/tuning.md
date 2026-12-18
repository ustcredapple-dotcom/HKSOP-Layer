# RF control of existing beam components

Run `hksop tune --example double_pass`. The [executable graph](../../../hksop/examples/double_pass.json) declares two visits to one AOM and a lens relay. It contains no double-pass operator or precomputed frequency multiplier.

## Inspect a map before asking for a range

```python
from hksop.tools import run

sample = run("example", {"name": "double_pass"})["request"]
derived = run("tune", {"document": sample["document"]})
rows = derived["mapping"]["fields"]
assert rows["O.freqShift"]["jacobian"] == {"F": 2, "P": 0}
assert rows["O.power"]["via"] == ["F", "P"]
assert not rows["O.da"]["tunable"]
assert run("tune", sample)["joint"]["common_range"] == [0, 49]
```

The vector at one setting still carries scalar `power` (mW), `freqShift` (MHz relative to the declared optical reference), position `dx,dh` (µm) and local angular deviations `da,db` (µrad). Optical irradiance requires a beam profile and a reference plane. A change in power scales irradiance at a fixed point only when the normalized profile and pointing there are unchanged.

Read the composed map under `mapping.fields["O.power"]` or select any intermediate component in `targets`. The response row carries its unit and working value, a derived `tunable` flag, actuator IDs in `via`, attainable marginal `range` when exact, a guaranteed outer `enclosure`, and local derivatives under `jacobian`. Each term represents its coefficient times the product of the named control powers. An empty term list evaluates to zero. A flat derivative at one point can coexist with a finite tuning range.

## Calibrate one visit

Use `bench@1` and `bench_aom_rf` for a selected first order. The legacy `bench_aom` remains available for a specified scalar efficiency. A nominal carrier alone cannot establish sweep capability. [LBTEK's product page](https://lbtek.com/product/494?fid=466&sid=469&tid=) describes fixed-frequency standard drivers and separately customized tunable drivers. Verify the installed driver and AOM together.

| Parameter | Meaning |
| --- | --- |
| `fields` | Include `lambda,power,freqShift,dx,da,dh,db`. If polarized, include all three power-valued Stokes components. |
| `device`, `rf`, `drive` | One stable physical ID and two references to factors in MHz and W. Repeat visits share both IDs. When present, the hardware ID and device ID must correspond one to one. |
| `order` | +1 or −1, signed by the frequency change in this visit. |
| `calibration.source`, `wavelength_nm` | Identify the measurement and nominal wavelength. Record alignment, polarization, temperature, pass, and the RF power reference plane with the source. |
| `rf_mhz`, `drive_w`, `eta` | One calibrated rectangle with increasing endpoint pairs. Two rows in increasing RF frequency, two columns in increasing RF power. Entries are selected-order power fractions in [0,1]. |
| `reference_mhz`, `slope_urad_per_mhz` | Aligned reference and two signed local slopes per MHz for the positive order, expressed in this visit's unfolded axes. |

Use a `fixed` factor for a locked driver. Give each continuous `control` a range wholly inside the calibration. Choose its range using actual electronic limits and the region of validated optical alignment. A missing working value uses the declared interval midpoint for the local report. Missing calibration or extrapolation yields `unknown`. Reject malformed units, duplicate physical controls or efficiencies outside [0,1].

One visit interpolates efficiency η bilinearly in frequency F and drive power P. It scales optical power and Stokes components by η, adds mF to frequency shift, and adds m(F−F₀) times the signed slope vector to the angular deviations. The aligned ray already includes nominal deflection. Calibrate the return separately if incidence, orientation or efficiency differs. Include optical transmission losses once at the appropriate ports. [ISOMET's application note](https://isomet.com/App-Manual_pdf/FOA1065%20%26%20AO%20set-up.pdf) describes RF intensity modulation. A single interpolation cell is a local approximation.

## Derive the double-pass result

In the example, each propagation leg has length f and the lens has focal length f. In unfolded coordinates the relay from the AOM to the mirror exchanges position and angle with reciprocal scale factors and a sign change. Two legs of this relay give −I. The first angular kick returns with reversed sign. The second equal kick then cancels it. Two +1 events add +2F to the input shift, and the selected optical power is the incident power times both efficiencies. These are consequences of composition. Changing the return order or moving a lens changes the result. See [Donley et al. on double-pass AOMs](https://tf.nist.gov/general/pdf/2071.pdf).

The synthetic table gives η = (2.4 − 0.02F)P with F in MHz and P in W. With 100 mW incident and zero input shift, the common upper power over 75–85 MHz drive frequency is 49 mW at 85 MHz. The individual peak is 81 mW at 75 MHz. At zero power the order is dark and its optical frequency cannot be observed.

| Requested shift | Requested power | RF frequency | RF power |
| --- | --- | --- | --- |
| +160 MHz | 16 mW | 80 MHz | 1/2 W |
| +170 MHz | 16 mW | 85 MHz | 4/7 W |
| +170 MHz | 12.25 mW | 85 MHz | 1/2 W |

## Request simultaneous capability

Pass the source `document` with this optional `tuning` object. All values inherit the component units.

```json
{
  "format": "HKSOP-Tuning/1",
  "ranges": {"O.freqShift": [150, 170], "O.power": [10, 40]},
  "hold": {"O.da": [-1, 1], "O.db": [-1, 1]},
  "stages": [
    {"name": "load", "targets": {"O.freqShift": 160, "O.power": 16}},
    {"name": "scan", "targets": {"O.freqShift": 170, "O.power": 16}, "tolerance": {"O.power": 0.001}}
  ]
}
```

- `ranges` requests every combination in a closed box. `joint` tests coverage. When one output uniquely fixes one actuator and the other is monotone in a second actuator, the engine intersects the endpoint intervals over the first requested range. `common_range` is the resulting power interval in this example. Request 60 mW at +170 MHz for a counterexample. Read `exact` before interpreting a conservative interval.
- `hold` must hold throughout the entire declared RF control box. The report also checks graph constraints, standards and output assertions. A domain restriction that cannot be proved over the box can make coverage unknown. Narrow the declared operating box when justified.
- `stages` requests up to 64 static settings on the same graph. The engine solves one shared control vector per stage, then replays the graph and checks tolerances, holds and constraints. Missing tolerances mean exact equality. The local Jacobian rank is a differential diagnostic. Read the joint and stage results separately.
- For an OFDL adapter, use one consistent frequency reference for the source and desired tone. If the input carries the source offset, put the desired offset directly in the output target. If the input is zero-referenced to the source, subtract the source offset once. Allocate per-tone power at the correct reference plane. Simultaneous tones need distinct modeled optical channels. Use stages only for changes over time.

The proof uses bounded rational polynomials and Bernstein enclosures. Unsupported responses, discrete drives, unproved coverage and exhausted complexity limits give `unknown`. Other factors stay at their working values. Check the overall state before accepting results. This is a static model. It provides no dynamic ramp, settling time, Bragg acceptance, extraction, clipping, thermal drift or manufacturing guarantee.
