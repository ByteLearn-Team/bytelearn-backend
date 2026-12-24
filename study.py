import json, re, secrets, time, random, html, unicodedata
from datetime import datetime, timedelta
from collections import defaultdict
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import numpy as np
import groq_study
from accounts import database, current, limit
from textbooks import catalogue, ROOT, STOP
from encoder import encode

routes = APIRouter(dependencies=[Depends(current)])


def chapter(db, cid):
    for row in catalogue(db):
        if row["chapter_id"] == cid:
            return dict(row)
    raise HTTPException(404, "Chapter not found.")


@routes.get("/classes")
def classes(db=Depends(database)):
    return list(map(dict, db.execute("select * from classes")))


@routes.get("/subjects")
def subjects(db=Depends(database)):
    return list(map(dict, db.execute("select * from subjects")))


@routes.get("/chapters")
def chapters(db=Depends(database)):
    return list(map(dict, catalogue(db)))


@routes.get("/source/{cid}")
def source(cid: int, db=Depends(database)):
    row = db.execute("select path from editions where cid=?", (cid,)).fetchone()
    root = (ROOT / "Subjects").resolve()
    if not row or not (root / row[0]).resolve().is_relative_to(root):
        raise HTTPException(404)
    return FileResponse(root / row[0], media_type="application/pdf")


def ref(row):
    return f"NCERT · {row['chapter_name']} · PDF p. {row['page']}"


def highlights(db, cid):
    return [
        dict(x)
        for x in db.execute(
            """select h.*,c.chapter_name from highlights h join chapters c on c.chapter_id=h.cid
    where cid=? order by page,h.rowid""",
            (cid,),
        )
    ]


def display_notes(text):
    # Strip imported page markers before Markdown or KaTeX can render them as equations.
    text = text.split("### Find it in NCERT")[0]
    text = re.sub(
        r"(?i)[ \t]*\(?[ \t]*(?:\\?\[|\\\()?[ \t]*\*{0,2}\bpp?\.\s*\d+(?:\s*[-‐‑–—,]\s*\d+)*\*{0,2}[ \t]*(?:\\?\]|\\\))?[ \t]*\)?",
        "",
        text,
    )
    return re.sub(r"[ \t]+\.", ".", text).strip()


@routes.get("/summaries")
def summaries(chapter_id: int, db=Depends(database)):
    ch = chapter(db, chapter_id)
    rows = list(
        map(
            dict,
            db.execute("select * from summaries where chapter_id=?", (chapter_id,)),
        )
    )
    guide = db.execute(
        "select markdown from revision where cid=?", (chapter_id,)
    ).fetchone()
    if guide:
        for row in rows:
            row["original"] = True
        rows.insert(
            0, dict(chapter_id=chapter_id, summary_data=guide[0], original=False)
        )
    for row in rows:
        row["summary_data"] = display_notes(row["summary_data"])
    return rows


def blank(row):
    return re.sub(
        r"\b" + re.escape(row["term"]) + r"\b",
        "____",
        row["sentence"],
        count=1,
        flags=re.I,
    )


@routes.get("/flashcards")
def cards(chapter_id: int, db=Depends(database)):
    ch = chapter(db, chapter_id)
    rows = list(
        map(
            dict,
            db.execute("select * from flashcards where chapter_id=?", (chapter_id,)),
        )
    )
    prepared = db.execute(
        "select items from teaching_cards where cid=?", (chapter_id,)
    ).fetchone()
    deck = (
        [
            dict(chapter_id=chapter_id, flashcard_data=json.dumps(card))
            for card in json.loads(prepared[0])
        ]
        if prepared
        else []
    )
    for row in rows:
        item = json.loads(row["flashcard_data"])
        if ch["subject_name"] != "Biology" and (
            re.search(
                r"(?i)femur|this (unit|chapter)|example\?|what does solvent|ppm fluoride|properties of solutions are studied|correlated with|charge on a uniformly charged sphere",
                item["front"],
            )
            or re.search(
                r"(?i)forms shown|concept of organic reactions|as shown|see fig|this unit",
                item["back"],
            )
        ):
            continue
        deck.append(row)
    return deck


def terms(s):
    s = re.sub(r"\bcolo(u?)rs?\b", "colour", s, flags=re.I)
    s = re.sub(r"\bleaves\b", "leaf", s, flags=re.I)
    skip = STOP | set(
        "is it of in on as at by be an or if me my to us so am we he hi hey hello whats whys pls plz could would tell explain what when which how who why does did do the and for are can explain describe about please tell give define meaning with from this that its examples state calculate into through between have where will would".split()
    )
    return {
        w[:-1]
        if len(w) > 4 and w.endswith("s") and not w.endswith(("ss", "is", "us", "ics"))
        else w
        for w in re.findall(r"\w+", unicodedata.normalize("NFKC", s).lower())
        if len(w) > 1 and w not in skip
    }


