"""One validated HKSOP design, with revision-scoped projections and undo."""

import json
from copy import deepcopy
from functools import wraps
from hashlib import sha256
from threading import RLock

from hksop.language import core
from hksop.language.core import check, ident

FORMAT = "HKSOP-Design/1"


def _exact(data):
    # Decode the same way whether the caller used json.load, core.loads or Python.
    return core.loads(core.dumps(data))


def _plain(data):
    return json.loads(core.dumps(data))


def _hash(data):
    value = json.dumps(_plain(data), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(value.encode()).hexdigest()


def _revision(doc, requirements):
    return _hash({"document": doc, "requirements": requirements})


def _guard(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return locked


def _term(value, names, *, params=False):
    """Bind syntax, never search/replace a free-form metadata string."""
    if isinstance(value, list):
        if value and value[0] == "lit":
            return value
        if not params and value and value[0] == "scale":
            return value[:-1] + [_term(value[-1], names)]
        return [_term(v, names, params=params) for v in value]
    if isinstance(value, dict):
        return {k: _term(v, names, params=params) for k, v in value.items()}
    if isinstance(value, str):
        if value.startswith("@"):
            check(value[1:] in names, "undefined factor " + value)
            return "@" + names[value[1:]]
        if not params and "." in value:
            key, field = value.split(".", 1)
            return names[key] + "." + field
    return value


def _subtree(maps, root):
    yield root
    for child in maps[root].get("children", []):
        yield from _subtree(maps, child)


def _combine(old, new, label):
    for key, value in new.items():
        if key in old:
            check(_hash(old[key]) == _hash(value), "conflicting " + label + " " + key)
        else:
            old[key] = value


def _splice(doc, key, sub, bindings):
    maps, vec = doc["maps"], doc["vectors"]
    fs = doc.setdefault("factors", {})
    check(key in maps, "unknown map " + key)
    before, after = maps[key], sub["maps"][sub["root"]]
    if before.get("params") and after["op"] != before["op"]:
        raise core.Unknown("parameterized operation needs explicit parameter binding")
    names = {sub["root"]: key}
    for side in ("in", "out"):
        check(len(before[side]) == len(after[side]), "incompatible boundary " + side)
        names.update(zip(after[side], before[side]))
    old_maps = set(_subtree(maps, key))
    old_vec = {v for k in old_maps for v in maps[k]["out"]} - set(before["out"])
    retained = (set(maps) - old_maps) | (set(vec) - old_vec) | set(fs)

    for src, target in bindings.items():
        ident(src)
        ident(target)
        if src in names:
            check(names[src] == target, "ordered boundary cannot be remapped")
        elif src in sub.get("factors", {}):
            check(target in fs, "unknown shared factor " + target)
        elif src in sub["vectors"]:
            check(target in old_vec, "not a replaceable internal vector")
        else:
            check(src in sub["maps"] and target in old_maps - {key}, "invalid map binding")
        names[src] = target

    for table in ("vectors", "maps", "factors"):
        for item in sub.get(table, {}):
            if item not in names:
                local = key + "__" + item
                check(
                    local not in retained and local not in old_vec | old_maps,
                    "ID collision; explicitly rebind or rename " + local,
                )
                names[item] = local
    check(len(set(names.values())) == len(names), "many-to-one binding")

    _combine(doc.setdefault("units", {}), sub.get("units", {}), "unit or period")
    for item, factor in sub.get("factors", {}).items():
        target = names[item]
        if target in fs:

            def semantic(f):
                return {k: v for k, v in f.items() if k not in ("note", "source")}

            check(
                _hash(semantic(fs[target])) == _hash(semantic(factor)),
                "incompatible shared factor " + target,
            )
        else:
            fs[target] = factor

    # External assertions on a removed internal port must have a surviving anchor.
    for name in old_vec - set(names.values()):
        check(not vec[name].get("v"), "explicitly bind asserted internal vector " + name)
        del vec[name]
    for name, vector in sub["vectors"].items():
        target = names[name]
        entry = vec.setdefault(target, {})
        for field, value in vector.items():
            if field == "v":
                values = _term(value, names)
                # A module input marked unknown is supplied by its parent.
                # Do not turn that placeholder into a locked acceptance test.
                if name in after["in"]:
                    values = {
                        k: v
                        for k, v in values.items()
                        if v is not None
                        or (
                            target in doc["maps"][doc["root"]]["in"] and k not in entry.get("v", {})
                        )
                    }
                if values:
                    _combine(entry.setdefault("v", {}), values, "boundary value")
            elif field in ("note", "source"):
                entry.setdefault(field, value)
            else:
                _combine(entry, {field: value}, "boundary")

    for old in old_maps:
        del maps[old]
    for name, node in sub["maps"].items():
        for side in ("in", "out", "children"):
            if side in node:
                node[side] = [names[k] for k in node[side]]
        if "expr" in node:
            node["expr"] = {
                _term(lhs, names): _term(rhs, names) for lhs, rhs in node["expr"].items()
            }
        if "params" in node:
            node["params"] = _term(node["params"], names, params=True)
        maps[names[name]] = node
    if "hardware" in before:
        _combine(maps[key], {"hardware": before["hardware"]}, "hardware")
    if before["op"] == after["op"] and "params" in before:
        _combine(maps[key].setdefault("params", {}), before["params"], "parameter")

    constraints = doc.setdefault("constraints", [])
    seen = {_hash(c) for c in constraints}
    for c in sub.get("constraints", []):
        for side in ("lhs", "rhs"):
            c[side] = _term(c[side], names)
        if "at" in c:
            c["at"] = names[c["at"]]
        if _hash(c) not in seen:
            constraints.append(c)
            seen.add(_hash(c))
    if "contract" in sub:
        contract = sub["contract"]
        contract["goals"] = [names[k] for k in contract["goals"]]
        contract["observe"] = _term(contract["observe"], names)
        check(_hash(doc.get("contract")) == _hash(contract), "incompatible coverage contract")
    return names


class Design:
    """The source is document + requirements. Views never modify either."""

    def __init__(self, doc, requirements=None):
        self._lock = RLock()
        self._doc = _exact(doc)
        core.validate(self._doc)
        self._requirements = _exact({} if requirements is None else requirements)
        self._rev = _revision(self._doc, self._requirements)
        self._views = {}
        self._history = []

    @property
    def rev(self):
        return self._rev

    @property
    def document(self):
        return deepcopy(self._doc)

    @property
    def requirements(self):
        return deepcopy(self._requirements)

    @property
    @_guard
    def history(self):
        return _plain(self._history)

    def _expect(self, rev):
        check(rev is None or rev == self._rev, "stale revision")

    def _commit(self, doc, action, **details):
        core.validate(doc)
        rev = _revision(doc, self._requirements)
        self._history.append(
            dict(
                action=action,
                before=self._rev,
                after=rev,
                document=self._doc,
                invalidated=sorted(self._views),
                **details,
            )
        )
        self._views = {}
        self._doc, self._rev = doc, rev
        return rev

    @_guard
    def replace(self, map_id, subdocument, *, expected_rev=None, bindings=None):
        self._expect(expected_rev)
        sub = _exact(subdocument)
        core.validate(sub)
        source_hash = _hash(sub)
        candidate = self.document
        names = _splice(candidate, ident(map_id), sub, bindings or {})
        return self._commit(
            candidate, "replace", map_id=map_id, source_sha256=source_hash, names=names
        )

    @_guard
    def set_factors(self, values, *, expected_rev=None):
        """Record a new operating point without changing ranges or physical data."""
        self._expect(expected_rev)
        check(isinstance(values, dict) and values, "provide factor settings")
        doc = self.document
        for name, value in values.items():
            f = doc.get("factors", {}).get(name)
            check(f and f["role"] in ("design", "install", "control"), "not adjustable: " + name)
            check(value not in (None, "*"), "a concrete setting is required")
            f["value"] = _exact(value)
        return self._commit(doc, "set_factors", factors=sorted(values))

    @_guard
    def merge(self, ids, name, *, expected_rev=None):
        self._expect(expected_rev)
        check(not isinstance(ids, str), "expected a sequence of sibling IDs")
        ids = list(ids)
        selected = set(ids)
        doc = self.document
        maps = doc["maps"]
        check(ids and len(ids) == len(selected), "empty or repeated map selection")
        check(
            ident(name) not in set(maps) | set(doc["vectors"]) | set(doc.get("factors", {})),
            "group name collision",
        )
        parent = next((m for m in maps.values() if selected <= set(m.get("children", ()))), None)
        check(parent is not None, "select siblings under one parent")
        children = parent["children"]
        ordered = [k for k in children if k in selected]
        first = children.index(ordered[0])
        parent["children"] = [k for k in children if k not in selected]
        parent["children"].insert(first, name)

        def ports(side):
            return list(dict.fromkeys(v for k in ordered for v in maps[k][side]))

        inputs, outputs = ports("in"), ports("out")
        maps[name] = {
            "op": "group",
            "children": ordered,
            "in": [v for v in inputs if v not in outputs],
            "out": [v for v in outputs if v not in inputs],
        }
        return self._commit(doc, "merge", ids=ordered, name=name)

    @_guard
    def rollback(self, rev, *, expected_rev=None):
        self._expect(expected_rev)
        snapshot = next(
            (e["document"] for e in reversed(self._history) if e["before"] == rev), None
        )
        check(snapshot is not None, "unknown historic revision")
        return self._commit(deepcopy(snapshot), "rollback", restored=rev)

    @_guard
    def record(self, stage, payload, *, expected_rev=None):
        self._expect(expected_rev)
        core.label(stage)
        data = _exact(payload)
        entry = dict(source_rev=self._rev, payload=data, sha256=_hash(data))
        self._views[stage] = entry
        return _plain(entry)

    @_guard
    def discard(self, stage):
        """Remove a derived result when changing its solver/model context."""
        self._views.pop(stage, None)

    @_guard
    def view(self, stage):
        entry = self._views.get(stage)
        return _plain(entry["payload"]) if entry and entry["source_rev"] == self._rev else None

    @_guard
    def as_dict(self):
        data = dict(
            format=FORMAT,
            document=self._doc,
            requirements=self._requirements,
            rev=self._rev,
            views=self._views,
            history=self._history,
        )
        return _plain(dict(data, checksum=_hash(data)))

    @classmethod
    def from_dict(cls, data):
        data = _exact(data)
        core.keys(data, "format document requirements rev views history checksum")
        digest = data.pop("checksum")
        check(data["format"] == FORMAT and digest == _hash(data), "design checksum mismatch")
        obj = cls(data["document"], data["requirements"])
        check(obj.rev == data["rev"], "design revision mismatch")
        at = obj.rev
        for event in reversed(data["history"]):
            check(
                event["after"] == at
                and event["before"] == _revision(event["document"], obj._requirements),
                "broken revision history",
            )
            core.validate(event["document"])
            at = event["before"]
        for key, entry in data["views"].items():
            core.label(key)
            check(
                entry["source_rev"] == obj.rev and entry["sha256"] == _hash(entry["payload"]),
                "stale or corrupted projection",
            )
        obj._history, obj._views = data["history"], data["views"]
        return obj
