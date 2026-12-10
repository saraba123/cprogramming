"""Rule engine for TR-181 device stats. Standard library only."""
import json
import re

SEV_ORDER = {"OK": 0, "WARNING": 1, "CRITICAL": 2}

OPS = {
    "eq":  lambda a, b: a == b,
    "ne":  lambda a, b: a != b,
    "gt":  lambda a, b: a > b,
    "gte": lambda a, b: a >= b,
    "lt":  lambda a, b: a < b,
    "lte": lambda a, b: a <= b,
    "in":     lambda a, b: a in b,
    "not_in": lambda a, b: a not in b,
}


def load_rules(path):
    with open(path) as f:
        return json.load(f)


def _num(v):
    """Return v as a number if it looks like one, else the original value."""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    try:
        s = str(v).strip()
        return int(s) if re.fullmatch(r"-?\d+", s) else float(s)
    except (ValueError, TypeError):
        return v


def _pattern(path):
    # '*' matches exactly one path segment; first '*' becomes the instance
    parts = [re.escape(p) if p != "*" else r"([^.]+)" for p in path.split(".")]
    return re.compile("^" + r"\.".join(parts) + "$")


def _matches(report, path):
    """Yield (instance, value, full_path) for every report key matching path."""
    pat = _pattern(path)
    for key, val in report.items():
        m = pat.match(key)
        if m:
            inst = ".".join(m.groups()) if m.groups() else ""
            yield inst, val, key


def _compare(op, actual, expected):
    a, e = _num(actual), _num(expected)
    try:
        return OPS[op](a, e)
    except TypeError:
        # mixed str/number: compare as text for eq/ne, otherwise treat as failing
        if op in ("eq", "ne"):
            return OPS[op](str(actual), str(expected))
        return False


def _fact(report, fact):
    vals = [v for _, v, _ in _matches(report, fact["path"])]
    if not vals:
        return None
    agg = fact["agg"]
    if agg == "count":
        return len(vals)
    if agg == "count_eq":
        return sum(1 for v in vals if str(v) == str(fact["value"]))
    if agg == "first":
        return vals[0]
    nums = [_num(v) for v in vals if isinstance(_num(v), (int, float))]
    if not nums:
        return None
    return {"sum": sum, "max": max, "min": min}[agg](nums)


def analyze(report, rules):
    """Return {'overall': str, 'sections': {name: {...}}, 'summary': str}."""
    sections = {}
    for name, spec in rules["sections"].items():
        # Does the report contain anything for this section at all?
        present = any(k.startswith("Device." + name) for k in report)
        if not present:
            sections[name] = {"status": "NO_DATA", "issues": [], "facts": {},
                              "text": f"{name}: no data reported"}
            continue

        worst = {}  # (group_or_id, instance) -> issue
        for r in spec["rules"]:
            key_base = r.get("group", r["id"])
            for inst, val, path in _matches(report, r["path"]):
                if _compare(r["op"], val, r["value"]):
                    continue  # condition met -> healthy
                issue = {
                    "rule": r["id"], "severity": r["severity"],
                    "path": path, "instance": inst, "value": val,
                    "message": r["message"].format(instance=inst, value=val, path=path),
                }
                k = (key_base, inst)
                if k not in worst or SEV_ORDER[issue["severity"]] > SEV_ORDER[worst[k]["severity"]]:
                    worst[k] = issue

        issues = sorted(worst.values(), key=lambda i: -SEV_ORDER[i["severity"]])
        status = "OK"
        for i in issues:
            if SEV_ORDER[i["severity"]] > SEV_ORDER[status]:
                status = i["severity"]

        facts = {}
        for f in spec.get("facts", []):
            v = _fact(report, f)
            if v is not None:
                facts[f["label"]] = v

        fact_txt = ", ".join(f"{k}: {v}" for k, v in facts.items())
        if issues:
            text = f"{name} {status}: " + "; ".join(i["message"] for i in issues)
        else:
            text = f"{name} healthy"
        if fact_txt:
            text += f" ({fact_txt})"
        sections[name] = {"status": status, "issues": issues, "facts": facts, "text": text}

    overall = "OK"
    for s in sections.values():
        if SEV_ORDER.get(s["status"], 0) > SEV_ORDER[overall]:
            overall = s["status"]
    summary = f"Overall: {overall}. " + " | ".join(s["text"] for s in sections.values())
    return {"overall": overall, "sections": sections, "summary": summary}
