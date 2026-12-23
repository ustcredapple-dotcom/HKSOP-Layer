"""Session-local artifacts. The transport never receives or resolves a client path."""

from base64 import b64encode
from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from hksop.language import core
from hksop.realization import pipeline

CHUNK = 48 * 1024


def describe():
    def schema(tool_name, description, required, **types):
        return {
            "name": tool_name,
            "description": description,
            "inputSchema": {
                "type": "object",
                "additionalProperties": False,
                "required": required.split(),
                "properties": {
                    k: {"type": v} if isinstance(v, str) else v for k, v in types.items()
                },
            },
        }

    return [
        schema(
            "realize",
            "Run ordered logic → mounted kit plan → STEP readback and verification. Supply a graph and placement. Use stations with auto=true and optional search.movable for matched kits, re-layout and rechecking. Stop early with through. Read files with read_artifact using bundle_id.",
            "document",
            document="object",
            placement="object",
            through={"type": "string", "enum": list(pipeline.STAGES)},
            models="array",
            catalogs="array",
            standards="array",
        ),
        schema(
            "read_artifact",
            "Read a file of a recent realization as base64 by byte offset. Continue with next_offset until null.",
            "id name",
            id="string",
            name="string",
            offset={"type": "integer", "minimum": 0},
        ),
    ]


class Bundles:
    """Keep at most three recent runs on disk, independent of JSON result paging."""

    def __init__(self):
        self.runs = OrderedDict()

    def store(self, files):
        """Store a host-rendered review, never a client-selected file name."""
        while len(self.runs) >= 3:
            self.runs.popitem(last=False)[1][0].cleanup()
        tmp = TemporaryDirectory(prefix="hksop-")
        try:
            root = Path(tmp.name) / "run"
            root.mkdir()
            for name, raw in files.items():
                core.check(
                    name == Path(name).name and name not in ("", ".", ".."),
                    "Invalid review filename",
                )
                (root / name).write_bytes(raw)
        except BaseException:
            tmp.cleanup()
            raise
        key = uuid4().hex
        self.runs[key] = (tmp, frozenset(files))
        return key

    def create(self, request):
        while len(self.runs) >= 3:
            self.runs.popitem(last=False)[1][0].cleanup()
        tmp = TemporaryDirectory(prefix="hksop-")
        try:
            manifest = pipeline.build(request, Path(tmp.name) / "run")
        except BaseException:
            tmp.cleanup()
            raise
        key = uuid4().hex
        self.runs[key] = (tmp, frozenset(manifest["files"]) | {"manifest.json"})
        return dict(bundle_id=key, **manifest)

    def read(self, args):
        core.keys(args, "id name", "offset")
        key, name, offset = args["id"], args["name"], args.get("offset", 0)
        core.check(isinstance(key, str) and key in self.runs, "Unknown or expired realization")
        tmp, allowed = self.runs[key]
        core.check(isinstance(name, str) and name in allowed, "Unknown artifact")
        path = Path(tmp.name) / "run" / name
        core.check(not path.is_symlink() and path.is_file(), "Unavailable artifact")
        size = path.stat().st_size
        core.check(type(offset) is int and 0 <= offset < size, "Invalid byte offset")
        with path.open("rb") as stream:
            stream.seek(offset)
            raw = stream.read(CHUNK)
        end = offset + len(raw)
        return dict(
            name=name,
            bytes=size,
            offset=offset,
            next_offset=end if end < size else None,
            base64=b64encode(raw).decode("ascii"),
        )
