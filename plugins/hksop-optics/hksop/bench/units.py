"""Reusable hardware patterns. Plate datums are proposals, never evidence of a fitted adaptor."""

import math
from functools import lru_cache

from hksop.library import directory

from .intent import add, angle, dot, relative, scale, turn
from .paths import mechanical_yaw

PAIR = "adjustable-05-45"
WIDE = "uma1-r8-mt-am1s5-45"
DM = "fixed-dichroic-1inch-45-r1"
LARGE_DM = "uma2-r3-mt-flf2s-dm20-45"
LENS = "new-lens-filter"
SOURCE = "fiber-coupling-mft-rear-r3"
TAP = "new-pbs-05"
SENSOR = "new-pd"
MODULATOR = "new-aom"


@lru_cache(None)
def kit(name):
    return directory.lookup(name)["entries"]["kits"]


def heading(yaw):
    a = math.radians(yaw)
    return math.cos(a), math.sin(a), 0.0


def local(pos, x, y, u):
    return add(add(pos, u, x), turn(u), y)


def clock(name, incoming, outgoing):
    return (
        angle(relative(incoming, outgoing)) - float(kit(name)["layout"]["opticalFrontNormalDeg"])
    ) % 360


def plate(base, w, h, yaw, grid=25, depth=12):
    return dict(
        size_mm=[w, h, depth],
        world_mm=base,
        pitch_mm=grid,
        origin_mm=[grid / 2, grid / 2],
        hole_diameter_mm=6,
        yaw_deg=yaw,
    )


