import os
import ssl
import urllib.parse as urlparse
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent
ROOT = BACKEND_DIR.parent.parent if len(BACKEND_DIR.parents) >= 2 else BACKEND_DIR
STATE = ROOT / ".local"

load_dotenv(BACKEND_DIR / ".env")
if (STATE / "settings.env").exists():
    load_dotenv(STATE / "settings.env", override=False)


def _normalize_pg_url(raw_url: str) -> str:
    parsed = urlparse.urlsplit(raw_url.strip())
    scheme = parsed.scheme.lower()
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+pg8000"
    elif scheme.startswith("postgresql+"):
        scheme = "postgresql+pg8000"
    # pg8000 receives SSL configuration through connect_args, not sslmode query param.
    query_pairs = [
        (k, v)
        for k, v in urlparse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in ("sslmode", "sslrootcert", "channel_binding")
    ]
    return urlparse.urlunsplit(
        (scheme, parsed.netloc, parsed.path, urlparse.urlencode(query_pairs), "")
    )


def _build_ssl_context() -> ssl.SSLContext:
    ca_pem = os.getenv("DATABASE_CA_PEM", "").strip()
    if ca_pem:
        # Support single-line env values where newlines are escaped as \n
        pem_text = ca_pem.replace("\\n", "\n")
        return ssl.create_default_context(cadata=pem_text)

    ca_candidates = [
        os.getenv("AIVEN_CA", "").strip(),
        os.getenv("DATABASE_CA_FILE", "").strip(),
        "/etc/secrets/ca.pem",
        str(STATE / "target.pem"),
        str(BACKEND_DIR / "certs" / "ca.pem"),
    ]
    for candidate in ca_candidates:
        if candidate and Path(candidate).is_file():
            return ssl.create_default_context(cafile=candidate)

    return ssl.create_default_context()


def _resolve_database() -> tuple[str, dict]:
    raw_url = (
        os.getenv("DATABASE_URL")
        or os.getenv("TARGET_DATABASE_URL")
        or os.getenv("POSTGRES_URL")
        or ""
    ).strip()

    if not raw_url and os.getenv("VECTOR_DB_HOST") and os.getenv("VECTOR_DB_PASSWORD"):
        user = urlparse.quote(os.getenv("VECTOR_DB_USER", "avnadmin"), safe="")
        pw = urlparse.quote(os.getenv("VECTOR_DB_PASSWORD", ""), safe="")
        host = os.getenv("VECTOR_DB_HOST", "")
        port = os.getenv("VECTOR_DB_PORT", "5432")
        name = os.getenv("VECTOR_DB_NAME", "defaultdb")
        raw_url = f"postgresql://{user}:{pw}@{host}:{port}/{name}"

    if raw_url.startswith(("postgres://", "postgresql://", "postgresql+")):
        pg_url = _normalize_pg_url(raw_url)
        connect_args = {"ssl_context": _build_ssl_context(), "timeout": 20}
        return pg_url, connect_args

    if raw_url.startswith("sqlite:"):
        return raw_url, {"timeout": 15, "check_same_thread": False}

    # Never silently fall back to an empty local SQLite file on Render/production.
    if os.getenv("RENDER") or os.getenv("BYTLEARN_ENV") == "production":
        raise RuntimeError(
            "DATABASE_URL is required in production. Set DATABASE_URL to your Aiven PostgreSQL URI."
        )

    STATE.mkdir(exist_ok=True, parents=True)
    db_path = Path(os.getenv("BYTLEARN_DB", STATE / "bytlearn.sqlite")).resolve()
    return "sqlite:///" + db_path.as_posix(), {
        "timeout": 15,
        "check_same_thread": False,
    }


DATABASE_URL, _connect_args = _resolve_database()
IS_POSTGRES = DATABASE_URL.startswith("postgresql")

_engine_kwargs = {"connect_args": _connect_args, "pool_pre_ping": False}
if IS_POSTGRES:
    _engine_kwargs.update(pool_recycle=120, pool_size=5, max_overflow=5)

engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
