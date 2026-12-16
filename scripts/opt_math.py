"""Portable finite design and surrogate engine. Also embedded verbatim in replay."""

import itertools as it, math, random, json, statistics
from decimal import Decimal as D, getcontext

getcontext().prec = 28
CONFLICT = "infeasible_constraint_conflict"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def dec(v):
    x = D(str(v))
    check(x.is_finite(), "nonfinite")
    return x


def fmt(v):
    return format(v.normalize(), "f") if v else "0"


def convert(v, u, t, cfg, delta=False):
    family = next((m for m in cfg["units"].values() if u in m and t in m), None)
    check(family, "dimension mismatch " + str((u, t)))
    offsets = {} if delta else cfg["offset"]
    return (
        dec(v) * dec(family[u]) + dec(offsets.get(u) or 0) - dec(offsets.get(t) or 0)
    ) / dec(family[t])


def condition(x, r):
    lhs = sum(dec(v) * dec(x[k]) for k, v in r["coefficients"].items())
    b = dec(r["rhs"])
    return {
        "<=": lhs <= b,
        ">=": lhs >= b,
        "==": lhs == b,
        "!=": lhs != b,
        "<": lhs < b,
        ">": lhs > b,
    }[r["op"]]


def coupled(x, p):
    return all(
        (r.get("if") and not condition(x, r["if"])) or condition(x, r)
        for r in p["coupled_constraints"]
        if r.get("version") != "superseded"
    )


def linear(x, m):
    return dec(m["fixed"]) + sum(
        dec(v) * dec(x[k]) for k, v in m["coefficients"].items()
    )


def price(x, p):
    c = p["cost_model"]
    h = linear(x, c["hours"])
    q = {k: linear(x, m) for k, m in c["reagents"].items()}
    check(h > 0 and all(v >= 0 for v in q.values()), "negative consumption")
    cost = (
        dec(c["assay_fee"])
        + dec(c["hour_rate"]) * h
        + sum(v * dec(c["reagents"][k]["unit_price"]) for k, v in q.items())
    )
    return cost, h, q


def totals(xs, p):
    c = p["cost_model"]
    cost = dec(c["setup_fee"])
    hours = dec(c["setup_hours"])
    qs = {}
    for x in xs:
        a, b, q = price(x, p)
        cost += a
        hours += b
        for k, v in q.items():
            qs[k] = qs.get(k, D(0)) + v
    return dict(
        total_budget=cost,
        total_hours=hours,
        trials=len(xs),
        booking_slots=len(xs) * c["slots_per_run"],
        reagents=qs,
    )


def deficits(t, p):
    return {
        k: v - dec(p["budget_limits"]["max_" + k])
        for k, v in t.items()
        if k != "reagents" and v > dec(p["budget_limits"]["max_" + k])
    }


def sample_grid(grid, p):
    rng = random.Random(p["random_seed"])
    n = 4096
    cols = []
    for levels in grid.values():
        idx = [
            levels[min(len(levels) - 1, int((i + rng.random()) * len(levels) / n))]
            for i in range(n)
        ]
        rng.shuffle(idx)
        cols.append(idx)
    samples = dict.fromkeys(zip(*cols))
    for f in (0, 0.5, 1):
        samples[tuple(v[int((len(v) - 1) * f)] for v in grid.values())] = None
    for c in p["controls"]:
        samples[tuple(fmt(dec(c["values"][k])) for k in grid)] = None
    for row in list(samples)[::64]:
        for i, v in enumerate(grid.values()):
            if row[i] not in v:
                continue
            j = v.index(row[i])
            for a in v[max(0, j - 2) : j + 3]:
                samples[row[:i] + (a,) + row[i + 1 :]] = None
    return samples


