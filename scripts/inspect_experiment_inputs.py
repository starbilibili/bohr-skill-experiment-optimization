from common import *


def main():
    p = parser()
    for k in ("list", "constraints", "budget", "faults", "plans"):
        p.add_argument("--" + k, action="store_true")
    for k in ("asset", "table", "rows", "cols", "search", "regex"):
        p.add_argument("--" + k)
    for k, n in [("offset", 0), ("limit", 20), ("max-chars", 6000)]:
        p.add_argument("--" + k, type=int, default=n)
    a = p.parse_args()
    w = a.work
    v = inventory(w)
    rows = lines(w / "context_chunks.jsonl")
    if a.list:
        rows = v["assets"] + v["pilot_tables_summary"]
    if a.constraints:
        rows = v["parameter_bounds_clues"]
    if a.budget:
        rows = v["budget_and_pricing_clues"]
    if a.faults:
        rows = v["blocking_issues"] + v["advisory_issues"]
    if a.plans:
        rows = [
            r
            for r in rows
            if r["asset_id"] in v["candidate_plan_requirements"]["seeds"]
        ]
        if (w / "optimization_results.json").exists():
            rows += load(w / "optimization_results.json")["candidate_plans"]
    if a.asset:
        rows = [r for r in rows if obj(r).get("asset_id") == a.asset]
    if a.table:
        t = next(t for t in v["tables"] if t["table_id"] == a.table)
        sl = slice(*[int(x) if x else None for x in (a.rows or ":").split(":")])
        rows = [
            {k: r.get(k) for k in (a.cols.split(",") if a.cols else t["columns"])}
            for r in t["rows"][sl]
        ]
    data = []
    for r in rows:
        s = dump(r)
        if (
            a.search
            and a.search.lower() not in s.lower()
            or a.regex
            and not re.search(a.regex, s)
        ):
            continue
        data.extend(s[j : j + 1000] for j in range(0, len(s), 1000))
    i = max(0, a.offset)
    cap = min(6000, max(1, a.max_chars))
    n = min(50, max(1, a.limit))
    page = []
    for line in data[i : i + n]:
        if len("\n".join(page + [line])) > cap - 40:
            break
        page.append(line)
    out = "\n".join(page)
    if i + len(page) < len(data):
        if not page:
            out = data[i][: max(0, cap - 40)]
        out += " … --offset " + str(i + (len(page) or 1))
    out = out[: cap - 1]
    trace(w, "experiment_input_inspect", sha(w / "experiment_inventory.json"), out)
    print(out)


if __name__ == "__main__":
    run(main)