class Parts:
    def __init__(self):
        self.boards = {}
        self.stations = {}
        self.arms = {}
        self.ports = {}
        self.trains = []
        self.meters = []

    def trim_carriers(self, clearance=1.5):
        """Relieve plate edges, keeping the selected hole grid and every optical centre fixed."""
        for name in self.arms:
            board = self.boards[name]
            board["world_mm"] = local(
                board["world_mm"], clearance, clearance, heading(board["yaw_deg"])
            )
            board["size_mm"][:2] = [d - 2 * clearance for d in board["size_mm"][:2]]
            board["origin_mm"] = [d - clearance for d in board["origin_mm"]]
            for row in self.stations.values():
                if row.get("board") == name:
                    row["anchor_mm"] = [d - clearance for d in row["anchor_mm"]]

    def place(self, tag, kind, center, record=None, *, yaw=0, board=None, anchor=None, **extra):
        row = dict(kind=kind, center_mm=center, **extra)
        if record:
            row.update(record=record, yaw_deg=yaw % 360)
        if board:
            row.update(board=board, anchor_mm=anchor)
        if tag in self.stations:
            raise ValueError("Repeated station " + tag)
        self.stations[tag] = row
        return tag, center

    def single(self, tag, kind, center, record, yaw, side=50, **extra):
        """A small removable shoe may be clocked without rotating the whole arm."""
        name = tag + "_shoe"
        base = local(center, -side / 2, -side / 2, heading(yaw))
        z = float(kit(record)["opticalAxisHeightMm"])
        self.boards[name] = plate((*base[:2], base[2] - z), side, side, yaw % 360)
        if side % 50:
            self.boards[name]["pitch_mm"] = 12.5
        return self.place(tag, kind, center, record, board=name, anchor=[side / 2] * 2, **extra)

    def fold(self, tag, center, incoming, outgoing, *, diameter=25.4, compact=False):
        """Clock horizontal shoes to the derived normal. Check non-planar residuals in Creator."""
        az, pitch = mechanical_yaw(incoming, outgoing)
        if max(abs(incoming[2]), abs(outgoing[2])) < 1.0e-8:
            record = "adjustable-1-90" if abs(dot(incoming, outgoing) + 1) < 1e-8 else "fixed-1-45"
            return self.single(
                tag,
                "mirror",
                center,
                record,
                clock(record, incoming, outgoing),
                diameter_mm=diameter,
            )
        if abs(pitch) > 22.5 or abs(pitch) < 1.0e-8:
            return self.place(
                tag,
                "mirror",
                center,
                diameter_mm=diameter,
                intent="Non-planar fold. Check the complete front normal and support against registered travel.",
            )
        # Re-use an axial 12.5 mm row. Snap the local feed screw datum, never the beam.
        yaw = 0 if compact else 45 * round(az / 45) - 90
        u = heading(yaw)
        along = dot(center, u)
        shift = along - 12.5 * round(along / 12.5)
        shift = 0.0 if abs(shift) < 0.0001 or abs(pitch) < 0.01 or compact else shift
        station = add(center, u, -shift)
        half = 43.75 if shift else 25
        base = local(station, -half, -half, u)
        name = tag + "_grid"
        self.boards[name] = plate(
            (*base[:2], center[2] - (87.5 if shift else 62.5)),
            2 * half,
            2 * half,
            yaw % 360,
            12.5 if shift else 25,
        )
        return self.place(
            tag,
            "mirror",
            center,
            board=name,
            anchor=[half, half],
            diameter_mm=diameter,
            adjustments=dict(axes=["yaw", "pitch"] + (["x"] if shift else [])),
            intent="Independent one-axis feed row on a proposed carrier. Confirm the carrier-to-frame interface.",
        )

    def arm(self, name, output, direction, hand, wide=False):
        """An orthogonal, removable two-mirror arm. PBS leakage is a calibrated, conditional tap."""
        mirror = WIDE if wide else PAIR
        u = direction
        v = scale(turn(u), hand)
        yaw = angle(u)
        entry = kit(SOURCE)["layout"]
        source_angle = -float(entry["opticalDirectionDeg"])
        offset = entry["opticalCenterMm"]
        shift = local((0, 0, 0), float(offset["xMm"]), float(offset["yMm"]), heading(source_angle))

        def at(x, y):
            return add(add(output, u, x), v, y)

        height = float(kit(SOURCE)["opticalAxisHeightMm"])
        base = at(-150, -150 if hand > 0 else 25)
        self.boards[name] = plate((*base[:2], output[2] - height), 175, 175, yaw % 360)

        def put(suffix, x, y, kind, record, az, point=None, **opts):
            p = at(x, y) if point is None else point
            anchor = [150 + x, 150 + y if hand > 0 else 25 - y]
            return self.place(
                name + suffix,
                kind,
                p,
                record,
                board=name,
                anchor=anchor,
                yaw=az - yaw,
                **opts,
            )

        source = put(
            "_in",
            -75,
            -125,
            "source",
            SOURCE,
            yaw + source_angle,
            at(-75 + shift[0], -125 + hand * shift[1]),
        )
        m1 = put("_steer1", 0, -125, "mirror", mirror, clock(mirror, u, v), motorized=0)
        m2 = put("_steer2", 0, 0, "mirror", mirror, clock(mirror, v, u), motorized=0)
        tap_dir = scale(u, -1)
        normal = angle(relative(v, tap_dir))
        split = put(
            "_tap",
            0,
            -50,
            "pbs",
            TAP,
            normal - float(kit(TAP)["layout"]["pbsDiagonalAngleLocalDeg"]) - 90,
        )
        sensor = put(
            "_monitor",
            -75,
            -50,
            "detector",
            SENSOR,
            yaw,
            intent="Check spectral response, active area, polarization, sensitivity and saturation.",
        )
        self.arms[name] = dict(
            source=source[0],
            pair=[m1[0], m2[0]],
            tap=split[0],
            detector=sensor[0],
            port_mm=at(25, 0),
            direction=u,
            calibration_plane_mm=at(37.5, 0),
            ports_open_during_meter=False,
            monitor_geometry=[split[1], sensor[1]],
        )
        self.meters.append((split, sensor))
        return [source, m1, split, m2]
