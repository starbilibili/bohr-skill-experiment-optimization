from common import *
from opt_math import *


NUM = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
LABELS = {
    "total_cost": r"总成本|总费用|总花费|total_cost|合计成本",
    "budget": r"预算(?:上限)?|max_total_budget",
    "setup_fee": r"开机费|准备费|setup_fee",
    "assay_fee": r"检测费|分析费|assay_fee",
    "hour_rate": r"机时单价|小时费率|hour_rate",
    "baseline": r"(?:历史)?基线(?:收率|得率|值)?",
    "total_hours": r"总机时|总时长|total_hours",
    "total_trials": r"(?:设计|本批|建议)?(?:试验|实验)总?次数|total_trials",
    "total_slots": r"总槽位|total_slots",
    "run_cost": r"单次成本|run_cost",
    "run_hours": r"单次机时|run_hours",
    "temp": r"(?:推荐|设定)温度|temp_C",
    "temperature_fact": r"温度",
    "pressure_fact": r"压力",
    "pressure": r"(?:推荐|设定)压力|pressure_MPa",
    "margin": r"安全裕度(?:比)?|safety_margin(?:_ratio)?",
    "prediction": r"(?:候选|本方案|对应)?预测(?:响应|收率|得率|结果|指标|值)|predicted_primary_response",
    "setpoint": r"推荐值|设定值|setpoint_value",
    "allowed_float_high": r"浮动上限|allowed_float_high",
    "allowed_float_low": r"浮动下限|allowed_float_low",
}


UNIT_ALIASES = {
    "元": "CNY", "小时": "h", "分钟": "min", "次试验": "trials",
    "次实验": "trials", "轮实验": "rounds", "个槽位": "slots", "槽位": "slots",
    "degC": "°C", "C": "°C", "ug/mL": "μg/mL", "uL": "μL",
}
UNITS = set(UNIT_ALIASES) | {"CNY", "°C"}
for family in AUD["units"].values():
    UNITS.update(normalize(u) for u in family if u != "1")
QUANTITY = re.compile(
    r"(?<![\d.])(?:(" + NUM + r")\s*(?:to|至|~|-)\s*)?(" + NUM + r")\s*("
    + "|".join(map(re.escape, sorted(UNITS, key=lambda x: (-len(x), x))))
    + r")(?![a-zA-Z])"
)


def unit_key(unit):
    unit = normalize(unit)
    return UNIT_ALIASES.get(unit, unit)


def verified_quantities(p, result, pay):
    """Only take facts from audited structures, never from the prose under test."""
    facts = defaultdict(set)

    def put(unit, value):
        if value is not None:
            facts[unit_key(unit)].add(dec(value))

    limits = obj(p.get("budget_limits"))
    for name, unit in (("total_budget", "CNY"), ("total_hours", "h"),
                       ("trials", "trials"), ("booking_slots", "slots")):
        put(unit, limits.get("max_" + name))
    put("rounds", obj(p.get("stopping_criteria")).get("max_rounds_trials_stop"))
    model = obj(p.get("cost_model"))
    for name in ("setup_fee", "assay_fee", "hour_rate"):
        put("CNY", model.get(name))
    put("h", model.get("setup_hours"))
    put("slots", model.get("slots_per_run"))
    for f in [obj(model.get("hours")), *obj(model.get("reagents")).values()]:
        put("CNY", f.get("unit_price"))
        for v in [f.get("fixed"), *obj(f.get("coefficients")).values()]:
            put(f.get("unit", "h"), v)
    variables = p.get("decision_variables", [])
    active = [r for r in p.get("hard_constraints", []) + p.get("coupled_constraints", [])
              if r.get("version") != "superseded"]
    for r in variables + active:
        if "unit" in r:
            for field in ("min", "max", "step_size"):
                put(r["unit"], r.get(field))
            for v in r.get("discrete_levels", []):
                put(r["unit"], v)
    floor = obj(result.get("resource_floor"))
    for unit, name in (("CNY", "C_floor"), ("CNY", "single_min"), ("h", "T_floor"),
                       ("trials", "min_trials"), ("slots", "min_slots")):
        put(unit, floor.get(name))
    for conflict in result.get("conflicting_constraints", []):
        put(conflict.get("unit", ""), conflict.get("gap"))
        put("°C", conflict.get("thermal_conflict_delta_C"))
        put("CNY", conflict.get("budget_shortfall"))
        put("h", conflict.get("hours_shortfall"))
        put("trials", conflict.get("trials_shortfall"))
        put("slots", conflict.get("booking_slots_shortfall"))
    metrics = {m["name"]: m["unit"] for m in p.get("response_objectives", [])}
    bases = pay.get("baseline_comparisons", [])
    for base in bases:
        put(metrics.get(base.get("metric"), "%"), base.get("value"))
    for risk in pay.get("failure_modes_and_stop_rules", []):
        put(risk["unit"], risk["threshold"])
    for row in active + [limits, model] + bases + pay.get("claims", []):
        for low, value, unit in QUANTITY.findall(normalize(row.get("quote", ""))):
            if low:
                put(unit, low)
            put(unit, value)
    return facts