def retrieve(db, cid, question, section=None):
    keys = terms(question)
    if not keys:
        return []
    candidates = list(
        db.execute(
            "select * from passages where cid=? and (? is null or section=?)",
            (cid, section, section),
        )
    )
    if not candidates:
        return []
    qvec = encode([question])[0]
    result = []
    for row in candidates:
        body = row["body"]
        match = len(keys & terms(body)) / len(keys)
        sim = (
            float(np.frombuffer(row["vector"], dtype="float32") @ qvec)
            if row["vector"]
            else 0
        )
        if match < 1 and (len(keys) <= 2 or match < 0.7 or sim < 0.42):
            continue
        for s in re.split(r"(?<=[.?!])\s+(?=[A-Z])", body):
            overlap = len(keys & terms(s)) / len(keys)
            if (
                re.match(
                    r"(?i)^(find out|list |discuss |describe |collect |observe |suggest |can you |how many |name |try to |activity |draw )",
                    s,
                )
                or overlap < (1 if len(keys) <= 2 else 0.7)
                or not 40 <= len(s) <= 550
                or not s.endswith(".")
                or re.search(r"[A-Z]{6}|[\ue000-\uf8ff]|�|(?:\b\w ){6}", s)
            ):
                continue
            result.append((overlap + sim * 0.6 + match * 0.3, dict(row, sentence=s)))
    unique = {}
    for _, r in sorted(result, key=lambda x: -x[0]):
        unique.setdefault(r["sentence"], r)
    return list(unique.values())[:6]


def evidence(db, ch, question, section=None):
    """Rank scoped NCERT paragraphs, retaining adjacent sentences for pronoun context."""
    keys = terms(question) - set(
        "look appear get make give cause reason seem really please usually".split()
    )
    if not keys:
        return []
    subject = ch["subject_name"]
    # An explicit subject definition may come from a different subject.
    for row in catalogue(db):
        if not section and keys == terms(row["subject_name"]):
            subject = row["subject_name"]
    vec = encode([question])[0]
    results = []
    for row in db.execute(
        """select p.cid,p.page,p.body,p.vector,c.chapter_name from passages p
      join chapters c on c.chapter_id=p.cid join subjects s on s.subject_id=c.subject_id
      where s.subject_name=? and (? is null or (p.cid=? and p.section=?))""",
        (subject, section, ch["chapter_id"], section),
    ):
        body = row["body"]
        if re.search(r"\b(?:EXERCISES|QUESTIONS)\b|\(a\).*\(b\)", body):
            continue
        sim = (
            float(np.frombuffer(row["vector"], dtype="float32") @ vec)
            if row["vector"]
            else 0
        )
        tokens = terms(body)
        joined = re.sub(r"[\s-]+", "", body.lower())
        hits = {k for k in keys if k in tokens or len(k) >= 7 and k in joined}
        coverage = len(hits) / len(keys)
        if not hits or (coverage < 1 and (sim < 0.4 or coverage < 0.5)):
            continue
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", body)
        for i, line in enumerate(sentences):
            if not 20 <= len(line) <= 550 or re.search(
                r"[\ue000-\uf8ff�]|\(a\)|^(find out|activity|collect |observe |draw |list |discuss )",
                line,
                re.I,
            ):
                continue
            norm = re.sub(r"[\s-]+", "", line.lower())
            overlap = sum(
                k in terms(line) or len(k) >= 7 and k in norm for k in hits
            ) / len(keys)
            if overlap < 0.4:
                continue
            defin = bool(
                re.search(
                    r"\b(is a|is the|are the|called|known as|refers to|defined as)\b",
                    line,
                    re.I,
                )
            )
            defines_query = len(keys) == 1 and any(
                re.search(
                    r"\b" + re.escape(k) + r"s? (is|are|means|refers)\b", line.lower()
                )
                for k in keys
            )
            score = (
                0.35 * defines_query
                + sim
                + 0.34 * overlap
                + 0.2 * coverage
                + 0.17 * defin
                + 0.07 * (row["cid"] == ch["chapter_id"])
                - 0.14 * line.endswith("?")
            )
            if re.search(r"^(They|It |These |This )", line) and i:
                line = sentences[i - 1] + " " + line
            results.append(
                (
                    score,
                    dict(
                        cid=row["cid"],
                        page=row["page"],
                        sentence=line,
                        chapter=row["chapter_name"],
                    ),
                )
            )
    ranked = sorted(results, key=lambda r: -r[0])
    if not ranked:
        return []
    selected = []
    for score, row in ranked:
        if score < ranked[0][0] - 0.42 or row in selected:
            continue
        if sum(x["cid"] == row["cid"] for x in selected) >= 3:
            continue
        selected.append(row)
        if len(selected) == 6:
            break
    return selected


