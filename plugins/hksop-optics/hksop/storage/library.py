"""Open an explicitly attached, read-only parts library. Never execute asset content."""

import os
from functools import lru_cache
from hashlib import file_digest
from pathlib import Path

from hksop.language import core
from hksop.library import records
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
