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
- `ALLOWED_ORIGINS`: exact comma-separated frontend origins. For the public static dashboard include `https://ai-health-scanner-web.onrender.com`.
- `DATABASE_URL`: recommended PostgreSQL connection URL. Without it, the API uses SQLite at `backend/users.db`. On ephemeral hosting, SQLite may not survive instance replacement or redeployment.
- `OPENAI_API_KEY`: optional; without it, the chatbot uses the safe local fallback.
- `OPENAI_MODEL`: optional; defaults to `gpt-4o-mini`.

The dashboard's system panel displays the database backend and whether the API reports it as persistent. No PostgreSQL instance was present in the connected Render workspace at the time of this code change, so this change does not provision or switch databases.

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
