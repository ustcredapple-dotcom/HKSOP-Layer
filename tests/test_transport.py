"""Exercise the public command line and an interactive MCP session outside the checkout."""

import asyncio
import base64
import csv
import json
import os
import subprocess
import sys
import unittest
from hashlib import sha256
from importlib.util import find_spec
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

COMMAND = [sys.executable, "-B", "-m", "hksop"]


def environment():
    # Resolve the package selected by the caller, including an installed wheel.
    spec = find_spec("hksop")
    if spec and spec.origin:
        root = Path(spec.origin).resolve().parents[1]
    else:
        root = Path(__file__).resolve().parents[1] / "plugins" / "hksop-optics"
    return dict(os.environ, PYTHONPATH=str(root), PYTHONIOENCODING="utf-8")


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.account = self.enterContext(TemporaryDirectory())
        self.proc = await asyncio.create_subprocess_exec(
            *COMMAND,
            "mcp",
            cwd=self.root,
            env=dict(environment(), HKSOP_HOME=self.account),
            limit=2**22,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.shutdown)
        self.sequence = 0

    async def shutdown(self):
        try:
            extra, errors = await asyncio.wait_for(self.proc.communicate(input=b""), 10)
        except TimeoutError:
            self.proc.kill()
            await self.proc.wait()
            self.fail("MCP failed to exit at EOF")
        self.assertEqual(self.proc.returncode, 0, errors.decode())
        self.assertEqual(extra, b"", "unexpected MCP stdout")
        self.assertEqual(errors, b"")
        self.assertEqual(
            list(self.root.iterdir()), [], "stdio tools wrote to the working directory"
        )

    async def exchange(self, frame):
        self.proc.stdin.write(frame + b"\n")
        await asyncio.wait_for(self.proc.stdin.drain(), 15)
        line = await asyncio.wait_for(self.proc.stdout.readline(), 15)
        self.assertTrue(line, "unexpected EOF in MCP session")
        response = json.loads(line)
        self.assertEqual(response["jsonrpc"], "2.0")
        return response

    async def rpc(self, method, params=None, *, error=None):
        self.sequence += 1
        request = {"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params or {}}
        response = await self.exchange(json.dumps(request).encode())
        self.assertEqual(response["id"], request["id"])
        if error is not None:
            self.assertEqual(response["error"]["code"], error)
            return
        self.assertNotIn("error", response)
        return response["result"]

    async def initialize(self):
        params = {
            "protocolVersion": "2025-06-18",
            "clientInfo": {"name": "transport-test", "version": "1"},
            "capabilities": {},
        }
        init = await self.rpc("initialize", params)
        self.assertEqual(init["protocolVersion"], params["protocolVersion"])
        self.assertTrue({"tools", "resources"} <= init["capabilities"].keys())
        # A notification must not insert a reply before the next request.
        self.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')

    async def call(self, name, args, *, invalid=False):
        result = await self.rpc("tools/call", {"name": name, "arguments": args})
        self.assertIs(result["isError"], invalid)
        data = result["structuredContent"]
        self.assertEqual(json.loads(result["content"][0]["text"]), data)
        if invalid:
            self.assertEqual(data["state"], "invalid")
        return data

    async def test_mechanical_presets_over_stdio(self):
        await self.initialize()
        req = {"sku": "AI21-D-R1", "requirements": {"axis": "yaw", "value": 22.5}}
        response = (await self.call("adjustment_map", req))["result"]
        self.assertEqual(response["state"], "blocked")
        self.assertFalse(response["manufacturing_released"])
        self.assertEqual([s["lock_hole"] for s in response["settings"]], ["M4-1", "M4-2"])
        self.assertEqual([s["step_pose_matches"] for s in response["settings"]], [True, False])

    async def test_operating_rules_over_stdio(self):
        await self.initialize()
        uri = "hksop://standards/engineering/operation"
        guide = await self.rpc("resources/read", {"uri": uri})
        self.assertIn("所有实验点共用这组修正", guide["contents"][0]["text"])
        self.assertIn("免手调恢复", guide["contents"][0]["text"])
        self.assertIn("样品响应由实验端判断", guide["contents"][0]["text"])

    async def test_aperture_rule_and_selection_over_stdio(self):
        await self.initialize()
        guide = await self.rpc("resources/read", {"uri": "hksop://standards/engineering/aperture"})
        self.assertIn("1.5", guide["contents"][0]["text"])
        request = {
            "kind": "mirror",
            "wavelength_nm": 532,
            "aperture": {"radius_mm": 10, "incidence_deg": 45},
        }
        selection = (await self.call("select", request))["result"]
        self.assertEqual(selection["selected"], "BDM2-A")
        self.assertFalse(selection["manufacturing_released"])

    async def test_adjustable_station_orders_over_stdio(self):
        await self.initialize()
        sample = await self.call("example", {"name": "adjustable"})
        src = sample["result"]["request"]
        reply = await self.call("layout", src)
        pending = await self.call("read_result", {"id": reply["result_id"], "pointer": "/wishes"})
        self.assertEqual(set(pending["value"]), {"M", "L"})
        self.assertEqual(pending["value"]["M"]["kind"], "mirror")
        await self.call("layout", dict(src, modules=["M"]), invalid=True)
        await self.call("layout", dict(src, assembly="board"), invalid=True)
        self.assertFalse((self.root / "board").exists())

    async def test_ordered_artifact_over_stdio(self):
        await self.initialize()
        example = await self.rpc("resources/read", {"uri": "hksop://realization/relay"})
        req = json.loads(example["contents"][0]["text"])
        m = await self.call("realize", dict(req, through="logic"))
        self.assertEqual([r["stage"] for r in m["stages"]], ["logic"])
        self.assertEqual(m["state"], "pass")
        ref = {"id": m["bundle_id"], "name": "01-logic.svg"}
        chunk = await self.call("read_artifact", ref)
        raw = base64.b64decode(chunk["base64"], validate=True)
        self.assertEqual(sha256(raw).hexdigest(), m["files"]["01-logic.svg"]["sha256"])
        await self.call("read_artifact", dict(ref, name="../01-logic.svg"), invalid=True)
        self.assertEqual(await self.rpc("ping"), {})

    async def test_standards_and_account_actions(self):
        await self.initialize()
        tools = {t["name"]: t for t in (await self.rpc("tools/list"))["tools"]}
        self.assertFalse(tools["feedback"]["annotations"]["readOnlyHint"])
        self.assertTrue(tools["interview"]["annotations"]["readOnlyHint"])
        r = await self.call("interview", {"conversation_id": "first"})
        self.assertTrue(r["result"]["questions"])
        a = await self.call(
            "feedback",
            {
                "conversation_id": "first",
                "form_id": "one",
                "expected_revision": 0,
                "items": [],
                "finish": True,
            },
        )
        self.assertEqual(a["result"]["stage"], "complete")
        resources = (await self.rpc("resources/list"))["resources"]
        standards = [r for r in resources if r["mimeType"] == "text/markdown"]
        self.assertEqual(len(standards), 9)
        for row in standards:
            content = (await self.rpc("resources/read", {"uri": row["uri"]}))["contents"][0]
            self.assertTrue(content["text"].startswith("# "))

    async def test_discovery_examples_and_exact_results(self):
        await self.initialize()
        tools = (await self.rpc("tools/list"))["tools"]
        by_name = {t["name"]: t for t in tools}
        self.assertEqual(len(tools), len(by_name))
        self.assertTrue(
            {
                "example",
                "diagnose",
                "read_result",
                "artifact",
                "propose",
                "schematic",
                "realize",
                "read_artifact",
            }
            <= by_name.keys()
        )
        self.assertEqual(
            set(by_name["propose"]["inputSchema"]["required"]), {"document", "requirements"}
        )
        resources = (await self.rpc("resources/list"))["resources"]
        uris = {r["name"]: r["uri"] for r in resources}
        self.assertTrue({"fiber", "drift", "steering"} <= uris.keys())
        response = await self.rpc("resources/read", {"uri": uris["drift"]})
        example = json.loads(response["contents"][0]["text"])
        self.assertEqual(example, (await self.call("example", {"name": "drift"}))["result"])
        data = await self.call(example["action"], example["request"])
        robust = data["result"]["robust"]
        self.assertEqual(robust["state"], "fail")
        self.assertIn("$q", robust["counterexample"]["residual"])

    async def test_tuning_via_resource_and_session_reference(self):
        await self.initialize()
        resource = await self.rpc("resources/read", {"uri": "hksop://examples/double_pass"})
        sample = json.loads(resource["contents"][0]["text"])
        self.assertEqual(sample["action"], "tune")
        data = await self.call("example", {"name": "double_pass"})
        result = await self.call(
            "tune",
            {
                key: {"$result": data["result_id"], "pointer": "/request/" + key}
                for key in ("document", "tuning")
            },
        )
        fields = (
            await self.call(
                "read_result", {"id": result["result_id"], "pointer": "/mapping/fields"}
            )
        )["value"]
        self.assertEqual(fields["O.freqShift"]["jacobian"], {"F": 2, "P": 0})
        self.assertTrue(fields["O.power"]["tunable"])
        self.assertFalse(fields["O.da"]["tunable"])

    async def test_references_paging_and_artifacts(self):
        await self.initialize()
        sample = await self.call("example", {"name": "fiber"})
        refs = {
            key: {"$result": sample["result_id"], "pointer": "/request/" + key}
            for key in ("document", "requirements")
        }
        proposal = await self.call("propose", refs)
        self.assertEqual(proposal["summary"]["nominal"], "pass")
        self.assertEqual(proposal["summary"]["state"], "unknown")
        key = proposal["result_id"]
        pages, offset = [], 0
        for _ in range(100):
            args = {"id": key, "pointer": "/design", "offset": offset}
            page = await self.call("read_result", args)
            pages.append(page["json"])
            offset += len(page["json"])
            if page["next_offset"] is None:
                break
            self.assertEqual(page["next_offset"], offset)
        else:
            self.fail("result pagination did not terminate")
        self.assertGreater(len(pages), 1)
        design = json.loads("".join(pages))
        parts = design["views"]["parts"]
        self.assertEqual(parts["source_rev"], design["rev"])
        pointer = "/design/views/parts/payload/0"
        first = await self.call("read_result", {"id": key, "pointer": pointer})
        self.assertEqual(first["value"], parts["payload"][0])
        board = await self.call("artifact", {"id": key, "name": "board.svg"})
        self.assertTrue(ElementTree.fromstring(board["text"]).tag.endswith("svg"))
        bom = await self.call("artifact", {"id": key, "name": "bom.csv"})
        self.assertFalse(bom["manufacturing_released"])
        rows = list(csv.DictReader(StringIO(bom["text"])))
        self.assertCountEqual(
            [r["instance"] for r in rows], [p["instance"] for p in parts["payload"]]
        )

    async def test_protocol_and_tool_errors_are_recoverable(self):
        await self.rpc("tools/list", error=-32002)
        await self.initialize()
        for frame, code in [(b"{", -32700), (b"x" * (2**20 + 1), -32600)]:
            reply = await self.exchange(frame)
            self.assertEqual(reply["error"]["code"], code)
            self.assertIsNone(reply["id"])
        await self.rpc("unknown", error=-32601)
        await self.rpc("tools/call", {"name": "unknown"}, error=-32602)
        await self.rpc("resources/read", {"uri": "file:///example"}, error=-32002)
        await self.call("example", {"name": "bad"}, invalid=True)
        await self.call("validate", {"document": {"$result": "missing"}}, invalid=True)
        sample = await self.call("example", {"name": "fiber"})
        key = sample["result_id"]
        for extra in [{"offset": -1}, {"pointer": "missing"}, {"pointer": "/missing"}]:
            await self.call("read_result", {"id": key, **extra}, invalid=True)
        await self.call("artifact", {"id": key, "name": "../board.svg"}, invalid=True)
        await self.call("artifact", {"id": key, "name": "bom.csv"}, invalid=True)
        data = await self.call("read_result", {"id": key, "pointer": "/action"})
        self.assertEqual(data["value"], "propose")


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, stdin=None, invalid=False):
        run = subprocess.run(
            [*COMMAND, *args],
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            cwd=self.root,
            env=environment(),
            timeout=20,
        )
        self.assertEqual(run.returncode, 2 if invalid else 0, run.stderr)
        if invalid:
            self.assertEqual(run.stdout, "")
            self.assertEqual(json.loads(run.stderr)["state"], "invalid")
            return
        self.assertEqual(run.stderr, "")
        return json.loads(run.stdout)

    def test_json_stdin_and_file(self):
        example = self.cli("example", stdin=json.dumps({"name": "fiber"}))
        request = example["request"]
        request["requirements"]["coupling_efficiency"] = 0.5
        text = json.dumps(request)
        (self.root / "input.json").write_text(text, encoding="utf-8")
        for result in (self.cli("propose", stdin=text), self.cli("propose", "input.json")):
            self.assertEqual(result["state"], "fail")
            self.assertGreater(result["required_mw"], result["available_mw"])
        self.cli("example", stdin='{"name":"drift","name":"fiber"}', invalid=True)

    def test_issue_verify_and_detect_tampering(self):
        receipt = self.cli("propose", "--example", "fiber", "--bundle", "review")
        self.assertFalse(receipt["verified"])
        verified = self.cli("verify", "review")
        self.assertTrue(verified["verified"] and verified["recomputed"])
        self.assertFalse(verified["manufacturing_released"])
        board = self.root / "review" / "board.svg"
        self.assertTrue(board.is_file())
        board.write_bytes(b"<svg/>")
        self.cli("verify", "review", invalid=True)
