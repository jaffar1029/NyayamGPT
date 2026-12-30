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
Include this directory, [Streamlit settings](../.streamlit/config.toml), the
**current** [backend application](../backend/app/) (including new modules,
not just the last commit), [hash manifest](../backend/scripts/runtime_hashes.json), and the migration
files [alembic.ini](../backend/alembic.ini) and [migrations](../backend/migrations/).
The React build, Docker image, development environment, .env files, local
databases, Redis dumps and unreviewed staging data are not demo inputs.

The local [runtime package](../backend/.runtime/) stays Git-ignored. Instead,
include **both** release archives (regular Git files, not LFS pointers):
- [minilm.zip](assets/minilm.zip): 10 all-MiniLM-L6-v2 weights, tokenizer,
  vocabulary, pooling and configuration files.
- [legal.zip](assets/legal.zip): the active-count marker, Chroma SQLite
  dataset and five HNSW files. This is the 3,182-chunk statutory corpus;
  raw/enriched JSON datasets and the local user database are not needed.

From the repository root with Python 3.11:

```sh
python demo/runtime_assets.py local  # verify original local package (build machine only)
python demo/runtime_assets.py build  # create or replace both archives from verified files
python demo/runtime_assets.py check  # verify release without .runtime, network or credentials
```

The first two commands are unnecessary when both archives are present.
If rebuilding without a local package, follow the [offline packaging procedure](../backend/DEPLOYMENT.md)
using the approved staging export and cached model revision. Never reindex.
Only these two ZIP names are exempt from the repository ignore rule; include
them via Git, not the browser uploader. Check both are tracked in the release
branch with `git ls-files demo/assets`; run the check command in a fresh checkout.
The loader prefers the archive directory whenever present, and refuses a
partial or corrupt release instead of mixing sources. Only a checkout without
that directory uses the local fallback. Allow ~121 MiB of temporary space
plus room for the application copy and Chroma working files.

Check a fresh checkout before publishing. Never regenerate hashes to accept a
mismatch. Startup copies verified assets and backend code into an ephemeral
directory so the existing relative staging lookup works without touching the
source index. Production startup checks 3,182 chunks, 384 dimensions and an
Article 21 query. No indexing or model download. Restart the process after
asset, code or secret changes rather than clearing the cache in place.

## Setup

1. Use a dedicated Neon database. In a clean Python 3.11 Linux x86-64
   environment install `python -m pip install -r demo/requirements.txt`.
   [The demo lock](requirements.txt) uses a direct CPU-only PyTorch wheel;
   other packages come from PyPI. Do not add a global extra index or also
   install the separate Docker requirements. For offline testing
   only, also install `aiosqlite` and run `python demo/offline.py` from root.
   This uses in-memory SQLite, fake credentials, mocked generation/validation
   and external citation lookup, real snapshot retrieval, and Streamlit AppTest.
