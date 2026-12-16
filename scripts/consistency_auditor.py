from contract_compiler import *


def main():
    a = parser("case", "output").parse_args()
    w = a.work
    o = a.output
    inv = batch(w, o)
    try:
        verify_batch(a, inv)
    except Exception as exc:
        # Even unreadable JSON at the gate must revoke a prior release.
        errors = ["gate input unreadable: " + str(exc)[:240]]
        write(
            w / "gate_report.json",
            dict(status="partial", blocking_issues=errors, gates={"1": "fail"}),
        )
        try:
            schema = discover_output_contract(load(Path(inv["case"])))
        except Exception:
            schema = {}
        try:
            rich = load(o / "result.json")
        except Exception:
            rich = load(w / "candidate.json")["result"]
        write(o / "result.json", downgrade(rich, schema, errors))
        write(
            o / "final_reply_brief.md",
            "partial · 门禁输入损坏，暂停并复核。\n"
            + "\n".join("/app/output/" + n for n in CORE)
            + "\n",
        )
        raise


def verify_batch(a, inv):
    w, o = a.work, a.output
    checks = {}
    errors = []

    def gate(n):
        def test(fn):
            try:
                fn()
                checks[n] = "pass"
            except Exception as e:
                checks[n] = "fail"
                errors.append("Gate " + str(n) + " " + str(e)[:280])

        return test

    c = load(w / "candidate.json")
    result = c["result"]
    schema = discover_output_contract(load(Path(inv["case"])))
    logged = lines(w / "tool_trace.jsonl")

    def last(tool):
        return next(r for r in reversed(logged) if r["tool"] == tool)

    @gate(1)
    def fingerprints():
        batch(w, o, a.case)
        check_snapshot(w)
        require(
            last("contract_compile")["candidate_sha256"] == digest(c),
            "candidate changed",
        )
        require(
            last("experiment_inventory")["output_sha256"] == digest(inv),
            "inventory changed",
        )
        require(
            c == build(w, c["projection"], c["draft"], c["append"]),
            "stage fingerprints",
        )
        current = load(o / "result.json")
        if current not in (checkpoint(c, schema), result):
            # Only replay the last downgrade after this exact compile.
            previous = next(row for row in reversed(logged) if row["tool"] in (
                "contract_compile", "consistency_audit"
            ))
            report = load(w / "gate_report.json")
            issues = report["blocking_issues"]
            require(
                previous["tool"] == "consistency_audit"
                and previous["input_sha256"] == digest(digest(c))
                and previous.get("downgrade_sha256") == digest(current)
                and issues
                and current == downgrade(clone.deepcopy(result), schema, issues),
                "output altered, rerun Step 5",
            )

    @gate(2)
    def bounds():
        p, s, l = locked(w)
        require(last("constraint_space_audit")["output_sha256"] == digest(l), "lock")
        r = load(w / "optimization_results.json")
        require(
            len(r["candidate_plans"]) == (0 if s["feasible_status"] == CONFLICT else 3),
            "version count",
        )
        for plan in r["candidate_plans"]:
            xs = [run["values"] for run in plan["runs"]]
            require(
                all(x in s["points"] for x in xs) and not deficits(totals(xs, p), p),
                "domain or budget",
            )

    @gate(3)
    def contract():
        issues = validate_against_contract(result, schema, [])
        require(not issues and result["case_id"] == inv["case_id"], str(issues[:6]))

    @gate(4)
    def arithmetic():
        rec, _ = reconcile(w, load(w / "tradeoff_risk_payload.json"))
        issues = verify_numbers(
            result,
            load(w / "optimization_results.json"),
            load(w / "optimization_plan.json"),
            rec["payload"],
        )
        require(not issues, str(issues[:3]))
        require(
            rec == load(w / "reconciled_optimization.json")
            and rec["verified_snippet"]
            == readable(w / "verified_opt_snippet.md").read_text(),
            "reconciliation",
        )
        require(
            last("optimization_search")["output_sha256"] == rec["exec_sha256"]
            and last("tradeoff_risk_reconcile")["output_sha256"] == digest(rec),
            "execution changed",
        )
        require(
            c == build(w, c["projection"], c["draft"], c["append"]),
            "compilation mismatch",
        )

    @gate(5)
    def exports():
        for n in (
            "candidate_runs.csv",
            "pareto_tradeoff_matrix.csv",
            "repro_optimization.py",
            "cleaned_pilot_data/normalized.csv",
            "charts/pareto_tradeoff.svg",
            "charts/feasible_space_margin.svg",
        ):
            require(
                sha(w / n)
                == sha(
                    o / ("candidate_parameters.csv" if n == "candidate_runs.csv" else n)
                ),
                n,
            )
        require(
            sha(o / "constraint_and_risk_audit.csv") == digest(c["audit"].encode()),
            "audit bytes",
        )
        require(
            sha(o / "repro_optimization.py")
            == c["manifest"]["repro_sha256"]
            == digest(
                replay(load(w / "optimization_plan.json"), inv["tables"]).encode()
            ),
            "script changed",
        )
        verify_repro(o / "repro_optimization.py", load(w / "optimization_results.json"))

    @gate(6)
    def evidence_chain():
        require(sha(o / "report.md") == digest(c["report"].encode()), "report changed")
        for x in load(w / "reconciled_optimization.json")["payload"]["claims"]:
            require(
                claim_line(x) in c["report"].splitlines(), "missing claim " + x["id"]
            )

    @gate(7)
    def traces():
        exported = load(o / "tool_trace.json")
        require(
            logged[: len(exported)] == exported
            and last("contract_compile") in exported
            and all(x["replay_cmd"] for x in logged),
            "trace prefix",
        )
        for n in (
            "experiment_inventory",
            "constraint_space_audit",
            "optimization_search",
            "tradeoff_risk_reconcile",
            "contract_compile",
        ):
            last(n)
        proof = load(w / "rollback_verification.json")
        require(
            proof == dict(verified=True, manifest_sha256=inv["manifest_sha256"])
            and last("opt_rollback_verify")["output_sha256"] == digest(proof),
            "rollback",
        )

    @gate(8)
    def honesty():
        b = readable(o / "final_reply_brief.md").read_text()
        r = load(w / "optimization_results.json")
        require(
            b in (brief(r, "partial"), brief(r, "complete"))
            and len(b) <= 2500
            and tokens(b) <= 400,
            "brief",
        )
        require(
            load(w / "reconciled_optimization.json")["payload"]["uncertainty"],
            "uncertainty",
        )
        require(
            c["partial"]
            == bool(inv["blocking_issues"] or r["feasibility_status"] == CONFLICT),
            "partial mismatch",
        )

    status = "partial" if errors or c["partial"] else "complete"
    write(
        w / "gate_report.json",
        dict(
            gates=checks,
            blocking_issues=errors,
            status=status,
            advisory_issues=c["advisory_issues"],
        ),
    )
    if errors:
        if not any(row.get("candidate_sha256") == digest(c) for row in logged):
            result = load(o / "result.json")
        result = downgrade(clone.deepcopy(result), schema, errors)
    write(o / "result.json", result)
    if errors:
        write(
            o / "final_reply_brief.md",
            "partial · 门禁未通过，禁止执行。参见 gate_report.json\n"
            + "\n".join("/app/output/" + n for n in CORE)
            + "\n",
        )
    else:
        write(
            o / "final_reply_brief.md",
            brief(load(w / "optimization_results.json"), status),
        )
    trace(
        w, "consistency_audit", digest(c), checks, status=status,
        downgrade_sha256=digest(result) if errors else None,
    )
    if checks[7] == "pass":
        write(o / "tool_trace.json", lines(w / "tool_trace.jsonl"))
    print(status, str(errors)[:400])
    sys.exit(2 if errors else 0)


if __name__ == "__main__":
    run(main)
