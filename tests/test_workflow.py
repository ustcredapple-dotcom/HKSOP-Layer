"""Agent workflows using only the public action dispatcher and bundled examples."""

import unittest
from copy import deepcopy

from hksop.tools import run


def example(name="steering"):
    return run("example", {"name": name})["request"]


def edit(action, design, **params):
    return run(action, {"design": design, "expected_rev": design["rev"], **params})


def assemble(req):
    """Manually follow the two substitutions from the supplied problem."""
    initial = run("create", {"document": req["document"]})
    rules = req["rules"]
    first = edit("replace", initial, map_id="System", subdocument=rules["UserDifferential"][0])
    pair = first["history"][-1]["names"]["Pair"]
    op = first["document"]["maps"][pair]["op"]
    final = edit("replace", first, map_id=pair, subdocument=rules[op][1])
    return initial, first, final


def presteer():
    """Create a new rule with a common steering mirror and one linked return mirror."""
    req = example()
    rules = req["rules"]
    common, differential = rules.pop("UserPair")
    branch = deepcopy(common)
    branch["id"] = "LinkedReturn"
    branch["vectors"]["z"] = {}
    maps = branch["maps"]
    maps["S"]["out"][1] = "z"
    maps["G"]["children"].append("MB")
    maps["MB"] = differential["maps"]["MB"]
    maps["MB"]["in"] = ["z"]
    # A = 2(drive + bias). B receives the same ray plus a correction of −4 drive.
    maps["MB"]["params"]["turn"] = [{"factor": "@drive", "gain": -2}]
    branch["constraints"] = [{"use": "target", "at": "S", "lhs": "z.power", "cmp": "==", "rhs": 5}]
    rules["UserDifferential"][0]["maps"]["Pair"]["op"] = "Presteer"
    rules["Presteer"] = [common, branch]
    return req