class Doubt(BaseModel):
    chapter_id: int
    question: str = Field(min_length=2, max_length=600)
    section: str | None = None


@routes.post("/ask-doubt")
def ask(q: Doubt, uid=Depends(current), db=Depends(database)):
    limit(db, f"ask{uid}", 20, 60)
    ch = chapter(db, q.chapter_id)
    question = re.sub(r"\bwhat['’]?s\b", "what is", q.question.strip().lower()).strip(
        " ?!\\."
    )
    conversational = bool(
        re.fullmatch(
            r"(hi|hello|hey|hai|hiya)( there)?|(?:who|what) (?:are|r) (?:you|u)|what can (?:you|u) do|help|your name",
            question,
        )
    )
    rows = [] if conversational else evidence(db, ch, question, q.section)
    groq_study.status.set("")
    if conversational:
        answer = groq_study.introduction(db, q.question, ch["chapter_name"])
    else:
        answer, rows = groq_study.explanation(db, q.question, rows)
    if answer:
        mode = "Groq AI"
    elif not rows or groq_study.status.get() == "AI response not validated":
        return dict(
            answer="I couldn’t verify an answer from the textbook. Try adding a specific concept or chapter."
            if not conversational
            else "The assistant is unavailable right now.",
            sources=[],
            mode=groq_study.status.get() or "No matching text",
        )
    else:
        rows = [r for r in rows if not r["sentence"].endswith("?")][:1]
        mode = "NCERT excerpts · " + groq_study.status.get()
        answer = "\n\n".join(r["sentence"] for r in rows)
    sources = []
    for row in rows:
        link = dict(page=row["page"], chapter_id=row["cid"], chapter=row["chapter"])
        if link not in sources:
            sources.append(link)
    label = ""
    with db:
        did = db.execute(
            "insert into doubts(doubt_question,student_id,chapter_id,created_at) values(?,?,?,?)",
            (q.question, uid, q.chapter_id, datetime.now().isoformat()),
        ).lastrowid
        if answer:
            db.execute(
                "insert into responses(doubt_response,doubt_id,created_at) values(?,?,?)",
                (answer, did, datetime.now().isoformat()),
            )
    return dict(
        answer=answer
        or "I couldn’t find enough evidence in this NCERT chapter. Try a specific textbook term.",
        sources=sources,
        mode=mode,
        reference=label,
    )


class Quiz(BaseModel):
    chapter_id: int | None = None
    chapter_ids: list[int] = Field(default_factory=list, max_length=100)
    num_questions: int = Field(10, ge=1, le=90)
    class_type: str | None = None
    section: str | None = None
    topic: str | None = Field(None, max_length=200)


