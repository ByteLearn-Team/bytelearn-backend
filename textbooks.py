import models  # noqa: F401 - registers the existing ORM tables

"""Rebuild only derived chapter data, preserving the imported NCERT and study records."""

import csv, gzip, hashlib, json, re, sqlite3, unicodedata
from collections import Counter
import pymupdf
from database import Base, engine, ROOT, STATE, DB


def connect():
    db = sqlite3.connect(DB, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=on")
    return db


def init(db):
    Base.metadata.create_all(engine)
    db.executescript("""
    pragma journal_mode=wal;
    create table if not exists editions(cid integer primary key, path text unique, digest text, report text);
    create table if not exists passages(cid integer, page integer, section text, body text, vector blob);
    create index if not exists scopes on passages(cid,section);
    create table if not exists highlights(cid integer,page integer,section text,sentence text,term text,unique(cid,sentence));
    """)
    csv.field_size_limit(20000000)
    with db:
        for t in (
            "classes",
            "subjects",
            "chapters",
            "summaries",
            "flashcards",
            "ncert",
        ):
            f = ROOT / ".backup" / (t + ".jsonl.gz")
            if not f.exists() and db.execute("select count(*) from " + t).fetchone()[0]:
                continue
            with gzip.open(f, "rt", encoding="utf8") as stream:
                records = [
                    json.loads(x[0]) for x in csv.reader(stream, quotechar=chr(1))
                ]
            keys = records[0].keys()
            assert set(keys) <= set(Base.metadata.tables[t].columns.keys())
            db.executemany(
                f"insert into {t} ({','.join(keys)}) values ({','.join(':' + k for k in keys)}) on conflict do nothing",
                records,
            )
            for r in records:
                key = next(iter(Base.metadata.tables[t].primary_key.columns)).name
                if (
                    dict(
                        db.execute(
                            f"select * from {t} where {key}=?", (r[key],)
                        ).fetchone()
                    )
                    != r
                ):
                    raise ValueError(
                        f"Existing {t} row differs from snapshot: {r[key]}"
                    )


def catalogue(db):
    return db.execute("""select chapter_id,chapter_number,chapter_name,subject_id,subject_name,class_id,class_name
    from chapters join subjects using(subject_id) join classes using(class_id)
    order by class_id,subject_id,chapter_number""").fetchall()


def sources(db):
    for subject in db.execute("select * from subjects join classes using(class_id)"):
        folder = ROOT / "Subjects" / subject["subject_name"] / subject["class_name"]
        files = sorted(folder.rglob("*[0-9][0-9].pdf"), key=lambda f: f.name)
        chapters = [
            x for x in catalogue(db) if x["subject_id"] == subject["subject_id"]
        ]
        for i, (ch, f) in enumerate(zip(chapters, files, strict=True), 1):
            assert i == ch["chapter_number"] and int(f.stem[-2:]) == sum(
                x.stem[:-2] == f.stem[:-2] for x in files[:i]
            ), f
            yield ch, f


def clean(s):
    return " ".join(
        unicodedata.normalize("NFC", s)
        .replace("ﬁ", "fi")
        .replace("ﬂ", "fl")
        .replace("\xad", "")
        .split()
    )


STOP = set(
    """about above according after again almost along already another around because before between called cannot chapter consider different during example examples figure first following given greater hence however important increase instead large lower number often other present question result second shown since small sometimes such these their there therefore those through under using values various which where while would known means certain occurs similar rather being should also corresponding defined further respectively obtained without system always generally together contain depends""".split()
)


def words(text):
    return [x for x in re.findall(r"[a-zA-Z]{5,}", text.lower()) if x not in STOP]


def extract(ch, f):
    n = ch["chapter_number"]
    section = "Introduction"
    pages = []
    flags = []
    sections = set()
    with pymupdf.open(f) as doc:
        for num, page in enumerate(doc, 1):
            text = page.get_text()
            if len(text.strip()) < 80 or re.search("[\x00-\x08\x0b-\x1f\ufffd]", text):
                flags.append(num)
            buf = ""
            for raw in text.split("\n"):
                # NCERT kech202 has a shifted custom font in the prose spans.
                if (
                    f.stem == "kech202"
                    and re.search(r"[D-Z\\\[\]]{3,}", raw)
                    and not re.search("[a-z]{2,}", raw)
                ):
                    raw = "".join(
                        chr(ord(a) + 29)
                        if 3 <= ord(a) <= 93 and a != " "
                        else a.upper()
                        if a.islower()
                        else a
                        for a in raw
                    )
                line = clean(raw)
                if (
                    not line
                    or line.isdigit()
                    or re.match("Reprint|^Physics$|^Chemistry$|^Biology$", line, re.I)
                ):
                    continue
                match = re.match(
                    rf"^({n}\.\d{{1,2}})(?:\s+([A-Z][^=]{{2,72}}))?$", line
                )
                if match and int(match[1].split(".")[1]) <= 35:
                    if buf:
                        pages.append((num, section, buf))
                        buf = ""
                    section = match[1]
                    sections.add(section)
                if re.search("[\x00-\x08\x0b-\x1f\ufffd]", line):
                    continue
                if len(buf) + len(line) > 750 and buf.endswith((".", "?", "!")):
                    pages.append((num, section, buf))
                    buf = ""
                buf = buf + " " + line if buf else line
            if buf:
                pages.append((num, section, buf))
        total = len(doc)
    freq = Counter(x for _, _, p in pages for x in words(p))
    selected = []
    used = set()
    for page, sec, body in pages:
        choices = []
        for s in re.split(r"(?<=[.?!])\s+(?=[A-Z])", body):
            if not (55 <= len(s) <= 260 and s.endswith(".") and s[0].isupper()):
                continue
            if re.search(
                r"[\x00-\x1f�]|[A-Z]{4}|(?:\b[A-Za-z] ){4}|Fig\.|Table |Example |Exercise |[?=]|^(?:This|These|It |They |We |As |Thus|Here |In Fig|Let |You |What |Find |Calculate |Hence|Now |However|Such )",
                s,
            ):
                continue
            if s.count("(") != s.count(")") or len(words(s)) < 3:
                continue
            terms = [
                x
                for x in words(s)
                if freq[x] >= 2 and x not in used and s.lower().count(x) == 1
            ]
            if not terms:
                continue
            term = max(terms, key=lambda x: freq[x] * len(x))
            score = sum(min(freq[x], 20) for x in set(words(s))) / len(s) ** 0.5
            if re.search(r"\b(is|are|called|defined|refers|consists|means)\b", s):
                score *= 1.7
            choices.append((score, s, term))
        if choices:
            _, sentence, term = max(choices)
            if sentence in used:
                continue
            used.update((term, sentence))
            selected.append((page, sec, sentence, term))
    return (
        pages,
        selected,
        dict(
            pages=total,
            sections=sorted(sections),
            review_pages=flags,
            pages_with_text=len({p for p, _, _ in pages}),
            sections_without_highlights=sorted(sections - {x[1] for x in selected}),
        ),
    )


def validate_notes(db, row):
    cid = row["chapter_id"]
    candidates = db.execute(
        "select rowid,section,sentence,term from highlights where cid=?", (cid,)
    ).fetchall()
    exclude = [
        (r[0],)
        for r in candidates
        if re.search(
            r"[\ue000-\uf8ff]|^(?:Prove|Show|Derive|Explain|Compare|Determine|Draw|Give|Discuss|Write|Describe|State|Obtain|Consider)\b",
            r[2],
        )
        or r[2].casefold().startswith(row["chapter_name"].casefold() + " ")
        or not re.search(r"\b" + re.escape(r[3]) + r"\b", r[2], re.I)
    ]
    with db:
        db.executemany("delete from highlights where rowid=?", exclude)
        sections = [
            x[0]
            for x in db.execute("select section from highlights where cid=?", (cid,))
        ]
        row.update(
            highlights=len(sections),
            generated_cards=len(sections) if row["subject_name"] != "Biology" else 0,
            sections_without_highlights=sorted(set(row["sections"]) - set(sections)),
            status="local practice only",
            review_required=True,
        )
        db.execute("update editions set report=? where cid=?", (json.dumps(row), cid))


def build(db):
    init(db)
    report = []
    for ch, f in sources(db):
        cid = ch["chapter_id"]
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        old = db.execute(
            "select report from editions where cid=? and digest=?",
            (cid, ("v2:" if f.stem == "kech202" else "v1:") + digest),
        ).fetchone()
        if old:
            report.append(json.loads(old[0]))
            continue
        pages, notes, details = extract(ch, f)
        assert pages and all(
            s in body
            for p, sec, s, t in notes
            for body in [next(b for a, z, b in pages if a == p and sec == z and s in b)]
        )
        counts = {
            t: db.execute(
                "select count(*) from " + t + " where chapter_id=?", (cid,)
            ).fetchone()[0]
            for t in ("summaries", "flashcards", "ncert")
        }
        row = dict(
            ch,
            **details,
            **counts,
            pdf=f.name,
            sha256=digest,
            chunks=len(pages),
            highlights=len(notes),
            generated_cards=len(notes) if ch["subject_name"] != "Biology" else 0,
        )
        with db:
            for table in ("passages", "highlights"):
                db.execute("delete from " + table + " where cid=?", (cid,))
            db.executemany(
                "insert into passages values(?,?,?,?,null)", [(cid, *r) for r in pages]
            )
            db.executemany(
                "insert into highlights values(?,?,?,?,?)", [(cid, *r) for r in notes]
            )
            db.execute(
                "insert or replace into editions values(?,?,?,?)",
                (
                    cid,
                    str(f.relative_to(ROOT / "Subjects")),
                    ("v2:" if f.stem == "kech202" else "v1:") + digest,
                    json.dumps(row),
                ),
            )
        report.append(row)
        print(cid, f.name, len(pages), len(notes), flush=True)
    for r in report:
        validate_notes(db, r)
        r["embeddings"] = db.execute(
            "select count(vector) from passages where cid=?", (r["chapter_id"],)
        ).fetchone()[0]
    (STATE / "coverage.json").write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    build(connect())
