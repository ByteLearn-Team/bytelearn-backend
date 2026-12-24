from pathlib import Path
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".local"
STATE.mkdir(exist_ok=True)
DB = Path(os.getenv("BYTLEARN_DB", STATE / "bytlearn.sqlite")).resolve()
DATABASE_URL = "sqlite:///" + DB.as_posix()
engine = create_engine(DATABASE_URL, connect_args={"timeout": 15})
# Create session factory
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

# Create base class for models
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
