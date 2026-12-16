from tradeoff_and_risk_reconciler import *

AUDIT = "audit_id,category,target_entity,constraint_or_risk_rule,source_asset_id,source_anchor,hard_limit_or_budget,candidate_worst_value,margin_value,audit_status,mitigation_or_stop_rule,human_confirmation_required,linked_claims".split(
    ","
)
CORE = "result.json report.md candidate_parameters.csv constraint_and_risk_audit.csv tool_trace.json final_reply_brief.md".split()


def audit_csv(p, s, r, pay):
    rows = []

    def add(category, target, rule, anchor, limit, worst, margin, status, action, ids):
        rows.append(
            dict(
                zip(
                    AUDIT,
                    [
                        "H%02d" % (len(rows) + 1),
                        category,
                        target,
                        rule,
                        anchor.split(":")[0],
                        anchor,
                        limit,
                        worst,
                        margin,
                        status,
                        action,
                        True,
                        ids,
                    ],
                )
            )
        )

    for c in p["hard_constraints"]:
        k = c["variable"]
        b = s["bounds"][k]
        values = [
            dec(run["parameters"][k][f])
            for a in r["candidate_plans"]
            for run in a["runs"]
            for f in ("allowed_float_low", "allowed_float_high")
        ]
        v = (
            min(values, key=lambda x: min(x - dec(b["min"]), dec(b["max"]) - x))
            if values
            else None
        )
        margin = fmt(min(v - dec(b["min"]), dec(b["max"]) - v)) if v is not None else ""
        add(
            c["category"],
            k,
            c["quote"],
            c["source_anchor"],
            [b["min"], b["max"], b["unit"]],
            fmt(v) if values else "",
            margin,
            "superseded"
            if c.get("version") == "superseded"
            else "pass"
            if values
            else CONFLICT,
            "越界即暂停",
            "C01",
        )
    for c in p["coupled_constraints"]:
        add(
            "coupled",
            "all",
            c["quote"],
            c["source_anchor"],
            c["rhs"],
            "",
            "",
            s["feasible_status"],
            "违规点剔除",
            "C01",
        )
    for k, key in [
        ("total_budget", "total_cost"),
        ("total_hours", "total_hours"),
        ("booking_slots", "total_slots"),
        ("trials", "total_trials"),
    ]:
        limit = p["budget_limits"]["max_" + k]
        vals = [dec(t[key]) for t in r["candidate_plans"]]
        add(
            "budget",
            k,
            "per alternative",
            p["budget_limits"]["source_anchor"],
            limit,
            fmt(max(vals)) if vals else "",
            fmt(dec(limit) - max(vals)) if vals else "",
            s["feasible_status"],
            "资源不足停止",
            "C04",
        )
    for x in pay["failure_modes_and_stop_rules"]:
        add(
            "risk",
            x["risk"],
            x["trigger"],
            "",
            str(x["threshold"]) + " " + x["unit"],
            "",
            "",
            "pending",
            x["action"],
            "C05 C06",
        )
    return csv_text(rows, AUDIT)


def claim_line(c):
    return compact(
        "["
        + c["id"]
        + "] "
        + c["text"]
        + " "
        + " ".join(
            "[" + a + "]" for a in [c["source_anchor"]] + (c.get("anchors") or [])
        )
    )