@routes.post("/generate_mock_test")
@routes.post("/generate_quiz")
def generate(q: Quiz, uid=Depends(current), db=Depends(database)):
    limit(db, f"quiz{uid}", 15, 60)
    ids = [q.chapter_id] if q.chapter_id else list(dict.fromkeys(q.chapter_ids))
    if not ids:
        raise HTTPException(400, "Select chapters.")
    chapters = [chapter(db, c) for c in ids]
    if len({r["class_id"] for r in chapters}) != 1 or any(
        q.class_type and q.class_type != "class" + r["class_name"].split()[-1]
        for r in chapters
    ):
        raise HTTPException(400, "Class mismatch.")
    # Track the underlying facts, even when Groq paraphrases the question.
    recent, last_chapter = {}, {}
    for age, (items,) in enumerate(
        db.execute(
            "select items from papers where uid=? order by rowid desc limit 20", (uid,)
        )
    ):
        for item in json.loads(items):
            if item.get("chapter_id") in ids:
                recent.setdefault(item["explanation"], age)
                last_chapter.setdefault(item["chapter_id"], age)
    by_subject = {c["chapter_id"]: c["subject_id"] for c in chapters}
    counts = defaultdict(int)
    pools = {}
    for cid in ids:
        rows = highlights(db, cid)
        matches = retrieve(db, cid, q.topic, q.section) if q.topic else []
        pages = {r["page"] for r in matches}
        eligible = [
            r
            for r in rows
            if (not q.section or r["section"] == q.section)
            and (
                not q.topic
                or r["page"] in pages
                and terms(q.topic) & terms(r["sentence"])
            )
        ]
        random.shuffle(eligible)

        # Prefer standalone definitions over figure references and filler words.
        def quality(r):
            text = r["sentence"]
            if r["term"] in {
                "presence",
                "effect",
                "fact",
                "example",
                "number",
                "though",
                "since",
                "taken",
                "above",
                "shown",
                "therefore",
                "because",
                "however",
                "would",
                "having",
                "which",
                "quite",
                "about",
                "other",
            }:
                return -2
            if re.search(
                r"\b(?:this|that|these|those|here|above|below|it|such|figure|they|thus|also)\b|[()]",
                text,
                re.I,
            ):
                return -1
            return int(
                bool(re.search(r"\b(?:is|are|means|called|refers)\b", text))
                and len(text) < 180
            )

        eligible.sort(
            key=lambda r: (
                recent.get(html.escape(r["sentence"] + " — " + ref(r)), 21),
                quality(r),
            )
        )
        pools[cid] = (eligible, {r["term"] for r in rows})
    quiz = []
    while len(quiz) < q.num_questions:
        ready = [cid for cid in ids if pools[cid][0]]
        if not ready:
            raise HTTPException(422, "Insufficient distinct NCERT evidence.")
        random.shuffle(ready)
        # Rotate chapters within each subject and interleave subjects for full-class mocks.
        ready.sort(key=lambda c: last_chapter.get(c, 21), reverse=True)
        while ready:
            cid = min(ready, key=lambda c: counts[by_subject[c]])
            ready.remove(cid)
            pool, vocab = pools[cid]
            r = pool.pop()
            candidates = [t for t in vocab if t not in r["sentence"].lower()]
            if len(candidates) < 3 or "____" not in blank(r):
                continue
            options = random.sample(candidates, 3) + [r["term"]]
            random.shuffle(options)
            counts[by_subject[cid]] += 1
            quiz.append(
                dict(
                    question="Complete the NCERT statement. " + html.escape(blank(r)),
                    options=options,
                    correct_answer="ABCD"[options.index(r["term"])],
                    explanation=html.escape(r["sentence"] + " — " + ref(r)),
                    chapter_name=r["chapter_name"],
                    chapter_id=cid,
                    page=r["page"],
                )
            )
            if len(quiz) == q.num_questions:
                break
    groq_study.status.set("")
    groq_study.improve(db, quiz)
    ticket = secrets.token_urlsafe(24)
    with db:
        db.execute(
            "delete from papers where expires<? and answers is null", (time.time(),)
        )
        db.execute(
            "insert into papers values(?,?,?,?,null)",
            (ticket, uid, time.time() + 14400, json.dumps(quiz)),
        )
    count = sum(item["question"].startswith("AI practice") for item in quiz)
    return dict(
        quiz=quiz,
        ticket=ticket,
        ai_count=count,
        mode=f"Groq AI {count}/{len(quiz)}"
        if count
        else "Groq AI 0/"
        + str(len(quiz))
        + " · NCERT practice · "
        + (groq_study.status.get() or "AI questions not validated"),
    )


class Result(BaseModel):
    ticket: str
    student_id: int
    user_answers: list[int | None]
    total_time_seconds: float = Field(ge=0, le=14400)


@routes.post("/save_quiz_result")
def save(data: Result, uid=Depends(current), db=Depends(database)):
    if data.student_id != uid:
        raise HTTPException(403)
    with db:
        db.execute("begin immediate")
        row = db.execute(
            "select items from papers where ticket=? and uid=? and answers is null and expires>?",
            (data.ticket, uid, time.time()),
        ).fetchone()
        if not row:
            raise HTTPException(409, "Unknown, expired or already submitted.")
        items = json.loads(row[0])
        if len(items) != len(data.user_answers) or any(
            a not in (None, 0, 1, 2, 3) for a in data.user_answers
        ):
            raise HTTPException(400, "Invalid answers.")
        groups = defaultdict(list)
        for item, a in zip(items, data.user_answers):
            groups[item["chapter_id"]].append(a == "ABCD".index(item["correct_answer"]))
        score = round(100 * sum(map(sum, groups.values())) / len(items), 2)
        now = datetime.now()
        cid = next(iter(groups)) if len(groups) == 1 else None
        attempt = db.execute(
            "select count(*)+1 from quizzes where student_id=? and chapter_id is ?",
            (uid, cid),
        ).fetchone()[0]
        qid = db.execute(
            "insert into quizzes(created_at,result_date,attempt_number,started_at,ended_at,score,chapter_id,student_id) values(?,?,?,?,?,?,?,?)",
            (
                now.isoformat(),
                now.isoformat(),
                attempt,
                (now - timedelta(seconds=data.total_time_seconds)).isoformat(),
                now.isoformat(),
                score,
                cid,
                uid,
            ),
        ).lastrowid
        for chapter_id, hits in groups.items():
            db.execute(
                "insert into progress(student_id,chapter_id,quiz_id,accuracy,avg_time) values(?,?,?,?,?)",
                (
                    uid,
                    chapter_id,
                    qid,
                    100 * sum(hits) / len(hits),
                    data.total_time_seconds / len(items),
                ),
            )
        db.execute(
            "update papers set answers=? where ticket=?",
            (json.dumps(data.user_answers), data.ticket),
        )
    return {"score": score, "quiz_id": qid}
