"""Offline distribution checks and disposable input probes."""

from experiment_context_inventory import *
import py_compile
from unittest.mock import patch


def github(root, strict):
    p = root / "GITHUB_URL.txt"
    if p.is_file():
        ls = p.read_text().splitlines()
        require(
            1 <= len(ls) <= 2
            and re.fullmatch(
                r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+(?:/[^\s]*)?",
                ls[0],
            ),
            "invalid repository address",
        )
        if len(ls) == 2:
            safe(ls[1])
    else:
        require(not strict, "missing GITHUB_URL.txt")


def package(root, d, strict=False):
    github(root, strict)
    paths = list(root.rglob("*"))
    files = [f for f in paths if f.is_file()]
    require(
        len(files) == 35 + int((root / "GITHUB_URL.txt").is_file()), "package count"
    )
    require(sum(f.stat().st_size for f in files) <= 2000000, "size")
    for f in paths:
        require(
            not f.is_symlink() and f.name not in (".git", "__pycache__", ".DS_Store"),
            "unsafe entry",
        )
        require(
            stat.S_IMODE(f.stat().st_mode) == (0o755 if f.is_dir() else 0o644),
            "mode " + str(f),
        )
    for j, f in enumerate(files):
        require(
            f.stat().st_size <= 500000
            and (
                f.suffix in (".py", ".md", ".json", ".csv", ".tsv", ".yaml", ".txt")
                or f.name == "LICENSE"
            ),
            "bad format",
        )
        text = f.read_bytes().decode("utf8")
        require(
            all(
                k not in text
                for k in ("\x00", "/Use" + "rs/", "/ho" + "me/", "C" + ":" + chr(92))
            )
            and not re.search(
                r'(?:sk-|ghp_|github_pat_)[a-zA-Z0-9_-]{18,}|BEGIN [A-Z ]*PRIVATE KEY|(?:api_key|password)\s*=\s*["\x27][^"\x27]{8}',
                text,
                re.I,
            ),
            "sensitive content " + str(f),
        )
        if f.suffix == ".py":
            py_compile.compile(str(f), cfile=str(d / (str(j) + ".bin")), doraise=True)
        if f.suffix in (".json", ".yaml"):
            load(f)
    skill = (root / "SKILL.md").read_text()
    sub = (root / "SUBMISSION.md").read_text()
    require(
        175 <= len(skill.splitlines()) <= 195
        and tokens(skill) < 3000
        and skill.startswith(
            "---\nname: constrained-experimental-parameter-optimization\ndescription: "
        ),
        "skill " + str(tokens(skill)),
    )
    require(
        50 <= len(sub.splitlines()) <= 70
        and re.findall("^## .*", sub, re.M) == ["## 好任务", "## 好作品", "## 好效果"],
        "description",
    )


def make_inputs(i):
    with zipfile.ZipFile(i / "probe.xlsx", "w") as z:
        z.writestr(
            "xl/styles.xml",
            '<styleSheet><numFmts><numFmt numFmtId="171" formatCode="[Red]0.00"/></numFmts><cellXfs><xf numFmtId="171"/><xf numFmtId="14"/></cellXfs></styleSheet>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            "<worksheet><sheetData><row>"
            + "".join('<c t="str"><v>' + c + "</v></c>" for c in "abcde")
            + '</row><row><c><v>42</v></c><c s="1" t="str"><v>41</v></c><c s="1" t="e"><v>#N/A</v></c><c t="s"><v/></c><c s="1"><v>45000</v></c></row></sheetData></worksheet>',
        )
    db = sqlite3.connect(i / "probe.sqlite")
    try:
        db.executescript(
            "create table a(n TEXT);insert into a values ('3'),('Na');create table empty(n int);"
        )
    finally:
        db.close()


def pdf_fixture(encrypted=False, scan=False):
    stream = b"BT /F1 10 Tf 1 0 0 1 10 20 Tm (temperature and pressure limits are synthetic 120 C) Tj ET"
    stream = base64.a85encode(zlib.compress(stream)) + b"~>"
    extra = b""
    if encrypted:
        owner = b"Z" * 32
        fid = b"A" * 16
        key = md5(PAD + owner + (-4).to_bytes(4, "little", signed=True) + fid)[:5]
        user = rc4(key, PAD)
        stream = decrypt_stream(key, 2, 0, stream, len(stream))
        extra = (
            b"3 0 obj << /R 2 /Filter /Standard /P -4 /O <"
            + owner.hex().encode()
            + b"> /U <"
            + user.hex().encode()
            + b"> >> endobj\ntrailer << /Encrypt 3 0 R /ID [<"
            + fid.hex().encode()
            + b"><00>] >>"
        )
    return (
        b"%PDF-1.4\n1 0 obj << /Type /Page /Contents 2 0 R >> endobj\n2 0 obj << "
        + (b"/Subtype /Image " if scan else b"")
        + b"/Length "
        + str(len(stream)).encode()
        + b" /Filter [/ASCII85Decode /FlateDecode] >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n"
        + extra
        + b"\n%%EOF"
        + b" " * 1500
    )


