<p align="center">
  <img src="assets/bytlearn-backend-banner.svg?v=2" alt="BytLearn Backend — NCERT-Grounded FastAPI &amp; RAG Engine for NEET-UG" width="100%" />
</p>

<p align="center">
  <strong>NCERT-grounded FastAPI backend powering BytLearn — an AI-assisted NEET-UG preparation platform.</strong><br/>
  Biology, Physics &amp; Chemistry (Classes 11 &amp; 12) · <strong>79 chapters</strong> · <strong>1,874 pgvector passages</strong> · <strong>817 flashcards</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/FastAPI-0.120-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/PostgreSQL-pgvector-336791?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL pgvector" />
  <img src="https://img.shields.io/badge/LLM-Groq%20Failover-F55036?style=flat-square" alt="Groq LLM" />
  <img src="https://img.shields.io/badge/Marking-NTA%20%2B4%20%2F%20%E2%88%921%20%2F%200-B6E645?style=flat-square&labelColor=11151D" alt="NTA Marking" />
  <img src="https://img.shields.io/badge/Hosted%20on-Render-46E3B7?style=flat-square&logo=render&logoColor=11151D" alt="Render" />
</p>

<p align="center">
  <a href="https://bytelearn-frontend.vercel.app/welcome.html"><strong>Live Frontend</strong></a> ·
  <a href="https://bytelearn-backend.onrender.com/health"><strong>Health Check</strong></a> ·
  <a href="https://github.com/ByteLearn-Team/bytelearn-frontend"><strong>Frontend Repo</strong></a>
</p>

---

## ✨ Overview

**BytLearn Backend (`bytelearn-backend`)** serves all curriculum data, chapter-aware RAG doubt clearing, NEET-standard quiz & mock-test generation, server-authoritative grading, authentication, and student analytics for the **BytLearn** platform.

| Metric | Value |
| :--- | :--- |
| **Curriculum coverage** | **79 / 79** NCERT chapters (Biology, Physics, Chemistry · Classes 11 & 12) |
| **Validated flashcards** | **817** cards |
| **RAG vector corpus** | **1,874** passages (`vector(384)` with IVFFlat index) |
| **Official NCERT PDFs** | **79 / 79** direct chapter links |
| **Scoring scheme** | Official NTA NEET-UG (**+4** correct, **−1** wrong, **0** skipped) |

---

## 🏗️ System Architecture

<p align="center">
  <img src="assets/bytlearn-architecture.svg" alt="BytLearn Full-Stack Architecture" width="100%" />
</p>

```mermaid
flowchart LR
    UI["Vercel Frontend<br/>welcome / learn / mock"] --> PX["Vercel API Proxy<br/>same-origin cookies"]
    PX --> API["FastAPI Backend<br/>Render"]
    API --> PG[("Aiven PostgreSQL<br/>pgvector(384)")]
    API --> LLM["Groq LLM<br/>Primary + Backup"]
    API --> MAIL["OTP Mail Webhook<br/>Signed HTTP"]
```

---

## 🧠 Core Capabilities

### 🔐 Authentication & Sessions
- Registration, email **OTP verification**, login, logout, and forgot/reset password flows.
- Salted **`bcrypt`** password hashing and **SHA-256** hashed HTTP-only session cookies.
- Challenge tracking and rate limiting backed by PostgreSQL (`auth_challenges`, `rate_limits`).

### 📚 Curriculum & Study Content
- `/classes`, `/subjects`, `/chapters` — structured Class 11 & 12 syllabus navigation.
- `/summaries` — rich chapter summaries with official NCERT chapter PDF links for all **79 / 79** chapters.
- `/flashcards` — **817** validated flip cards ready for rapid revision.

### 💬 Chapter-Aware RAG Doubt Clearing (`/ask-doubt`)
- Strictly **subject-scoped** retrieval over PostgreSQL `bytelearn_documents` (with `ncert` fallback and optional **pgvector hybrid scoring** when the ONNX MiniLM encoder is configured via `BYTLEARN_ENCODER_DIR`).
- Multi-turn conversational continuity (`history`), natural multilingual greeting handling, and **page-level source citations**.

### 🧪 NEET-Standard Quizzes & Mock Tests
- `/generate_quiz` and `/generate_mock_test` — subject-aware NTA NEET-UG prompts:
  - **Physics:** numerical & ratio problems
  - **Chemistry:** stoichiometry, reactions & periodic trends
  - **Biology:** Statement I/II & Assertion–Reason questions
