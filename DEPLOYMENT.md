# Deployment

## Render services

- Static web dashboard: https://ai-health-scanner-web.onrender.com
- Primary API used by the static dashboard: https://ai-health-backend-g329.onrender.com
- API health: https://ai-health-backend-g329.onrender.com/health
- API docs: https://ai-health-backend-g329.onrender.com/docs

The static-site build copies the root `index.html`, `script.js`, and `style.css` into its publish directory. The root dashboard is configured to call the primary API origin. The FastAPI service serves the matching frontend from `backend/www` and uses same-origin API calls.

## Required backend environment

Configure these on each backend service:

- `SECRET_KEY`: unique, random, high-entropy value. Never commit it.
- `ALLOWED_ORIGINS`: exact comma-separated frontend origins. The current public dashboard uses `https://ai-health-scanner-web.onrender.com`; do not use `*` in production.
- `DATABASE_URL`: required for durable account and scan-history storage. Without it, the API uses SQLite at `backend/users.db`; on Render Free, local files are lost on restarts, spin-downs, and redeploys. Render Free Postgres expires after 30 days, so use a paid database for durable production data.
- `OPENAI_API_KEY`: optional; without it, the chatbot uses the safe local fallback.
- `OPENAI_MODEL`: optional; defaults to `gpt-4o-mini`.

The dashboard's system panel displays the database backend and persistence status. The application now provides a per-IP, in-process rate limiter for sensitive endpoints, no-store headers for private health data, account data export, and permanent account/history deletion. The in-process limiter is not shared across multiple instances; use a managed shared limiter before horizontal scaling. A PostgreSQL instance was not provisioned because a durable Render database can incur recurring cost; the current SQLite deployment is still ephemeral.

## API smoke tests

After a deployment, verify:

1. `GET /health` returns HTTP 200 and reports the database backend.
2. `POST /register` accepts a valid email and password (at least 8 characters).
3. `POST /login` returns a bearer token.
4. Authenticated `GET /profile` returns the current account.
5. Authenticated `POST /predict-simple`, `POST /heart-risk`, and `POST /diabetes-risk` return bounded screening scores.
6. Authenticated `POST /scan-image` accepts a valid supported image and rejects malformed or MIME-spoofed uploads.
7. Authenticated `GET /history` returns saved results.

Backend regression tests run through GitHub Actions for pull requests into `main`. The public Playwright workflow can be run manually or on a main-branch push.

## Clinical limitation

Outputs are educational screening estimates, not a diagnosis or a substitute for professional medical care. There is no validated medical vision model in this application; image upload is validation/intake only. Do not use the model as the sole basis for treatment decisions.
