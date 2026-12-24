# BytLearn — Backend

FastAPI backend powering **BytLearn**, an NCERT-grounded NEET-UG preparation platform covering **Biology, Physics, and Chemistry** (Classes 11 & 12 — **79 chapters**).

**Live Frontend:** https://bytelearn-frontend.vercel.app/welcome.html  
**Health Check:** `GET https://bytelearn-backend.onrender.com/health`

---

## Key Features
- **Authentication & OTP:** Registration, email OTP verification, login, logout, password reset, salted `bcrypt` hashing, and SHA-256 hashed HTTP-only session cookies.
- **Curriculum & Study Content:** `/classes`, `/subjects`, `/chapters`, `/summaries` (with official NCERT chapter PDF links for all 79/79 chapters), and `/flashcards` (817 validated cards).
- **Chapter-Aware RAG Doubt Clearing (`/ask-doubt`):**
  - Strictly subject-scoped retrieval over PostgreSQL `bytelearn_documents` (with `ncert` fallback and optional pgvector hybrid scoring when the ONNX MiniLM encoder is configured via `BYTLEARN_ENCODER_DIR`).
  - Multi-turn conversational continuity (`history`), natural multilingual greeting handling, and page-level source citations.
- **NEET-Standard Quizzes & Mock Tests (`/generate_quiz`, `/generate_mock_test`):**
  - Subject-aware NTA NEET-UG prompts (numerical/ratio problems in Physics, stoichiometry/reactions/trends in Chemistry, Statement I/II & Assertion–Reason in Biology) with automatic retry and anchor grounding validation.
  - Answer keys & explanations remain hidden server-side until submission.
- **Server-Authoritative Grading (`/save_quiz_result`):** Official NTA NEET-UG marking (**+4** correct, **−1** wrong, **0** skipped) stored via one-time `quiz_papers` tickets.
- **Progress & Mock History (`/students/{id}/statistics`, `/students/{id}/mock_history`):**
  - Unified chapter progress across quizzes and mock tests, `Chapters Covered (X / 79)`, study streak, weekly trend, deduplicated study suggestions, and full PostgreSQL-backed mock test history.

---

## Environment Variables (`bytelearn-backend/.env`)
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
`GROQ_API_KEY_BACKUP` is automatically used if the primary key encounters HTTP `429` or provider errors.

---

## Database Schema
Core tables in Aiven PostgreSQL:
- `classes`, `subjects`, `chapters`, `summaries`, `flashcards`, `ncert`
- `bytelearn_documents` (documented in [migrations/001_bytelearn_documents.sql](migrations/001_bytelearn_documents.sql)) — 1,874 passages with `vector(384)` embeddings & IVFFlat index
- `students`, `pending_registrations`, `auth_sessions`, `auth_challenges`, `rate_limits`
- `doubts`, `responses`, `quizzes`, `quiz_papers`, `progress`

---

## Running Locally
```bash
pip install -r requirements.txt
uvicorn main:app --reload
```
Frontend repository: https://github.com/ByteLearn-Team/bytelearn-frontend
