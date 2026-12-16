"""Replay both synthetic branches in disposable directories."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from common import *


def call(name, w, *args, code=0):
    cmd = [sys.executable, "-B", ROOT / "scripts" / (name + ".py"), "--work", w, *args]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    require(
        r.returncode == code, name + " " + str(r.returncode) + " " + r.stdout + r.stderr
    )
    return r.stdout


STAGES = "experiment_context_inventory constraint_and_space_auditor optimization_search_and_planner tradeoff_and_risk_reconciler contract_compiler consistency_auditor".split()


def demo(d, stdlib=False, conflict=False, setup=None, stop=6):
    i, w, o = [Path(d) / x for x in ("input", "work", "output")]
    shutil.copytree(ROOT / "examples/minimal_case", i)
    payload = load(ROOT / "examples/minimal_case_replay.json")
    p = payload["optimization_plan"]
    risk = payload["tradeoff_risk_payload"]
    if conflict:
        p["hard_constraints"].append(payload["conflict_constraint"])
        risk["plan_tradeoffs"] = []
    if setup:
        setup(i, p, risk)
    extra = ["--output", o, "--case", i / "case.json"]
    mode = ["--stdlib-only"] if stdlib else []
    call(STAGES[0], w, "--input", i, *extra, *mode)
    write(w / "optimization_plan.json", p)
    write(w / "tradeoff_risk_payload.json", risk)
    write(w / "draft.md", payload["draft"])
    if stop >= 2:
        call(STAGES[1], w, "--spec", w / "optimization_plan.json")
    if stop >= 3:
        call(STAGES[2], w, "--output", o, *mode)
        call(STAGES[2], w, "--rollback-verify")
    if stop >= 4:
        call(STAGES[3], w, "--payload", w / "tradeoff_risk_payload.json")
    if stop >= 5:
        call(
            STAGES[4],
            w,
            *extra,
            "--draft-report",
            w / "draft.md",
            "--append-missing-claims",
        )
    if stop >= 6:
        call(STAGES[5], w, *extra)
    return i, w, o


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--stdlib-only", action="store_true")
    args = a.parse_args()
    fingerprints = []
    for conflict in (False, True):
        with tempfile.TemporaryDirectory() as td:
            i, w, o = demo(Path(td).resolve(), args.stdlib_only, conflict)
            r = load(o / "result.json")
            require(
                r["status"] == ("partial" if conflict else "complete")
                and len(r["candidate_plans"]) == (0 if conflict else 3),
                "demo status",
            )
            fingerprints.append(
                digest(
                    [
                        sha(w / "optimization_results.json"),
                        sha(o / "candidate_parameters.csv"),
                        sha(o / "pareto_tradeoff_matrix.csv"),
                        sha(o / "repro_optimization.py"),
                    ]
                )
            )
    print(dump(dict(fingerprints=fingerprints, gates=16)))


if __name__ == "__main__":
    run(main)
