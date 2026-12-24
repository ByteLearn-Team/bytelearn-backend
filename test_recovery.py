"""Run directly. Use an isolated copy, never a real student account."""

import os, sqlite3, secrets
from pathlib import Path


def test_flows():
    from fastapi.testclient import TestClient
    import accounts
    from local_app import app
    from textbooks import connect, catalogue, build
    import study

    a = TestClient(app)
    db = connect()
    codes = {}
    accounts.deliver = lambda email, code, purpose: codes.update({email: code})

    def ok(res):
        assert res.is_success, (res.request.url, res.status_code, res.text[:240])
        return res.json()

    email = "learner@example.org"
    pw = "TestOnly123!"

    def post(path, **data):
        return a.post("/" + path, json=dict(email=email, **data))

    assert a.get("/students").status_code == 401
    ok(post("register", name="Test Learner", password_hash=pw))
    assert (
        post(
            "verify_otp", otp="123456" if codes[email] != "123456" else "111111"
        ).status_code
        == 400
    )
    ok(post("verify_otp", otp=codes[email]))
    assert post("verify_otp", otp=codes[email]).status_code == 400
    uid = ok(post("login", password=pw))["student_id"]
    assert a.get(f"/students/{uid + 1}/statistics").status_code == 403
    assert a.put(f"/students/{uid + 1}", json={"name": "Bad"}).status_code == 403
    ok(a.put(f"/students/{uid}", json={"name": "Changed"}))
    assert ok(a.get("/students"))[0]["name"] == "Changed"
    ok(post("forgot_password"))
    assert post("reset_password", new_password=pw).status_code == 400
    ok(post("verify_reset_otp", otp=codes[email]))
    ok(post("reset_password", new_password=pw + "2"))
    assert a.get("/students").status_code == 401
    assert post("login", password=pw).status_code == 401
    ok(post("login", password=pw + "2"))
    print(
        "PASS signup, OTP reuse, login, profile, isolation, reset, session revocation"
    )
    chapters = ok(a.get("/chapters"))
    assert len(chapters) == len(list(catalogue(db)))
    for ch in chapters:
        cid = ch["chapter_id"]
        for path in ("summaries", "flashcards"):
            rows = ok(a.get("/" + path, params={"chapter_id": cid}))
            assert rows and all(r["chapter_id"] == cid for r in rows)
        quiz = study.generate(study.Quiz(chapter_id=cid), uid=uid, db=db)
        assert len({x["question"] for x in quiz["quiz"]}) == 10
        for x in quiz["quiz"]:
            assert (
                x["chapter_id"] == cid and len(set(x["options"])) == 4 and x["page"] > 0
            )
        db.execute("delete from limits where bucket=?", ("quiz" + str(uid),))
        db.commit()
    print("PASS", len(chapters), "chapter summaries, flashcards and quizzes")
    for cid, question, source, keyword in [
        (3, "whats powerhouse of cell", 8, "mitochondria"),
        (3, "whats is biology", 1, "biology"),
        (3, "why does plant have green color", 11, "pigment"),
        (3, "whats phytoplanktons", 31, "phytoplankton"),
        (20, "whats flowers", 5, "shoot"),
    ]:
        result = ok(a.post("/ask-doubt", json=dict(chapter_id=cid, question=question)))
        assert (
            source in {x["chapter_id"] for x in result["sources"]}
            and keyword in result["answer"].lower()
        ), question
    print("PASS related chapter retrieval")
    for cid, q in [
        (1, "What is taxonomy?"),
        (47, "electric charge"),
        (64, "tetravalence of carbon"),
        (70, "Raoult’s law"),
        (1, "quantum chromodynamics"),
    ]:
        r = ok(a.post("/ask-doubt", json=dict(question=q, chapter_id=cid)))
        print(cid, r["answer"][:105])
        assert bool(r["sources"]) == ("quantum" not in q)
        assert all(
            x["chapter_id"]
            in {
                c["chapter_id"]
                for c in chapters
                if c["subject_name"]
                == next(z["subject_name"] for z in chapters if z["chapter_id"] == cid)
            }
            for x in r["sources"]
        )
    for subject in ok(a.get("/subjects")):
        ids = [
            ch["chapter_id"]
            for ch in chapters
            if ch["subject_id"] == subject["subject_id"]
        ]
        quiz = ok(
            a.post("/generate_mock_test", json=dict(chapter_ids=ids, num_questions=20))
        )
        assert all(x["chapter_id"] in ids for x in quiz["quiz"])
        result = dict(
            ticket=quiz["ticket"],
            student_id=uid,
            user_answers=["ABCD".index(x["correct_answer"]) for x in quiz["quiz"]],
            total_time_seconds=80,
        )
        assert ok(a.post("/save_quiz_result", json=result))["score"] == 100
        assert a.post("/save_quiz_result", json=result).status_code == 409
    quiz = ok(a.post("/generate_quiz", json=dict(chapter_id=1)))
    ok(
        a.post(
            "/save_quiz_result",
            json=dict(
                ticket=quiz["ticket"],
                student_id=uid,
                user_answers=[None] * 10,
                total_time_seconds=15,
            ),
        )
    )
    stats = ok(a.get(f"/students/{uid}/statistics"))
    assert stats["performance"]["quizzes_completed"] == 7
    print("PASS 6 mock groups, server scoring, replay protection, stats")
    ok(a.post("/logout"))
    assert a.get("/students").status_code == 401

    def counts():
        return [
            db.execute("select count(*) from " + t).fetchone()[0]
            for t in ("passages", "highlights", "summaries", "flashcards", "ncert")
        ]

    before = counts()
    build(db)
    assert before == counts()
    print("PASS repeat import", before)
    db.close()


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / ".local"
    os.environ["BYTLEARN_TEST"] = "1"
    os.environ["BYTLEARN_DB"] = str(root / ("test-" + secrets.token_hex(4) + ".sqlite"))
    with (
        sqlite3.connect(root / "bytlearn.sqlite") as source,
        sqlite3.connect(os.environ["BYTLEARN_DB"]) as dest,
    ):
        source.backup(dest)
    dest.close()
    source.close()
    try:
        test_flows()
    finally:
        import database

        database.engine.dispose()
        import gc

        gc.collect()
        Path(os.environ["BYTLEARN_DB"]).unlink(missing_ok=True)
