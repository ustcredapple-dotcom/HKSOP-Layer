"""One-shot JSON client, local review packaging and stdio entry point."""

import argparse
import sys
from pathlib import Path

from hksop import __version__
from hksop.delivery import issue, verify
from hksop.tools import TOOLS, decode, describe, encode, run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hksop", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("mcp", help="Serve MCP over stdin and stdout")
    actions.add_parser("tools", help="Print application tool schemas")
    check = actions.add_parser("verify", help="Recompute and compare a review bundle")
    check.add_argument("folder", type=Path)
    for name, tool in TOOLS.items():
        cmd = actions.add_parser(name, help=tool.about, description=tool.about)
        source = cmd.add_mutually_exclusive_group()
        source.add_argument("input", nargs="?", help="UTF-8 JSON file (stdin by default)")
        source.add_argument("--example", choices=("fiber", "steering", "drift"))
        cmd.add_argument("--bundle", type=Path, help="Create a new review directory")
    args = parser.parse_args(argv)
    try:
        if args.action == "mcp":
            from hksop.mcp import serve

            serve()
            return 0
        if args.action == "tools":
            result = describe()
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
            result = run(args.action, request)
            if args.bundle:
                result = issue(args.bundle, args.action, request, result)
        sys.stdout.buffer.write((encode(result) + "\n").encode())
        return 0
    except (OSError, ValueError, RecursionError) as exc:
        print(encode({"state": "invalid", "reason": str(exc)}), file=sys.stderr)
        return 2
