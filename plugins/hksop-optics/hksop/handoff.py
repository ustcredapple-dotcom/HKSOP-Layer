"""Host-owned, local Layer → Creator → Layer exchange.

API input cannot select an executable, working directory, archive path or
library. Only a trusted host may supply the frozen bytes for a verification.
"""

import os
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from hksop.language import core
from hksop.library import controls, mounts, review
from hksop.library import handoff as protocol


class Result(dict):
    """JSON report plus binary artifacts for the host, outside the JSON codec."""

    def __init__(self, result, files):
        super().__init__(result)
        self.artifacts = files


def artifact(name):
    return name in (protocol.QUEUE, protocol.ANSWER) or bool(
        re.fullmatch(r"review-[a-f0-9]{64}\.(step|json)", name)
    )


def _json(data):
    return (core.dumps(data) + "\n").encode("utf-8")


def _invoke(root, frozen):
    """Invoke only the installed companion, without adding the caller's cwd."""
    env = dict(os.environ)
    if not sys.flags.isolated and env.get("PYTHONPATH"):
        # Source checkouts can supply absolute package roots. Do not let a
        # relative path turn a bundle directory into an import directory.
        paths = [p for p in env["PYTHONPATH"].split(os.pathsep) if os.path.isabs(p)]
        env["PYTHONPATH"] = os.pathsep.join(paths)
        flags = ["-P", "-s"]
    else:
        flags = ["-I"]
    cmd = [sys.executable, *flags, "-B", "-m", "hksop_creator", "handoff", "request.json", "reply"]
    if frozen is not None:
        cmd.append("--replay")
    done = subprocess.run(
        cmd,
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        check=False,
    )
    if done.returncode:
        if frozen is not None:
            raise ValueError("Creator could not independently replay the returned batch")
        raise core.Unknown(
            "Local Creator unavailable or batch rejected. Check pinned installation."
        )


def _exchange(request, frozen):
    """Only canonical names cross the file boundary, never names from a receipt."""
    allowed = {protocol.QUEUE, protocol.ANSWER}
    for wish in request["wishes"].values():
        allowed.update(protocol.names(wish))
    with TemporaryDirectory(prefix="hksop-creator-") as tmp:
        root = Path(tmp)
        (root / "request.json").write_bytes(_json(request))
        out = root / "reply"
        if frozen is not None:
            core.check(
                frozen.keys() <= allowed and protocol.ANSWER in frozen,
                "Missing or foreign Creator artifacts",
            )
            out.mkdir()
            for name, data in frozen.items():
                (out / name).write_bytes(data)
        _invoke(root, frozen)
        core.check(out.is_dir() and not out.is_symlink(), "No Creator reply")
        files = {}
        for f in out.iterdir():
            core.check(
                f.name in allowed and f.is_file() and not f.is_symlink() and f.stat().st_nlink == 1,
                "Unexpected Creator output",
            )
            files[f.name] = f.read_bytes()
        core.check(files.pop(protocol.QUEUE) == _json(request), "Changed request")
        answer = core.loads(files.pop(protocol.ANSWER).decode("utf-8"))
        reports, models = {}, {}
        for key, wish in request["wishes"].items():
            mapping, step = protocol.names(wish)
            if mapping not in files:
                continue
            doc = review.validate(core.loads(files.pop(mapping).decode("utf-8")))
            raw = files.pop(step)
            core.check(
                doc["wish_sha256"] == mounts.fingerprint(wish)
                and doc["step"]["bytes"] == len(raw)
                and doc["step"]["sha256"] == sha256(raw).hexdigest(),
                "Wrong Creator model or station",
            )
            reports[key] = doc
            models[mapping] = _json(doc)
            models[step] = raw
        core.check(not files, "Unpaired Creator model")
        receipt = protocol.check_receipt(request, answer, reports)
        models[protocol.ANSWER] = _json(receipt)
        return receipt, reports, models


def missing(project, key, kind, reason, **context):
    return dict(
        format=controls.WISH,
        project_sha256=project,
        station=key,
        kind=kind,
        missing=core.label(reason),
        **context,
    )


def dispatch(project, wishes, *, frozen=None):
    """Every station is accounted for even when the local companion is missing."""
    if not wishes:
        core.check(not frozen, "Unexpected Creator files without outstanding stations")
        return {}, {}, {}
    request = protocol.batch(project, wishes)
    files = {protocol.QUEUE: _json(request)}
    try:
        reply, reports, models = _exchange(request, frozen)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        if frozen is not None:
            raise ValueError("Creator batch failed independent verification") from exc
        return (
            {
                k: dict(
                    state="undelivered",
                    reason=str(exc),
                    station=k,
                    wish_sha256=mounts.fingerprint(w),
                    installed=False,
                    placement_allowed=False,
                    manufacturing_released=False,
                )
                for k, w in wishes.items()
            },
            {},
            files,
        )
    return reply["jobs"], reports, {**files, **models}


def attach(result, project, standard, exchange, *, physical=True):
    """Keep stock, blocked returns and unacknowledged work explicitly disjoint."""
    jobs, reports, files = exchange
    core.check(not set(standard).intersection(jobs), "Ambiguous stock and custom station")
    missed = sorted(k for k, v in jobs.items() if v["state"] == "undelivered")
    result["handoff"] = dict(
        format="HKSOP-StationLedger/1",
        project_sha256=project,
        policy=protocol.POLICY,
        standard=sorted(standard),
        requested=len(jobs),
        acknowledged=len(jobs) - len(missed),
        returned=sorted(reports),
        undelivered=missed,
        unresolved=sorted(jobs),
        jobs=jobs,
        state="incomplete" if missed else ("held" if jobs else "no_customization"),
        manufacturing_released=False,
    )
    if jobs:
        result["manufacturing_released"] = False
        if physical and result.get("state") == "pass":
            result["state"] = "unknown"
    return Result(result, files)
