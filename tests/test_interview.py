"""Optional preference interviews, confirmation and subsequent changes."""

import json
import unittest
from copy import deepcopy
from fractions import Fraction

from hksop.preferences import interview, policy


def item(target, evidence="explicit", action="prefer", **scope):
    return dict(target=target, evidence=evidence, action=action, scope=scope)


BRAND = {"brand": "LBTEK"}
RULE = item(BRAND)
MAYBE = item(BRAND, "inferred")
CONFUSE = item(BRAND, "inferred", "avoid")


def submit(state, conversation, form, *items, finish=False):
    revision = state["profile"]["revision"]
    return interview.submit(state, conversation, form, list(items), revision, finish)


class Interview(unittest.TestCase):
    def test_new_state_optional_and_one_step_finish(self):
        initial = interview.empty()
        plan = interview.plan(initial)
        self.assertEqual(plan["stage"], "first")
        self.assertTrue(plan["optional"] and plan["can_finish"])
        self.assertEqual(len(plan["questions"]), 4)
        original = deepcopy(initial)
        done = submit(initial, "one", "answer", RULE, finish=True)
        self.assertEqual(initial, original)
        plan = interview.plan(done, "later")
        self.assertEqual((plan["revision"], plan["stage"], plan["questions"]), (1, "complete", []))
        self.assertEqual(plan["rules"][0]["target"], BRAND)
        plan["rules"].clear()
        self.assertTrue(done["profile"]["rules"])

    def test_skip_and_later_correction(self):
        done = submit(interview.empty(), "one", "skip", finish=True)
        self.assertEqual(interview.plan(done)["stage"], "complete")
        updated = submit(done, "one", "later", RULE)
        self.assertTrue(updated["profile"]["rules"])
        self.assertFalse(interview.plan(updated, "two")["questions"])

    def test_repeated_turns_in_one_conversation(self):
        s = submit(interview.empty(), "one", "s1", MAYBE)
        s = submit(s, "one", "s2", item({"feature": "stability"}))
        self.assertEqual(interview.plan(s)["stage"], "first")
        self.assertEqual(interview.plan(s, "one")["questions"], [])
        plan = interview.plan(s, "two")
        self.assertEqual(plan["stage"], "second")
        self.assertTrue(any("LBTEK" in q for q in plan["questions"]))
        self.assertTrue(any("复用" in q for q in plan["questions"]))
        self.assertFalse(any("常备" in q or "哪两项" in q for q in plan["questions"]))
        confirmed = submit(s, "two", "s3", RULE)
        self.assertEqual(interview.plan(confirmed, "three")["stage"], "complete")
        self.assertEqual(confirmed["profile"]["pending"], [])

    def test_two_independent_forms_do_not_promote_inferences(self):
        s = submit(interview.empty(), "one", "f1", MAYBE)
        s = submit(s, "two", "f2", MAYBE)
        for conversation in ("one", "two", "three", None):
            plan = interview.plan(s, conversation)
            self.assertEqual(plan["stage"], "complete")
            self.assertFalse(plan["questions"] or plan["rules"])
            self.assertEqual(len(plan["pending"]), 1)

    def test_targeted_conflict_does_not_reopen_interview(self):
        s = submit(interview.empty(), "one", "f1", RULE, finish=True)
        s = submit(s, "one", "f2", CONFUSE)
        plan = interview.plan(s, "one")
        self.assertEqual((plan["stage"], len(plan["questions"])), ("confirm", 1))
        self.assertIn("LBTEK", plan["questions"][0])
        self.assertIn("改", plan["questions"][0])
        self.assertEqual(plan["rules"][0]["action"], "prefer")
        self.assertEqual(interview.plan(s, "two")["questions"], [])
        s = submit(s, "two", "f3", CONFUSE)
        self.assertFalse(interview.plan(s, "two")["questions"])
        s = submit(s, "two", "f4", item(BRAND, action="avoid"))
        self.assertFalse(interview.plan(s, "two")["questions"])
        self.assertEqual(s["profile"]["rules"][0]["action"], "avoid")
        self.assertFalse(s["profile"]["pending"])

    def test_scoped_exception_and_removal(self):
        s = submit(interview.empty(), "one", "f1", RULE, finish=True)
        s = submit(s, "new", "f2", item(BRAND, "inferred", "avoid", project="低温"))
        self.assertIn("低温", interview.plan(s)["questions"][0])
        s = submit(s, "new", "f3", item(BRAND, action="avoid", project="低温"))
        rows = [dict(id="A", brand="LBTEK", kind="pbs"), dict(id="B", brand="B", kind="pbs")]
        self.assertEqual(policy.rank(s["profile"], rows, {"project": "低温"}), list(reversed(rows)))
        self.assertEqual(policy.rank(s["profile"], rows, {"project": "高温"}), rows)
        s = submit(s, "new", "f4", item(BRAND, action="remove", project="低温"))
        self.assertEqual(len(s["profile"]["rules"]), 1)
        self.assertEqual(policy.rank(s["profile"], rows, {"project": "低温"}), rows)

    def test_no_prompt_for_once_or_existing_preference(self):
        s = submit(interview.empty(), "c1", "f1", RULE, finish=True)
        for i, prediction in enumerate(
            (MAYBE, item(BRAND, "once", "avoid"), item(BRAND, "inferred", project="冷原子"))
        ):
            s = submit(s, "c2", f"form{i}", prediction)
            self.assertFalse(interview.plan(s, "c2")["questions"])

    def test_new_conversation_hides_once_before_another_submission(self):
        initial = interview.empty()
        choices = [
            item(BRAND, "once", project="临时项目"),
            item({"feature": "reuse"}, "once"),
            item({"feature": "stock"}, "once"),
        ]
        state = submit(initial, "one", "f1", *choices)
        saved = json.loads(json.dumps(state))
        plan = interview.plan(saved, "two")
        self.assertEqual(plan["stage"], "second")
        self.assertEqual(plan["questions"], interview.plan(initial)["questions"])
        self.assertEqual(plan["pending"], [])
        self.assertEqual(interview.plan(saved)["pending"], [])
        self.assertEqual(len(interview.plan(saved, "one")["pending"]), 3)
        self.assertEqual(saved, state)
        self.assertEqual(interview.submit(saved, "one", "f1", choices, 0), state)

    def test_once_survives_unrelated_forms_only_within_the_same_conversation(self):
        choice = item(BRAND, "once")
        state = submit(interview.empty(), "one", "f1", choice)
        state = submit(state, "one", "f2", item({"feature": "cost"}))
        self.assertEqual(interview.plan(state, "one")["pending"][0]["target"], BRAND)
        self.assertEqual(interview.submit(state, "one", "f1", [choice], 0), state)
        plan = interview.plan(state, "two")
        self.assertEqual(plan["pending"], [])
        self.assertTrue(any("常备" in q for q in plan["questions"]))
        self.assertFalse(any("哪两项" in q for q in plan["questions"]))
        next_state = submit(state, "two", "f3", finish=True)
        self.assertFalse(next_state["profile"]["pending"])
        self.assertEqual(interview.submit(next_state, "one", "f1", [choice], 0), next_state)

    def test_once_correction_resolution_and_scoped_removal(self):
        scoped = item(BRAND, "once", wavelength_nm=399.1)
        state = submit(interview.empty(), "one", "f1", item(BRAND, "once"), scoped)
        state = submit(state, "one", "f2", item(BRAND, "once", "avoid"))
        self.assertEqual(len(interview.plan(state, "one")["pending"]), 2)
        undo = item(BRAND, "once", "remove", wavelength_nm=Fraction(3991, 10))
        state = submit(state, "one", "f3", undo)
        (remaining,) = interview.plan(state, "one")["pending"]
        self.assertEqual((remaining["action"], remaining["scope"]), ("avoid", {}))
        state = submit(state, "one", "f4", RULE)
        self.assertFalse(interview.plan(state, "one")["pending"])
        self.assertEqual(interview.plan(state, "two")["rules"][0]["target"], BRAND)

    def test_completed_interview_hides_once_without_breaking_confirmation_indices(self):
        state = submit(interview.empty(), "one", "f1", finish=True)
        once = item({"brand": "A"}, "once")
        state = submit(state, "two", "f2", once, MAYBE)
        self.assertEqual(len(interview.plan(state, "two")["pending"]), 2)
        for conversation in (None, "three"):
            plan = interview.plan(state, conversation)
            self.assertEqual([x["evidence"] for x in plan["pending"]], ["inferred"])
        self.assertIn("LBTEK", interview.plan(state)["questions"][0])
        self.assertEqual(interview.plan(state, "three")["questions"], [])

    def test_finish_suppresses_followup(self):
        s = submit(interview.empty(), "one", "f1", finish=True)
        s = submit(s, "two", "f2", item({"feature": "reuse"}, "inferred"))
        self.assertEqual(interview.plan(s)["stage"], "confirm")
        s = submit(s, "two", "f3", finish=True)
        self.assertEqual(interview.plan(s, "two")["stage"], "complete")

    def test_manual_rules_protected(self):
        with self.assertRaises(ValueError):
            submit(interview.empty(), "one", "f1", item(BRAND, "manual"))
        s = submit(interview.empty(), "one", "skip", finish=True)
        s["profile"] = policy.update(
            s["profile"], [dict(id="admin", items=[item(BRAND, "manual")])], expected_revision=1
        )
        s = submit(s, "two", "f2", CONFUSE)
        self.assertIn("人工", interview.plan(s)["questions"][0])
        with self.assertRaises(ValueError):
            submit(s, "two", "f3", item(BRAND, action="remove"))

    def test_idempotence_and_conflicting_form_reuse(self):
        s = submit(interview.empty(), "one", "f1", RULE)
        s = submit(s, "two", "f2", item(BRAND, action="remove"))
        self.assertEqual(interview.submit(s, "one", "f1", [RULE], 0), s)
        self.assertEqual(submit(s, "one", "f1", RULE), s)
        self.assertFalse(s["profile"]["rules"])
        for conversation, items, finish in (
            ("new", [RULE], False),
            ("one", [], False),
            ("one", [RULE], True),
        ):
            with self.assertRaises(ValueError):
                interview.submit(s, conversation, "f1", items, 2, finish)
        with self.assertRaises(ValueError):
            interview.submit(s, "new", "new", [RULE], 0)

    def test_no_raw_ids_or_unstructured_content(self):
        s = submit(interview.empty(), "opaque-conversation", "opaque-form", MAYBE)
        encoded = json.dumps(s)
        self.assertNotIn("opaque", encoded)
        interview.validate(json.loads(encoded))
        for malformed in (dict(s, prompts=[0]), dict(s, receipts=[{}]), dict(s, other="raw")):
            with self.assertRaises(ValueError):
                interview.validate(malformed)
        with self.assertRaises(ValueError):
            submit(s, "opaque-conversation", "another", dict(MAYBE, text="raw"))
        with self.assertRaises(ValueError):
            interview.submit(s, "opaque-conversation", "another", [], 1, "yes")

    def test_targeted_priority_change_requires_confirmation(self):
        s = submit(interview.empty(), "one", "f1", dict(RULE, priority=90), finish=True)
        s = submit(s, "two", "f2", MAYBE)
        self.assertFalse(interview.plan(s)["questions"])
        s = submit(s, "two", "f3", dict(MAYBE, priority=10))
        plan = interview.plan(s)
        self.assertIn("90", plan["questions"][0])
        self.assertIn("10", plan["questions"][0])
        self.assertEqual(plan["rules"][0]["priority"], 90)
