"""One-shot JSON client, local review packaging and stdio entry point."""

import argparse
import sys
from importlib.resources import files
from pathlib import Path

from hksop import __version__, services
from hksop.delivery import issue, verify
from hksop.realization import mounts, pipeline, session
from hksop.storage import library
from hksop.tools import EXAMPLES, TOOLS, decode, describe, encode, run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hksop", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("mcp", help="Serve MCP over stdin and stdout")
    actions.add_parser("tools", help="Print application tool schemas")
    physical = actions.add_parser("realize", help=session.describe()[0]["description"])
    source = physical.add_mutually_exclusive_group()
    source.add_argument("input", nargs="?", help="Request JSON, defaults to stdin")
    source.add_argument("--example", choices=("relay",))
    physical.add_argument("--through", choices=pipeline.STAGES)
    physical.add_argument("--bundle", type=Path, required=True, help="New evidence directory")
    check = actions.add_parser("verify", help="Recompute and compare a review bundle")
    check.add_argument("folder", type=Path)
    for name in ("audit-library", "attach-library"):
        actions.add_parser(
            name,
            help="Verify a local library"
            if name == "audit-library"
            else "Verify and remember a local library",
        ).add_argument("folder", type=Path)
    for name, action in services.ACTIONS.items():
        actions.add_parser(name, help=action.description).add_argument(
            "input", nargs="?", help="JSON file, defaults to stdin"
        )
    for name, tool in TOOLS.items():
        cmd = actions.add_parser(name, help=tool.about, description=tool.about)
        source = cmd.add_mutually_exclusive_group()
        source.add_argument("input", nargs="?", help="UTF-8 JSON file (stdin by default)")
        source.add_argument("--example", choices=tuple(EXAMPLES))
        if name == "layout":
            export = cmd.add_mutually_exclusive_group()
            export.add_argument(
                "--review-assembly",
                type=Path,
                help="Reinsert held Library models on a separate review board",
            )
            export.add_argument(
                "--assembly",
                type=Path,
                help="Write a complete, checked custom-mount STEP assembly to a new directory",
            )
            cmd.add_argument(
                "--auto-adjust",
                action="store_true",
                help="Detect differences from the nominal mounting datum",
            )
        if name in ("layout", "module_layout"):
            cmd.add_argument(
                "--module",
                type=Path,
                action="append",
                help="Local Creator package. Repeat to try multiple candidates.",
            )
        cmd.add_argument("--bundle", type=Path, help="Create a new review directory")
    args = parser.parse_args(argv)
    try:
        if args.action == "mcp":
            from hksop.mcp import serve

            serve()
            return 0
        if args.action == "tools":
            result = describe() + services.describe() + session.describe()[:1]
        elif args.action == "realize":
            if args.example:
                raw = files("hksop.realization").joinpath(args.example + ".json").read_bytes()
            else:
                raw = (
                    Path(args.input).read_bytes()
                    if args.input not in (None, "-")
                    else sys.stdin.buffer.read()
                )
            request = decode(raw)
            if args.through:
                request["through"] = args.through
            result = pipeline.build(request, args.bundle)
        elif args.action in ("audit-library", "attach-library"):
            result = (library.audit if args.action == "audit-library" else library.attach)(
                args.folder
            )
        elif args.action in services.ACTIONS:
            raw = (
                Path(args.input).read_bytes()
                if args.input not in (None, "-")
                else sys.stdin.buffer.read()
            )
            result = services.dispatch(args.action, decode(raw or b"{}"))
        elif args.action == "verify":
            result = verify(args.folder, run)
        else:
            if args.example:
                example = run("example", {"name": args.example})
                if args.action != example["action"]:
                    parser.error(f"use {example['action']} --example {args.example}")
                request = example["request"]
            else:
                raw = (
                    Path(args.input).read_bytes()
                    if args.input not in (None, "-")
                    else sys.stdin.buffer.read()
                )
                request = decode(raw)
            if args.action in ("layout", "module_layout") and args.module:
                if "modules" in request:
                    parser.error("Choose --module folders or inline modules")
                request["modules"] = [library.read_module(folder) for folder in args.module]
            if args.action == "layout" and args.auto_adjust:
                request.setdefault("adjustments", {}).setdefault("*", {})
            result = run(args.action, request)
            assembly = None
            if args.action == "layout" and args.assembly:
                assembly = mounts.build(request, result, args.module, args.assembly)
            if args.action == "layout" and args.review_assembly:
                assembly = mounts.build_review(request, result, args.module, args.review_assembly)
            if args.bundle:
                result = issue(args.bundle, args.action, request, result)
            if assembly is not None:
                result["assembly"] = assembly
        sys.stdout.buffer.write((encode(result) + "\n").encode())
        return int(args.action == "realize" and result["state"] != "pass")
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        print(encode({"state": "invalid", "reason": str(exc)}), file=sys.stderr)
        return 2
