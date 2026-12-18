"""Optional, two-conversation elicitation of structured optical preferences."""

import re
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256

from hksop.preferences import policy

__all__ = ["empty", "validate", "plan", "submit"]

FORMAT = "HKSOP-Interview/1"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_LABELS = {
    "brand": "厂商",
    "id": "型号",
    "kind": "类别",
    "project": "项目",
    "wavelength_nm": "波长",
}
_TOPICS = {
    "priorities": "成本、现货、体积、稳定性、调节便利和参数依据，你最看重哪两项？哪项优先？",
    "supply": "常备哪些型号或厂商的器件？有没有想少用的？",
    "reuse": "希望优先复用哪些现有镜架或光学元件？",
    "scope": "哪些选择长期适用，哪些只限某个项目、波长或本次设计？",
}


def empty():
    return {"format": FORMAT, "profile": policy.empty(), "receipts": [], "prompts": []}


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _digest(identifier):
    _check(
        isinstance(identifier, str)
        and 1 <= len(identifier) <= 128
        and identifier == identifier.strip()
        and all(c.isalnum() or c in "-_:/ .+" for c in identifier),
        "Expected a stable identifier",
    )
    return sha256(identifier.encode("utf-8")).hexdigest()


def _rounds(receipts):
    """Only the first two distinct conversations count, even after later edits."""
    rounds = set()
    for entry in receipts:
        rounds.add(entry["conversation"])
        if entry["finish"] or len(rounds) == 2:
            return rounds, True
    return rounds, False


def validate(state):
    _check(
        isinstance(state, dict)
        and state.keys() == {"format", "profile", "receipts", "prompts"}
        and state["format"] == FORMAT,
        "Invalid interview state",
    )
    profile = state["profile"]
    policy.validate(profile)
    receipts = state["receipts"]
    _check(isinstance(receipts, list), "Invalid interview receipts")
    seen = set()
    for entry in receipts:
        _check(
            isinstance(entry, dict)
            and entry.keys() == {"form", "conversation", "finish"}
            and type(entry["finish"]) is bool
            and isinstance(entry["conversation"], str)
            and _DIGEST.fullmatch(entry["conversation"])
            and isinstance(entry["form"], str)
            and entry["form"] in profile["seen"]
            and entry["form"] not in seen,
            "Invalid interview receipt",
        )
        seen.add(entry["form"])
    _check(len(receipts) <= profile["revision"], "Inconsistent interview revision")
    prompts = state["prompts"]
    _check(isinstance(prompts, list), "Invalid prompts")
    _check(
        all(
            type(i) is int
            and 0 <= i < len(profile["pending"])
            and profile["pending"][i]["evidence"] == "inferred"
            for i in prompts
        )
        and len(set(prompts)) == len(prompts),
        "Invalid confirmation reference",
    )
    if prompts:
        _check(
            _rounds(receipts)[1] and not receipts[-1]["finish"],
            "Unexpected confirmation outside the current form",
        )


def _missing_topics(profile):
    answered = set()
    for item in profile["rules"] + profile["pending"]:
        if item["evidence"] == "once":
            continue
        target = item["target"]
        feature = target.get("feature")
        if feature == "reuse":
            answered.add("reuse")
        elif feature:
            answered.add("priorities")
        if "id" in target or "brand" in target or feature == "stock":
            answered.add("supply")
        if item["scope"] or item["evidence"] == "explicit":
            answered.add("scope")
    return [question for name, question in _TOPICS.items() if name not in answered]


def _scope_text(scope):
    parts = [
        label + " `" + str(scope[key]) + "`" + (" nm" if key == "wavelength_nm" else "")
        for key, label in _LABELS.items()
        if key in scope
    ]
    return "、".join(parts) or "所有场景"


def _overlaps(a, b):
    return all(a[k] == b[k] for k in a.keys() & b.keys())


