"""Pure transformations of structured preference forms and eligible component lists."""

import json
import re
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256

__all__ = ["empty", "validate", "update", "rank", "render"]

FORMAT = "HKSOP-Preferences/1"
FEATURES = {
    "cost": "成本",
    "stock": "库存",
    "compact": "紧凑性",
    "stability": "稳定性",
    "adjustability": "可调性",
    "reuse": "复用",
    "evidence": "资料依据",
}
_TARGETS = {"id": "型号", "brand": "厂商", "kind": "类别", "feature": "特性"}
_SCOPE = {"id": "型号", "brand": "厂商", "kind": "类别", "project": "项目", "wavelength_nm": "波长"}
_ACTIVE = ("manual", "explicit")
_PENDING = ("once", "inferred")
_SOURCES = {"manual": "人工", "explicit": "已确认", "once": "仅本次", "inferred": "待确认"}
_DIGEST = re.compile(r"[0-9a-f]{64}")


def empty():
    """Create an independent profile. The host owns persistence and locking."""
    return {"format": FORMAT, "revision": 0, "rules": [], "pending": [], "seen": {}}


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _object(value, required, optional=()):
    _check(isinstance(value, dict), "Expected an object")
    _check(set(required) <= value.keys() <= set(required) | set(optional), "Invalid object fields")


def _name(value):
    # Names are data, including multilingual product IDs. Exclude Markdown
    # delimiters, control characters, bidi overrides and paths to resources.
    _check(
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and value == value.strip()
        and any(c.isalnum() for c in value)
        and all(c.isalnum() or c in " ._-+:/()°×" for c in value)
        and not value.startswith(("/", "."))
        and ".." not in value
        and "//" not in value
        and not value.lower().startswith(("javascript:", "data:", "file:")),
        "Expected a short single-line identifier",
    )
    return value


def _wave(value):
    """Use a JSON number that survives a round trip through the exact reader."""
    _check(type(value) in (int, float, Fraction), "Expected a positive wavelength")
    try:
        exact = Fraction(str(value)) if isinstance(value, float) else Fraction(value)
        number = int(exact) if exact.denominator == 1 else float(exact)
        _check(exact > 0 and Fraction(str(number)) == exact, "Invalid wavelength")
    except (OverflowError, ValueError) as exc:
        raise ValueError("Invalid wavelength") from exc
    return number


def _scope(value):
    _object(value, (), _SCOPE)
    return {k: _wave(v) if k == "wavelength_nm" else _name(v) for k, v in value.items()}


def _item(raw):
    _object(raw, ("target", "evidence"), ("action", "scope", "priority"))
    target = raw["target"]
    _object(target, (), _TARGETS)
    _check(len(target) == 1, "Select exactly one target")
    key, value = next(iter(target.items()))
    _name(value)
    if key == "feature":
        _check(value in FEATURES, "Unknown preference feature")
    scope = _scope(raw.get("scope", {}))
    _check(key not in scope or scope[key] == value, "Target contradicts its scope")
    priority = raw.get("priority", 50)
    _check(type(priority) is int and 1 <= priority <= 100, "Priority must be an integer in 1–100")
    action, evidence = raw.get("action", "prefer"), raw["evidence"]
    _check(action in ("prefer", "avoid", "remove"), "Invalid preference action")
    _check(evidence in _ACTIVE + _PENDING, "Invalid evidence")
    return dict(
        target={key: value}, scope=scope, priority=priority, action=action, evidence=evidence
    )


def _key(item):
    return next(iter(item["target"].items())), tuple(sorted(item["scope"].items()))


def _index(items, sources):
    _check(isinstance(items, list), "Expected a list of preference items")
    index = {}
    for raw in items:
        item = _item(raw)
        _check(
            item.keys() == raw.keys() and item["action"] != "remove", "Invalid stored preference"
        )
        _check(item["evidence"] in sources, "Preference is in the wrong section")
        key = _key(item)
        _check(key not in index, "Duplicate scoped preference")
        index[key] = item
    return index


def validate(profile):
    """Reject malformed or noncanonical stored data before any use."""
    _object(profile, ("format", "revision", "rules", "pending", "seen"))
    _check(profile["format"] == FORMAT, "Unsupported preference format")
    revision = profile["revision"]
    _check(type(revision) is int and revision >= 0, "Invalid preference revision")
    seen = profile["seen"]
    _check(isinstance(seen, dict), "Invalid form receipts")
    for key, digest in seen.items():
        _check(
            isinstance(key, str)
            and _DIGEST.fullmatch(key)
            and isinstance(digest, str)
            and _DIGEST.fullmatch(digest),
            "Invalid form receipt",
        )
    _index(profile["rules"], _ACTIVE)
    _index(profile["pending"], _PENDING)