def solve_feasible_space(p, cfg):
    grid = {}
    bounds = {}
    errors = []
    changes = []
    for j in p["decision_variables"]:
        k, u = j["name"], j["unit"]
        lo = base = convert(j["min"], u, u, cfg)
        hi = dec(j["max"])
        step = dec(j["step_size"])
        check(step > 0 and hi >= lo and k not in grid, "bad step/domain")
        sources = []
        for r in p["hard_constraints"]:
            if r["variable"] != k:
                continue
            if r.get("version") == "superseded":
                changes.append(r)
                continue
            sources.append(r["source_anchor"])
            if r.get("min") is not None:
                lo = max(lo, convert(r["min"], r["unit"], u, cfg))
            if r.get("max") is not None:
                hi = min(hi, convert(r["max"], r["unit"], u, cfg))
        check(sources, "missing active limit " + k)
        bounds[k] = dict(
            min=fmt(lo), max=fmt(hi), unit=u, step_size=fmt(step), sources=sources
        )
        if "discrete_levels" in j:
            vals = sorted(
                set(dec(v) for v in j["discrete_levels"] if lo <= dec(v) <= hi)
            )
        else:
            start = int(
                ((lo - base) / step).to_integral_value(rounding="ROUND_CEILING")
            )
            end = int((hi - base) // step)
            check(end - start < 500000, "axis too large; specify discrete levels")
            vals = [
                base + step * m
                for m in range(start, end + 1)
                if lo <= base + step * m <= hi
            ]
        if not vals:
            e = dict(variable=k, unit=u, gap=fmt(max(D(0), lo - hi)), sources=sources)
            if u in ("C", "°C", "degC", "K"):
                e["thermal_conflict_delta_C"] = (
                    "+" + e["gap"] + ("" if "." in e["gap"] else ".0")
                )
            errors.append(e)
        grid[k] = list(map(fmt, vals))
    size = math.prod(map(len, grid.values()))
    exact = size <= 50000
    rows = it.product(*grid.values()) if exact else sample_grid(grid, p)
    pts = [dict(zip(grid, row)) for row in rows if coupled(dict(zip(grid, row)), p)]
    ctrl = [
        {k: fmt(dec(c["values"][k])) for k in grid}
        for c in p["controls"]
        for _ in range(c["replicates"])
    ]
    if not pts and not errors:
        check(exact, "sampling inconclusive: no feasible point")
        errors.append(dict(coupled_conflict=p["coupled_constraints"]))
    floor = {}
    fallback_batch = []
    n = p["search_strategy"]["batch_size"]
    if pts:
        check(all(x in pts for x in ctrl), "control out of bounds")
        prices = [price(x, p) for x in pts]
        t = totals(ctrl, p)
        floor = dict(single_min=fmt(min(a for a, b, q in prices)))
        t["total_budget"] += n * min(a for a, b, q in prices)
        t["total_hours"] += n * min(b for a, b, q in prices)
        t["trials"] += n
        t["booking_slots"] += n * p["cost_model"]["slots_per_run"]
        floor.update(
            C_floor=fmt(t["total_budget"]),
            T_floor=fmt(t["total_hours"]),
            min_trials=t["trials"],
            min_slots=t["booking_slots"],
        )
        gaps = deficits(t, p)
        if gaps:
            check(exact, "sampling cannot certify budget conflict")
            errors.append(
                {
                    k.replace("total_", "") + "_shortfall": "+" + fmt(v)
                    for k, v in gaps.items()
                }
            )
        else:
            # At equal cost only the lowest time can matter to feasibility.
            base_totals = totals(ctrl, p)
            money = (
                dec(p["budget_limits"]["max_total_budget"])
                - base_totals["total_budget"]
            )
            time = (
                dec(p["budget_limits"]["max_total_hours"]) - base_totals["total_hours"]
            )
            for x, (c, h, _) in zip(pts, prices):
                if c * n <= money and h * n <= time:
                    fallback_batch = [x] * n
                    break
            if not fallback_batch:

                def prune(rows):
                    best = None
                    for c, h, idx in sorted(rows):
                        if best is None or h < best:
                            yield c, h, idx
                            best = h

                single = list(prune((c, h, [i]) for i, (c, h, _) in enumerate(prices)))
                states = [(D(0), D(0), [])]
                for _ in range(n):
                    check(
                        len(states) * len(single) < 1000000,
                        "joint search needs smaller batch",
                    )
                    states = list(
                        prune(
                            (c + a, h + b, idx + j)
                            for c, h, idx in states
                            for a, b, j in single
                        )
                    )
                for c, h, idx in states:
                    if c <= money and h <= time:
                        fallback_batch = [pts[i] for i in idx]
                        break
                if not fallback_batch:
                    check(exact, "sampling cannot certify joint caps")
                    errors.append(
                        dict(
                            joint_caps=True,
                            budget_shortfall="+"
                            + fmt(min(c - money for c, h, _ in states if h <= time)),
                            hours_shortfall="+"
                            + fmt(min(h - time for c, h, _ in states if c <= money)),
                        )
                    )

    def legal(x):
        return (
            set(x) == set(grid)
            and all(fmt(dec(v)) in grid[k] for k, v in x.items())
            and coupled(x, p)
        )

    for r in p.get("proposed_runs") or []:
        check(not errors and legal(r), "out of bounds proposal")
    if p.get("proposed_runs"):
        check(
            not deficits(totals(ctrl + p["proposed_runs"], p), p),
            "proposal over budget",
        )
    for r in p["decision_variables"]:
        for k in ("setpoint_value", "allowed_float_low", "allowed_float_high"):
            if k in r:
                check(not errors and fmt(dec(r[k])) in grid[r["name"]], "invalid " + k)
    if any(
        any(
            k in r
            for k in ("setpoint_value", "allowed_float_low", "allowed_float_high")
        )
        for r in p["decision_variables"]
    ):
        ranges = []
        for r in p["decision_variables"]:
            k = r["name"]
            v = dec(r.get("setpoint_value", ctrl[0][k]))
            a, b = (
                dec(r.get("allowed_float_low", v)),
                dec(r.get("allowed_float_high", v)),
            )
            check(a <= v <= b, "float order")
            ranges.append([x for x in grid[k] if a <= dec(x) <= b])
        check(math.prod(map(len, ranges)) <= 50000, "window too large")
        for coords in it.product(*ranges):
            x = dict(zip(grid, coords))
            check(
                legal(x) and not deficits(totals(ctrl + [x] * n, p), p),
                "proposal window or budget",
            )
    return dict(
        feasible_status=CONFLICT if errors else "feasible",
        bounds=bounds,
        grid=grid,
        domain_size=size,
        exhaustive=exact,
        points=[] if errors else pts,
        controls=[] if errors else ctrl,
        fallback_batch=fallback_batch,
        conflicting_constraints=errors,
        resource_floor=floor,
        changes=changes,
        relaxation="提交负责人复核所列最小差额或网格步进，申请资源或调整目标后重新审计，禁止放宽安全限值。"
        if errors
        else "",
    )


def clean_pilots(p, s, tables, cfg):
    clean = []
    issues = []
    seen = set()
    for m in p.get("pilot_column_mappings") or []:
        t = next(t for t in tables if t["table_id"] == m["table_id"])
        keys = list(s["grid"]) + [r["name"] for r in p["response_objectives"]]
        check(all(k in m["fields"] for k in keys), "incomplete mapping")
        for i, row in enumerate(t["rows"], 2):
            loc = t["table_id"] + ":" + str(i)
            vals = {}
            for k in keys:
                f = m["fields"][k]
                v = str(row.get(f["column"])).strip()
                if (
                    v in cfg["missing"]["missing"] + cfg["missing"]["censored"]
                    or v.startswith("<")
                    or v == "None"
                ):
                    issues.append([loc, k, "isolated", v])
                    break
                unit = row.get(f.get("unit_column")) or f.get("unit")
                target = (
                    s["bounds"][k]["unit"]
                    if k in s["grid"]
                    else next(
                        r["unit"] for r in p["response_objectives"] if r["name"] == k
                    )
                )
                try:
                    dec(v)
                except ArithmeticError:
                    issues.append([loc, k, "invalid", v])
                    break
                vals[k] = fmt(convert(v, unit, target, cfg))
            else:
                x = {k: vals[k] for k in s["grid"]}
                if any(
                    not dec(b["min"]) <= dec(x[k]) <= dec(b["max"])
                    for k, b in s["bounds"].items()
                ) or not coupled(x, p):
                    issues.append([loc, "outside"])
                    continue
                key = tuple(vals.values()) + tuple(
                    row.get(c) for c in m.get("identity_columns") or []
                )
                if key in seen:
                    issues.append([loc, "duplicate"])
                    continue
                seen.add(key)
                clean.append(dict(location=loc, **vals, raw=row))
    return clean, issues


def gauss(a, b):
    m = [list(x) + [v] for x, v in zip(a, b)]
    for i in range(len(m)):
        j = max(range(i, len(m)), key=lambda j: abs(m[j][i]))
        m[i], m[j] = m[j], m[i]
        q = m[i][i]
        check(abs(q) > 1e-14, "singular")
        m[i] = [x / q for x in m[i]]
        for j, r in enumerate(m):
            if j != i:
                f = r[i]
                m[j] = [x - f * y for x, y in zip(r, m[i])]
    return [r[-1] for r in m]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def dist(x, y):
    return sum((a - b) ** 2 for a, b in zip(x, y))


def features(x, method, centres):
    if method == "RBF":
        return [math.exp(-2 * dist(x, y)) for y in centres]
    return [1, *x] + (
        [a * b for i, a in enumerate(x) for b in x[i:]] if method == "quadratic" else []
    )


def fit(xs, ys, method, diagnostics=None):
    f = [features(x, method, xs) for x in xs]
    cols = list(zip(*f))
    a = [
        [dot(x, y) + 1e-7 * (i == j) for i, x in enumerate(cols)]
        for j, y in enumerate(cols)
    ]
    b = [dot(x, ys) for x in cols]
    beta = gauss(a, b)
    if diagnostics is not None:
        diagnostics.append((a, b, beta, f))
    return lambda x: dot(features(x, method, xs), beta)


def model(xs, ys, diagnostics):
    n = len(xs)
    d = len(xs[0])
    method = (
        "quadratic" if n > (d + 1) * (d + 2) // 2 else "linear" if n > d + 1 else "RBF"
    )
    predict = fit(xs, ys, method, diagnostics)
    errors = [
        fit(xs[:i] + xs[i + 1 :], ys[:i] + ys[i + 1 :], method)(x) - ys[i]
        for i, x in enumerate(xs)
    ]
    rmse = math.sqrt(dot(errors, errors) / n)
    ss = sum((y - statistics.mean(ys)) ** 2 for y in ys)
    return predict, dict(
        method=method,
        n=n,
        LOOCV_RMSE=rmse,
        R2=1 - sum((predict(x) - y) ** 2 for x, y in zip(xs, ys)) / ss if ss else None,
    )


def doe(strategy, d, n, seed):
    rng = random.Random(seed)
    if strategy == "latin_hypercube":
        n = min(n, 128)

        def trial():
            return list(
                zip(
                    *[
                        [(i + rng.random()) / n for i in rng.sample(range(n), n)]
                        for _ in range(d)
                    ]
                )
            )

        return max(
            (trial() for _ in range(8)),
            key=lambda t: min(
                (dist(a, b) for a, b in it.combinations(t, 2)), default=0
            ),
        )
    design = [(0.5,) * d]
    if strategy == "box_behnken":
        check(d >= 3, "BBD requires three factors")
        for i, j in it.combinations(range(d), 2):
            for a, b in it.product((0, 1), repeat=2):
                v = [0.5] * d
                v[i] = a
                v[j] = b
                design.append(tuple(v))
    elif strategy == "central_composite":
        check(d <= 14, "CCD too large")
        design.extend(it.product((0, 1), repeat=d))
        for i in range(d):
            for a in (0, 1):
                v = [0.5] * d
                v[i] = a
                design.append(tuple(v))
    return design


def pareto(rows):
    # Strict dominance. Equal vectors share a rank and never eliminate one another.
    vectors = set(tuple(r["vector"]) for r in rows)

    def tree(vs):
        cap = tuple(map(max, zip(*vs)))
        if len(vs) <= 12:
            return cap, vs, ()
        spans = [float(max(x) - min(x)) for x in zip(*vs)]
        axis = spans.index(max(spans))
        vs.sort(key=lambda v: v[axis], reverse=True)
        mid = len(vs) // 2
        return cap, (), (tree(vs[:mid]), tree(vs[mid:]))

    def dominated(node, x):
        cap, leaf, kids = node
        if cap == x or any(a < b for a, b in zip(cap, x)):
            return False
        return any(v != x and all(a >= b for a, b in zip(v, x)) for v in leaf) or any(
            dominated(k, x) for k in kids
        )

    if not vectors:
        return []
    root = tree(sorted(vectors))
    front = {v for v in vectors if not dominated(root, v)}
    return [r for r in rows if tuple(r["vector"]) in front]


def compute(p, s, clean, issues, rules, diagnostics=None):
    objs = p["response_objectives"]
    strategy = p["search_strategy"]
    n = strategy["batch_size"]
    plans = []
    models = {}
    matrix = []
    stops = p["stopping_criteria"]
    result = dict(
        feasibility_status=s["feasible_status"],
        candidate_plans=plans,
        model_diagnostics=models,
        pilot_count=len(clean),
        pilot_exclusions=issues,
        convergence_and_stopping_criteria=stops,
        conflicting_constraints=s["conflicting_constraints"],
        relaxation=s["relaxation"],
        resource_floor=s["resource_floor"],
        pareto_count=0,
    )
    if s["feasible_status"] == CONFLICT:
        return result, matrix
    grid = s["grid"]
    bounds = s["bounds"]
    ctrl = s["controls"]

    def norm(x):
        return tuple(
            float((dec(x[k]) - dec(b["min"])) / (dec(b["max"]) - dec(b["min"]) or 1))
            for k, b in bounds.items()
        )

    xs = list(map(norm, clean))
    functions = {}
    if len(set(xs)) >= 2:
        for r in objs:
            k = r["name"]
            functions[k], models[k] = model(
                xs, [float(row[k]) for row in clean], diagnostics
            )
    ranges = [(min(c), max(c)) for c in zip(*xs)]
    method = strategy["method"]
    if not functions and method in (
        "sequential_surrogate_ucb",
        "grid_response_surface",
    ):
        method = "latin_hypercube"
    result["effective_method"] = method
    result["prediction_scope"] = (
        "No calibration"
        if not functions
        else "LOOCV RMSE; axis-aligned interpolation bounds"
    )
    result["seed_audit"] = [
        dict(
            values=x,
            within_grid=all(k in x and fmt(dec(x[k])) in g for k, g in grid.items())
            and coupled(x, p),
        )
        for x in p.get("existing_candidates") or []
    ]
    for x in s["points"]:
        z = norm(x)
        cost, h, q = price(x, p)
        nearest = math.sqrt(
            min((dist(z, y) for y in xs), default=dist(z, norm(ctrl[0])))
        )
        extrap = any(not lo <= v <= hi for v, (lo, hi) in zip(z, ranges))
        basis = (
            ("model_extrapolated" if extrap else "empirical_interpolated")
            if functions
            else "domain_prior_only_uncalibrated"
        )
        mu = {}
        pi = {}
        vec = []
        sigma = {}
        for r in objs:
            k = r["name"]
            if functions:
                y = functions[k](z)
                sd = models[k]["LOOCV_RMSE"] * (1 + nearest)
                mu[k] = round(y, 7)
                sigma[k] = sd
                pi[k] = [round(y - 1.96 * sd, 7), round(y + 1.96 * sd, 7)]
                vec.append(mu[k] * (1 if r["direction"] == "max" else -1))
            else:
                mu[k] = pi[k] = None
        margin = min(
            (min(a, 1 - a) for a, g in zip(z, grid.values()) if len(g) > 1), default=0.0
        )
        eligible = not deficits(totals(ctrl + [x], p), p)
        matrix.append(
            dict(
                values=x,
                predicted_responses=mu,
                prediction_interval_95=pi,
                prediction_basis=basis,
                run_cost=fmt(cost),
                run_hours=fmt(h),
                reagents={k: fmt(v) for k, v in q.items()},
                safety_margin_ratio=margin,
                vector=vec + [-cost, -h, margin],
                eligible=eligible,
                acquisition=vec[0]
                + float(strategy.get("kappa") or 1.96) * sigma[objs[0]["name"]]
                if vec
                else nearest,
            )
        )

    def rowkey(x):
        return tuple(x[k] for k in grid)

    bypoint = {rowkey(r["values"]): r for r in matrix}
    valid = [r for r in matrix if r["eligible"]]
    front = pareto(valid)
    result["pareto_count"] = len(front)
    spans = [(min(c), max(c)) for c in zip(*(r["vector"] for r in front))]
    ids = {id(x) for x in front}
    for r in matrix:
        r["pareto"] = id(r) in ids
        r["utility"] = 1 - math.sqrt(
            sum(
                float((hi - x) / (hi - lo or 1)) ** 2
                for x, (lo, hi) in zip(r.pop("vector"), spans)
            )
            / len(spans)
        )
    pool = valid
    if method in ("latin_hypercube", "box_behnken", "central_composite"):
        design = doe(method, len(grid), max(3 * n, 9), p["random_seed"])
        projected = {}
        for point in design:
            key = tuple(
                g[round(v * (len(g) - 1))] for g, v in zip(grid.values(), point)
            )
            r = bypoint.get(key)
            if not r or not r["eligible"]:
                if method != "latin_hypercube":
                    continue
                r = min(valid, key=lambda t: dist(norm(t["values"]), point))
            projected[rowkey(r["values"])] = r
        result["doe_design"] = [r["values"] for r in projected.values()]
        pool = list(projected.values()) or valid
    history = strategy.get("history") or []
    gains = [
        abs(float(a["best"]) - float(b["best"])) for a, b in zip(history, history[1:])
    ]
    result["stopping_evaluation"] = dict(
        objective_gain_tolerance_stop=len(gains) >= 2
        and max(gains[-2:]) < float(stops["objective_gain_tolerance_stop"]),
        uncertainty_stagnation_stop=len(history) >= 2
        and float(history[-2]["sigma"]) - float(history[-1]["sigma"])
        < float(stops["uncertainty_stagnation_stop"]),
        safety_excursion_abort=any(h.get("excursion") for h in history),
    )
    for j, version in enumerate(rules["versions"]):
        if j == 0:
            ordered = sorted(
                valid,
                key=lambda r: (
                    -r["safety_margin_ratio"],
                    r["prediction_basis"] == "model_extrapolated",
                    dec(r["run_cost"]),
                ),
            )
        elif j == 1:
            ordered = sorted(
                valid, key=lambda r: (r["pareto"], r["utility"]), reverse=True
            )
        else:
            score = lambda r: (
                r["acquisition"]
                if method == "sequential_surrogate_ucb" or not functions
                else r["predicted_responses"][objs[0]["name"]]
                * (1 if objs[0]["direction"] == "max" else -1)
            )
            ordered = sorted(pool, key=score, reverse=True)
            if len(pool) < len(valid):
                ordered += sorted(valid, key=score, reverse=True)
        # Reserve enough time and money for the rest of the batch.
        cheap = sorted(
            valid, key=lambda row: (dec(row["run_cost"]), dec(row["run_hours"]))
        )
        fast = sorted(
            valid, key=lambda row: (dec(row["run_hours"]), dec(row["run_cost"]))
        )
        chosen = []

        def finishable(prefix):
            remaining = n - len(prefix)
            for ordering in (cheap, fast):
                trial = ctrl + prefix
                if remaining:
                    for alt in ordering:
                        if alt["values"] not in trial:
                            trial.append(alt["values"])
                        if len(trial) == len(ctrl) + n:
                            break
                if len(trial) == len(ctrl) + n and not deficits(totals(trial, p), p):
                    return True
            return False

        for r in ordered:
            x = r["values"]
            if x in chosen or x in ctrl:
                continue
            if finishable(chosen + [x]):
                chosen.append(x)
                if len(chosen) == n:
                    break
        if len(chosen) < n:
            chosen = next(
                (
                    [r["values"]] * n
                    for r in ordered
                    if not deficits(totals(ctrl + [r["values"]] * n, p), p)
                ),
                s["fallback_batch"],
            )
        t = totals(ctrl + chosen, p)
        runs = []
        for i, x in enumerate(ctrl + chosen):
            r = bypoint[rowkey(x)]
            params = {}
            for k, b in bounds.items():
                v = x[k]
                g = grid[k]
                ix = g.index(v)
                allowed = [v]
                # Permit only one moving coordinate. Never increase resource use.
                if i >= len(ctrl) and not any(
                    z["allowed_float_low"] != z["allowed_float_high"]
                    for z in params.values()
                ):
                    for y in g[max(ix - 1, 0) : ix + 2]:
                        alt = {**x, k: y}
                        if rowkey(alt) in bypoint and coupled(alt, p):
                            c, h, _ = price(alt, p)
                            if c <= dec(r["run_cost"]) and h <= dec(r["run_hours"]):
                                allowed.append(y)
                margin = min(dec(v) - dec(b["min"]), dec(b["max"]) - dec(v))
                params[k] = dict(
                    setpoint_value=v,
                    unit=b["unit"],
                    allowed_float_low=min(allowed, key=dec),
                    allowed_float_high=max(allowed, key=dec),
                    step_size=b["step_size"],
                    hard_min=b["min"],
                    hard_max=b["max"],
                    safety_margin=fmt(margin),
                )
            runs.append(
                dict(
                    **r,
                    parameters=params,
                    run_id="R%02d" % (i + 1),
                    run_role="control" if i < len(ctrl) else "design",
                    control_baseline_ref="R01",
                    tight_margin_warning=r["safety_margin_ratio"]
                    < rules["margin_warning"],
                    interpretation={
                        "empirical_interpolated": "model_interpolated",
                        "domain_prior_only_uncalibrated": "uncalibrated_exploratory",
                    }.get(r["prediction_basis"], r["prediction_basis"]),
                )
            )
        nxt = deficits(totals(ctrl + chosen + [chosen[0]], p), p)
        stop = dict(
            **result["stopping_evaluation"],
            budget_cap_stop="total_budget" in nxt,
            time_slot_cap_stop=bool(set(nxt) & {"total_hours", "booking_slots"}),
            max_rounds_trials_stop="trials" in nxt
            or len(history) + 1 >= stops["max_rounds_trials_stop"],
        )
        plans.append(
            dict(
                plan_id=version[:3],
                plan_version=version[4:],
                strategy_role=version,
                distinct_design_points=len(set(map(rowkey, chosen))),
                replicated_design=len(set(map(rowkey, chosen))) < n,
                minimum_design_margin_ratio=min(
                    r["safety_margin_ratio"] for r in runs if r["run_role"] == "design"
                ),
                runs=runs,
                total_cost=fmt(t["total_budget"]),
                total_hours=fmt(t["total_hours"]),
                total_slots=t["booking_slots"],
                total_trials=t["trials"],
                total_reagents={k: fmt(v) for k, v in t["reagents"].items()},
                stop_flags=stop,
                next_round="暂停并复核"
                if any(stop.values())
                else "仅经确认和实测后重拟合，扣除已用资源，再按 UCB 补点并重审。",
            )
        )
    return result, matrix
