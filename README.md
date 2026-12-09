# QueryPilot — Multi-database Text-to-SQL

QueryPilot turns natural-language questions into SQL, applies read-only guardrails, and returns tabular results. It includes a DuckDB demo database and can connect on demand to external PostgreSQL (including Supabase) and MySQL databases.

## Project structure

```text
text2sql/
├── app/
│   ├── api.py                 # FastAPI endpoints
│   ├── connections.py         # External DB URL validation and engines
│   ├── schema_extractor.py    # Dynamic schema discovery
│   ├── pipeline.py            # NL -> SQL -> validation -> execution
│   ├── sandbox_executor.py    # Read-only query execution
│   ├── guardrails.py          # SQL safety checks
│   └── ...                    # Existing confidence, hallucination and history modules
├── data/shop.duckdb           # Built-in sample database
├── frontend/                  # React + Vite application
├── tests/                     # Backend tests
├── evals/                     # Evaluation suite
├── requirements.txt
└── render.yaml                # Render backend blueprint
```

## Supported data sources

- Built-in DuckDB demo (no connection URL required).
- PostgreSQL using `postgresql://` or `postgresql+psycopg://` SQLAlchemy URLs.
- MySQL using `mysql+pymysql://` SQLAlchemy URLs.
- Supabase is supported as PostgreSQL. Prefer the Supabase **Transaction pooler** connection string for a serverless/free-hosting style deployment, and include the database password only in the QueryPilot connection form.

SQLite file upload is not included: a path on the user's laptop is not accessible to the hosted Render backend. CSV upload can be added as a separate feature later.

## Local setup

Use Python 3.12 and Node.js 20+.

### Backend

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Add your Groq key to `.env`, then run:

```powershell
uvicorn app.api:app --reload --port 8000
```

API docs: http://localhost:8000/docs

`ALLOW_PRIVATE_DB_HOSTS=true` is for local development only. It permits localhost/LAN database hosts. Do not enable it on a public deployment.

### Frontend

In a second terminal:

```powershell
cd frontend
npm install
copy .env.example .env.local
npm run dev
```

Open http://localhost:5173.

## Connect a database in the UI

1. Paste a SQLAlchemy connection URL into **Data source**.
2. Click **Test & load schema**.
3. Select the tables QueryPilot is allowed to use.
4. Ask a natural-language question.

Examples (replace placeholders; never commit these URLs):

```text
postgresql://readonly_user:URL_ENCODED_PASSWORD@db.example.com:5432/appdb
mysql+pymysql://readonly_user:URL_ENCODED_PASSWORD@db.example.com:3306/appdb
```

Supabase: in the Supabase dashboard choose **Connect**, select the Transaction pooler, and copy its PostgreSQL connection string. URL-encode special characters in the password. For production databases, create a dedicated user with SELECT-only permissions and grant only the required schema/table access.

For PostgreSQL/Supabase, an administrator can create a dedicated read-only login (adjust database/schema names to your setup):

```sql
CREATE ROLE querypilot_readonly LOGIN PASSWORD 'use-a-strong-unique-password';
GRANT CONNECT ON DATABASE postgres TO querypilot_readonly;
GRANT USAGE ON SCHEMA public TO querypilot_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO querypilot_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT ON TABLES TO querypilot_readonly;
```

Run these statements as a database administrator, not as the read-only account. If your tables live in another schema, grant access to that schema instead.

Connection credentials are kept only in React component memory and sent to the backend per request over HTTPS. This version does not save them to browser storage or a server-side credential vault. Refreshing the page clears the form. The backend avoids logging connection URLs. Use trusted databases only.

## API endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | API/LLM health |
| GET | `/v1/schema` | Built-in DuckDB schema |
| POST | `/v1/connections/test` | Test an external DB URL |
| POST | `/v1/connections/schema` | Discover external DB tables/columns |
| POST | `/v1/query` | Generate and execute a question; accepts `database_url` and `selected_tables` |
| POST | `/v1/execute` | Validate and execute edited SQL; accepts `database_url` |
| GET | `/v1/history` | Recent query history |
| POST | `/v1/feedback` | Save feedback |

## Deploy backend on Render

1. Push the repository to GitHub.
2. In Render choose **New → Blueprint** and select the repository. Render reads `render.yaml`.
3. Add `GROQ_API_KEY` as a secret.
4. Set `FRONTEND_ORIGINS` to the exact Vercel production origin (for example `https://your-app.vercel.app`).
5. Keep `ALLOW_PRIVATE_DB_HOSTS=false`.
6. Deploy and test `/health`.

The blueprint uses the free web-service plan for a personal demo. Free Render services spin down after 15 minutes without traffic and their local filesystem is ephemeral. The included SQLite query-history database can therefore reset after restarts/spin-down/redeploys. The DuckDB demo file is bundled with the code and remains available after a deploy, but do not write user data into it.

## Deploy frontend on Vercel

1. Import the same GitHub repository.
2. Set **Root Directory** to `frontend` and framework to Vite.
3. Build command: `npm run build`; output directory: `dist`.
4. Add `VITE_API_URL=https://YOUR-RENDER-SERVICE.onrender.com`.
5. Deploy, then update Render's `FRONTEND_ORIGINS` to the exact Vercel URL and redeploy the backend.

Vercel Hobby is intended for personal, non-commercial use. Check the current plan terms before using this for a commercial product.

## Free-tier and safety boundaries

- Render Free is suitable for a portfolio/demo, not a dependable production service. Expect cold starts and ephemeral local files.
- Supabase Free can host a PostgreSQL database to connect to. Current published limits include 500 MB database storage and 5 GB egress per project; free projects can pause after a week of low activity. Monitor usage in the Supabase dashboard.
- QueryPilot's own history currently uses local SQLite and is not durable on Render Free. If durable multi-user history is needed, the next step is moving history to Supabase and adding Supabase Auth/RLS.
- The app is a technical demo, not yet a secure multi-tenant SaaS. It has no user authentication or per-user authorization. Do not expose it publicly for arbitrary users to submit database URLs until Supabase Auth (or another identity provider), per-user rate limits, credential vaulting, audit logs, and stronger network egress controls are implemented.
- External database queries skip the DuckDB-only EXPLAIN scan estimator. SQL validation and keyword guardrails still run. Always use a SELECT-only database account; guardrails are defense-in-depth, not a substitute for database permissions.
- Avoid large schema scans and large result sets. Schema discovery does not fetch sample values from external databases. Results are capped at 1,000 rows.
- Never commit `.env`, `.env.local`, API keys, or database URLs.
