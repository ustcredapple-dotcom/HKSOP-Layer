"""Enforce dependency direction without importing or executing production code."""

import ast
import sys
import unittest
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugins" / "hksop-optics" / "hksop"
LAYERS = {
    "language": set(),
    "handoff": {"library", "language"},
    "bench": {"language", "library"},
    "drawing": {"language"},
    "cad": set(),
    "realization": {"drawing", "cad", "storage", "language", "library", "engine"},
    "preferences": set(),
    "storage": {"library", "preferences", "language"},
    "services": {"library", "language", "preferences", "storage", "tools"},
    "library": {"language"},
    "engine": {"language", "library"},
    "design": {"language", "library", "engine"},
    "tools": {"language", "library", "engine", "design", "drawing"},
    "delivery": {"language", "library", "engine", "design", "drawing"},
    "cli": {"services", "storage", "tools", "delivery", "mcp", "realization"},
    "mcp": {"services", "tools", "delivery", "realization"},
    "__main__": {"cli"},
}
# A package is not a blanket license to depend on every sibling.
PEERS = {
    "cli": {"bench.bundle"},
    "bench.bundle": {
        "cad.solids",
        "delivery",
        "realization.render",
        "tools",
        "bench.arrange",
        "bench.audit",
        "bench.frame",
        "bench.intent",
        "bench.modes",
        "bench.native",
        "bench.proofs",
        "bench.report",
        "bench.service",
        "bench.view",
    },
    "bench.arrange": {"bench.intent", "bench.routing", "bench.units"},
    "bench.audit": {"bench.arrange", "cad.solids"},
    "bench.frame": {"cad.solids"},
    "bench.modes": {"bench.paths"},
    "bench.native": {"bench.intent", "bench.units"},
    "bench.paths": {"bench.intent"},
    "bench.proofs": {"bench.intent", "bench.native", "bench.units"},
    "bench.routing": {"bench.intent", "bench.paths", "bench.units"},
    "bench.service": {"bench.arrange", "bench.intent", "bench.units"},
    "bench.units": {"bench.intent", "bench.paths"},
    "bench.view": {"cad.solids", "drawing.viewer"},
    "delivery": {"handoff"},
    "tools": {"realization.inventory"},
    "realization.inventory": {"realization.scene", "realization.geometry", "handoff"},
    "engine.sizing": {"engine.entrance"},
    "design.fanout": {"design.layout"},
    "drawing.preview": {"drawing.plan"},
    "realization.geometry": {"realization.scene"},
    "realization.render": {"realization.geometry"},
    "realization.mounts": {"realization.geometry", "realization.scene"},
    "realization.requirements": {"handoff", "realization.clearance", "realization.inventory"},
    "realization.pipeline": {
        "realization.requirements",
        "realization.geometry",
        "realization.scene",
        "realization.binding",
        "realization.clearance",
        "realization.alternatives",
    },
    "realization.alternatives": {"realization.matching"},
    "realization.session": {"realization.pipeline"},
    "preferences.interview": {"preferences.policy"},
    "storage.profiles": {"storage.local"},
    "storage.library": {"storage.local"},
    "engine.pipeline": set(),
    "engine.point": {"engine.pipeline", "engine.entrance"},
    "engine.tuning": {
        "engine.linear",
        "engine.point",
        "engine.polynomial",
        "engine.coverage",
        "engine.rf_domain",
    },
    "engine.rf_domain": {"engine.polynomial", "engine.pipeline"},
    "engine.coupling": {
        "engine.point",
        "engine.pipeline",
        "engine.solver",
        "engine.recovery",
        "engine.linear",
    },
    "engine.partition": {"engine.point"},
    "engine.joint": {
        "engine.linear",
        "engine.partition",
        "engine.pipeline",
        "engine.policy",
        "engine.solver",
    },
    "engine.analysis": {"engine.point", "engine.pipeline", "engine.solver"},
    "design.modules": {"design.layout"},
    "design.adjustments": {"design.layout"},
    "design.physical": {
        "design.layout",
        "design.adjustments",
        "design.modules",
        "design.synthesis",
        "handoff",
    },
    "design.search": {"design.document"},
    "design.synthesis": {"design.fanout", "design.document", "design.layout"},
}
METADATA = {"__version__", "__author__", "__license__", "__all__", "VERSION"}