class DesignWorkflow(unittest.TestCase):
    def test_expand_group_set_and_undo(self):
        req = example()
        initial, first, realized = assemble(req)
        self.assertEqual(run("trace", {"document": first["document"]})["state"], "unknown")
        names = realized["history"][-1]["names"]
        grouped = edit("merge", realized, ids=[names["MB"], names["MA"]], name="Arms")
        self.assertEqual(grouped["document"]["maps"]["Arms"]["out"], ["A", "B"])
        self.assertEqual(grouped["document"]["constraints"], req["document"]["constraints"])
        drive = names["drive"]
        witness = run("solve", {"document": grouped["document"]})["witness"]
        self.assertEqual(witness, {drive: 4})
        tuned = edit("set_factors", grouped, values=witness)
        self.assertEqual(grouped["document"]["factors"][drive]["value"], 0)
        self.assertEqual(tuned["document"]["factors"][drive]["range"], [-4, 4])
        point = run("trace", {"document": tuned["document"]})
        self.assertTrue(all(row["satisfied"] for row in point["comparisons"]))
        self.assertEqual([point["outputs"][k]["da"] for k in "AB"], [8, -8])
        restored = edit("rollback", tuned, rev=initial["rev"])
        self.assertEqual(restored["document"], initial["document"])
        self.assertEqual(restored["rev"], initial["rev"])
        self.assertEqual(
            [e["action"] for e in restored["history"]],
            ["replace", "replace", "merge", "set_factors", "rollback"],
        )

    def test_reject_stale_or_corrupt_history_and_invalid_settings(self):
        _, previous, db = assemble(example())
        snapshot = deepcopy(db)
        names = db["history"][-1]["names"]
        with self.assertRaisesRegex(ValueError, "stale revision"):
            edit("set_factors", db, values={names["drive"]: 1}, expected_rev=previous["rev"])
        with self.assertRaises(ValueError):
            edit("rollback", db, rev="0" * 64)
        for values in ({names["drive"]: 5}, {names["drive"]: 1, names["bias"]: 1}):
            with self.assertRaises(ValueError):
                edit("set_factors", db, values=values)
        self.assertEqual(db, snapshot)
        snapshot["history"][0]["document"]["vectors"]["I"]["v"]["power"] = 100
        with self.assertRaisesRegex(ValueError, "checksum"):
            edit("rollback", snapshot, rev=previous["rev"])

    def test_manual_and_automatic_replacement_keep_unbound_parameters_visible(self):
        req = example()
        req["document"]["maps"]["System"]["params"] = {"direction": 7}
        base = run("create", {"document": req["document"]})
        sub = req["rules"]["UserDifferential"][0]
        manual = edit("replace", base, map_id="System", subdocument=sub)
        automatic = run("search", req)
        self.assertEqual(manual["state"], "unknown")
        self.assertEqual(automatic["state"], "unknown")
        self.assertEqual(automatic["tried"][-1]["reason"], manual["reason"])
        self.assertIsNone(automatic["selected"])

    def test_ordered_ports_and_explicit_sharing(self):
        req = example()
        module = req["rules"]["UserPair"][1]
        req["document"]["factors"] = {"master": deepcopy(module["factors"]["drive"])}
        _, first, _ = assemble(req)
        pair = first["history"][-1]["names"]["Pair"]

        def install(bindings):
            return edit("replace", first, map_id=pair, subdocument=module, bindings=bindings)

        db = install({"drive": "master"})
        report = run("diagnose", {"document": db["document"], "targets": req["targets"]})
        self.assertEqual(report["controls"], ["master"])
        self.assertEqual(report["J"], [[2], [-2]])
        for bad in ({"a": "B"}, {"bias": "master"}, {"drive": "missing"}):
            with self.assertRaises(ValueError):
                install(bad)

    def test_proposal_changes_invalidate_all_views(self):
        result = run("propose", example("fiber"))
        db = result["design"]
        gate = db["history"][-1]["names"]["axisG1H"]
        closed = edit("set_factors", db, values={gate: 0})
        self.assertEqual(closed["views"], {})
        self.assertEqual(closed["history"][-1]["invalidated"], sorted(db["views"]))
        point = run("trace", {"document": closed["document"]})
        self.assertEqual(point["outputs"]["A"]["power"], 0)
        self.assertFalse(point["comparisons"][0]["satisfied"])
        restored = edit("rollback", closed, rev=db["rev"])
        self.assertEqual(restored["views"], {})
        current = run("trace", {"document": restored["document"]})
        self.assertAlmostEqual(current["outputs"]["A"]["power"], result["output_mw"]["A"])

    def test_discover_and_check_installed_optic(self):
        doc = example()["rules"]["UserPair"][0]
        mirror = doc["maps"]["M"]
        sku = mirror["hardware"].split("/")[0]
        operations = run("query", {"field": "da", "wavelength_nm": 556})["operations"]
        match = next(op for op in operations if op["operation"] == mirror["op"])
        self.assertIn(sku, match["candidates"]["mirror"])
        assignment = {"sku": sku, "kind": "mirror", "wavelength_nm": 556}
        self.assertEqual(run("check_part", assignment)["state"], "pass")
        assignment["wavelength_nm"] = 399
        self.assertEqual(run("check_part", assignment)["state"], "fail")
        assignment.pop("sku")
        alternatives = run("select", dict(assignment, filters={"diameter_mm": 25.4}))
        self.assertEqual([x["sku"] for x in alternatives["candidates"]], ["BDM1-UVA"])


