"""Deterministic local review bundles. Only issue() writes to disk.

A replay checks the supplied request against the current engine. It cannot
authenticate an author or establish that a physical design is ready to build.
"""

import csv
import os
import re
import stat
import unicodedata
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from hksop import handoff
from hksop.design import adjustments, modules, synthesis
from hksop.design.layout import layout, svg
from hksop.drawing import logic
from hksop.engine.pipeline import plain
from hksop.language import core

FORMAT = "HKSOP-Delivery/1"
PHYSICAL = "HKSOP-Delivery/2"
_BASE = {"request.json", "result.json", "manifest.json"}
_MODULE = _BASE | {"board.svg"}
_EARLY_PROPOSAL = _BASE | {"board.svg", "bom.csv"}
_PROPOSAL = _EARLY_PROPOSAL | {"logic.svg"}
_COLUMNS = ("instance", "kind", "brand", "sku", "proxy", "status", "source")


def _ordered(value):
    """Object member order in a report may depend on the process hash seed."""
    if isinstance(value, dict):
        return {key: _ordered(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_ordered(item) for item in value]
    return value


def _encode(value, *, keep_order=False):
    # Use the same representation for a Python decimal and its replayed Fraction.
    exact = core.loads(core.dumps(value))
    return (core.dumps(exact if keep_order else _ordered(exact)) + "\n").encode("utf-8")


def _cell(value):
    """Keep each field on one line and neutralize spreadsheet formula prefixes."""
    if value is None:
        return ""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf") else c for c in str(value))
    if unicodedata.normalize("NFKC", text).lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _bom(parts):
    core.check(isinstance(parts, list), "expected a list of parts")
    stream = StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    columns = (
        _COLUMNS + ("record",)
        if any(isinstance(r, dict) and "record" in r for r in parts)
        else _COLUMNS
    )
    writer.writerow(columns)
    for row in parts:
        core.check(isinstance(row, dict), "expected a component record")
        writer.writerow(_cell(row.get(key)) for key in columns)
    return stream.getvalue().encode("utf-8-sig")


def _manifest(action, files, edition=None):
    if edition is None:
        edition = PHYSICAL if any(handoff.artifact(k) for k in files) else FORMAT
    core.check(
        isinstance(action, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", action),
        "invalid action name",
    )
    return _encode(
        {
            "format": edition,
            "action": action,
            "manufacturing_released": False,
            "files": {name: sha256(data).hexdigest() for name, data in files.items()},
        }
    )


def render(action: str, request: dict, result: dict) -> dict[str, bytes]:
    """Render once, keeping the complete graph and its views only in result.json."""
    core.check(isinstance(request, dict), "expected a request object")
    if isinstance(result, dict):
        core.check(
            result.get("manufacturing_released", False) is False,
            "a review bundle cannot release manufacturing",
        )
    # Preserve the user's declaration order for deterministic graph traversal.
    files = {"request.json": _encode(request, keep_order=True), "result.json": _encode(result)}
    if action == "propose" and isinstance(result, dict) and result.get("design") is not None:
        try:
            files["logic.svg"] = logic.render(result["design"]["document"]).encode()
            views = result["design"]["views"]
            layout = plain(core.loads(core.dumps(views["layout"]["payload"])))
            files["board.svg"] = svg(layout).encode("utf-8")
            files["bom.csv"] = _bom(views["parts"]["payload"])
        except (KeyError, IndexError, TypeError, AttributeError, ArithmeticError) as exc:
            raise ValueError("invalid proposal views") from exc
    if action == "layout" and result.get("parts"):
        files["board.svg"] = svg(result).encode("utf-8")
    if action == "module_layout" and result.get("layout"):
        files["board.svg"] = svg(plain(core.loads(core.dumps(result["layout"])))).encode("utf-8")
    edition = FORMAT
    if isinstance(result, dict) and "handoff" in result:
        edition = PHYSICAL
        models = getattr(result, "artifacts", {})
        core.check(
            bool(models) == bool(result["handoff"]["requested"])
            and all(handoff.artifact(name) for name in models),
            "Missing Creator artifacts",
        )
        files.update(models)
    files["manifest.json"] = _manifest(action, files, edition)
    return files


def issue(folder, action, request, result) -> dict:
    """Publish a complete bundle to a fresh directory, never merge into an existing one."""
    root = Path(folder)
    if root.exists() or root.is_symlink():
        raise FileExistsError(root)
    files = render(action, request, result)
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root.parent, prefix=".hksop-") as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        for name, data in files.items():
            (bundle / name).write_bytes(data)
        if root.exists() or root.is_symlink():
            raise FileExistsError(root)
        bundle.rename(root)
    status = {}
    if isinstance(result, dict) and "handoff" in result:
        ledger = result["handoff"]
        status = dict(
            design_state=result.get("state"),
            handoff_state=ledger["state"],
            requested=ledger["requested"],
            acknowledged=ledger["acknowledged"],
            returned=ledger["returned"],
            unresolved=ledger["unresolved"],
        )
    return dict(
        **status,
        state="pass",
        action=action,
        files=sorted(files),
        verified=False,
        scope="File export only. Replay has not run.",
        manufacturing_released=False,
    )


def _snapshot(root):
    """Read a fixed, flat set of regular files. Never open a path from the manifest."""
    core.check(not root.is_symlink() and root.is_dir(), "expected a regular bundle directory")
    names = {item.name for item in root.iterdir()}
    plain_names = {name for name in names if not handoff.artifact(name)}
    core.check(
        plain_names in (_BASE, _PROPOSAL, _EARLY_PROPOSAL, _MODULE), "unexpected bundle file set"
    )
    files = {}
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    for name in sorted(names):
        path = root / name
        info = path.lstat()
        core.check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe file " + name)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            core.check(os.path.samestat(info, os.fstat(stream.fileno())), "file changed " + name)
            files[name] = stream.read()
    return files


def verify(folder, run, *, inspect_model=None) -> dict:
    """Verify checksums, execute the recorded request, then compare every rendered byte."""
    try:
        files = _snapshot(Path(folder))
    except OSError as exc:
        raise ValueError("cannot read bundle") from exc
    raw = files.pop("manifest.json")
    meta = core.loads(raw.decode("utf-8"))
    core.keys(meta, "format action files manufacturing_released")
    action = meta["action"]
    edition = meta["format"]
    core.check(
        edition in (FORMAT, PHYSICAL) and raw == _manifest(action, files, edition),
        "invalid manifest or changed bundle files",
    )
    request = core.loads(files["request.json"].decode("utf-8"))
    core.check(isinstance(request, dict), "expected a request object")
    # Only read frozen STEP pairs and requests. No result.json goes into a solver.
    archived = False
    if edition == PHYSICAL:
        core.check(
            action in ("layout", "module_layout", "assemble", "propose"), "Not a station action"
        )
        frozen = {k: v for k, v in files.items() if handoff.artifact(k)}
        fresh = run(action, request, frozen=frozen)
        core.check("handoff" in fresh, "Missing station inventory")
    elif action == "layout":
        archived = True
        try:
            fresh = adjustments.run(request, layout)
        except core.Unknown as exc:
            fresh = dict(state="unknown", reason=str(exc), manufacturing_released=False)
    elif action == "propose":
        fresh = run(action, request)
        if "handoff" in fresh:
            fresh = synthesis.propose(request)
        archived = bool(fresh.get("design") and fresh.get("placement") != "pass")
    elif action == "module_layout":
        fresh = modules.select(request)
        archived = fresh.get("state") != "pass"
    else:
        fresh = run(action, request)
    expected = render(action, request, fresh)
    files["manifest.json"] = raw
    legacy = {
        ("layout", frozenset(_BASE)): "board.svg",
        ("propose", frozenset(_EARLY_PROPOSAL)): "logic.svg",
    }
    extra = legacy.get((action, frozenset(k for k in files if not handoff.artifact(k))))
    if extra in expected and not (action == "layout" and "placement" in request):
        del expected[extra]
        expected["manifest.json"] = _manifest(
            action, {k: v for k, v in expected.items() if k != "manifest.json"}
        )
    core.check(files.keys() == expected.keys(), "replay produced a different file set")
    for name, content in expected.items():
        core.check(files[name] == content, "replay differs in " + name)
    extra_info = {"model_checked": False}
    if inspect_model is not None:
        core.check(
            action == "assemble" and edition == PHYSICAL, "Expected an assembly review bundle"
        )
        extra_info.update(model=inspect_model(request, fresh), model_checked=True)
    if archived:
        extra_info.update(archived=True, physical_inventory_checked=False)
    if edition == PHYSICAL:
        ledger = fresh["handoff"]
        extra_info.update(
            physical_inventory_checked=True,
            handoff_state=ledger["state"],
            unresolved=ledger["unresolved"],
        )
    return dict(
        **extra_info,
        state="pass",
        action=action,
        files=sorted(files),
        verified=True,
        recomputed=True,
        scope="Integrity and reproducibility only. Authorship and physical performance are unverified.",
        manufacturing_released=False,
    )
