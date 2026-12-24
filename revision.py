"""Link original revision notes to related pages in the chapter body."""

from collections import Counter, defaultdict
from pathlib import Path
import re, math, json
from textbooks import catalogue, connect, STATE, words


def index(db):
    root = Path(__file__).parent
    topics = (root / "topics.txt").read_text(encoding="utf8").splitlines()
    examples = {
        int(row[0]): row[1:]
        for row in (
            line.split("|")
            for line in (root / "teaching.txt").read_text(encoding="utf8").splitlines()
        )
    }
    entries = {}
    for line in (
        Path(__file__).with_name("revision.txt").read_text(encoding="utf8").splitlines()
    ):
        cid, *points = line.split("|")
        assert int(cid) not in entries and len(points) == 4
        entries[int(cid)] = points
    chapters = {c["chapter_id"]: c for c in catalogue(db)}
    assert chapters.keys() == entries.keys()
    rows = []
    for cid, points in entries.items():
        pages = defaultdict(str)
        for page, body in db.execute(
            "select page,body from passages where cid=? order by page,rowid", (cid,)
        ):
            part = re.split(r"\b(?:SUMMARY|EXERCISES|POINTS TO PONDER)\b", body)[0]
            pages[page] += " " + part
            if part != body:
                break
        terms = {p: Counter(w.rstrip("s") for w in words(s)) for p, s in pages.items()}
        freq = Counter(w for counts in terms.values() for w in counts)
        refs = []
        content = ["## " + chapters[cid]["chapter_name"]]
        for i, point in enumerate(points):
            keys = {w.rstrip("s") for w in words(point)}

            def score(p):
                return sum(
                    math.log(1 + len(pages) / freq[w]) * min(terms[p][w], 3) ** 0.5
                    for w in keys & terms[p].keys()
                )

            p = max(terms, key=score)
            assert score(p) > 0, (cid, i)
            label = topics[cid - 1].split("|")[i]
            content.append(f"### {label}\n\n{point}")
            refs.append(f"[{label} · p. {p}](/source/{cid}#page={p})")
        prompt, explain, question, answer = examples[cid]
        original = db.execute(
            "select summary_data from summaries where chapter_id=?", (cid,)
        ).fetchone()[0]
        original = (
            re.sub(r"\(pp?\.\s*[\d,\s–\-]+\)", "", original).replace(" .", ".").strip()
        )
        if cid == 36:
            original = "Pressure measures normal force per area. A fluid at rest pushes perpendicular to every surface it touches. A column of height h adds weight per area equal to density times g times h. This explains why holes lower down a tank release faster jets. Along a streamline a liquid can also exchange pressure energy, kinetic energy and gravitational potential energy. Viscosity converts some mechanical energy into heat, limiting the ideal-flow approximation."
        if cid == 64:
            original = "In a bond-line drawing each unlabelled end or vertex represents carbon. Supply enough implied hydrogens for carbon to have valence four. A terminal carbon joined by one single bond and bearing no other substituent is CH₃. A vertex joined by two single bonds is CH₂. Label heteroatoms explicitly. Count the carbon skeleton before choosing the parent chain and locating branches."
        if cid == 47:
            original = "A source charge changes the space around it. A test charge placed there experiences a force. Dividing this force by the signed test charge gives the electric field, a property of the sources. A positive test charge accelerates along the field and a negative one in the opposite direction. Field lines indicate direction by their tangent and relative strength by their density. They cannot cross because the field at a point has a unique direction."
        if cid in (3, 70):
            content = [
                (root / ("plant.md" if cid == 3 else "solutions.md"))
                .read_text(encoding="utf8")
                .strip()
            ]
        elif len(original.split()) >= 300:
            original = re.sub(
                r"^\s*#*\s*\*{0,2}"
                + re.escape(chapters[cid]["chapter_name"])
                + r"[^\n]*\n",
                "",
                original,
                flags=re.I,
            )
            body = re.sub(
                r"(?im)^.*(?:all statements are taken|word count|approximate word count).*?$",
                "",
                original,
            )
            content = [
                f"## {chapters[cid]['chapter_name']}",
                body,
                "## Revision outline",
                *content[1:],
            ]
        else:
            content.insert(
                1,
                re.sub(
                    r"(?i)This chapter (?:introduces|covers|discusses).*?\.\s*",
                    "",
                    original,
                ),
            )
        content.insert(1, f"### {prompt}\n\n{explain}")
        content.extend(
            [
                f"### Check your understanding\n\n**{question}**\n\n{answer}",
                "### Find it in NCERT\n\n" + " · ".join(refs),
            ]
        )
        cards = [dict(front=prompt, back=explain), dict(front=question, back=answer)]
        for label, point in zip(topics[cid - 1].split("|"), points, strict=True):
            cards.append(dict(front=f"{label} — what should you remember?", back=point))
        rows.append((cid, "\n\n".join(content), json.dumps(cards)))
    with db:
        db.execute(
            "create table if not exists teaching_cards(cid integer primary key, items text not null)"
        )
        db.executemany(
            "insert or replace into teaching_cards values(?,?)",
            [(c, k) for c, m, k in rows],
        )
    with db:
        db.execute(
            "create table if not exists revision(cid integer primary key,markdown text not null)"
        )
        db.executemany(
            "insert or replace into revision values(?,?)", [(c, m) for c, m, k in rows]
        )
    return len(rows)


if __name__ == "__main__":
    print(index(connect()), "chapters")
