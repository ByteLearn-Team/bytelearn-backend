# Local BytLearn review build

Use this branch with the matching frontend branch. Do not deploy the legacy main.py or use the standalone static frontend with this local API. Login and content use the same origin.

Place both repositories under one folder, with Subjects, .backup and .local one level above that folder. Keep those directories private. Use Python 3.14 with requirements-local.txt installed. Run the commands below in bytelearn-backend.

1. Put the approved NCERT PDFs in Subjects/<subject>/Class 11 or Class 12, preserving filenames and part folders.
2. Supply an existing private content snapshot in .backup or run python aiven_content.py once. This reads only classes, subjects, chapters, summaries, flashcards and ncert. Configure VECTOR_DB_HOST, VECTOR_DB_PORT, VECTOR_DB_NAME, VECTOR_DB_USER, VECTOR_DB_PASSWORD and AIVEN_CA in the backend .env. Use the CA for your service. The export refuses to overwrite an existing snapshot.
3. Place the Xenova/all-MiniLM-L6-v2 tokenizer.json and onnx/model_quantized.onnx under .local/encoder using the base filenames.
4. Run python textbooks.py, python revision.py and python encoder.py in order. Content must match the recovered chapter catalogue.
5. In .local/settings.env set BYTLEARN_MAIL=local for a private test inbox or smtp with SMTP_HOST, SMTP_PORT, SMTP_USER and SMTP_PASSWORD for STARTTLS. For optional generation set GROQ_API_KEY, BYTLEARN_GROQ_MODEL and GROQ_DAILY_CALLS. The provider may impose separate limits. Only questions and selected excerpts are sent for learning requests.
6. Run python test_recovery.py then python -m uvicorn local_app:app --host 127.0.0.1 --port 8730. Visit /welcome.html. Local accounts and results stay in SQLite.

This branch is for review. A production cutover still needs a PostgreSQL application data migration, hosting and secure session configuration, and deployment tests. The legacy cloud entry point is not supported by this local configuration.