def _question(item, rules):
    """Present a possible change without treating an inference as approval."""
    target, scope, action = item["target"], item["scope"], item["action"]
    related = [r for r in rules if r["target"] == target and _overlaps(r["scope"], scope)]
    key, value = next(iter(target.items()))
    subject = policy.FEATURES[value] if key == "feature" else _LABELS[key] + " `" + value + "`"
    choice = f"优先考虑{subject}" if action == "prefer" else f"降低{subject}的优先级"
    where = _scope_text(scope)
    for rule in related:
        if rule["scope"] == scope and rule["action"] == action:
            # A default priority alone is not evidence of a change.
            if rule["evidence"] == "manual" or item["priority"] in (50, rule["priority"]):
                return None
            return (
                f"在{where}中，{subject}的优先级是 {rule['priority']}。"
                f"要改为 {item['priority']}，还是只限本次？"
            )
    reverse = [r for r in related if r["action"] != action]
    if reverse:
        rule = max(
            reverse, key=lambda r: (r["evidence"] == "manual", len(r["scope"]), r["priority"])
        )
        if rule["evidence"] == "manual":
            return f"{subject} 与人工规则冲突，人工规则会保留。这只是本次需要吗？"
        prior = f"优先考虑{subject}" if rule["action"] == "prefer" else f"降低{subject}的优先级"
        return f"目前在{_scope_text(rule['scope'])}中{prior}。要在{where}中改为{choice}，还是只限本次？"
    if any(r["scope"].items() <= scope.items() for r in related):
        return None
    return f"今后在{where}中都要{choice}，还是只限本次？"


def plan(state, conversation_id=None):
    """Omitting the ID hides temporary choices and never advances a round."""
    validate(state)
    current = _digest(conversation_id) if conversation_id is not None else None
    profile = state["profile"]
    receipts = state["receipts"]
    # Prompt references index the original pending list, not this filtered view.
    same_conversation = bool(receipts) and current == receipts[-1]["conversation"]
    pending = [
        item for item in profile["pending"] if item["evidence"] != "once" or same_conversation
    ]
    rounds, finished = _rounds(receipts)
    questions = []
    if finished:
        stage = "complete"
        if state["prompts"] and current in (None, receipts[-1]["conversation"]):
            for i in state["prompts"]:
                question = _question(profile["pending"][i], profile["rules"])
                if question:
                    questions.append(question)
            if questions:
                stage = "confirm"
    elif not rounds:
        stage = "first"
        questions = _missing_topics(profile)
    elif current is None or current in rounds:
        stage = "first"
    else:
        stage = "second"
        for item in profile["pending"]:
            if item["evidence"] == "inferred":
                question = _question(item, profile["rules"])
                if question:
                    questions.append(question)
        questions.extend(_missing_topics(profile))
    return {
        "stage": stage,
        "questions": questions,
        "revision": profile["revision"],
        "pending": deepcopy(pending),
        "rules": deepcopy(profile["rules"]),
        "optional": True,
        "can_finish": True,
    }


def _selection_key(item):
    """Compare already validated answers across JSON decimal and exact readers."""
    scope = dict(item.get("scope", {}))
    if "wavelength_nm" in scope:
        scope["wavelength_nm"] = Fraction(str(scope["wavelength_nm"]))
    return next(iter(item["target"].items())), frozenset(scope.items())


def submit(state, conversation_id, form_id, items, expected_revision, finish=False):
    """Submit a current form. An empty form with finish=True skips any remaining prompts."""
    validate(state)
    _check(type(finish) is bool, "Expected a boolean finish flag")
    _check(isinstance(items, list), "Expected structured items")
    for item in items:
        _check(
            isinstance(item, dict) and item.get("evidence") != "manual",
            "Interview forms cannot author manual decisions",
        )
    entry = dict(form=_digest(form_id), conversation=_digest(conversation_id), finish=finish)
    profile = state["profile"]
    previous = state["receipts"]
    if entry["form"] in profile["seen"]:
        _check(entry in previous, "Form ID reused in a different context")
        # A network retry may carry the original revision. Verify the full
        # canonical payload through policy.update before returning unchanged.
        _check(
            type(expected_revision) is int and 0 <= expected_revision <= profile["revision"],
            "Invalid retry revision",
        )
        policy.update(
            profile, [{"id": form_id, "items": items}], expected_revision=profile["revision"]
        )
        return deepcopy(state)

    updated = policy.update(
        profile, [{"id": form_id, "items": items}], expected_revision=expected_revision
    )
    if previous and previous[-1]["conversation"] == entry["conversation"]:
        # The policy expires temporary answers per form. Here one conversation
        # can span multiple forms, so keep only untouched temporary answers.
        touched = {_selection_key(item) for item in items}
        updated["pending"].extend(
            deepcopy(item)
            for item in profile["pending"]
            if item["evidence"] == "once" and _selection_key(item) not in touched
        )
    receipts = previous + [entry]
    prompts = []
    if not finish and _rounds(receipts)[1]:
        for i, item in enumerate(updated["pending"]):
            if item["evidence"] != "inferred" or item in profile["pending"]:
                continue
            if _question(item, updated["rules"]):
                prompts.append(i)
    return dict(format=FORMAT, profile=updated, receipts=receipts, prompts=prompts)