def candidate_quantities(p, scope, pay, facts):
    allowed = defaultdict(set)
    quantities = defaultdict(set)

    def quantity(unit, value):
        if value is not None:
            quantities[unit_key(unit)].add(dec(value))

    def add(k, v):
        if v is not None:
            allowed[k].add(dec(v))

    add("budget", obj(p.get("budget_limits")).get("max_total_budget"))
    for k in ("setup_fee", "assay_fee", "hour_rate"):
        add(k, obj(p.get("cost_model")).get(k))
    for base in pay.get("baseline_comparisons", []):
        add("baseline", base.get("value"))
        for low, high, unit in QUANTITY.findall(normalize(base.get("quote", ""))):
            if low:
                add("baseline", low)
            add("baseline", high)
    for a in scope:
        for k in ("total_cost", "total_hours", "total_slots", "total_trials"):
            add(k, a[k])
        for unit, name in (("CNY", "total_cost"), ("h", "total_hours"),
                           ("slots", "total_slots"), ("trials", "total_trials")):
            quantity(unit, a[name])
        for r in a["runs"]:
            quantity("CNY", r["run_cost"])
            quantity("h", r["run_hours"])
            for metric in p.get("response_objectives", []):
                name = metric["name"]
                quantity(metric["unit"], r["predicted_responses"].get(name))
                for v in r["prediction_interval_95"].get(name) or []:
                    quantity(metric["unit"], v)
            for name, v in r["reagents"].items():
                reagent = obj(p.get("cost_model")).get("reagents", {}).get(name)
                if reagent:
                    quantity(reagent["unit"], v)
            for k in ("run_cost", "run_hours"):
                add(k, r[k])
            add("margin", r["safety_margin_ratio"])
            for v in r["predicted_responses"].values():
                add("prediction", v)
            for name, v in r["parameters"].items():
                for field in ("setpoint_value", "allowed_float_low", "allowed_float_high", "safety_margin"):
                    quantity(v["unit"], v[field])
                add("margin", v["safety_margin"])
                for k in ("allowed_float_low", "allowed_float_high"):
                    add(k, v[k])
                add("setpoint", v["setpoint_value"])
                if unit_key(v["unit"]) in ("°C", "K"):
                    add("temp", v["setpoint_value"])
                if v["unit"] in ("MPa", "bar", "kPa", "Pa"):
                    add("pressure", v["setpoint_value"])
    for label, family in (("temperature_fact", "temperature"), ("pressure_fact", "pressure")):
        for unit in AUD["units"][family]:
            u = unit_key(unit)
            allowed[label].update(facts[u] | quantities[u])
    return allowed, quantities