def _session(raw):
    _object(raw, ("id", "items"))
    identifier = sha256(_name(raw["id"]).encode("utf-8")).hexdigest()
    _check(isinstance(raw["items"], list), "Expected a list of form items")
    items = {}
    for value in raw["items"]:
        item = _item(value)
        key = _key(item)
        _check(key not in items or items[key] == item, "Conflicting answers in one form")
        items[key] = item
    normalized = [items[k] for k in sorted(items)]
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return identifier, sha256(encoded.encode("utf-8")).hexdigest(), normalized


def update(profile, sessions, *, expected_revision):
    """Apply one or two ordered preference changes atomically, returning a new profile.

    A correction uses a new form ID and the same target and scope. A receipt
    prevents a repeated form from undoing a correction or removal.
    """
    validate(profile)
    _check(
        type(expected_revision) is int and expected_revision == profile["revision"],
        "Stale preference revision",
    )
    _check(isinstance(sessions, list) and 1 <= len(sessions) <= 2, "Expected one or two forms")
    seen = dict(profile["seen"])
    rules = _index(profile["rules"], _ACTIVE)
    pending = _index(profile["pending"], _PENDING)
    for raw in sessions:
        identifier, digest, items = _session(raw)
        if identifier in seen:
            _check(seen[identifier] == digest, "Form ID reused with different content")
            _check(
                identifier not in profile["seen"] or len(seen) == len(profile["seen"]),
                "Submit forms in chronological order",
            )
            continue
        seen[identifier] = digest
        # Once-only answers expire on the next new form. Inferences need
        # explicit confirmation, regardless of how often they recur.
        pending = {k: v for k, v in pending.items() if v["evidence"] != "once"}
        for item in items:
            key = _key(item)
            remove = item["action"] == "remove"
            if item["evidence"] in _PENDING:
                if remove:
                    pending.pop(key, None)
                else:
                    pending[key] = item
                continue
            old = rules.get(key)
            if old and old["evidence"] == "manual" and item["evidence"] != "manual":
                _check(not remove and old["action"] == item["action"], "Protected manual rule")
                pending.pop(key, None)
                continue
            pending.pop(key, None)
            if remove:
                rules.pop(key, None)
            else:
                rules[key] = item
    if seen == profile["seen"]:
        return deepcopy(profile)
    return {
        "format": FORMAT,
        "revision": profile["revision"] + 1,
        "rules": deepcopy(list(rules.values())),
        "pending": deepcopy(list(pending.values())),
        "seen": seen,
    }


def rank(profile, candidates, context=None):
    """Stably reorder an already eligible set, without changing any candidate."""
    validate(profile)
    context = _scope({} if context is None else context)
    _check(isinstance(candidates, list), "Expected a list of candidates")
    levels = {}
    for rule in _index(profile["rules"], _ACTIVE).values():
        # Manual decisions lead. Within a tier compare priority, then scope.
        level = (rule["evidence"] == "manual", rule["priority"], len(rule["scope"]))
        levels.setdefault(level, []).append(rule)
    groups = [levels[level] for level in sorted(levels, reverse=True)]

    def score(candidate):
        _check(
            isinstance(candidate, dict) and {"id", "brand", "kind"} <= candidate.keys(),
            "Expected candidate id, brand and kind",
        )
        facts = {**context, **{k: _name(candidate[k]) for k in ("id", "brand", "kind")}}
        features = candidate.get("features", [])
        _check(
            isinstance(features, list) and all(isinstance(f, str) for f in features),
            "Expected a list of feature names",
        )

        def contribution(rule):
            key, value = next(iter(rule["target"].items()))
            if not (value in features if key == "feature" else facts[key] == value):
                return 0
            if any(facts.get(k) != v for k, v in rule["scope"].items()):
                return 0
            return 1 if rule["action"] == "prefer" else -1

        # Equal and opposite decisions at the same level cancel. Equal
        # vectors leave the incoming order intact, including complete ties.
        return tuple(sum(map(contribution, group)) for group in groups)

    return sorted(candidates, key=score, reverse=True)


def render(profile):
    """Render only validated structured values. Receipts stay out of the text."""
    validate(profile)
    lines = [
        "# 光学设计偏好",
        "",
        f"修订号 {profile['revision']}",
        "",
        "偏好只调整符合硬性条件的候选顺序。人工规则优先，同级按优先级和适用范围排序。",
    ]
    for key, title in (("rules", "已生效"), ("pending", "暂存，未参与排序")):
        lines.extend(["", "## " + title, ""])
        if not profile[key]:
            lines.append("暂无。")
        for raw in profile[key]:
            item = _item(raw)
            name, value = next(iter(item["target"].items()))
            if name == "feature":
                value = FEATURES[value]
            scope = "、".join(
                f"{label} `{item['scope'][field]}`" + (" nm" if field == "wavelength_nm" else "")
                for field, label in _SCOPE.items()
                if field in item["scope"]
            )
            action = "优先" if item["action"] == "prefer" else "降低排序"
            lines.append(
                f"- {action} · {_TARGETS[name]} `{value}` · {scope or '所有场景'}"
                f" · 优先级 {item['priority']} · {_SOURCES[item['evidence']]}"
            )
    return "\n".join(lines) + "\n"