def pdf_checks(d):
    path = d / "probe.pdf"
    for enc in (False, True):
        write(path, pdf_fixture(enc))
        r = extract_pdf(path, True)
        require("120 C" in str(r["pages"]), "ASCII85 " + str(r))
    with (
        patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                [], 0, b"readable material tolerance data here (cid:12)"
            ),
        ),
        patch("common.parse_pdf", side_effect=ValueError("unsupported")),
    ):
        r = extract_pdf(path)
        require(
            "partial_glyph_loss" in r["issues"] and len(r["attempts"]) == 5,
            "encrypted fallback",
        )
    write(path, pdf_fixture(scan=True))
    require(extract_pdf(path, True)["status"] == "unextractable_scan_layer", "scan")


def probes(d):
    i = mkdir(d / "input")
    w = d / "work"
    o = d / "output"
    write(i / "case.json", dict(case_id="test", resources=[{"x": 1}]))
    write(i / "task.md", "|note|x|\n|---|---|\n|a|x|")
    write(
        i / "spec.md",
        "~~~\nrange 12\n~~~\nReferences\nMethods: Elsevier 2000.\nAppendix A\nlimit",
    )
    make_inputs(i)
    pdf_checks(d)
    f = i / "hidden"
    write(f, "data")
    alias = d / "alias"
    alias.symlink_to(d, target_is_directory=True)
    try:
        f.chmod(0)
        cmd = [
            sys.executable,
            "-B",
            ROOT / "scripts/experiment_context_inventory.py",
            "--work",
            alias / "work",
            "--input",
            i,
            "--case",
            i / "case.json",
            "--output",
            o,
            "--stdlib-only",
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        v = load(w / "experiment_inventory.json")
        require(
            len(v["tables"]) == 2
            and v["tables"][1]["rows"][0]["d"] == ""
            and v["tables"][1]["rows"][0]["b"] == "41"
            and v["tables"][1]["rows"][0]["a"] == "42"
            and v["tables"][1]["rows"][0]["c"] == "#N/A",
            "xlsx",
        )
        require(
            "sqlite_text_numeric_mix" in str(v["advisory_issues"])
            and "file_unreadable" in str(v["blocking_issues"])
            and "task.md:empty_table" not in str(v),
            "inventory",
        )
        require(
            "range 12" in str(evidence(w))
            and "Elsevier" not in str(evidence(w))
            and "limit" in str(evidence(w)),
            "evidence",
        )
        require(
            stat.S_IMODE((o / "result.json").stat().st_mode) == 0o644
            and not missing("Na")
            and missing("NA"),
            "mode or Na",
        )
        subprocess.run(
            [
                sys.executable,
                "-B",
                ROOT / "scripts/optimization_search_and_planner.py",
                "--work",
                alias / "work",
                "--rollback-verify",
            ],
            check=True,
            capture_output=True,
        )
        (w / "escape").symlink_to(i, target_is_directory=True)
        require(
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    ROOT / "scripts/constraint_and_space_auditor.py",
                    "--work",
                    w,
                    "--spec",
                    w / "escape/case.json",
                ],
                capture_output=True,
            ).returncode
            == 2,
            "symlink",
        )
    finally:
        f.chmod(0o644)
        alias.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--strict-github", action="store_true")
    p.add_argument("--stdlib-only", action="store_true")
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as td:
        d = Path(td).resolve()
        package(ROOT, d, a.strict_github)
        probes(d)
    demos = []
    for mode in ([], ["--stdlib-only"]):
        r = subprocess.run(
            [sys.executable, "-B", ROOT / "examples/run_minimal_demo.py", *mode],
            text=True,
            capture_output=True,
            timeout=180,
        )
        require(not r.returncode, r.stderr + r.stdout)
        demos.append(json.loads(r.stdout))
    require(demos[0] == demos[1], "fingerprint drift")
    print(
        dump(
            dict(
                pass_gates=sum(r["gates"] for r in demos),
                fingerprints=demos[0]["fingerprints"],
                equal=True,
            )
        )
    )


if __name__ == "__main__":
    run(main)