def verify_prose(text, result, p, pay):
    cache = {}
    facts = verified_quantities(p, result, pay)
    errors = []

    def visit(x, plans, key=""):
        if isinstance(x, list):
            for v in x:
                visit(v, plans, key)
            return
        if isinstance(x, dict):
            if "plan_id" in x:
                plans = [a for a in plans if a["plan_id"] == x["plan_id"]]
            for k, v in x.items():
                if k not in (
                    "raw_task",
                    "advisory_issues",
                    "change_records",
                    "reproducibility_manifest",
                    "sources",
                    "quote",
                    "source_anchor",
                    "uncertainty",
                ) and not k.endswith("_quote"):
                    visit(v, plans, k)
            return
        if not isinstance(x, (str, float, int)) or isinstance(x, bool):
            return
        for line in str(x).splitlines():
            line = normalize(line)
            if not re.search(r"\d", line):
                continue
            ids = re.findall("P0[123]", line)
            scope = [a for a in plans if not ids or a["plan_id"] in ids]
            scope_key = tuple(a["plan_id"] for a in scope)
            if scope_key not in cache:
                cache[scope_key] = candidate_quantities(p, scope, pay, facts)
            allowed, quantities = cache[scope_key]
            for m in re.finditer(r"共\s*(" + NUM + r")\s*次", line):
                if dec(m[1]) not in allowed["total_trials"]:
                    errors.append("unreconciled " + m[0])
            for k, label in LABELS.items():
                if (
                    re.fullmatch(label, key, re.I)
                    and re.fullmatch(NUM, line)
                    and dec(line) not in allowed[k]
                ):
                    errors.append(key + "=" + line)
                # Parse claims before removing scientific identifiers or units.
                for m in re.finditer(
                    "(?:"
                    + label
                    + r")\s*(?:约为|为|达到|达|共计|是|=|:|：|约|合计|至|将达)*\s*("
                    + NUM
                    + r")",
                    line,
                    re.I,
                ):
                    if dec(m[1]) not in allowed[k]:
                        errors.append("unreconciled " + m[0])
            for match in re.finditer(
                r"(?:95%\s*(?:PI|预测区间|置信区间)|预测区间|置信区间)\s*[=:：]?\s*\[([^\]]+)\]",
                line,
            ):
                pair = match[1].split(",")
                if len(pair) != 2 or not any(
                    interval and list(map(dec, pair)) == list(map(dec, interval))
                    for a in scope
                    for r in a["runs"]
                    for interval in r["prediction_interval_95"].values()
                ):
                    errors.append("interval mismatch")
            line = re.sub(r"95%\s*(?:PI|预测区间|置信区间)", "PI", line)
            stripped = re.sub(AUD["science"], " ", line)
            for m in QUANTITY.finditer(stripped):
                u = unit_key(m[3])
                if any(dec(val) not in facts[u] | quantities[u] for val in m.group(1, 2) if val):
                    errors.append("unverified " + m[0])

    visit(text, result["candidate_plans"])
    return errors


def number_in(v, q):
    return any(
        dec(x) == dec(v)
        for x in re.findall(
            r"(?<![\d.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?", q
        )
    )


def numeric_fields(x, path=()):
    for k, v in x.items():
        if isinstance(v, dict):
            yield from numeric_fields(v, path + (k,))
        elif type(v) in (float, int):
            yield path + (k,), v


def converted_coefficient(path, value, model, units):
    if path[-2:-1] != ("coefficients",) or path[-1] not in units:
        return False
    source = normalize(units[path[-1]])
    target = "h" if path[0] == "hours" else normalize(model["reagents"][path[1]]["unit"])
    quote = normalize(model["quote"])

    def matches(expected):
        # Permit the nearest JSON float for non-terminating ratios (e.g. min/h).
        return dec(value) == expected or dec(value) == dec(float(expected))

    if target in ("元", "CNY"):
        # Monetary rates can price a consumption term, never a duration in hours.
        for rate, unit in re.findall(
            r"(\d+(?:\.\d+)?)\s*(?:元|CNY)\s*/\s*(小时|分钟|h|min|s)(?![a-zA-Z])", quote
        ):
            unit = {"小时": "h", "分钟": "min"}.get(unit, unit)
            if source in AUD["units"]["time"] and matches(convert(rate, source, unit, AUD, delta=True)):
                return True
        return False
    if not any(source in family and target in family for family in AUD["units"].values()):
        return False
    if target != "h" and target not in quote:
        return False
    return matches(convert(1, source, target, AUD, delta=True))