class RuleWorkflow(unittest.TestCase):
    def test_new_topology_remaps_local_tests_and_keeps_parent_constraints(self):
        req = presteer()
        original = deepcopy(req)
        result = run("search", req)
        self.assertEqual(req, original)
        self.assertEqual(result["state"], "pass")
        self.assertFalse(result["manufacturing_released"])
        db = result["selected"]
        names = db["history"][-1]["names"]
        rules = db["document"]["constraints"]
        self.assertEqual(rules[:-1], req["document"]["constraints"])
        self.assertEqual(rules[-1]["at"], names["S"])
        self.assertEqual(rules[-1]["lhs"], names["z"] + ".power")
        leaf = next(t for t in result["tried"] if t["state"] == "pass")
        self.assertEqual(leaf["rev"], db["rev"])
        tuned = edit("set_factors", db, values=leaf["witness"])
        point = run("trace", {"document": tuned["document"]})
        self.assertTrue(all(row["satisfied"] for row in point["comparisons"]))
        self.assertEqual(point["vectors"][names["z"]]["da"], 8)
        self.assertEqual(point["outputs"]["B"]["da"], -8)
        # Grouping across a still-external splitter would create a dependency cycle.
        with self.assertRaises(ValueError):
            edit("merge", tuned, ids=[names["M"], names["MB"]], name="Loop")

    def test_budget_ends_after_infeasible_branch(self):
        req = presteer()
        limited = run("search", dict(req, budget=3))
        self.assertEqual(len(limited["tried"]), 3)
        self.assertEqual(limited["tried"][-1]["state"], "fail")
        self.assertTrue(limited["budget_exhausted"])
        self.assertEqual(limited["state"], "unknown")
        self.assertIsNone(limited["selected"])
        self.assertEqual(run("search", dict(req, budget=4))["state"], "pass")

    def test_noise_counterexample_replays_in_trace(self):
        req = presteer()
        req["rules"]["Presteer"][1]["factors"]["bias"]["range"] = [-2, 2]
        search = run("search", req)
        self.assertEqual(search["state"], "fail")
        self.assertIsNone(search["selected"])
        candidate = next(t for t in search["tried"] if t.get("targets") == "pass")
        self.assertIsNone(candidate["witness"])
        _, _, db = assemble(req)
        self.assertEqual(db["rev"], candidate["rev"])
        report = run("diagnose", {"document": db["document"], "targets": req["targets"]})
        bad = candidate["counterexample"]
        self.assertEqual(bad, report["robust"]["counterexample"])
        self.assertEqual(bad["controls"], candidate["nominal_witness"])
        self.assertEqual(abs(bad["residual"]), 8)
        self.assertEqual(bad["tol"], 4)
        scenario = edit("set_factors", db, values=bad["controls"])["document"]
        # A noise realization is a separate test scenario, never an actuator setting.
        for name, value in bad["noise"].items():
            scenario["factors"][name]["value"] = value
        replay = run("trace", {"document": scenario})["comparisons"][bad["index"]]
        self.assertFalse(replay["satisfied"])
        self.assertEqual(replay["residual"], bad["residual"])

    def test_diagnostic_rows_do_not_hide_output_assertions(self):
        req = presteer()
        req["targets"] = ["A.da"]
        req["document"]["vectors"]["B"] = {"v": {"power": 6}}
        result = run("search", req)
        self.assertEqual(result["state"], "fail")
        self.assertIsNone(result["selected"])

    def test_external_standard_can_exclude_an_otherwise_usable_topology(self):
        req = example()
        rule = dict(scope=["B"], fields=["da"], unit="urad", use="accept", cmp=">=", rhs=-9)
        req["standards"] = [{"format": "HKSOP-Standard/1", "id": "BeamLimit", "rules": [rule]}]
        result = run("search", req)
        self.assertEqual(result["state"], "fail")
        leaf = next(t for t in result["tried"] if t.get("targets") == "pass")
        bad = leaf["counterexample"]
        self.assertEqual(bad["index"], len(req["document"]["constraints"]))
        self.assertEqual(bad["residual"], -1)  # B reaches −10 µrad when bias = −1 µrad.

    def test_rule_cannot_supply_its_own_objective(self):
        req = presteer()
        req["document"]["constraints"].clear()
        result = run("search", req)
        self.assertEqual(result["state"], "unknown")
        self.assertIsNone(result["selected"])
        self.assertIn("missing_objective", {t.get("reason") for t in result["tried"]})


if __name__ == "__main__":
    unittest.main()
