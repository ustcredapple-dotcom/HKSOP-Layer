"""Resolve explicitly selected instruments, operators and engineering standards."""

from copy import deepcopy

from hksop.language.core import (
    Unknown,
    check,
    dimensions,
    ident,
    ids,
    keys,
    label,
    literals,
    number,
    period_value,
    topology,
    validate,
)


def bind(doc, catalog):
    keys(catalog, "format id types instances", "note")
    check(catalog["format"] == "HKSOP-Components/1", "器件库版本错误")
    label(catalog["id"])
    d = deepcopy(doc)
    fs = d.setdefault("factors", {})
    for name, item in catalog["instances"].items():
        ident(name)
        keys(item, "type maps bind", "note")
        check(item["type"] in catalog["types"], "未知器件类型")
        kind = catalog["types"][item["type"]]
        keys(kind, "params factors", "source note")
        slots = item["bind"]
        check(
            slots.keys() == kind["factors"].keys() and len(ids(list(slots.values()))) == len(slots),
            name + " 实物绑定不完整或因素重名",
        )
        check(ids(item["maps"]), name + " 需要对应映射")
        for slot, key in slots.items():
            ident(slot)
            check(key not in fs, "因素已经存在 " + key)
            fs[key] = dict(deepcopy(kind["factors"][slot]))
            fs[key].setdefault("source", catalog["id"] + "/" + name + "/" + slot)

        def sub(x):
            if isinstance(x, str) and x.startswith("@"):
                check(x[1:] in slots, "未知槽位 " + x)
                return "@" + slots[x[1:]]
            if isinstance(x, list):
                return [sub(y) for y in x]
            if isinstance(x, dict):
                return {k: sub(v) for k, v in x.items()}
            return x

        for k in item["maps"]:
            check(k in d["maps"], "器件引用悬空 " + k)
            m = d["maps"][k]
            check(
                "hardware" not in m and m["op"] not in ("expr", "group"), "重复或无效实物绑定 " + k
            )
            p = m.setdefault("params", {})
            check(not p.keys() & kind["params"].keys(), "禁止覆盖参数 " + k)
            p.update(sub(kind["params"]))
            m["hardware"] = catalog["id"] + "/" + name
    return d


def expand(doc, policy):
    keys(policy, "format id rules", "note")
    check(policy["format"] == "HKSOP-Standard/1", "工程规范版本错误")
    name = label(policy["id"])
    check(isinstance(policy["rules"], list) and policy["rules"], "空规范")
    units, _ = dimensions(doc.get("units", {}))
    out = []
    for i, rule in enumerate(policy["rules"]):
        keys(rule, "scope fields unit use cmp rhs", "tol note")
        scope = rule["scope"]
        if scope == "*":
            scope = list(doc["vectors"])
        check(ids(scope) and ids(rule["fields"]), "规则必须有明确作用范围")
        check(rule["use"] in ("window", "accept", "target"), "外部规范不得改写物理域")
        number(rule["rhs"])
        for k in scope:
            check(k in doc["vectors"], "不存在的工程截面 " + k)
            for field in rule["fields"]:
                check(units.get(field) == label(rule["unit"]), "规范单位不符 " + field)
                out.append(
                    {
                        "use": rule["use"],
                        "at": k,
                        "lhs": k + "." + field,
                        "cmp": rule["cmp"],
                        "rhs": rule["rhs"],
                        "tol": rule.get("tol", 0),
                        "source": name + "#" + str(i),
                    }
                )
    return out


def compose(document, *, models=(), catalogs=(), standards=()):
    d = literals(document)
    topology(d)
    selected = set()

    def use(tag):
        label(tag)
        check(tag not in selected, "不能重复加载 " + tag)
        selected.add(tag)

    for library in catalogs:
        use(library["id"])
        d = bind(d, library)
    units, operators = d.setdefault("units", {}), {}
    for model in models:
        use(model.ID)
        for key, u in model.UNITS.items():
            current = units.setdefault(key, u)
            if isinstance(current, dict):
                keys(current, "unit period")
            declared = current["unit"] if isinstance(current, dict) else current
            check(declared == u, "分量单位冲突 " + key)
        for key, spec in getattr(model, "PERIODS", {}).items():
            unit = spec["unit"]
            period = period_value(spec["period"], unit)
            current = units.get(key, unit)
            if isinstance(current, dict):
                keys(current, "unit period")
                check(
                    current["unit"] == unit and period_value(current["period"], unit) == period,
                    "模型和文档的周期或单位冲突 " + key,
                )
            else:
                check(current == unit, "模型和文档的单位冲突 " + key)
            units[key] = dict(unit=unit, period=period)
        for key, fn in model.OPS.items():
            check(
                key not in operators and key not in ("group", "expr") and "+" not in key,
                "模型操作重名 " + key,
            )
            operators[key] = fn
    validate(d)
    sources = {}
    dimensions = {v: set(d["vectors"][v].get("v", {})) for v in d["maps"][d["root"]]["in"]}
    order = topology(d)
    for k in order:
        m = d["maps"][k]
        if m["op"] == "expr":
            for v in m["out"]:
                dimensions[v] = {ref.split(".")[1] for ref in m["expr"] if ref.startswith(v + ".")}
            continue
        expressions = {}
        for op in m["op"].split("+"):
            if op not in operators:
                raise Unknown("未加载物理操作 " + op)
            output = operators[op](dict(deepcopy(m), op=op))
            check(not expressions.keys() & output.keys(), "多模型输出冲突 " + k)
            expressions.update(output)
        for v in m["out"]:
            dimensions[v] = {ref.split(".")[1] for ref in expressions if ref.startswith(v + ".")}
        # 对等截面的内置模型不允许隐式丢弃输入通道。转换和降维可用显式 expr。
        if len(m["in"]) == 1 and all(
            getattr(operators[op], "preserve_fields", False) for op in m["op"].split("+")
        ):
            for v in m["out"]:
                missing = dimensions[m["in"][0]] - dimensions[v]
                check(not missing, "未给出输出分量的处理方式 " + str(sorted(missing)))
        sources[k] = {"op": m["op"], "params": m.pop("params", {})}
        m.update(op="expr", expr=expressions)
    for policy in standards:
        use(policy["id"])
        d.setdefault("constraints", []).extend(expand(d, policy))
    if selected:
        meta = d.setdefault("meta", {})
        check("resolution" not in meta, "请从原文档重新绑定，不能对已展开图重复装配")
        meta["resolution"] = {"selected": sorted(selected), "bindings": sources}
    validate(d, resolved=True)
    return d