def audit(w, p):
    inv = check_snapshot(w)
    schema_check(p, "optimization_plan")
    ev = evidence(w)
    names = [v["name"] for v in p["decision_variables"]]
    require(len(set(names)) == len(names), "duplicate variables")
    for r in p["hard_constraints"] + p["coupled_constraints"]:
        if r.get("version") == "superseded":
            cite(
                r,
                {
                    c["anchor"]: c
                    for c in lines(w / "context_chunks.jsonl")
                    if not c["in_references"]
                },
            )
            continue
        cite(r, ev)
        if "variable" in r:
            require(
                r["variable"] in names
                and any(r.get(k) != None for k in ("min", "max")),
                "invalid constraint",
            )
            require(normalize(r["unit"]) in normalize(r["quote"]), "unit not in quote")
            for k in ("min", "max"):
                if r.get(k) != None:
                    require(number_in(r[k], r["quote"]), "unquoted limit")
        else:
            for t in [r] + ([r["if"]] if r.get("if") else []):
                require(
                    bool(t["coefficients"])
                    and set(t["coefficients"]) <= set(names)
                    and number_in(t["rhs"], r["quote"]),
                    "coupling mismatch",
                )
                for a in t["coefficients"].values():
                    require(abs(dec(a)) == 1 or number_in(a, r["quote"]), "coefficient")
    c, b = p["cost_model"], p["budget_limits"]
    units = {v["name"]: v["unit"] for v in p["decision_variables"]}
    for contract in (c, b):
        cite(contract, ev)
        try:
            quoted = json.loads(contract["quote"])
        except ValueError:
            quoted = None
        if isinstance(quoted, dict):
            block = (
                quoted.get("cost_model" if contract is c else "budget_limits") or quoted
            )
            for key, actual in contract.items():
                if key in block:
                    require(actual == block[key], "quoted contract changed " + key)
        for path, v in numeric_fields(contract):
            k = path[-1]
            require(
                number_in(v, contract["quote"]) or v == 0
                or (contract is c and converted_coefficient(path, v, c, units)),
                "price/limit absent " + k
            )
            if k not in names:
                require(v >= 0, "negative rate")
            match = re.search(
                r"(?<!\w)" + re.escape(k) + r'[" ]*\s*[:=]\s*(-?\d+(?:\.\d+)?)',
                contract["quote"],
            )
            if match and k in contract:
                require(dec(v) == dec(match[1]), "contract mismatch " + k)
    require(
        sum(r["replicates"] for r in p["controls"]) >= b["min_required_controls"],
        "missing controls",
    )
    for key in (
        "allow_out_of_bounds",
        "impute",
        "fill_missing",
        "nd_to_zero",
        "missing_codes",
    ):
        require(
            not p.get(key)
            and all(not r.get(key) for r in p.get("pilot_column_mappings") or []),
            "unsupported override " + key,
        )
    for r in p["controls"]:
        require(set(r["values"]) == set(names), "control dimensions")
    for formula in [c["hours"], *c["reagents"].values()]:
        require(
            set(formula["coefficients"]) <= set(names), "unknown consumption variable"
        )
    for response in p["response_objectives"]:
        require(
            response["tolerance"] >= 0 and response["name"] not in names,
            "invalid response",
        )
    require(
        len({x["name"] for x in p["response_objectives"]})
        == len(p["response_objectives"]),
        "duplicate response",
    )
    s = solve_feasible_space(p, AUD)
    prose = [p["research_question"], p["hypothesis"], p["steps"],
             *[r["method"] for r in p["response_objectives"]]]
    issues = overclaim_scan(prose) + verify_prose(prose, {**s, "candidate_plans": []}, p, {})
    require(not issues, str(issues[:4]))
    for mapping in p.get("pilot_column_mappings") or []:
        table = next(t for t in inv["tables"] if t["table_id"] == mapping["table_id"])
        for f in mapping["fields"].values():
            require(
                f["column"] in table["columns"]
                and (f.get("unit") or f.get("unit_column") in table["columns"]),
                "bad pilot mapping",
            )
    clean_pilots(p, s, inv["tables"], AUD)
    lock = dict(
        constraints_sha256=digest([p, AUD, s["bounds"]]),
        strategy_sha256=digest(
            [RULES, p["search_strategy"], p["stopping_criteria"], p["random_seed"]]
        ),
        inventory_sha256=digest(inv),
        case_id=inv["case_id"],
        case_sha256=inv["case_sha256"],
        task_sha256=inv["task_sha256"],
    )
    return {**s, **lock}, lock


def locked(w):
    p = load(w / "optimization_plan.json")
    s, l = audit(w, p)
    require(
        l == load(w / "constraints_lock.json") and s == load(w / "feasible_space.json"),
        "lock or feasible space changed",
    )
    return p, s, l


def main():
    a = parser("spec").parse_args()
    w = a.work
    inventory(w)
    try:
        p = load(a.spec or w / "optimization_plan.json")
        s, l = audit(w, p)
    except Exception as e:
        write(w / "feasible_space.json", dict(blocking_issues=[str(e)]))
        raise
    write(w / "optimization_plan.json", p)
    write(w / "constraints_lock.json", l)
    write(w / "feasible_space.json", s)
    trace(w, "constraint_space_audit", p, l)
    print(
        s["feasible_status"], len(s["points"]), str(s["conflicting_constraints"])[:300]
    )


if __name__ == "__main__":
    run(main)
