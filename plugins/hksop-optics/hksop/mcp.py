"""Line-framed MCP stdio adapter. No network listener, path arguments or dynamic imports."""

import json
import sys
from collections import OrderedDict
from hashlib import sha256
from importlib.resources import files

from hksop import __version__, services
from hksop.delivery import render
from hksop.realization import session
from hksop.tools import EXAMPLES, TOOLS, decode, describe, encode, run

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_REQUEST = 2**20
MAX_CACHE = 16 * 2**20
PAGE = 10000

_READ = {
    "name": "read_result",
    "description": "Inspect a session result. Use JSON Pointer, e.g. /design/views/parts/payload. Large values return JSON text pages.",
    "inputSchema": {
        "type": "object",
        "required": ["id"],
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string"},
            "pointer": {"type": "string"},
            "offset": {"type": "integer", "minimum": 0},
        },
    },
}


_ARTIFACT = {
    "name": "artifact",
    "description": "Get a proposal's logic.svg, envelope board.svg or bom.csv from a session result. Returns text, never writes files.",
    "inputSchema": {
        "type": "object",
        "required": ["id", "name"],
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string"},
            "name": {"type": "string", "enum": ["logic.svg", "board.svg", "bom.csv"]},
        },
    },
}

_EXAMPLES = {f"hksop://examples/{key}": key for key in tuple(EXAMPLES)}


_RELAY = "hksop://realization/relay"
_GUIDES = {
    f"hksop://standards/{name}": name
    for name in (
        "intake",
        "preferences",
        "realization",
        "engineering/aperture",
        "engineering/assembly",
        "engineering/coupling",
        "engineering/operation",
        "engineering/drawing",
        "engineering/manufacturing",
    )
}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class Results:
    """A bounded, process-private store of immutable results, keyed by content."""

    def __init__(self):
        self.bundles = session.Bundles()
        self.entries = OrderedDict()
        self.size = 0

    def put(self, value):
        blob = compact(value).encode()
        if len(blob) > MAX_CACHE:
            raise ValueError("result exceeds session limit; use the local CLI")
        key = sha256(blob).hexdigest()[:24]
        if key in self.entries:
            self.entries.move_to_end(key)
            return key
        while self.size + len(blob) > MAX_CACHE or len(self.entries) >= 32:
            self.size -= len(self.entries.popitem(last=False)[1])
        self.entries[key] = blob
        self.size += len(blob)
        return key

    def get(self, key, pointer=""):
        if not isinstance(key, str) or key not in self.entries:
            raise ValueError("unknown or evicted session result")
        if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
            raise ValueError("use a JSON Pointer")
        self.entries.move_to_end(key)
        value = json.loads(self.entries[key])
        for part in pointer.split("/")[1:]:
            name = part.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list) and name.isascii() and name.isdigit():
                value = value[int(name)]
            elif isinstance(value, dict):
                value = value[name]
            else:
                raise ValueError("invalid pointer segment " + name)
        return value

    def resolve(self, args):
        """Only resolve top-level object inputs. Never interpret nested user data."""
        return {
            k: self.get(v["$result"], v.get("pointer", ""))
            if isinstance(v, dict) and "$result" in v and v.keys() <= {"$result", "pointer"}
            else v
            for k, v in args.items()
        }

    def read(self, args):
        if args.keys() - {"id", "pointer", "offset"}:
            raise ValueError("unexpected read_result arguments")
        offset = args.get("offset", 0)
        value = self.get(args["id"], args.get("pointer", ""))
        text = compact(value)
        if type(offset) is not int or not 0 <= offset < len(text):
            raise ValueError("offset outside the JSON value")
        if not offset and len(text) <= PAGE:
            return {"value": value}
        end = min(len(text), offset + PAGE)
        return {"json": text[offset:end], "next_offset": end if end < len(text) else None}

    def invoke(self, name, args):
        if not isinstance(args, dict):
            raise ValueError("expected an argument object")
        if name == "read_result":
            return self.read(args)
        if name == "realize":
            return json.loads(encode(self.bundles.create(self.resolve(args))))
        if name == "read_artifact":
            return self.bundles.read(args)
        if name == "artifact":
            if set(args) != {"id", "name"} or args["name"] not in (
                "logic.svg",
                "board.svg",
                "bom.csv",
            ):
                raise ValueError("expected id and an artifact name")
            result = self.get(args["id"])
            if not result.get("design") or "power_balance" not in result:
                raise ValueError("expected a successful proposal")
            # Draw only the cached proposal views. The full sealed CAD bundle
            # lives separately in the session's read_artifact store.
            view = {k: v for k, v in result.items() if k != "handoff"}
            content = render("propose", {}, view)[args["name"]]
            return {
                "name": args["name"],
                "text": content.decode("utf-8-sig"),
                "manufacturing_released": False,
            }
        # Transport numbers are parsed exactly by the language codec, then
        # converted to portable JSON for clients with binary floating point.
        request = self.resolve(args)
        result = services.dispatch(name, request)
        data = json.loads(encode(result))
        if isinstance(result, dict) and getattr(result.get("assembly"), "artifacts", None):
            bundle = render("assemble", result["assembly_request"], result["assembly"])
            data.update(bundle_id=self.bundles.store(bundle), files=sorted(bundle))
        elif getattr(result, "artifacts", None):
            bundle = render(name, request, result)
            data.update(bundle_id=self.bundles.store(bundle), files=sorted(bundle))
        key = self.put(data)
        if len(self.entries[key]) <= PAGE:
            return {"result_id": key, "result": data}
        summary = {}
        for k, v in data.items():
            if len(compact(v)) < 2500 and len(compact(summary)) + len(compact(v)) < PAGE:
                summary[k] = v
        return {
            "result_id": key,
            "summary": summary,
            "keys": list(data),
            "read": "Use read_result(id=result_id, pointer='/...') or pass an object argument as {$result: result_id, pointer: '/...'}.",
        }


