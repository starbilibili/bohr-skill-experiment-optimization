from constraint_and_space_auditor import *

PARAM = "plan_id,plan_version,strategy_role,run_id,run_role,parameter_name,unit,setpoint_value,allowed_float_low,allowed_float_high,step_size,hard_min,hard_max,safety_margin,margin_unit,coupled_constraints_passed,predicted_primary_response,prediction_interval_95,prediction_basis,run_cost,run_hours,linked_claims".split(
    ","
)
MATRIX = "values predicted_responses prediction_interval_95 prediction_basis run_cost run_hours reagents safety_margin_ratio eligible acquisition pareto utility conflict relaxation".split()


def candidate_csv(result, p):
    rows = []
    for plan in result["candidate_plans"]:
        for run in plan["runs"]:
            for k, v in run["parameters"].items():
                rows.append(
                    {
                        **plan,
                        **run,
                        **v,
                        "parameter_name": k,
                        "margin_unit": v["unit"],
                        "coupled_constraints_passed": True,
                        "predicted_primary_response": run["predicted_responses"][
                            p["response_objectives"][0]["name"]
                        ],
                        "linked_claims": "C01 C02 C04",
                    }
                )
    return csv_text(rows, PARAM)


def chart(matrix, margin):
    key = "safety_margin_ratio" if margin else "utility"
    xs = [float(r["run_cost"]) for r in matrix]
    ys = [r[key] for r in matrix]

    def scale(a, vs):
        return (a - min(vs)) / (max(vs) - min(vs) or 1)

    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="100%" height="100%" fill="white"/><path d="M65 30V310H615" fill="none" stroke="#334155"/>',
        f'<text x="65" y="20">{key} / run cost · orange = Pareto</text>',
    ]
    if xs:
        ax, bx = min(xs), max(xs)
        ay, by = min(ys), max(ys)
        svg.append(
            f'<text x="65" y="337">{ax:g}</text><text x="565" y="337">{bx:g}</text><text x="4" y="40">{by:.3g}</text><text x="4" y="310">{ay:.3g}</text>'
        )
        for flag in (False, True):
            for r, x, y in zip(matrix, xs, ys):
                if r["pareto"] == flag:
                    svg.append(
                        '<circle cx="%.2f" cy="%.2f" r="3" fill="%s"/>'
                        % (
                            68 + 540 * (x - ax) / (bx - ax or 1),
                            307 - 270 * (y - ay) / (by - ay or 1),
                            "#ed6a25" if flag else "#5282a4",
                        )
                    )
    else:
        svg.append('<text x="100" y="140">No feasible design</text>')
    return "".join(svg) + "</svg>\n"


def replay(p, tables):
    source = (ROOT / "scripts/opt_math.py").read_text()
    return (
        source
        + "\np,tables,cfg,rules=json.loads("
        + repr(dump([p, tables, AUD, RULES]))
        + ")\n"
        + """
s=solve_feasible_space(p,cfg)
clean,issues=clean_pilots(p,s,tables,cfg)
result,_=compute(p,s,clean,issues,rules)
print(json.dumps(result,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False))
"""
    )


def generate(w, p, s, diag=None):
    tables = inventory(w)["tables"]
    clean, issues = clean_pilots(p, s, tables, AUD)
    result, matrix = compute(p, s, clean, issues, RULES, diag)
    conflicts = [
        dict(conflict=x, relaxation=s["relaxation"])
        for x in s["conflicting_constraints"]
    ]
    files = {
        "candidate_runs.csv": candidate_csv(result, p),
        "pareto_tradeoff_matrix.csv": csv_text(matrix or conflicts, MATRIX),
        "repro_optimization.py": replay(p, tables),
        "cleaned_pilot_data/normalized.csv": csv_text(
            clean, list(clean[0]) if clean else ["location", "raw"]
        ),
        "charts/pareto_tradeoff.svg": chart(matrix, False),
        "charts/feasible_space_margin.svg": chart(matrix, True),
    }
    return result, files


def verify_repro(path, r):
    require(
        subprocess.run(
            [sys.executable, "-I", "-B", str(readable(path))],
            capture_output=True,
            timeout=120,
            check=True,
        ).stdout
        == (dump(r) + "\n").encode(),
        "repro mismatch",
    )


def rollback(w):
    with tempfile.TemporaryDirectory() as d:
        v = check_snapshot(w, Path(d).resolve())
    proof = dict(verified=True, manifest_sha256=v["manifest_sha256"])
    write(w / "rollback_verification.json", proof)
    trace(w, "opt_rollback_verify", v["manifest_sha256"], proof, verified=True)
    print("rollback verified")


def main():
    parser_ = parser("output")
    parser_.add_argument("--rollback-verify", action="store_true")
    a = parser_.parse_args()
    w = a.work
    batch(w, a.output)
    if a.rollback_verify:
        return rollback(w)
    p, s, l = locked(w)
    diag = []
    result, files = generate(w, p, s, diag)
    for name, value in files.items():
        write(w / name, value)
    write(w / "optimization_results.json", result)
    verify_repro(w / "repro_optimization.py", result)
    diff = None
    if not a.stdlib_only and diag:
        try:
            import numpy as np

            diffs = []
            for A, b, beta, f in diag:
                delta = np.linalg.lstsq(A, b, rcond=None)[0] - beta
                diffs.extend([float(max(abs(delta))), float(max(abs(f @ delta)))])
            diff = max(diffs)
        except (ImportError, ArithmeticError, ValueError):
            pass
    write(w / "crosscheck.json", dict(numpy_scipy_crosscheck_max_diff=diff))
    trace(w, "optimization_search", l, result, numpy_scipy_crosscheck_max_diff=diff)
    print(
        "plans",
        len(result["candidate_plans"]),
        "Pareto",
        result["pareto_count"],
        digest(result),
    )


if __name__ == "__main__":
    run(main)
