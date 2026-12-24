# BytLearn Backend

FastAPI backend powering **BytLearn**, an NCERT-grounded NEET preparation platform covering **Biology, Physics, and Chemistry** (Classes 11 & 12 — 79 chapters).

## Key Features
- **Authentication & OTP:** Student registration, email OTP verification, login, password reset, and HTTP-only session cookies (bcrypt password hashing).
- **Curriculum & Study Content:** `/classes`, `/subjects`, `/chapters`, `/summaries` (with official NCERT chapter PDF links), and `/flashcards`.
- **RAG Doubt Clearing (`/ask-doubt`):** Retrieves chapter passages from PostgreSQL (`bytelearn_documents`, with graceful fallback to `ncert`) and answers using Groq AI with source citations.
- **NEET-Standard Quizzes & Mock Tests (`/generate_quiz`, `/generate_mock_test`):** Generates conceptual, Assertion–Reason, Statement I/II, and numerical/application MCQs grounded in NCERT excerpts, with strict anchor validation and automatic backup API key rotation.
- **Progress & Statistics (`/save_quiz_result`, `/students/{id}/statistics`):** Performance trends, strong/weak chapter analysis, and rule-based study suggestions.

## Environment Variables (`bytelearn-backend/.env`)
```env
BYTLEARN_ENV=production
DATABASE_URL=postgres://...
DATABASE_CA_PEM=-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----
GROQ_API_KEY=your_primary_groq_key
GROQ_API_KEY_BACKUP=your_backup_groq_key
BYTLEARN_GROQ_MODEL=openai/gpt-oss-120b
GROQ_DAILY_CALLS=100
MAIL_WEBHOOK_URL=https://...
MAIL_WEBHOOK_SECRET=...
```
> **Note:** `GROQ_API_KEY_BACKUP` is automatically used if `GROQ_API_KEY` hits HTTP 429 or fails.

## Database Tables
Core production tables in PostgreSQL (Aiven):
- `classes`, `subjects`, `chapters`, `summaries`, `flashcards`, `ncert`
- `bytelearn_documents` (`id`, `content`, `embedding`, `metadata` JSONB, `chapter_id`, `chapter_name`, `subject`, `class_id`, `created_at`) — primary RAG passage store covering all 79 chapters
- `students`, `pending_registrations`, `auth_sessions`, `auth_challenges`, `rate_limits`
- `doubts`, `responses`, `quizzes`, `quiz_papers`, `progress`

## Running Locally
```bash
pip install -r requirements.txt
uvicorn main:app --reload
```
Health check: `GET /health`
