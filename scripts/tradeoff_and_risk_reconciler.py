from optimization_search_and_planner import *


def verify_opt_numbers(text, result, p=None, payload=None):
    if p is None:
        p = text if isinstance(text, dict) and "reproducibility_manifest" in text else {}
    errors = []
    # Match engine fields structurally, including all coordinates and intervals.
    # A rejected seed, historical reading or coefficient is not a recommendation.
    if isinstance(text, dict):
        extra = {}
        for k, v in text.items():
            if k == "feasible_space" and p:
                solved = solve_feasible_space(p, AUD)
                if v != {
                    key: solved[key]
                    for key in ("bounds", "grid", "exhaustive", "domain_size")
                }:
                    errors.append("domain changed")
            elif k in result:
                if v != result[k]:
                    errors.append("engine field changed " + k)
            elif k in p and k in (
                "decision_variables",
                "hard_constraints",
                "coupled_constraints",
                "existing_candidates",
                "controls",
                "cost_model",
                "pilot_column_mappings",
                "budget_limits",
                "search_strategy",
                "stopping_criteria",
                "proposed_runs",
            ):
                if v != p[k]:
                    errors.append("plan field changed " + k)
            else:
                extra[k] = v
        text = extra
    return errors + verify_prose(text, result, p, payload if payload is not None else p)


verify_numbers = audit_numbers = verify_opt_numbers


def recompute(w):
    p, s, lock = locked(w)
    r, files = generate(w, p, s)
    require(r == load(w / "optimization_results.json"), "search replay differs")
    for n, v in files.items():
        require(sha(w / n) == digest(v.encode()), "work artifact mismatch " + n)
    for plan in r["candidate_plans"]:
        xs = []
        # Independent ledger: price the aggregated quantities, then add fixed fees.
        model = p["cost_model"]
        quantities = defaultdict(D)
        elapsed = dec(model["setup_hours"])
        for run in plan["runs"]:
            x = run["values"]
            xs.append(x)

            def amount(f):
                return dec(f["fixed"]) + sum(
                    dec(x[k]) * dec(a) for k, a in f["coefficients"].items()
                )

            elapsed += amount(model["hours"])
            for name, f in model["reagents"].items():
                quantities[name] += amount(f)
            for name, z in run["parameters"].items():
                b = s["bounds"][name]
                v = dec(x[name])
                require(
                    dec(z["safety_margin"])
                    == min(v - dec(b["min"]), dec(b["max"]) - v),
                    "margin mismatch",
                )
            ranges = {}
            for k, z in run["parameters"].items():
                lo, hi = map(dec, [z["allowed_float_low"], z["allowed_float_high"]])
                g = s["grid"][k]
                require(
                    fmt(lo) in g
                    and fmt(hi) in g
                    and lo <= dec(x[k]) <= hi
                    and dec(z["safety_margin"]) >= 0,
                    "float limit",
                )
                ranges[k] = [v for v in g if lo <= dec(v) <= hi]
            for coords in it.product(*ranges.values()):
                alt = dict(zip(ranges, coords))
                cost, h, q = price(alt, p)
                require(
                    coupled(alt, p)
                    and cost <= dec(run["run_cost"])
                    and h <= dec(run["run_hours"]),
                    "unsafe window",
                )
        estimate = dec(model["setup_fee"]) + dec(model["assay_fee"]) * len(xs)
        estimate += (elapsed - dec(model["setup_hours"])) * dec(model["hour_rate"])
        estimate += sum(
            q * dec(model["reagents"][k]["unit_price"]) for k, q in quantities.items()
        )
        require(
            estimate == dec(plan["total_cost"]) and elapsed == dec(plan["total_hours"]),
            "independent ledger",
        )
        t = totals(xs, p)
        require(
            not deficits(t, p)
            and t["total_budget"] == dec(plan["total_cost"])
            and t["total_hours"] == dec(plan["total_hours"])
            and t["booking_slots"] == plan["total_slots"]
            and t["reagents"] == {k: dec(v) for k, v in plan["total_reagents"].items()},
            "arithmetic",
        )
    return p, s, lock, r, files


