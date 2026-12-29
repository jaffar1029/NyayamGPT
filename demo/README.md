# NyayamGPT · Community Cloud demo

This is a separate entry point, not a React build or a public API. Run from
the repository root in a dedicated Python **3.11** process. Streamlit caches
one FastAPI lifespan on an AnyIO event loop. HTTPX dispatches requests in
memory, with no listening API port or shared HTTP cookies. The synthetic
HTTPS origin is internal only. The database pool, LangGraph workflow, MiniLM
and Chroma are shared; Redis is disabled. Each browser session holds its own
tokens, selected chat and validation notices. Reloading may require signing
in again. Neon retains accounts, refresh-token records, messages and citations.
Old answers without available validation status show a verification warning.

## Release inputs

Use a private GitHub repository until distribution rights are confirmed.
Include this directory, the **current** [backend application](../backend/app/)
(including new modules, not just the last commit), [production dependencies](../backend/requirements.production.txt),
[hash manifest](../backend/scripts/runtime_hashes.json), and the migration
files [alembic.ini](../backend/alembic.ini) and [migrations](../backend/migrations/).
The React build, Docker image, development environment, .env files, local
databases, Redis dumps and unreviewed staging data are not demo inputs.

The verified [runtime package](../backend/.runtime/) is Git-ignored. Supply
**only the 17 manifest paths**, rooted at backend/.runtime/: the MiniLM model
and tokenizer, data/staging/active-count and data/staging/chroma/ including
SQLite and its HNSW files. Total ~121 MiB, largest ~87 MiB. Preserve binary
and text bytes (set `backend/.runtime/** -text` in root .gitattributes before
adding these files). Use Git rather than the browser uploader. To explicitly
stage only these ignored files **when preparing a later release**, in PowerShell:

```powershell
$manifest = Get-Content backend/scripts/runtime_hashes.json -Raw | ConvertFrom-Json
foreach ($entry in $manifest.PSObject.Properties) {
    $path = "backend/.runtime/" + $entry.Name
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash -ne $entry.Value) { throw $path }
    git add --force -- $path
}
```

Check a fresh checkout before publishing. Never regenerate hashes to accept a
mismatch. Startup copies verified assets and backend code into an ephemeral
directory so the existing relative staging lookup works without touching the
source index. Production startup checks 3,182 chunks, 384 dimensions and an
Article 21 query. No indexing or model download. Restart the process after
asset, code or secret changes rather than clearing the cache in place.

## Setup

1. Use a dedicated Neon database. In a clean Python 3.11 Linux x86-64
   environment install `python -m pip install -r demo/requirements.txt`.
   The CPU wheel index supplies the exact PyTorch build. For offline testing
   only, also install `aiosqlite` and run `python demo/offline.py` from root.
   This uses in-memory SQLite, fake credentials, mocked generation/validation
   and external citation lookup, real snapshot retrieval, and Streamlit AppTest.
2. For provisioning only, securely set DATABASE_URL to the **direct**, unpooled
   Neon URL and ENVIRONMENT to production. From backend run
   `python -m alembic upgrade head` (expected revision 0001). Run
   [limits.sql](limits.sql) once in the same database using Neon's SQL editor.
   Grant the runtime role access to the tables, including SELECT/INSERT/UPDATE
   on demo_limits. No schema creation occurs in the live demo.
3. In [Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
   select the repository, branch and **demo/streamlit_app.py**. Under Advanced
   settings select **Python 3.11** and enter root-level TOML secrets below.
   For local use only, put them in the ignored root .streamlit/secrets.toml
   and run `streamlit run demo/streamlit_app.py`. Never commit actual values.

```toml
DATABASE_URL = "postgresql://USER:ENCODED_PASSWORD@DIRECT_HOST/DB?sslmode=verify-full"
GROQ_API_KEY = "replace-with-a-fresh-demo-key"
JWT_SECRET_KEY = "replace-with-at-least-32-random-bytes-encoded-as-hex"
```

Omit channel_binding=require; URL-encode credentials. Use a separate signing
secret from production. No Google billing, Redis or Gemini key is needed.
Set provider spending limits before allowing public access. Live questions
use Groq; research may send terms to search providers.

4. Verify cold-start memory, signup, login, refresh, logout, separate accounts,
   saved citations, validation warnings and history after restart. Only send
   live questions when authorized. The sidebar shows the latest 50 chats.
   Neon enforces 60-second buckets per normalized email (3 signup, 5 login),
   plus 30 per auth action globally, 10 chats per account and 10 refreshes
   per token. SlowAPI also runs in process. Expired buckets are reused;
   periodically delete stale rows with `DELETE FROM demo_limits WHERE expires
   < EXTRACT(EPOCH FROM now()) - 86400;`. These limits are not a billing cap.
   Local disk is disposable; sleep/restarts incur model and database cold starts.
