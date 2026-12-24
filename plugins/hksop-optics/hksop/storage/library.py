"""Open an explicitly attached, read-only parts library. Never execute asset content."""

import os
from functools import lru_cache
from hashlib import file_digest, sha256
from pathlib import Path
from stat import S_ISREG

from hksop.language import core
from hksop.library import module, records
from hksop.storage import local


def attached():
    configured = os.environ.get("HKSOP_LIBRARY")
    pointer = local.home() / "library.path"
    if configured is None and pointer.is_file():
        configured = pointer.read_text(encoding="utf-8").strip()
    if configured is None:
        return None
    path = Path(configured)
    core.check(path.is_absolute(), "Expected absolute library directory")
    return path


def _load(file):
    core.check(not file.is_symlink() and file.is_file(), f"Missing or linked {file.name}")
    return core.loads(file.read_text(encoding="utf-8"))


def read(root):
    stamp = []
    for name in ("library.json", "priorities.json"):
        path = root / name
        core.check(not path.is_symlink(), f"Linked {name}")
        if name == "priorities.json" and not path.exists():
            stamp.append(None)
        else:
            info = path.stat()
            stamp.append((info.st_ino, info.st_mtime_ns, info.st_size))
    return _snapshot(root, tuple(stamp))


@lru_cache(maxsize=2)
def _snapshot(root, stamp):
    catalog = _load(root / "library.json")
    index = records.index(catalog)
    priorities = {}
    if stamp[1] is not None:
        document = _load(root / "priorities.json")
        core.keys(document, "format revision entries")
        core.check(
            document["format"] == "HKSOP-Priorities/1"
            and document["revision"] == catalog["revision"],
            "Priority manifest does not match library",
        )
        priorities = document["entries"]
        core.check(
            isinstance(priorities, dict) and priorities.keys() <= index.keys(),
            "Unknown priority record",
        )
        for entry in priorities.values():
            core.keys(entry, "tier uses designs basis", "features purposes")
            for field in ("tier", "uses", "designs"):
                core.check(
                    type(entry[field]) is int and entry[field] >= 0, "Invalid priority counter"
                )
            core.check(
                entry["tier"] in (1, 2, 3) and entry["uses"] >= entry["designs"],
                "Invalid priority evidence",
            )
            core.label(entry["basis"])
            purposes = entry.get("purposes", [])
            core.check(
                isinstance(purposes, list)
                and all(isinstance(x, str) and x.strip() for x in purposes),
                "Invalid use cases",
            )
            features = entry.get("features", [])
            core.check(
                isinstance(features, list) and all(isinstance(x, str) for x in features),
                "Invalid features",
            )
    return catalog["revision"], index, priorities


def _evidence(root, assets):
    """Only digest-named JSON on this record. Never follow paths from evidence."""
    folder = root / "assets"
    if root.is_symlink() or folder.is_symlink():
        return
    budget = 256 * 1024
    for ref in assets:
        if ref["role"] != "evidence" or ref["extension"] != "json":
            continue
        size = ref["bytes"]
        if size > 64 * 1024:
            continue
        budget -= size
        if budget < 0:
            raise ValueError("Grid evidence exceeds read budget")
        path = folder / records.filename(ref)
        try:
            if path.is_symlink() or not path.is_file():
                continue
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not S_ISREG(info.st_mode) or info.st_size != size:
                    continue
                data = stream.read(size + 1)
            if len(data) == size and sha256(data).hexdigest() == ref["sha256"]:
                yield ref["sha256"], core.loads(data.decode("utf-8"))
        except (ValueError, OSError, RecursionError):
            continue


def _reverse_reference(documents, models, pitch, lo, hi):
    """Cross-link a valid reverse pose to a reference model on the same record."""
    match = None
    for digest, poses in documents:
        if not isinstance(poses, list):
            continue
        for pose in poses:
            if not isinstance(pose, dict) or pose.get("direction") != -1:
                continue
            travel = core.number(pose.get("travel"))
            if not (
                pose.get("valid") is True
                and pose.get("sha256") in models
                and lo <= travel <= hi
                and travel > 0
                and core.number(pose.get("gridX")) == pitch
                and core.number(pose.get("mountX")) == pitch - travel
            ):
                return None
            if match is not None and digest != match:
                return None
            match = digest
    return match