def reconcile(w, payload):
    schema_check(payload, "tradeoff_risk_payload")
    p, s, l, r, files = recompute(w)
    ev = evidence(w)
    plans = r["candidate_plans"]
    require(
        sorted(t["plan_id"] for t in payload["plan_tradeoffs"])
        == [a["plan_id"] for a in plans],
        "tradeoff coverage",
    )
    claims = payload["claims"]
    require(
        set(RULES["claims"]) <= {a["category"] for a in claims}
        and len({c["id"] for c in claims}) == len(claims),
        "six claims",
    )
    for c in claims + payload["baseline_comparisons"]:
        cite(c, ev)
        require(
            "\n" not in c["text"] and all(k in ev for k in c.get("anchors") or []),
            "claim evidence",
        )
        if "value" in c:
            require(number_in(c["value"], c["quote"]), "baseline mismatch")
    require(
        set(RULES["risks"])
        <= {a["risk"] for a in payload["failure_modes_and_stop_rules"]},
        "risk coverage",
    )
    for risk in payload["failure_modes_and_stop_rules"]:
        require(
            re.search("停|中止|终止|隔离|abort|stop|hold|halt", risk["action"], re.I),
            "no stop action",
        )
    require(
        set(RULES["confirm"])
        <= {a["category"] for a in payload["human_confirmation_items"]},
        "human confirmations",
    )
    for risk in payload["failure_modes_and_stop_rules"]:
        family = {"temperature": "temperature", "pressure": "pressure"}.get(
            risk["risk"]
        )
        if family:
            for b in s["bounds"].values():
                if b["unit"] in AUD["units"][family]:
                    val = convert(risk["threshold"], risk["unit"], b["unit"], AUD)
                    require(val <= dec(b["max"]), "risk threshold above limit")
        if normalize(risk["unit"]) == "%":
            require(0 <= dec(risk["threshold"]) <= 100, "invalid percentage")
        if risk["risk"] == "budget":
            require(
                dec(risk["threshold"]) <= dec(p["budget_limits"]["max_total_budget"]),
                "budget stop too late",
            )
    errors = overclaim_scan(payload) + verify_opt_numbers(payload, r, p, payload)
    require(not errors, str(errors[:4]))
    comparisons = []
    for base in payload["baseline_comparisons"]:
        k = base.get("metric")
        if "value" not in base or not k:
            continue
        objective = next((x for x in p["response_objectives"] if x["name"] == k), None)
        require(objective, "unknown baseline metric")
        for plan in plans:
            obs = [
                x["predicted_responses"][k]
                for x in plan["runs"]
                if x["run_role"] == "design"
            ]
            if None in obs:
                continue
            best = (max if objective["direction"] == "max" else min)(obs)
            comparisons.append(
                dict(
                    plan_id=plan["plan_id"],
                    metric=k,
                    unit=objective["unit"],
                    source_anchor=base["source_anchor"],
                    historical_value=base["value"],
                    best_prediction=best,
                    prediction_minus_baseline=fmt(dec(best) - dec(base["value"])),
                )
            )
    snippet = ["候选互斥，仅为规划，需人工复核。"]
    for plan in plans:
        snippet.append(
            "{plan_id} 总成本={total_cost} 总机时={total_hours} 试验次数={total_trials}".format(
                **plan
            )
        )
    if not plans:
        snippet.append(CONFLICT + " " + s["relaxation"])
    text = "\n".join(snippet) + "\n"
    require(not verify_opt_numbers(text, r, p), "snippet reconciliation")
    return dict(
        **l,
        exec_sha256=digest(r),
        payload=payload,
        verified_snippet=text,
        baseline_deltas=comparisons,
    ), files


def main():
    a = parser("payload").parse_args()
    w = a.work
    inventory(w)
    payload = load(a.payload or w / "tradeoff_risk_payload.json")
    rec, _ = reconcile(w, payload)
    write(w / "tradeoff_risk_payload.json", payload)
    write(w / "reconciled_optimization.json", rec)
    write(w / "verified_opt_snippet.md", rec["verified_snippet"])
    trace(w, "tradeoff_risk_reconcile", payload, rec)
    print(rec["verified_snippet"][:400])


if __name__ == "__main__":
    run(main)
