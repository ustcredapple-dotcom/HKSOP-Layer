"""One explicit realization for the ratio-scan example, not a PM equipment rule.

Use the existing bench@1 model and the registered manual two-slot holder.
The stated PM axes, transmission and ideal polarization laws are assumptions.
"""

import json
import math
from copy import deepcopy
from pathlib import Path

from hksop.engine.pipeline import plain
from hksop.language import core
from hksop.library import directory
from hksop.tools import run

HOLDER = "waveplate-centered-dual-1-wpc2-r1"
PM_AXIS = {"A": 0, "B": 45, "C": 90}  # deg in each receiver's local frame


def extend_board(view):
    """This example has all receivers on the right, with straight +X final legs."""
    stations = {
        k: {field: v[field] for field in ("record", "anchor_mm", "yaw_deg")}
        for k, v in view["placement"]["stations"].items()
    }
    kit = directory.lookup(HOLDER)["entries"]["kits"]
    assert kit["actuation"] == "manual" and len(kit["opticalSlots"]) == 2
    nodes = [dict(id=p["id"], kind=p["kind"]) for p in view["parts"]]
    edges = []
    for leg in view["routes"]:
        a, b = leg["from"], leg["to"]
        if b in ("F1", "F2", "F3"):
            x, y = stations[b]["anchor_mm"]
            plate = "PM" + b[1:]
            stations[plate] = dict(record=HOLDER, yaw_deg=270)
            pitch = view["placement"]["board"]["pitch_mm"]
            options = [[x - n * pitch, y] for n in (5, 4, 6)]
            nodes.append(dict(id=plate, kind="dual", positions_mm=options))
            edges.append({"from": a, "to": plate, "radius_mm": leg["radius_mm"]})
            a = plate
        edges.append({"from": a, "to": b, "radius_mm": leg["radius_mm"]})
    spec = dict(
        board_mm=view["placement"]["board"]["size_mm"],
        nodes=nodes,
        edges=edges,
        placement=dict(stations=stations),
        gap_mm=3,
        margin_mm=5,
    )
    board = run("layout", spec)
    assert board["state"] == "pass", board["issues"]
    assert board["placement"]["state"] == "pass"
    return spec, board


def receivers(doc, board):
    lengths = {(r["from"], r["to"]): r["length_mm"] for r in board["routes"]}
    group = doc["maps"][doc["root"]]
    initial = run("trace", {"document": doc})
    for i, output in enumerate(group["out"], 1):
        path = f"Split__Space_M{i}b_to_F{i}"
        air = doc["maps"].pop(path)
        fields = air["params"]["fields"]
        entry = initial["vectors"][air["out"][0]]
        # Ideal PBS and neutral mirrors deliver P or S. A QWP parallel to P
        # leaves either linear. Choose the HWP to bisect input and target.
        assert entry["power"] > 0 and abs(entry["s1"]) == entry["power"]
        incident = 0 if entry["s1"] > 0 else 90
        h = (incident + PM_AXIS[output]) / 2
        key = f"PM{i}"
        for prefix, value, stop in (("Q", 0, 180), ("W", h, 90)):
            doc["factors"][prefix + key] = dict(
                role="control",
                unit="deg",
                value=value,
                range=[0, stop],
                source="Ideal setup interval. Verify installed rotation and plate order.",
            )
        a, b = key + "In", key + "Out"
        doc["vectors"].update({a: {}, b: {}})
        visits = {
            key + "Before": dict(
                op="bench_space",
                **{"in": air["in"]},
                out=[a],
                params=dict(fields=fields, length=lengths[f"M{i}b", key]),
            ),
            key: dict(
                op="bench_dual",
                **{"in": [a]},
                out=[b],
                hardware=HOLDER + "/" + key,
                params=dict(fields=fields, order="QWP_HWP", qwp="@Q" + key, hwp="@W" + key),
            ),
            key + "After": dict(
                op="bench_space",
                **{"in": [b]},
                out=air["out"],
                params=dict(fields=fields, length=lengths[key, f"F{i}"]),
            ),
        }
        doc["maps"].update(visits)
        j = group["children"].index(path)
        group["children"][j : j + 1] = visits


def check():
    spec = core.loads(Path(__file__).with_name("ratio-scan.json").read_text())
    result = core.loads(core.dumps(run("propose", spec)))
    scan = result["ratio_scan"]
    design = result["design"]
    layout_spec, board = extend_board(design["views"]["layout"]["payload"])
    setup = design["document"]
    receivers(setup, board)
    alignment = run("coupling_audit", {"document": setup})
    assert alignment["structure"] == "pass"
    doc = deepcopy(setup)
    for key, f in doc["factors"].items():
        if key in scan["locked"]:
            assert f["value"] == scan["locked"][key]
        if f["role"] == "control" and key not in scan["axes"].values():
            f.update(role="fixed")
            f.pop("range")
    active = {k for k, f in doc["factors"].items() if f["role"] == "control"}
    assert active == set(scan["axes"].values())
    shots = []
    for command in scan["shots"]:
        for k, angle in command["angles_deg"].items():
            doc["factors"][scan["axes"][k]]["value"] = angle
        trace = run("trace", {"document": doc})
        assert all(r["satisfied"] for r in trace["comparisons"])
        overlaps = {}
        for i, output in enumerate(doc["maps"][doc["root"]]["out"], 1):
            power = trace["outputs"][output]["power"]
            assert math.isclose(power, command["output_mw"][output], rel_tol=1e-12)
            v = trace["vectors"][doc["maps"][f"Split__F{i}"]["in"][0]]
            assert v["power"] > 0  # the example asks for three lit outputs
            phi = math.radians(2 * PM_AXIS[output])
            u = v["s1"] * math.cos(phi) + v["s2"] * math.sin(phi)
            overlaps[output] = (1 + u / v["power"]) / 2
            assert abs(1 - overlaps[output]) < 1e-12
        shots.append(dict(command, ideal_axis_fraction=overlaps))
    summary = dict(
        holes=board["placement"]["holes"],
        setup_alignment=alignment["structure"],
        # A locked mirror pair correctly offers no further alignment in the run graph.
        locked_realign=trace["coupling"]["structure"],
        fixed=sum(f["role"] == "fixed" for f in doc["factors"].values()),
        active=sorted(active),
        shots=shots,
        state="unknown",
        manufacturing_released=False,
        pending="Installed polarization, timing, losses, travel, clearances and PER",
    )
    return plain(summary), setup, doc, layout_spec, board


if __name__ == "__main__":
    print(json.dumps(check()[0], indent=2))