2. For migrations only, securely set DATABASE_URL to the **direct**, unpooled
   Neon URL and ENVIRONMENT to production. From backend run
   `python -m alembic upgrade head` (expected revision 0001). Run
   [limits.sql](limits.sql) once in the same database using Neon's SQL editor.
   Use a separate, non-owner [runtime role](#runtime-permissions).
   No schema creation occurs in the live demo. Switch back
   to the **pooled** endpoint for runtime (a direct endpoint also works).
   The production SQLAlchemy/asyncpg adapter verifies the TLS certificate
   and hostname. Use sslmode=verify-full. See [Neon pooling guidance](https://neon.com/docs/connect/connection-pooling).
3. In [Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
   select the repository, branch and **demo/streamlit_app.py**. Under Advanced
   settings select **Python 3.11** and enter root-level TOML secrets below.
   Existing server environment variables take precedence. For local use only, put them in the ignored root .streamlit/secrets.toml
   and run `streamlit run demo/streamlit_app.py`. Never commit actual values.

```toml
DATABASE_URL = "<paste the encoded Neon PostgreSQL URI locally>"
GROQ_API_KEY = "replace-with-a-fresh-demo-key"
JWT_SECRET_KEY = "replace-with-at-least-32-random-bytes-encoded-as-hex"
```

The existing asyncpg adapter rejects channel_binding=require. If channel
binding is mandatory, stop and use a compatible driver; otherwise omit
that parameter and retain verified TLS. URL-encode credentials. Use a separate signing
secret from production. No Google billing, Redis or Gemini key is needed.
Set provider spending limits before allowing public access. Live questions
use Groq; research may send terms to search providers.

4. From the repository root, run `python demo/neon_check.py` for a **live**
   check. Only DATABASE_URL is needed, from the process environment first
   or the root .streamlit/secrets.toml. Do not pass credentials on the command
   line. This checks the Neon host, TLS, SQL, core tables and Alembic revision,
   inserts one unique expired probe counter into demo_limits, disposes the
   client connection pool and reads the committed counter on a new connection.
   No existing rows are modified and no schema changes occur. The probe remains
   in the table. This is separate from the SQLite tests and makes no LLM calls.
5. Verify cold-start memory, signup, login, refresh, logout, separate accounts,
   saved citations, validation warnings and history after restart. Only send
   live questions when authorized. The sidebar shows the latest 50 chats.
   Neon enforces 60-second buckets per normalized email (3 signup, 5 login),
   plus 30 per auth action globally, 10 chats per account and 10 refreshes
   per token. The demo also limits chat to 20 submissions per minute across
   accounts and two concurrent chat requests per process. SlowAPI also runs
   in process. Expired buckets are reused; include stale keys in the retention
   policy. These controls do not bound provider costs or prevent quota exhaustion.
   Local disk is disposable; sleep/restarts incur model and database cold starts.

## Runtime permissions

Create a separate login through the database administrator, not in app code.
It should not own tables, inherit the owner role, create roles/databases/schemas,
or bypass row security. Review inherited PUBLIC privileges too. Keep migrations
and cleanup on a separate administrative connection. Example grants for an
already-provisioned role named nyayam_runtime (review before applying):

```sql
GRANT USAGE ON SCHEMA public TO nyayam_runtime;
GRANT USAGE ON TYPE public.authprovider, public.userrole TO nyayam_runtime;
GRANT SELECT ON public.alembic_version TO nyayam_runtime;
GRANT SELECT, INSERT ON public.chat_messages, public.token_blacklist TO nyayam_runtime;
GRANT SELECT, INSERT, UPDATE ON public.users, public.chat_sessions,
    public.refresh_tokens, public.demo_limits TO nyayam_runtime;
```

Use the pooled URI of that role for runtime; do not give it access to the
verification schema. Confirm login, token rotation, chat, quota and logout with
the restricted role before opening access. Authorization is application-level:
these grants alone do not provide per-user row isolation. Before public access,
review data retention, test users, third-party processing, quota limits and
distribution rights for both archives. Never share signing keys across environments.

## Refreshing dependencies

Use [requirements.in](requirements.in) only as the input for a reviewed refresh.
With uv, compile twice using `uv pip compile demo/requirements.in --python-version
3.11 --only-binary :all: --no-header --no-annotate --python-platform TARGET`,
once for x86_64-manylinux_2_31 and once for x86_64-pc-windows-msvc.
Keep common pins once and use sys_platform markers on platform differences.
Audit the selected versions (including the base CPU torch version), verify
wheels install and rerun the offline tests before replacing the lock. The
lock pins versions, not artifact hashes. It targets x86-64, not ARM or macOS.
The [Cloud dependency guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies)
describes entry-point discovery and the uv/pip fallback.

## Single-query Groq verification

From the repository root, run `python demo/groq_check.py` for an offline
Streamlit AppTest with the real index, SQLite and mock Groq HTTP responses.
Run the [backend tests](../backend/tests/test_llm.py) from backend with
`python -m unittest discover -s tests`. The demo uses HTTPX, not a Groq SDK.

Only when authorized, `python demo/groq_check.py --live` uses the top-level
GROQ_API_KEY, DATABASE_URL and JWT_SECRET_KEY settings above. Use a fresh Groq
key, not a previously shared key. This creates a synthetic Neon account and
retains its session, messages, token and quota records. One Article 21 question
allows at most three Groq completions (classification, draft, validation) on
openai/gpt-oss-120b. No fallback, extra completions or live retries are allowed
by this probe. It suppresses external search and Indian Kanoon lookups so only
the packaged source is tested. Citation matching checks the retrieved provision
and source URL, not the external website's availability. Output reports counts,
latencies and available token totals, not prompts, credentials or answers.
On failure, inspect the reported stage before authorizing another live run.
