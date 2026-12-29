# NyayamGPT deployment notes

Use the backend directory as the Docker build context and the frontend directory as the Vercel project root. Nothing here provisions services. Keep the existing local SQLite workflow for development.

## Release inputs and offline checks

Use the approved 3,182-chunk Chroma export under data/staging/chroma, its active-count marker and the MiniLM snapshot specified by scripts/package_runtime.py in the local Hugging Face cache. These are not shipped in Git. Preserve a known-good copy before opening the index: Chroma may change the binary files. A clean CI checkout must receive these trusted assets separately. Never replace a failed hash check with hashes from an unreviewed export.

1. From backend with the existing Python environment, run `python scripts/package_runtime.py` once for a clean .runtime directory. It copies and hashes only the 17 approved files. Do not run a new indexing job. Check that you have permission to distribute the model and statutory data before publishing an image.
2. Run `python -m unittest discover -s tests`. On a Linux Docker host with Bash and OpenSSL, run `bash scripts/check_container.sh`. This builds locally, reports image bytes, creates a disposable, isolated PostgreSQL 17 TLS service, migrates it, and checks container readiness and memory at 1 CPU/2 GiB. No host ports or external services are needed at runtime. Image pulls and package installation require network access. The memory reading includes the probe and is not a load test.
3. For the actual image use `docker build --platform linux/amd64 -t nyayam-local:check .`. The image starts one Uvicorn worker on PORT (8080 by default). No migrations, legacy indexing, user uploads, model downloads or optional Redis connection run on startup. Liveness is /health/live. Readiness is /health/ready; provider configuration is checked without calling the LLM.

## Database and secrets

- Use a **direct**, unpooled Neon PostgreSQL URL with an encoded password and sslmode=verify-full. The asyncpg driver uses a verifying TLS context. Do not supply libpq-only channel_binding=require; if binding is mandatory this driver setup is incompatible. Store DATABASE_URL in Secret Manager, not the Docker image or a frontend variable.
- For an empty database use a separately privileged migration identity. From backend set ENVIRONMENT=production and DATABASE_URL privately and run `python -m alembic upgrade head`, then `python -m alembic check`. Use the same image with its command overridden if preferred. Do not stamp an unverified schema or downgrade a populated database. An existing SQLite file is not imported. Back up before schema changes. Runtime needs schema usage and table DML including SELECT on alembic_version, not DDL. The startup revision gate in app/db/session.py must follow future migration heads.
- Rotate the previously shared Groq key. Use separate secrets for GROQ_API_KEY and a high-entropy JWT_SECRET_KEY (at least 32 random bytes). Optional INDIAN_KANOON_TOKEN is server-side only. Groq remains primary with fallback disabled. REDIS_URL is optional.

## Cloud Run and Vercel

Fill the placeholders and secret versions in cloudrun.template.yaml using a private copy. Use a dedicated least-privilege service identity, a pinned image digest, and the exact Vercel HTTPS origin in CORS_ORIGINS (JSON array, no trailing slash). Cloud Run uses request billing, 0–1 instances, 1 vCPU, 2 GiB, concurrency 2. Public HTTP access for signup/login and probes is separate from app JWT authentication. No automatic release is configured.

Set VITE_API_URL to the Cloud Run HTTPS origin before `npm ci` and `npm run build` in frontend. Vercel serves dist with SPA routing. Only this public URL belongs in frontend settings. Check login, session restore, citations and warnings after a future authorized release.

The 32 KiB production body limit and SlowAPI limits are process-local. Client addresses may be shared behind the proxy; forwarded headers are not trusted. Limits reset on restart and are not a provider spending cap. Set usage alerts and provider limits before public traffic. Avoid sensitive case details; confirm retention, privacy and legal coverage before launch.