def failure(code, message, request_id=None):
    return dict(jsonrpc="2.0", id=request_id, error={"code": code, "message": str(message)})


def tool_response(value, *, failed=False):
    return {
        "content": [{"type": "text", "text": compact(value)}],
        "structuredContent": value,
        "isError": failed,
    }


class Server:
    def __init__(self):
        self.results = Results()
        self.initialized = False

    def handle(self, msg):
        if (
            not isinstance(msg, dict)
            or msg.get("jsonrpc") != "2.0"
            or not isinstance(msg.get("method"), str)
        ):
            return failure(-32600, "invalid request")
        method = msg["method"]
        if "id" not in msg:
            return None
        rid = msg["id"]
        if type(rid) not in (str, int):
            return failure(-32600, "expected string or integer ID")
        params = msg.get("params", {})
        if not isinstance(params, dict):
            return failure(-32602, "invalid params", rid)
        if method == "initialize":
            requested = params.get("protocolVersion")
            self.initialized = True
            result = {
                "protocolVersion": requested if requested in PROTOCOLS else PROTOCOLS[0],
                "serverInfo": {"name": "hksop-optics", "version": __version__},
                "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                "instructions": "For each new design conversation start with interview. Ask the user the relevant questions during the first one or two conversations. Use feedback for answers and later changes, never for transcripts. Rank with recommend and freeze sku_order in propose. Consult components and adjustment for mechanical options. Use adjustment_map to resolve unloaded mechanical angles and heights. Never place a blocked preset. Reconcile all physical stations with assemble before rendering a complete instrument. Inspect the Creator replies and preserve the held review layer. Start with hksop://standards/engineering/operation. Work back from delivered light. Leave sample response to the experiment. Bound missing optical targets. Separate shot changes from drift recovery. For precision alignment prefer remote recovery between runs. Hold the correction across shots. Require motorized=1 on the affected stations when necessary. Verify observability, timing, residual error, actual incidence and load. Read the application standards before placement. For fiber outputs run coupling_audit on the original candidate graph. Register both PBS exits and each receiver. Never use power rank as an alignment certificate. Use tune with double_pass for RF ranges and stage settings. Verify every projected clear diameter strictly exceeds 1.5 times the local 1/e² diameter. Use size_optics to screen all visits, then realize with complete mechanical candidates. Use realize in order: 01 graph, 02 verified kit projection on the breadboard, 03 3D assembly and verification. A proposal board.svg is only an envelope. Stop at any fail or unknown. Unknown is unproved. No tool releases manufacture.",
            }
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return failure(-32002, "initialize first", rid)
        elif method == "resources/list":
            result = {
                "resources": [
                    {"uri": uri, "name": key, "mimeType": "application/json"}
                    for uri, key in _EXAMPLES.items()
                ]
                + [{"uri": _RELAY, "name": "Mounted lens pair", "mimeType": "application/json"}]
                + [
                    {"uri": uri, "name": key, "mimeType": "text/markdown"}
                    for uri, key in _GUIDES.items()
                ]
            }
        elif method == "resources/templates/list":
            result = {"resourceTemplates": []}
        elif method == "resources/read":
            uri = params.get("uri")
            if uri == _RELAY:
                text = files("hksop.realization").joinpath("relay.json").read_text(encoding="utf-8")
                return dict(
                    jsonrpc="2.0",
                    id=rid,
                    result={
                        "contents": [{"uri": uri, "mimeType": "application/json", "text": text}]
                    },
                )
            if isinstance(uri, str) and uri in _GUIDES:
                guide = files("hksop").joinpath(
                    "standards", *_GUIDES[uri].split("/")[:-1], _GUIDES[uri].split("/")[-1] + ".md"
                )
                return {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {
                        "contents": [
                            {
                                "uri": uri,
                                "mimeType": "text/markdown",
                                "text": guide.read_text(encoding="utf-8"),
                            }
                        ]
                    },
                }
            if not isinstance(uri, str) or uri not in _EXAMPLES:
                return failure(-32002, "unknown resource", rid)
            example = run("example", {"name": _EXAMPLES[uri]})
            result = {
                "contents": [{"uri": uri, "mimeType": "application/json", "text": encode(example)}]
            }
        elif method == "tools/list":
            tools = describe() + services.describe() + session.describe() + [_READ, _ARTIFACT]
            for tool in tools:
                tool["annotations"] = {
                    "readOnlyHint": tool["name"] != "feedback",
                    "openWorldHint": False,
                }
                if tool["name"] == "feedback":
                    tool["annotations"].update(destructiveHint=True, idempotentHint=True)
            result = {"tools": tools}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in TOOLS.keys() | services.ACTIONS.keys() | {
                "realize",
                "read_artifact",
                "read_result",
                "artifact",
            }:
                return failure(-32602, "unknown tool", rid)
            try:
                result = tool_response(self.results.invoke(name, params.get("arguments", {})))
            except (
                ValueError,
                KeyError,
                TypeError,
                IndexError,
                ArithmeticError,
                RecursionError,
            ) as exc:
                result = tool_response({"state": "invalid", "reason": str(exc)}, failed=True)
        else:
            return failure(-32601, "method not found", rid)
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def serve():
    server = Server()
    stream = sys.stdin.buffer
    while line := stream.readline(MAX_REQUEST + 1):
        if len(line) > MAX_REQUEST:
            while line and not line.endswith(b"\n"):
                line = stream.readline(MAX_REQUEST + 1)
            response = failure(-32600, "request exceeds 1 MiB")
        else:
            try:
                message = decode(line)
            except (ValueError, TypeError, OverflowError, RecursionError):
                response = failure(-32700, "invalid JSON")
            else:
                try:
                    response = server.handle(message)
                except Exception:
                    # A tool bug must not corrupt framing or leak host tracebacks.
                    response = failure(
                        -32603,
                        "internal error",
                        message.get("id") if isinstance(message, dict) else None,
                    )
        if response is not None:
            sys.stdout.buffer.write((compact(response) + "\n").encode("utf-8", "backslashreplace"))
            sys.stdout.buffer.flush()