def render(p, s, r, pay, inv, rec, draft, append):
    rep = [
        "# 实验参数优化评审稿",
        "## 1 目标、假设与原件",
        p["research_question"],
        p["hypothesis"],
        draft,
        dump(p["decision_variables"]),
    ]
    rep.extend(
        a["asset_id"] + " " + a["relpath"] + " · " + a["role"] for a in inv["assets"]
    )
    rep += [
        "## 2 约束与可行域",
        s["feasible_status"],
        dump(s["bounds"]),
        dump(p["coupled_constraints"]),
        dump(s["resource_floor"]),
        dump(s["conflicting_constraints"]),
        s["relaxation"],
        "失效条款 " + dump(s["changes"]),
    ]
    rep += [
        "## 3 响应与历史对照",
        dump(p["response_objectives"]),
        dump(pay["baseline_comparisons"]),
        "下表比较各方案最佳预测值与同口径历史基线，差值不代表已实现增益。",
        "|方案|指标|单位|历史值|最佳预测|差值|",
        "|---|---|---|---:|---:|---:|",
        *[
            "|{plan_id}|{metric}|{unit}|{historical_value}|{best_prediction}|{prediction_minus_baseline}|".format(
                **row
            )
            for row in rec["baseline_deltas"]
        ],
        "未取得可比的校准预测。" if not rec["baseline_deltas"] else "",
        dump(r["model_diagnostics"]),
        "预测区间使用留一误差与最近样本距离估算。超出试点各轴范围标为外推。无校准时响应留空。",
        *pay["uncertainty"],
    ]
    rep += [
        "## 4 搜索与版本比较",
        dump(p["search_strategy"]),
        dump(p["controls"]),
        "非支配点数 " + str(r["pareto_count"]),
        "初稿复核 " + dump(r.get("seed_audit") or []),
        *p["steps"],
    ]
    for a in r["candidate_plans"]:
        rep += [
            "### " + a["strategy_role"],
            "独立设计点 {distinct_design_points} 个，最低归一化裕度 {minimum_design_margin_ratio:.3g}。".format(
                **a
            ),
            "当前批次含重复设计点，需复核重复目的。" if a["replicated_design"] else "",
            next(
                q["text"] for q in pay["plan_tradeoffs"] if q["plan_id"] == a["plan_id"]
            ),
        ]
        for run in a["runs"]:
            rep += [
                "- "
                + run["run_id"]
                + " "
                + run["run_role"]
                + " "
                + dump(run["values"])
                + " · "
                + run["interpretation"]
                + " "
                + dump(run["predicted_responses"])
                + " PI95 "
                + dump(run["prediction_interval_95"])
                + " · "
                + run["run_cost"]
                + " / "
                + run["run_hours"]
                + " h"
            ]
    rep += [
        "## 5 预算、窗口与停止",
        rec["verified_snippet"],
        dump(p["budget_limits"]),
        dump(p["cost_model"]),
        "设定点与离散浮动窗口见 candidate_parameters.csv。成本按标称点核算，偏移后复算试剂。连续两轮增益低于阈值即停。",
        dump(p["stopping_criteria"]),
    ]
    for a in r["candidate_plans"]:
        rep += [
            a["plan_id"]
            + " "
            + dump(a["total_reagents"])
            + " · "
            + dump(a["stop_flags"])
            + " "
            + a["next_round"]
        ]
    rep += [
        "## 6 停机与确认",
        "预测非实测。前瞻契约不代表真实厂商报价或正式安全审批。需主管和 EHS 确认。",
    ]
    rep += [
        "- {risk} · {trigger} {threshold} {unit} → {action}".format(**x)
        for x in pay["failure_modes_and_stop_rules"]
    ]
    rep += ["- [ ] " + x["item"] for x in pay["human_confirmation_items"]]
    rep += [
        "## 7 复核与证据",
        "python3 -B repro_optimization.py 重算。回滚记录见 tool_trace.json。",
        "~~~mermaid",
        "flowchart LR",
        "原件 --> 约束 --> 搜索 --> 复核 --> 人工确认 --> 试样 --> 约束",
        "~~~",
    ]
    for c in pay["claims"]:
        line = claim_line(c)
        if append or not draft or line in draft.splitlines():
            if line not in draft.splitlines():
                rep.append(line)
    return compact("\n".join(rep)) + "\n"


def brief(r, status):
    text = status + " · " + r["feasibility_status"] + "\n"
    if r["candidate_plans"]:
        text += "互斥方案按成本 / 机时比较\n"
        for a, label in zip(r["candidate_plans"], ["稳健", "平衡", "探索"]):
            text += (
                a["plan_id"]
                + " "
                + label
                + " "
                + a["total_cost"]
                + " / "
                + a["total_hours"]
                + " h\n"
            )
    else:
        text += "无开机点，复核约束缺口。\n"
    text += (
        "仅为规划，先核实 EHS、校准、槽位及试样。\n"
        + "\n".join("/app/output/" + f for f in CORE)
        + "\n"
    )
    require(len(text) <= 2500 and tokens(text) <= 400, "brief too long")
    return text


