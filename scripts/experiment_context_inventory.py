"""Capture originals and separate evidence from data tables."""

from common import *
import sqlite3

ABSTRACT_LABEL = re.compile(r"^(Methods|Results|Background|Conclusions?)[:：]", re.I)
DATA = "dataset data records observations samples pilot_data table tables rows".split()


def chunks(a, pages, ext=""):
    refs = abstract = False
    for p, ls in pages:
        buf = []

        def block(end):
            text = "\n".join(buf)
            return dict(
                anchor=f"{a}:p{p}:l{start}-l{end}",
                asset_id=a,
                text=text,
                in_references=refs,
                version="superseded"
                if re.search("superseded|已废止|已失效", text, re.I)
                else "current_effective",
            )

        # Contracts must remain quotable as one object, including blank lines.
        if ext in (".json", ".yaml", ".yml") and ls:
            start, buf = 1, ls
            yield block(len(ls))
            continue
        fence = None
        for i, line in enumerate(ls + [""], 1):
            t = line.strip().lstrip("# ").strip()
            mark = line.strip()[:3]
            if fence:
                buf.append(line)
                if mark == fence:
                    fence = None
                continue
            ref = re.fullmatch(
                r"[\d. ]*(references|bibliography|works cited|参考文献)[:：]?", t, re.I
            )
            head = BODY_HEADING.fullmatch(t) and not (
                abstract and ABSTRACT_LABEL.match(t)
            )
            if buf and (ref or head or not t or (ext != ".md" and len(buf) >= 16)):
                yield block(i - 1)
                buf = []
            if ref:
                refs = True
            if head:
                abstract = False
                if leaves_references(t, line):
                    refs = False
            if t.lower() in ("abstract", "摘要"):
                abstract = True
            if mark in ("~~~", chr(96) * 3):
                fence = mark
            if t:
                if not buf:
                    start = i
                buf.append(line)
        if buf:
            yield block(len(ls))


def markdown(text):
    fence = None
    group = []
    for l in text.splitlines() + [""]:
        m = l.strip()[:3]
        if m in ("~~~", chr(96) * 3):
            if fence is None or m == fence:
                fence = None if fence else m
            l = ""
        if not fence and "|" in l:
            group.append([x.strip() for x in l.strip().strip("|").split("|")])
        else:
            if len(group) >= 2 and all(re.fullmatch(":?-+:?", x) for x in group[1]):
                yield [group[0]] + group[2:]
            group = []


def xlsx(path):
    with zipfile.ZipFile(path) as z:

        def xml(k):
            return (
                ET.fromstring(z.read(k)) if k in z.namelist() else ET.Element("empty")
            )

        def txt(x):
            return "".join(t.text or "" for t in x.iterfind(".//{*}t"))

        strings = [txt(x) for x in xml("xl/sharedStrings.xml")]
        styles = xml("xl/styles.xml")
        dates = set(range(14, 23)) | {45, 46, 47}
        for f in styles.findall(".//{*}numFmt"):
            fmt = re.sub(r'\[.*?\]|"[^"]*"|\\.', "", f.get("formatCode") or "")
            if re.search("[ymdhs]", fmt, re.I):
                dates.add(int(f.get("numFmtId")))
        indexes = {
            i
            for i, f in enumerate(styles.findall("{*}cellXfs/{*}xf"))
            if int(f.get("numFmtId") or 0) in dates
        }
        for name in sorted(z.namelist()):
            if not re.fullmatch("xl/worksheets/[^/]+.xml", name):
                continue
            rows = []
            for row in xml(name).findall(".//{*}row"):
                cells = []
                for c in row.findall("{*}c"):
                    col = 0
                    for ch in re.findall("[A-Z]", c.get("r") or ""):
                        col = 26 * col + ord(ch) - 64
                    cells += [""] * (col - len(cells) - 1)
                    t = c.get("t") or "n"
                    v = c.findtext("{*}v") or ""
                    if t == "s":
                        v = strings[int(v)] if v else ""
                    if t == "inlineStr":
                        v = txt(c)
                    if t == "n" and v and int(c.get("s") or 0) in indexes:
                        v = (
                            datetime.datetime(1899, 12, 30)
                            + datetime.timedelta(days=float(v))
                        ).isoformat()
                    cells.append(v)
                rows.append(cells)
            yield name, rows


def json_tables(x, name="", explicit=False):
    if isinstance(x, list) and x and all(isinstance(r, dict) for r in x):
        cols = list(dict.fromkeys(k for r in x for k in r))
        yield name, [cols] + [[r.get(k) for k in cols] for r in x]
    elif isinstance(x, list) and x and all(isinstance(r, list) for r in x):
        yield name, x
    for k, v in obj(x).items():
        if k not in AUD["skip"].split() and (not explicit or k in DATA):
            yield from json_tables(v, name + "/" + k)