def imports(tree, package):
    """Resolve both 'from . import x' and 'from .x import function' to modules."""
    packages = {
        "hksop",
        *(f"hksop.{p.name}" for p in ROOT.iterdir() if (p / "__init__.py").is_file()),
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name, alias.asname or alias.name, set()
        elif isinstance(node, ast.ImportFrom):
            name = "." * node.level + (node.module or "")
            try:
                base = resolve_name(name, package)
            except ImportError as exc:
                raise AssertionError(f"line {node.lineno}: relative import escapes hksop") from exc
            if base in packages:
                for alias in node.names:
                    if alias.name not in METADATA:
                        yield (
                            node.lineno,
                            base + "." + alias.name,
                            alias.asname or alias.name,
                            set(),
                        )
            else:
                yield node.lineno, base, None, {alias.name for alias in node.names}


def allowed(source, target):
    if source == "design.layout":
        return target == "language.core"
    layer = source.split(".")[0]
    return target.split(".")[0] in LAYERS[layer] or target in PEERS.get(source, ())


class Boundaries(unittest.TestCase):
    def test_initializers_only_declare_metadata(self):
        for path in ROOT.rglob("__init__.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for i, node in enumerate(tree.body):
                if i == 0 and ast.get_docstring(tree) is not None:
                    continue
                with self.subTest(path=path.relative_to(ROOT), line=node.lineno):
                    self.assertIsInstance(node, ast.Assign)
                    self.assertEqual(len(node.targets), 1)
                    self.assertIsInstance(node.targets[0], ast.Name)
                    self.assertIn(node.targets[0].id, METADATA)
                    ast.literal_eval(node.value)

    def test_import_graph(self):
        graph = {}
        for path in sorted(ROOT.rglob("*.py")):
            if path.name == "__init__.py":
                continue
            source = ".".join(path.relative_to(ROOT).with_suffix("").parts)
            self.assertIn(source.split(".")[0], LAYERS, source)
            package = ("hksop." + source).rpartition(".")[0]
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            graph[source] = set()
            for line, name, alias, symbols in imports(tree, package):
                location = f"{source}:{line} imports {name}"
                if name.split(".")[0] != "hksop":
                    if name.split(".")[0] in {"hksop_language", "hksop_library"}:
                        external = {
                            "engine.point": "hksop_language.point",
                            "engine.pipeline": "hksop_language.observations",
                            **{
                                f"engine.{k}": "hksop_language"
                                for k in (
                                    "linear",
                                    "solver",
                                    "policy",
                                    "coverage",
                                    "polynomial",
                                    "recovery",
                                )
                            },
                        }
                        if source.startswith(("language.", "library.")):
                            self.assertEqual(name, "hksop_" + source.split(".")[0], location)
                        else:
                            self.assertEqual(name, external.get(source), location)
                        continue
                    if source == "cad.solids" and name.split(".")[0] == "OCP":
                        continue
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names, location)
                    continue
                target = name.removeprefix("hksop.")
                self.assertTrue(allowed(source, target), location)
                graph[source].add(target)
                if source == "design.layout":
                    # Geometry uses the language only to read exact JSON quantities.
                    accesses = {
                        n.attr
                        for n in ast.walk(tree)
                        if isinstance(n, ast.Attribute) and ast.unparse(n.value) == alias
                    }
                    self.assertLessEqual(accesses | symbols, {"loads", "dumps"}, location)
        self.assertTrue(graph, "production package missing")
        try:
            tuple(TopologicalSorter(graph).static_order())
        except CycleError as exc:
            self.fail("import cycle: " + " -> ".join(exc.args[1]))