- Automatic retry with anchor grounding validation.
- **Anti-cheat by design:** answer keys and explanations remain **hidden server-side** until submission.

### ✅ Server-Authoritative Grading & Analytics
- `/save_quiz_result` — grades one-time `quiz_papers` tickets strictly on the server using **+4 / −1 / 0** NTA marking.
- `/students/{id}/statistics` & `/students/{id}/mock_history` — unified chapter progress across quizzes and mock tests, **Chapters Covered (`X / 79`)**, study streak, weekly trend, deduplicated suggestions, and full mock-test history.

---

## 🔌 Key API Endpoints

| Endpoint | Purpose |
| :--- | :--- |
| `GET /health` | Service health check |
| `/auth/*` & OTP routes | Registration, email OTP, login, logout, password reset |
| `GET /classes`, `/subjects`, `/chapters` | Curriculum hierarchy |
| `GET /summaries`, `/flashcards` | Chapter summaries (with PDF links) & flashcards |
| `POST /ask-doubt` | Subject-scoped RAG doubt clearing with page citations |
| `POST /generate_quiz`, `/generate_mock_test` | NEET-standard quiz & mock test generation |
| `POST /save_quiz_result` | Server-authoritative grading via one-time `quiz_papers` |
| `GET /students/{id}/statistics` | Progress, streak, accuracy trend & suggestions |
| `GET /students/{id}/mock_history` | Full PostgreSQL-backed mock test history |

---

## 🗄️ Database Schema

Core tables in **Aiven PostgreSQL**:

| Group | Tables |
| :--- | :--- |
| **Curriculum & Content** | `classes`, `subjects`, `chapters`, `summaries`, `flashcards`, `ncert` |
| **RAG & Embeddings** | `bytelearn_documents` ([`migrations/001_bytelearn_documents.sql`](migrations/001_bytelearn_documents.sql)) — 1,874 passages with `vector(384)` & IVFFlat index |
| **Auth & Security** | `students`, `pending_registrations`, `auth_sessions`, `auth_challenges`, `rate_limits` |
| **Activity & Grading** | `doubts`, `responses`, `quizzes`, `quiz_papers`, `progress` |

---

## 🔑 Environment Variables

Configure these in `bytelearn-backend/.env` (never commit real secrets):

```env
BYTLEARN_ENV=production
DATABASE_URL=postgres://...
DATABASE_CA_PEM=-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----
GROQ_API_KEY=your_primary_key
GROQ_API_KEY_BACKUP=your_backup_key
BYTLEARN_GROQ_MODEL=openai/gpt-oss-120b
GROQ_DAILY_CALLS=100
MAIL_WEBHOOK_URL=https://...
MAIL_WEBHOOK_SECRET=...
```

> `GROQ_API_KEY_BACKUP` is automatically used if the primary key hits HTTP `429` or provider errors.

---

## 🚀 Running Locally

```bash
pip install -r requirements.txt
uvicorn main:app --reload
```

For local-only setup details, see [`LOCAL_REVIEW.md`](LOCAL_REVIEW.md) and [`requirements-local.txt`](requirements-local.txt).

---

## 📁 Project Structure

```text
bytelearn-backend/
├── assets/
│   ├── bytlearn-backend-banner.svg   # Vector hero banner (with pixel logo)
│   └── bytlearn-architecture.svg     # Vector full-stack architecture diagram
├── main.py                           # FastAPI app entry & routes
├── database.py / models.py / schemas.py
├── crud.py                           # Database query helpers
├── accounts.py / otp_utils.py        # Auth, bcrypt & OTP verification
├── study.py / revision.py            # Summaries, flashcards & study tools
├── groq_study.py / encoder.py        # Groq LLM failover & ONNX MiniLM encoder
├── aiven_content.py / textbooks.py   # NCERT content & chapter lookup
├── student_stats.py                  # Streaks, accuracy & mock history
├── migrations/
│   └── 001_bytelearn_documents.sql   # pgvector schema (1,874 passages)
├── certs/                            # Database CA certificate
└── requirements.txt                  # Python dependencies
```

---

<p align="center">
  Part of the <strong>ByteLearn-Team</strong> organization · Companion repo: <a href="https://github.com/ByteLearn-Team/bytelearn-frontend">bytelearn-frontend</a>
</p>