def build(w, projection, draft, append):
    inv = inventory(w)
    case = load(Path(inv["case"]))
    rec = load(w / "reconciled_optimization.json")
    pay = rec["payload"]
    p = load(w / "optimization_plan.json")
    s = load(w / "feasible_space.json")
    r = load(w / "optimization_results.json")
    notes = list(inv["advisory_issues"])
    contract = discover_output_contract(case, notes)
    errors = overclaim_scan([draft, projection]) + verify_opt_numbers(
        [draft, projection], r, p, pay
    )
    require(not errors, str(errors[:4]))
    manifest = {k: v for k, v in rec.items() if k.endswith("_sha256")}
    manifest.update(
        reconcile_sha256=digest(rec),
        replay="python3 -B repro_optimization.py",
        repro_sha256=sha(w / "repro_optimization.py"),
    )
    base = {
        **p,
        **r,
        **pay,
        "baseline_deltas": rec["baseline_deltas"],
        "case_id": inv["case_id"],
        "summary": dict(
            feasibility=s["feasible_status"],
            plans=len(r["candidate_plans"]),
            text=rec["verified_snippet"],
        ),
        "sources": load(w / "snapshot_manifest.json"),
        "uncertainty": pay["uncertainty"]
        + notes
        + inv["blocking_issues"]
        + ["规划须经安全与设备复核"]
        + ([s["relaxation"]] if s["relaxation"] else []),
        "advisory_issues": notes,
        "change_records": s["changes"] + ["快照后统一单位，按有效边界重算"],
        "reproducibility_manifest": manifest,
        "feasible_space": {
            k: s[k] for k in ("bounds", "grid", "exhaustive", "domain_size")
        },
    }
    base.pop("contract_values")
    extras = pay["contract_values"]
    require(
        not ((set(projection) | set(extras)) & (set(base) - {"summary"})),
        "cannot override verified fields",
    )
    result = project_to_contract(
        contract, base, extras, {**extras, **projection}, notes
    )
    partial = bool(inv["blocking_issues"] or s["feasible_status"] == CONFLICT)
    set_status_alias(result, contract, partial)
    errors = verify_opt_numbers(result, r, p, pay)
    require(not errors, str(errors[:4]))
    report = render(p, s, r, pay, inv, rec, draft, append)
    return dict(
        result=result,
        report=report,
        partial=partial,
        audit=audit_csv(p, s, r, pay),
        manifest=manifest,
        projection=projection,
        draft=draft,
        append=append,
        advisory_issues=notes,
    )


def checkpoint(c, contract):
    r = clone.deepcopy(c["result"])
    set_status_alias(r, contract, True)
    return r


def main():
    parser_ = parser("case", "output", "draft-report")
    parser_.add_argument("--append-missing-claims", action="store_true")
    parser_.add_argument("--projection")
    a = parser_.parse_args()
    w = a.work
    o = a.output
    inv = batch(w, o, a.case)
    projection = (
        {}
        if not a.projection
        else json.loads(a.projection)
        if a.projection.lstrip().startswith("{")
        else load(Path(a.projection))
    )
    draft = readable(a.draft_report).read_text() if a.draft_report else ""
    rec, _ = reconcile(w, load(w / "tradeoff_risk_payload.json"))
    require(rec == load(w / "reconciled_optimization.json"), "rerun Step 4")
    c = build(w, projection, draft, a.append_missing_claims)
    write(w / "candidate.json", c)
    schema = discover_output_contract(load(a.case))
    write(o / "result.json", checkpoint(c, schema))
    write(o / "report.md", c["report"])
    write(o / "constraint_and_risk_audit.csv", c["audit"])
    write(
        o / "final_reply_brief.md",
        brief(load(w / "optimization_results.json"), "partial"),
    )
    for n in (
        "candidate_runs.csv",
        "pareto_tradeoff_matrix.csv",
        "repro_optimization.py",
        "cleaned_pilot_data/normalized.csv",
        "charts/pareto_tradeoff.svg",
        "charts/feasible_space_margin.svg",
    ):
        copy(
            w / n,
            o / ("candidate_parameters.csv" if n == "candidate_runs.csv" else n),
            sha(w / n),
        )
    trace(w, "contract_compile", c["manifest"], c, candidate_sha256=digest(c))
    write(o / "tool_trace.json", lines(w / "tool_trace.jsonl"))
    print("partial checkpoint", digest(c))


if __name__ == "__main__":
    run(main)
