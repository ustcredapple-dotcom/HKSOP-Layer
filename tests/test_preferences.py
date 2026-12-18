"""Pure preference policy checks with synthetic component candidates."""

import json
import unittest
from copy import deepcopy
from fractions import Fraction

from hksop.preferences import policy


def item(target, evidence="explicit", **override):
    return dict(target=target, evidence=evidence, **override)


def form(identifier, *items):
    return dict(id=identifier, items=list(items))


def apply(profile, *sessions):
    return policy.update(profile, list(sessions), expected_revision=profile["revision"])


A = dict(id="L1/4", brand="本地 品牌", kind="mirror", features=["compact", "stock"])
B = dict(id="BDM1-A/M", brand="LBTEK", kind="mirror", features=["evidence"])
C = dict(id="kit:xx", brand="本地 品牌", kind="mount")
PREFER_B = item({"brand": "LBTEK"})


class PreferencePolicy(unittest.TestCase):
    def test_scope_and_stable_ranking(self):
        scope = dict(kind="mirror", project="冷原子 项目", wavelength_nm=399)
        active = apply(policy.empty(), form("s1", dict(PREFER_B, scope=scope)))
        rows = [A, C, B]
        original = deepcopy(rows)
        for context in (None, {"project": scope["project"]}, dict(scope, wavelength_nm=400)):
            self.assertEqual(policy.rank(active, rows, context), rows)
        context = dict(project=scope["project"], wavelength_nm=399)
        self.assertEqual(policy.rank(active, rows, context), [B, A, C])
        self.assertEqual(rows, original)
        self.assertEqual(policy.rank(active, [A, C], context), [A, C])
        self.assertEqual(policy.rank(active, [], context), [])

    def test_inferences_always_need_confirmation(self):
        tentative = dict(PREFER_B, evidence="inferred")
        p = apply(policy.empty(), form("first", tentative), form("second", tentative))
        self.assertEqual(p["revision"], 1)
        self.assertFalse(p["rules"])
        self.assertEqual(len(p["pending"]), 1)
        self.assertEqual(policy.rank(p, [A, B]), [A, B])
        q = apply(p, form("confirm", PREFER_B))
        self.assertFalse(q["pending"])
        self.assertEqual(policy.rank(q, [A, B]), [B, A])

    def test_once_expires_only_on_a_new_form(self):
        first = form("first", dict(PREFER_B, evidence="once"))
        p = apply(policy.empty(), first)
        self.assertEqual(len(p["pending"]), 1)
        self.assertEqual(apply(p, first), p)
        self.assertEqual(policy.rank(p, [A, B]), [A, B])
        self.assertFalse(apply(p, form("next"))["pending"])

    def test_correction_removal_and_replay(self):
        first = form("form-1", PREFER_B)
        correction = form("form-2", dict(PREFER_B, action="avoid"))
        p = apply(policy.empty(), first, correction)
        self.assertEqual(policy.rank(p, [B, A]), [A, B])
        self.assertEqual(apply(p, first), p)
        removed = apply(p, form("remove", dict(PREFER_B, action="remove")))
        self.assertFalse(removed["rules"])
        self.assertEqual(apply(removed, first, correction), removed)
        self.assertEqual(removed["revision"], 2)
        self.assertEqual(policy.rank(removed, [B, A]), [B, A])
        with self.assertRaises(ValueError):
            apply(removed, form("form-1", dict(PREFER_B, action="avoid")))

    def test_idempotence_ignores_item_order(self):
        other = item({"kind": "mount"})
        p = apply(policy.empty(), form("ordered", PREFER_B, other))
        self.assertEqual(apply(p, form("ordered", other, PREFER_B, PREFER_B)), p)

    def test_stale_revision_and_reversed_order(self):
        p = apply(policy.empty(), form("seen", PREFER_B))
        for revision in (True, 0, -1, 1.0, "1"):
            with self.assertRaises(ValueError):
                policy.update(p, [form("new")], expected_revision=revision)
        with self.assertRaises(ValueError):
            apply(p, form("new", PREFER_B), form("seen", PREFER_B))
        with self.assertRaises(ValueError):
            apply(p)
        with self.assertRaises(ValueError):
            apply(p, form("a"), form("b"), form("c"))

    def test_atomic_on_conflicting_answers(self):
        p = policy.empty()
        original = deepcopy(p)
        conflict = form("bad", PREFER_B, dict(PREFER_B, action="avoid"))
        with self.assertRaises(ValueError):
            apply(p, form("ok", item({"kind": "mount"})), conflict)
        self.assertEqual(p, original)

    def test_manual_protection_and_priority(self):
        manual = dict(PREFER_B, evidence="manual", priority=1)
        p = apply(policy.empty(), form("hand", manual))
        q = apply(p, form("new", item({"id": "L1/4"}, priority=100)))
        self.assertEqual(policy.rank(q, [A, B]), [B, A])
        for action in ("avoid", "remove"):
            with self.assertRaises(ValueError):
                apply(q, form("change", dict(PREFER_B, action=action)))
        self.assertEqual(apply(q, form("same", PREFER_B))["rules"], q["rules"])
        r = apply(q, form("authorized", dict(manual, action="remove")))
        self.assertEqual(policy.rank(r, [B, A]), [A, B])

    def test_feature_priority_and_conflict(self):
        premium = item({"feature": "evidence"}, priority=80)
        compact = item({"feature": "compact"}, priority=50)
        stock = item({"feature": "stock"}, priority=50)
        p = apply(policy.empty(), form("f", premium, compact, stock))
        self.assertEqual(policy.rank(p, [C, A, B]), [B, A, C])
        p = apply(policy.empty(), form("f", compact, dict(stock, action="avoid")))
        self.assertEqual(policy.rank(p, [B, A, C]), [B, A, C])
        self.assertEqual(policy.rank(p, [A, C, B]), [A, C, B])
        with self.assertRaises(ValueError):
            apply(p, form("bad", item({"feature": "anything"})))

    def test_unknown_features_never_match(self):
        active = apply(policy.empty(), form("f", item({"feature": "cost"})))
        rows = [dict(A, features=["low-cost"]), C, dict(B, features=["cost"])]
        self.assertEqual(policy.rank(active, rows), [rows[2], rows[0], rows[1]])
        with self.assertRaises(ValueError):
            policy.rank(active, [dict(A, features="cost")])

    def test_identifier_and_exact_decimal_round_trip(self):
        for sku in ("MT-AM1S5", "L1/4", "kit:xx", "BDM1-A/M", "ADFCA-11.0-APC", "镜架 一型"):
            p = apply(
                policy.empty(),
                form("f", item({"id": sku}, scope={"wavelength_nm": Fraction(799, 2)})),
            )
            restored = json.loads(json.dumps(p))
            policy.validate(restored)
            row = dict(B, id=sku)
            self.assertEqual(
                policy.rank(restored, [dict(C, id="other"), row], {"wavelength_nm": 399.5})[0], row
            )
            self.assertIn(sku, policy.render(restored))

    def test_profile_and_render_exclude_form_details(self):
        p = apply(policy.empty(), form("opaque-session-XYZ", PREFER_B))
        text = policy.render(p)
        self.assertNotIn("opaque-session-XYZ", json.dumps(p))
        self.assertNotIn(next(iter(p["seen"])), text)
        self.assertIn("已生效", text)
        self.assertIn("LBTEK", text)
        self.assertEqual(text, policy.render(json.loads(json.dumps(p))))

    def test_bad_fields_and_injection(self):
        for value in ("../x", "A\n# hi", "<b>", "X`x", "[link](url)", "\u202ehidden", "", "a|b"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                apply(policy.empty(), form("bad", item({"id": value})))
        for update in (
            {"priority": True},
            {"priority": 0},
            {"priority": 101},
            {"target": {"id": "A", "kind": "mirror"}},
            {"target": {}},
            {"scope": {"wavelength_nm": float("nan")}},
            {"scope": {"project": "x\ny"}},
            {"scope": {"other": "a"}},
            {"quote": "raw"},
            {"action": "force"},
            {"evidence": "assume"},
        ):
            with self.subTest(update=update), self.assertRaises(ValueError):
                apply(policy.empty(), form("bad", dict(PREFER_B, **update)))
        with self.assertRaises(ValueError):
            apply(policy.empty(), dict(form("bad"), text="raw"))

    def test_invalid_loaded_profile(self):
        good = apply(policy.empty(), form("f", PREFER_B))
        for update in (
            {"format": "incorrect"},
            {"revision": False},
            {"seen": {"plain": "raw"}},
            {"pending": good["rules"]},
            {"rules": good["rules"] * 2},
            {"rules": [dict(good["rules"][0], target={"brand": "X\n## heading"})]},
        ):
            with self.subTest(update=update), self.assertRaises(ValueError):
                policy.render(dict(good, **update))


if __name__ == "__main__":
    unittest.main()
