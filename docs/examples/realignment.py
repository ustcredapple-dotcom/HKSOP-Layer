"""Hold the target fixed. Recover measured drift between runs in one transverse plane."""

from fractions import Fraction as Q
from itertools import combinations

from hksop_language import api, core

from hksop.tools import run


def board(active):
    """Use the registered face of each kit. The two anchors are 150 mm apart."""
    stations = {}
    for name, y, yaw in [("M1", 75, 180), ("M2", 225, 0)]:
        motor = name in active
        stations[name] = dict(
            record="motor-1-45-flip-3dp-r1" if motor else "uma1-r8-mt-am1s5-45",
            anchor_mm=[225, y],
            yaw_deg=yaw if motor else (yaw + 180) % 360,
            motorized=int(motor),
        )
    return dict(
        board_mm=[400, 300],
        nodes=[
            dict(id="I", kind="port", center_mm=[25, 75]),
            dict(id="M1", kind="mirror"),
            dict(id="M2", kind="mirror"),
            dict(id="O", kind="port", center_mm=[375, 225]),
        ],
        edges=[
            {"from": a, "to": b, "radius_mm": 2}
            for a, b in [("I", "M1"), ("M1", "M2"), ("M2", "O")]
        ],
        placement=dict(stations=stations),
    )


def check(active, *, angle=True, measured=True, drift=6):
    """Synthetic bounds in µm and µrad. One correction holds for the whole next run."""
    placed = run("layout", board(active))
    if placed["state"] != "pass":
        raise ValueError(placed["issues"])
    _, span, tail = [Q(str(leg["length_mm"])) / 1000 for leg in placed["routes"]]
    # Positive local commands give positive output angle in the unfolded frame.
    rows = {"x": dict(dx=1, ex=1, M1=2 * (span + tail), M2=2 * tail)}
    limits = {"x": 1}
    offsets = {"dx": [-drift, drift]}
    hidden = {"ex": [Q(-2, 5), Q(2, 5)]}
    if angle:
        rows["a"] = dict(da=1, ea=1, M1=2, M2=2)
        limits["a"] = 3
        offsets["da"] = [-10, 10]
        hidden["ea"] = [-1, 1]
    if not measured:
        hidden.update(offsets)
        offsets = {}
    controls = {m: [-50, 50] if m in active else [0, 0] for m in ("M1", "M2")}
    return api.run(
        "recover",
        dict(rows=rows, controls=controls, observed=offsets, hidden=hidden, tolerances=limits),
    )


if __name__ == "__main__":
    for count in range(3):
        for active in combinations(("M1", "M2"), count):
            x = check(active, angle=False)
            both = check(active)
            blind = check(active, measured=False)
            print(active, x["state"], both["state"], blind["state"])
    print(core.dumps(both["policy"]))