def sqlite_tables(p, issues):
    db = sqlite3.connect(p.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        for (name,) in db.execute(
            "select name from sqlite_master where type='table' "
            "and lower(name) not glob 'sqlite_*' order by name"
        ):
            n = '"' + name.replace('"', '""') + '"'
            cols = list(db.execute("pragma table_info(" + n + ")"))
            rows = [
                [str(v) if v is not None else "" for v in r]
                for r in db.execute("select * from " + n)
            ]
            if any(
                "TEXT" in c[2].upper()
                and any(re.fullmatch(r"[-+]?\d+\.?\d*", r[i]) for r in rows)
                for i, c in enumerate(cols)
            ):
                issues.append("sqlite_text_numeric_mix")
            yield name, [[c[1] for c in cols]] + rows
    finally:
        db.close()


def main():
    p = parser("input", "case", "task", "output")
    p.add_argument("--exclude", nargs="*")
    a = p.parse_args()
    i, w, o = a.input, a.work, a.output
    separate(i, w, o)
    require(i.is_dir() and a.case.is_relative_to(i), "case outside input")
    task = absolute(a.task or i / "task.md")
    require(task.is_relative_to(i), "task outside input")
    case = load(a.case)
    cid = case["case_id"]
    write(
        o / "result.json",
        dict(
            case_id=cid,
            status="partial",
            uncertainty=["inventory in progress"],
            sources=[],
            change_records=["snapshot started"],
        ),
    )
    faults = []
    notes = []
    manifest = []
    assets = []
    cc = []
    tables = []
    names = set()

    def table(asset, name, rows):
        if len(rows) < 2 or not rows[0]:
            if asset["role"] != "control_meta":
                faults.append(asset["relpath"] + ":empty_table:" + name)
            return
        cols = list(map(str, rows[0]))
        if any(len(r) != len(cols) for r in rows[1:]):
            faults.append(name + ":ragged_rows")
        if len(set(cols)) != len(cols):
            faults.append(name + ":duplicate_columns")
        data = [dict(zip(cols, r)) for r in rows[1:]]
        tables.append(
            dict(
                table_id="T%02d" % (len(tables) + 1),
                asset_id=asset["asset_id"],
                name=name,
                columns=cols,
                rows=data,
                row_count=len(data),
                duplicates=len(data) - len(set(map(dump, data))),
                missing=sum(missing(v) for r in data for v in r.values()),
                mixed_units=[
                    k
                    for k in cols
                    if "unit" in k.lower() and len({str(r.get(k)) for r in data}) > 1
                ],
            )
        )

    def walk(d):
        mode = d.stat().st_mode
        if not (mode & 0o444 and mode & 0o111):
            faults.append(str(d.relative_to(i)) + ":directory_unreadable")
            return
        for f in sorted(d.iterdir()):
            rel = f.relative_to(i).as_posix()
            if f not in (task, a.case) and rel != "." and rel in arr(a.exclude):
                notes.append("excluded " + rel)
                continue
            if f.is_symlink():
                faults.append(rel + ":symlink")
                continue
            if f.is_dir():
                yield from walk(f)
            elif not f.is_file() or not f.stat().st_mode & 0o444:
                faults.append(rel + ":file_unreadable")
            else:
                yield f

    for f in walk(i):
        rel = f.relative_to(i).as_posix()
        aid = "A%02d" % (len(assets) + 1)
        if f.name in names:
            notes.append("same_name:" + rel)
            aid += "_" + digest(rel)[:7]
        names.add(f.name)
        ext = f.suffix.lower()
        meta = f in (a.case, task) or f.name in ("task.md", "case.json")
        role = (
            "control_meta"
            if meta
            else next(
                (
                    role
                    for pat, role in [
                        ("candidate|plan|候选", "candidate_plan_seed"),
                        (
                            "resource|budget|contract|price|booking|成本|预算",
                            "resource_and_budget_contract",
                        ),
                        (
                            "equipment|safety|spec|设备|安全",
                            "equipment_and_safety_spec",
                        ),
                    ]
                    if re.search(pat, rel, re.I)
                ),
                "scientific_source",
            )
        )
        asset = dict(asset_id=aid, relpath=rel, role=role)
        assets.append(asset)
        try:
            h = sha(f)
            snap = (
                w
                / "snapshots/raw"
                / (aid + "__" + re.sub(r"[^\w.-]", "_", f.name)[-60:])
            )
            copy(f, snap, h)
            chmod(snap, 0o444)
            manifest.append(
                dict(
                    **asset,
                    snapshot=snap.name,
                    mode=stat.S_IMODE(f.stat().st_mode),
                    size_bytes=f.stat().st_size,
                    sha256=h,
                )
            )
            pages = []
            issues = []
            raw = []
            if ext == ".pdf":
                r = extract_pdf(snap, a.stdlib_only)
                pages = r.pop("pages")
                asset.update(r)
                if r["status"] != "ok":
                    faults.append(rel + ":" + r["status"])
                issues += r["issues"]
            elif ext == ".xlsx":
                raw = list(xlsx(snap))
            elif ext in (".sqlite", ".db", ".sqlite3"):
                raw = list(sqlite_tables(snap, issues))
            elif ext in (
                ".md",
                ".txt",
                ".tsv",
                ".csv",
                ".json",
                ".jsonl",
                ".ndjson",
                ".yaml",
                ".yml",
            ):
                text, enc = decode(snap.read_bytes())
                issues.append("decoded_as:" + enc)
                pages = [(1, text.splitlines())]
                if not meta:
                    if ext in (".csv", ".tsv"):
                        raw = [
                            (
                                rel,
                                list(
                                    csv.reader(
                                        io.StringIO(text),
                                        delimiter="," if ext == ".csv" else "\t",
                                    )
                                ),
                            )
                        ]
                    elif ext in (".json", ".jsonl", ".ndjson") and role == "scientific_source":
                        raw = list(
                            json_tables(
                                json.loads(text) if ext == ".json" else
                                [json.loads(row) for row in text.splitlines() if row.strip()]
                            )
                        )
            else:
                asset["role"] = "noise_asset"
                issues.append("noise")
            notes.extend(rel + ":" + v for v in issues)
            if raw and not pages:
                pages = [
                    (j, [dump(row) for row in rows])
                    for j, (_, rows) in enumerate(raw, 1)
                ]
            blocks = list(chunks(aid, pages, ext))
            cc.extend(blocks)
            if ext == ".md" and not meta:
                raw = [
                    (rel, r)
                    for b in blocks
                    if not b["in_references"]
                    for r in markdown(b["text"])
                ]
            if raw and not meta:
                if role == "scientific_source":
                    asset["role"] = "historical_data_table"
                for n, rows in raw:
                    table(asset, n, rows)
        except Exception as e:
            faults.append(rel + ":" + str(e)[:160])
    if not tables and not any("empty_table" in x for x in faults):
        ca = next(r for r in assets if r["relpath"] == a.case.relative_to(i).as_posix())
        for n, rows in json_tables(case, explicit=True):
            table(ca, n, rows)
    if not task.is_file():
        faults.append("missing task")
    write(w / "snapshot_manifest.json", manifest)
    write_lines(w / "context_chunks.jsonl", cc)
    inv = dict(
        input=str(i),
        case=str(a.case),
        output=str(o),
        case_id=cid,
        case_sha256=sha(a.case),
        task_sha256=sha(task)
        if task.is_file() and task.stat().st_mode & 0o444
        else None,
        manifest_sha256=digest(manifest),
        chunks_sha256=sha(w / "context_chunks.jsonl"),
        assets=assets,
        tables=tables,
        blocking_issues=faults,
        advisory_issues=notes,
        pilot_tables_summary=[
            {k: v for k, v in t.items() if k != "rows"} for t in tables
        ],
        candidate_plan_requirements=dict(
            count=case.get("candidate_count") or 3,
            seeds=[a["asset_id"] for a in assets if a["role"] == "candidate_plan_seed"],
        ),
    )
    for k, pat in [
        ("objectives_and_responses", "目标|优化|收率|响应|yield|objective|response"),
        (
            "parameter_bounds_clues",
            "量程|限|安全|材料|步长|range|threshold|limit|[<>≤≥]|°C|MPa",
        ),
        ("budget_and_pricing_clues", "预算|费|单价|槽位|budget|price|cost|slot|rate"),
    ]:
        inv[k] = [
            b for b in cc if not b["in_references"] and re.search(pat, b["text"], re.I)
        ]
    write(w / "experiment_inventory.json", inv)
    write(
        w / "inventory_digest.md",
        "\n".join(
            map(
                dump,
                [
                    faults,
                    inv["candidate_plan_requirements"],
                    *inv["pilot_tables_summary"],
                    *assets,
                ],
            )
        )[:1500],
    )
    trace(w, "experiment_inventory", manifest, inv)
    print("assets", len(assets), "tables", len(tables), "limits", len(faults))


if __name__ == "__main__":
    run(main)
