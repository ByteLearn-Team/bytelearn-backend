"""Read-only Aiven export. Excludes student accounts, authentication and history."""

import csv, gzip, os, ssl, tempfile
from contextlib import closing
from pathlib import Path
from dotenv import dotenv_values
import pg8000.native as pg
from database import ROOT

TABLES = ("classes", "subjects", "chapters", "summaries", "flashcards", "ncert")


def export(folder):
    env = {**dotenv_values(".env"), **os.environ}
    folder.mkdir(exist_ok=True, parents=True)
    if any((folder / (t + ".jsonl.gz")).exists() for t in TABLES):
        raise FileExistsError(
            "Existing snapshot protected. Choose a new export directory."
        )
    tls = ssl.create_default_context(cafile=env.get("AIVEN_CA", "certs/ca.pem"))
    with (
        tempfile.TemporaryDirectory(dir=folder) as tmp,
        closing(
            pg.Connection(
                env["VECTOR_DB_USER"],
                password=env["VECTOR_DB_PASSWORD"],
                host=env["VECTOR_DB_HOST"],
                port=int(env["VECTOR_DB_PORT"]),
                database=env["VECTOR_DB_NAME"],
                ssl_context=tls,
                timeout=20,
            )
        ) as db,
    ):
        db.run("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for t in TABLES:
            with gzip.open(
                Path(tmp) / (t + ".jsonl.gz"), "wt", encoding="utf8", newline=""
            ) as stream:
                writer = csv.writer(stream, quotechar=chr(1))
                rows = db.run("select row_to_json(r)::text from public." + t + " r")
                if not rows:
                    raise ValueError("Empty " + t)
                writer.writerows(rows)
                print(t, len(rows))
        db.run("ROLLBACK")
        for f in Path(tmp).iterdir():
            f.rename(folder / f.name)


if __name__ == "__main__":
    try:
        export(Path(os.environ.get("BYTLEARN_SNAPSHOT", ROOT / ".backup")))
    except Exception as exc:
        raise SystemExit(
            "Export stopped. Check snapshot directory, connection settings and CA. "
            + type(exc).__name__
        )