def _clear_directions(report, lo, hi):
    """A reported interference disqualifies the affected direction."""
    clear = {1, -1}
    if "sampleInterferences" not in report:
        return set()
    samples = set()
    for sample in report["sampleInterferences"]:
        sign = core.number(sample["sign"])
        distance = core.number(sample["d"])
        if sign not in (1, -1) or not lo <= distance <= hi:
            return set()
        volumes = sample["intersectionVolumeMm3"]
        if (
            sample["issues"] != []
            or not isinstance(volumes, dict)
            or not volumes
            or any(core.number(v) != 0 for v in volumes.values())
        ):
            clear.discard(sign)
        samples.add((sign, distance))
    return {s for s in clear if (s, lo) in samples and (s, hi) in samples}


def grid_evidence(root, row):
    """Read one post-grid report for a validated record, never infer reversibility.

    The interval for a reversed stage is expressed in the first post's frame.
    A report does not verify a user's board, payload, or installed clearance.
    """
    spec = row.get("interfaces", {}).get("motion", {})
    if (
        spec.get("axis") != "translation"
        or spec.get("mount") != "post"
        or spec.get("mode") != "continuous"
        or spec.get("hold") is not False
        or row.get("status") != "review"
    ):
        return None
    try:
        assets = row["assets"]
        docs = list(_evidence(root, assets))
        ((digest, report),) = [(d, r) for d, r in docs if isinstance(r, dict) and "grid" in r]
        grid = report["grid"]
        pitch = core.number(grid["step"])
        lo, hi = map(core.number, spec["range"])
        clear = _clear_directions(report, lo, hi)
        if (
            1 not in clear
            or report.get("units") != "mm"
            or not 0 <= lo < hi <= pitch
            or list(map(core.number, grid["positive"])) != [lo, hi]
        ):
            return None
    except (KeyError, TypeError, ValueError):
        return None

    result = dict(
        pitch_mm=pitch,
        positive_mm=[lo, hi],
        negative_from_next_mm=None,
        reversible=False,
        evidence_sha256=digest,
        orientation_sha256=None,
    )
    try:
        reverse = [pitch - hi, pitch - lo]
        if (
            -1 not in clear
            or list(map(core.number, grid["negative_from_next"])) != reverse
            or core.number(report["nominalUpper180SymmetricDiffMm3"]) != 0
        ):
            return result
        models = set()
        for a in assets:
            if a["role"] != "reference" or a["extension"] not in ("step", "stp"):
                continue
            path = root / "assets" / records.filename(a)
            if not path.is_symlink() and path.is_file() and path.stat().st_size == a["bytes"]:
                models.add(a["sha256"])
        orientation = _reverse_reference(docs, models, pitch, lo, hi)
        if orientation:
            result.update(
                reversible=True, negative_from_next_mm=reverse, orientation_sha256=orientation
            )
    except (KeyError, TypeError, ValueError, OSError):
        return result
    return result


def audit(root):
    revision, entries, _ = read(root)
    sizes = {}
    assets = root / "assets"
    core.check(not assets.is_symlink(), "Linked asset directory")
    for row in entries.values():
        for ref in row["assets"]:
            name = records.filename(ref)
            if name in sizes:
                core.check(sizes[name] == ref["bytes"], "Inconsistent asset size")
                continue
            path = assets / name
            core.check(not path.is_symlink() and path.is_file(), f"Missing or linked asset {name}")
            core.check(path.stat().st_size == ref["bytes"], f"Wrong size for {name}")
            with path.open("rb") as f:
                core.check(
                    file_digest(f, "sha256").hexdigest() == ref["sha256"],
                    f"Wrong digest for {name}",
                )
            sizes[name] = ref["bytes"]
    return dict(
        revision=revision,
        records=len(entries),
        assets=len(sizes),
        bytes=sum(sizes.values()),
        manufacturing_released=False,
    )


def attach(root):
    root = root.resolve(strict=True)
    core.check("\n" not in str(root) and "\r" not in str(root), "Invalid directory")
    report = audit(root)
    with local.exclusive() as home:
        local.replace(home / "library.path", str(root) + "\n")
    return {**report, "active": attached() == root}


def read_module(folder):
    """Load the two-file package through the CLI's local storage boundary."""
    from hksop.library import review

    if (Path(folder) / review.REPORT).exists():
        return review.read(folder)
    return module.read(folder)



def verify_kits(root, folder):
    from hksop.library import kit_files

    return kit_files.verify(root, folder)
