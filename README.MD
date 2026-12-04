# AI Health Scanner — Nexus

A full-stack health-screening portfolio project built with a FastAPI API, scikit-learn models, SQLAlchemy, and a responsive browser dashboard.

## Live application

- Web dashboard: https://ai-health-scanner-web.onrender.com
- API: https://ai-health-backend-g329.onrender.com
- API documentation: https://ai-health-backend-g329.onrender.com/docs
- Health status: https://ai-health-backend-g329.onrender.com/health

## Features

- Account registration and JWT-protected API routes
- Password hashing with PBKDF2-SHA256
- Overview screening using transparent deterministic rules
- Heart-risk and diabetes-risk model inference when model artifacts load
- Explicit rule-based fallback when a model is unavailable
- Per-user screening history and aggregate analytics
- Browser chatbot with OpenAI integration when configured and a safe local fallback
- PDF screening summaries
- Medical image upload validation (not medical image diagnosis)
- GitHub Actions regression checks and Playwright public-site workflow

## Technology

- Frontend: HTML, CSS, JavaScript, Chart.js, jsPDF
- Backend: Python, FastAPI, SQLAlchemy, Pydantic
- Machine learning: scikit-learn, pandas, NumPy, joblib
- Database: SQLite by default; PostgreSQL when `DATABASE_URL` is configured
- Hosting: Render

## Important clinical limitations

The application is an educational screening demonstration, not a medical device and not a diagnostic service. Scores are not guaranteed to be calibrated probabilities of disease. The overview screen uses deterministic rules. Heart and diabetes screens use the packaged model artifacts only when they load successfully; otherwise, the API reports a rule-based fallback. The image endpoint validates supported image files but does not analyze or diagnose them.

Do not use the outputs to make treatment decisions or delay medical care. Concerning symptoms or results should be discussed with a qualified healthcare professional.

## Local development

1. Create and activate a Python 3.11 virtual environment.
2. Install dependencies with `pip install -r backend/requirements.txt`.
3. Set `SECRET_KEY` to a strong local-only secret.
4. Start the API with `cd backend && uvicorn main:app --reload`.
5. Open `http://127.0.0.1:8000`.

For a separately hosted static frontend, configure `window.HEALTH_API_URL` in `index.html` to the API origin. The backend-served frontend uses same-origin API calls.

## Environment variables

- `SECRET_KEY` — required in production; use a high-entropy random value.
- `DATABASE_URL` — optional; without it, SQLite is used. SQLite on ephemeral hosting may not preserve data across instance replacement or redeployment.
- `ALLOWED_ORIGINS` — comma-separated browser origins. Use the exact frontend origin in production.
- `OPENAI_API_KEY` — optional; without it, the safe local assistant is used.
- `OPENAI_MODEL` — optional model override.

Built by Lubhanshu.
