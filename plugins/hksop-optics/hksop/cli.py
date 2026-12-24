"""One-shot JSON client, local review packaging and stdio entry point."""

import argparse
import sys
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from hksop import __version__, services
from hksop.delivery import issue, verify
from hksop.realization import mounts, pipeline, render, session
from hksop.storage import library, local
from hksop.tools import EXAMPLES, TOOLS, decode, describe, encode, run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hksop", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("mcp", help="Serve MCP over stdin and stdout")
    actions.add_parser("tools", help="Print application tool schemas")
    bench = actions.add_parser(
        "bench",
        help="Start here for an output-only intent plus a STEP frame. Build a modular candidate, run Creator and render an offline review.",
    )
    bench.add_argument("input", type=Path, help="HKSOP output intent JSON")
    bench.add_argument("--frame", required=True, type=Path, help="Original STEP fixture")
    bench.add_argument("--bundle", type=Path, required=True, help="New review directory")
    physical = actions.add_parser("realize", help=session.describe()[0]["description"])
    source = physical.add_mutually_exclusive_group()
    source.add_argument("input", nargs="?", help="Request JSON, defaults to stdin")
    source.add_argument("--example", choices=("relay",))
    physical.add_argument("--through", choices=pipeline.STAGES)
    physical.add_argument("--bundle", type=Path, required=True, help="New evidence directory")
    check = actions.add_parser("verify", help="Recompute and compare a review bundle")
    check.add_argument("folder", type=Path)
    check.add_argument("--kits", type=Path, help="Library engineering root for a Creator kit batch")
    check.add_argument("--frame", type=Path, help="Also match the original STEP of a bench review")
    check.add_argument(
        "--input", type=Path, help="Also match the original intent of a bench review"
    )
    check.add_argument(
        "--model",
        type=Path,
        help="Also regenerate and measure the accompanying assemble --render directory",
    )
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
        if name == "assemble":
            cmd.add_argument(
                "--render",
                type=Path,
                help="Write the reconciled original STEP and an offline 3D viewer to a fresh directory",
            )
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
                help="Compatibility flag. Physical layouts always check all stations",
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
        elif args.action == "verify" and args.kits is not None:
            if args.frame or args.input or args.model:
                parser.error("--kits verifies only a Creator assembly batch")
            result = library.verify_kits(args.kits, args.folder)
        elif args.action == "bench" or (
            args.action == "verify"
            and (
                args.frame is not None
                or args.input is not None
                or (args.folder / "fixture.json").exists()
            )
        ):
            from hksop.bench import bundle

            def progress(note):
                print(note, file=sys.stderr, flush=True)

            if args.action == "bench":
                result = bundle.build(args.input, args.frame, args.bundle, progress=progress)
            else:
                if args.model is not None:
                    parser.error("A bench review already includes its own model directory")
                result = bundle.verify(
                    args.folder, source=args.input, fixture=args.frame, progress=progress
                )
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
            if getattr(result.get("assembly"), "artifacts", None):
                folder = local.home() / "reviews" / uuid4().hex
                issue(folder, "assemble", result["assembly_request"], result["assembly"])
                result["review_bundle"] = str(folder)
        elif args.action == "verify":
            result = verify(
                args.folder,
                run,
                inspect_model=(lambda req, r: render.verify(req, r, args.model))
                if args.model
                else None,
            )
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
            # Save the whole queue before optional CAD export. Even an empty
            # scene, missing CAD kernel or bad target folder must not lose it.
            exported = None
            if args.bundle:
                exported = issue(args.bundle, args.action, request, result)
            elif getattr(result, "artifacts", None):
                folder = local.home() / "reviews" / uuid4().hex
                issue(folder, args.action, request, result)
                result["review_bundle"] = str(folder)
            assembly = None
            if args.action == "layout" and args.assembly:
                assembly = mounts.build(request, result, args.module, args.assembly)
            if args.action == "layout" and args.review_assembly:
                folders = None if result.get("handoff", {}).get("returned") else args.module
                assembly = mounts.build_review(request, result, folders, args.review_assembly)
            if args.action == "assemble" and args.render:
                assembly = render.build(request, result, args.render)
            if exported is not None:
                result = exported
            if assembly is not None:
                result["assembly"] = assembly
        sys.stdout.buffer.write((encode(result) + "\n").encode())
        incomplete = isinstance(result, dict) and (
            result.get("handoff_state") == "incomplete"
            or result.get("handoff", {}).get("state") == "incomplete"
        )
        return int(incomplete or (args.action == "realize" and result["state"] != "pass"))
    except (
        ImportError,
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        KeyError,
        ArithmeticError,
    ) as exc:
        print(encode({"state": "invalid", "reason": str(exc)}), file=sys.stderr)
        return 2
