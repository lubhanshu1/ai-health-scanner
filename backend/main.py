import logging
import os
import warnings
from collections import defaultdict, deque
from io import BytesIO
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Generator, Literal

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, create_engine, func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, declarative_base, relationship, sessionmaker
from passlib.context import CryptContext
from jose import JWTError, jwt
import joblib
import pandas as pd
from PIL import Image, UnidentifiedImageError

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "www"
SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    if os.getenv("RENDER", "").lower() == "true" or os.getenv("ENVIRONMENT", "").lower() == "production":
        raise RuntimeError("SECRET_KEY must be configured in production.")
    SECRET_KEY = "dev-only-change-me"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'users.db'}")
# Render and some hosted Postgres providers still expose the legacy postgres:// scheme.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()

app = FastAPI(title="AI Health Scanner", version="3.2.0")
security = HTTPBearer(auto_error=False)
logger = logging.getLogger(__name__)

# Conservative per-IP limits for sensitive and compute-heavy endpoints. This limiter
# is intentionally process-local; use a shared Redis/edge limiter before scaling out.
RATE_LIMITS = {
    "/register": (5, 3600),
    "/login": (12, 900),
    "/chat": (30, 60),
    "/scan-image": (8, 60),
    "/predict": (40, 60),
    "/predict-simple": (40, 60),
    "/predict-heart": (40, 60),
    "/heart-risk": (40, 60),
    "/predict-diabetes": (40, 60),
    "/diabetes-risk": (40, 60),
}
_rate_limit_buckets: dict[tuple[str, str], deque] = defaultdict(deque)
_rate_limit_lock = Lock()


def _client_ip(request: Request) -> str:
    # Render's edge forwards Cloudflare's client-IP headers. Avoid trusting arbitrary
    # X-Forwarded-For values, which clients can sometimes prepend themselves.
    forwarded_ip = request.headers.get("cf-connecting-ip") or request.headers.get("true-client-ip")
    if forwarded_ip:
        return forwarded_ip.strip()[:64]
    return request.client.host if request.client else "unknown"


def _consume_rate_limit(path: str, client_ip: str) -> tuple[bool, int]:
    limit, window_seconds = RATE_LIMITS[path]
    now = monotonic()
    key = (path, client_ip)
    with _rate_limit_lock:
        events = _rate_limit_buckets[key]
        while events and now - events[0] >= window_seconds:
            events.popleft()
        if len(events) >= limit:
            retry_after = max(1, int(window_seconds - (now - events[0])))
            return False, retry_after
        events.append(now)
        # Prune stale identities so a burst of one-off IPs cannot grow this map forever.
        if len(_rate_limit_buckets) > 20000:
            for bucket_key, bucket in list(_rate_limit_buckets.items()):
                while bucket and now - bucket[0] >= RATE_LIMITS[bucket_key[0]][1]:
                    bucket.popleft()
                if not bucket:
                    _rate_limit_buckets.pop(bucket_key, None)
    return True, 0


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = None
    if request.method == "POST" and request.url.path in RATE_LIMITS:
        client_ip = _client_ip(request)
        allowed, retry_after = _consume_rate_limit(request.url.path, client_ip)
        if not allowed:
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please wait and try again."},
            )
            response.headers["Retry-After"] = str(retry_after)
    if response is None:
        response = await call_next(request)

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path in {"/profile", "/history", "/analytics", "/account", "/account/export"} or request.url.path.startswith(("/predict", "/heart-risk", "/diabetes-risk", "/chat", "/scan-image")):
        response.headers["Cache-Control"] = "no-store"
    if request.url.path == "/" or request.url.path.endswith(".html"):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob:; "
            "connect-src 'self' https://ai-health-backend-g329.onrender.com; "
            "object-src 'none'; base-uri 'self'; form-action 'self'",
        )
    return response


is_production = os.getenv("RENDER", "").lower() == "true" or os.getenv("ENVIRONMENT", "").lower() == "production"
configured_origins = os.getenv("ALLOWED_ORIGINS")
if configured_origins:
    allowed_origins = [x.strip() for x in configured_origins.split(",") if x.strip()]
elif is_production:
    allowed_origins = ["https://ai-health-scanner-web.onrender.com"]
else:
    allowed_origins = ["http://localhost:3000", "http://127.0.0.1:5500"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=allowed_origins != ["*"],
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(320), unique=True, index=True, nullable=False)
    password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    history = relationship("HealthHistory", back_populates="user", cascade="all, delete-orphan")


class HealthHistory(Base):
    __tablename__ = "health_history"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    prediction_type = Column(String(50), nullable=False)
    risk_level = Column(String(30), nullable=False)
    risk_score = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    user = relationship("User", back_populates="history")


Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(plain, hashed)
    except Exception:
        return False


def create_token(user_id: int, email: str) -> str:
    expires = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode({"sub": str(user_id), "email": email, "exp": expires}, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub", "0"))
    except (JWTError, ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return user


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class SimpleRequest(BaseModel):
    age: float = Field(ge=1, le=120)
    glucose: float = Field(ge=20, le=600)
    bp: float = Field(ge=40, le=300)
    bmi: float = Field(ge=5, le=100)


class HeartRequest(BaseModel):
    age: float = Field(ge=1, le=120)
    sex: int = Field(ge=0, le=1)
    trestbps: float = Field(ge=50, le=300)
    chol: float = Field(ge=50, le=700)
    thalach: float = Field(ge=40, le=250)
    oldpeak: float = Field(ge=0, le=20)


class DiabetesRequest(BaseModel):
    pregnancies: float = Field(ge=0, le=30)
    glucose: float = Field(ge=20, le=600)
    blood_pressure: float = Field(ge=30, le=250)
    skin_thickness: float = Field(ge=0, le=150)
    insulin: float = Field(ge=0, le=1000)
    bmi: float = Field(ge=5, le=100)
    diabetes_pedigree: float = Field(ge=0, le=5)
    age: float = Field(ge=1, le=120)


class ChatHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatHistoryMessage] = Field(default_factory=list, max_length=8)


def local_health_assistant(message: str, history: list[dict[str, str]] | None = None) -> str:
    q = message.strip().lower()
    previous = " ".join(str(x.get("content","")) for x in (history or [])[-4:]).lower()
    combined = q + " " + previous

    if any(x in q for x in ["hello", "hi", "hey", "who are you"]):
        return "Hi — I’m your Nexus Health Assistant. I can explain screening inputs, risk factors, and general health information. What are you checking today?"
    if any(x in q for x in ["thank", "thanks"]):
        return "You’re welcome. If you share what you’re trying to understand, I can break it into simple steps."
    if any(x in q for x in ["chest pain", "difficulty breathing", "can't breathe", "cannot breathe", "fainting", "passed out"]):
        return "Chest pain, severe breathing difficulty, fainting, or sudden severe symptoms can need urgent assessment. Please seek urgent medical care or contact local emergency services rather than relying on this app."
    if any(x in q for x in ["glucose", "blood sugar", "sugar level", "diabetes"]):
        if any(x in q for x in ["129", "126", "100", "high", "elevated"]):
            return "For glucose, the meaning depends on whether the measurement was fasting, after eating, or part of another test. A single reading does not establish a diagnosis. If you’re concerned about a repeated abnormal result, discuss it with a clinician."
        return "Glucose is one input used in diabetes screening. Interpretation depends on context such as fasting status, other measurements, symptoms, and medical history. This app provides a screening estimate rather than a diagnosis."
    if any(x in q for x in ["blood pressure", "bp", "systolic", "diastolic"]):
        return "Blood pressure is usually interpreted using repeated measurements rather than one isolated reading. Systolic pressure is the upper number and diastolic is the lower number. If readings are repeatedly elevated, consider discussing them with a healthcare professional."
    if any(x in q for x in ["heart", "cholesterol", "heart rate", "oldpeak"]):
        return "The heart screen uses several measurements together, including age, resting blood pressure, cholesterol, maximum heart rate, and an exercise-related ECG feature. The combined model output is a screening estimate, not a diagnosis."
    if "bmi" in q or "body mass" in q:
        return "BMI is calculated from weight and height. It is a population-level screening measure and does not by itself diagnose health conditions. It is best interpreted alongside other clinical information."
    if any(x in q for x in ["risk", "risk factors", "why", "result", "score"]):
        return "Risk scores combine several inputs into an estimate. A higher score does not prove that a person has a disease, and a lower score does not rule one out. I can explain any factor shown in your latest screening artifact."
    if any(x in q for x in ["fever", "temperature", "cold", "flu"]):
        return "For fever or an acute illness, focus on hydration, rest, symptom monitoring, and appropriate medical advice. Seek prompt care for severe symptoms, breathing difficulty, confusion, significant dehydration, or worsening illness."
    if any(x in q for x in ["diet", "food", "eat", "exercise", "workout"]):
        return "General healthy habits often include a varied diet, regular physical activity appropriate for your condition, adequate sleep, and avoiding tobacco. Specific medical or dietary plans should be individualized with a qualified professional."
    if any(x in q for x in ["fields", "inputs", "what do i enter", "how does this work"]):
        return "Overview uses age, glucose, systolic blood pressure, and BMI. Heart uses age, sex, resting BP, cholesterol, maximum heart rate, and oldpeak. Diabetes uses the standard screening variables shown in the form. I can explain any one of them."
    if any(x in combined for x in ["explain fields", "screening fields"]):
        return "Sure. Start with the field you’re unsure about — glucose, blood pressure, BMI, cholesterol, heart rate, or another input — and I’ll explain what it represents and why it appears in the screen."
    return "I can help with glucose, blood pressure, BMI, heart-risk inputs, diabetes-risk inputs, screening scores, or general health information. Tell me what you want to understand and I’ll answer that specific question."


# Load bundled models once at startup. A missing/incompatible model must not break API startup.
def _load_model(filename: str):
    model_path = BASE_DIR / filename
    try:
        return joblib.load(model_path) if model_path.is_file() else None
    except Exception as exc:
        warnings.warn(f"Could not load {filename}: {exc}")
        return None


DIABETES_MODEL = _load_model("diabetes_model.pkl")
HEART_MODEL = _load_model("heart_model.pkl")
MODEL_STATUS = {
    "diabetes": {"status": "ready" if DIABETES_MODEL is not None else "fallback", "model": "RandomForestClassifier" if DIABETES_MODEL is not None else "rule-based screening"},
    "heart": {"status": "ready" if HEART_MODEL is not None else "fallback", "model": "heart screening pipeline" if HEART_MODEL is not None else "rule-based screening"},
}


def classify(score: float) -> tuple[str, float]:
    score = max(0.0, min(1.0, float(score)))
    if score < 0.33:
        return "Low", score
    if score < 0.66:
        return "Moderate", score
    return "High", score


def score_explanation(method: str) -> str:
    if method == "deterministic screening":
        return "Rule-based screening score; not a calibrated disease probability."
    if method.startswith("trained"):
        return "Trained-model output; not independently clinically calibrated."
    return "Rule-based fallback score; not a calibrated disease probability."


def save_result(db: Session, user: User, prediction_type: str, risk: str, score: float) -> None:
    db.add(HealthHistory(
        user_id=user.id,
        prediction_type=prediction_type,
        risk_level=risk,
        risk_score=max(0.0, min(1.0, float(score))),
    ))
    db.commit()


def heart_screen(data: HeartRequest) -> tuple[str, float, list[str], str]:
    reasons = []
    fallback = HEART_MODEL is None
    method = "rule-based fallback (model unavailable)"
    score = 0.10
    if HEART_MODEL is not None:
        features = pd.DataFrame([{
            "age": data.age, "sex": data.sex, "trestbps": data.trestbps,
            "chol": data.chol, "thalach": data.thalach, "oldpeak": data.oldpeak,
        }], columns=["age", "sex", "trestbps", "chol", "thalach", "oldpeak"])
        try:
            probabilities = HEART_MODEL.predict_proba(features)[0]
            classes = list(getattr(HEART_MODEL, "classes_", [0, 1]))
            score = float(probabilities[classes.index(1)]) if 1 in classes else float(probabilities[-1])
            method = "trained heart model"
        except Exception as exc:
            warnings.warn(f"Heart model prediction failed; using fallback: {exc}")
            fallback = True
    if data.age >= 55: reasons.append("age-related factor")
    if data.trestbps >= 140: reasons.append("elevated resting blood pressure")
    if data.chol >= 240: reasons.append("elevated cholesterol")
    if data.thalach < 100: reasons.append("lower maximum heart rate")
    if data.oldpeak >= 2: reasons.append("exercise-related ECG factor")
    if fallback:
        score = 0.10
        if data.age >= 55: score += 0.12
        if data.trestbps >= 140: score += 0.12
        if data.chol >= 240: score += 0.10
        if data.thalach < 100: score += 0.10
        if data.oldpeak >= 2: score += 0.12
        method = "rule-based fallback (model unavailable)"
    risk, score = classify(score)
    if not reasons: reasons.append("No additional screening factors flagged")
    return risk, score, reasons, method


def diabetes_screen(data: DiabetesRequest) -> tuple[str, float, list[str], str]:
    reasons = []
    fallback = DIABETES_MODEL is None
    method = "rule-based fallback (model unavailable)"
    score = 0.10
    if DIABETES_MODEL is not None:
        columns = ["Pregnancies", "Glucose", "BloodPressure", "SkinThickness", "Insulin", "BMI", "DiabetesPedigreeFunction", "Age"]
        features = pd.DataFrame([[
            data.pregnancies, data.glucose, data.blood_pressure, data.skin_thickness,
            data.insulin, data.bmi, data.diabetes_pedigree, data.age
        ]], columns=columns)
        try:
            probabilities = DIABETES_MODEL.predict_proba(features)[0]
            classes = list(getattr(DIABETES_MODEL, "classes_", [0, 1]))
            score = float(probabilities[classes.index(1)]) if 1 in classes else float(probabilities[-1])
            method = "trained diabetes model"
        except Exception as exc:
            warnings.warn(f"Diabetes model prediction failed; using fallback: {exc}")
            fallback = True
    if data.glucose >= 126: reasons.append("elevated glucose")
    elif data.glucose >= 100: reasons.append("borderline glucose")
    if data.bmi >= 30: reasons.append("high BMI")
    if data.age >= 45: reasons.append("age-related factor")
    if data.pregnancies >= 4: reasons.append("pregnancy history factor")
    if fallback:
        score = 0.10
        if data.glucose >= 126: score += 0.25
        elif data.glucose >= 100: score += 0.12
        if data.bmi >= 30: score += 0.10
        if data.age >= 45: score += 0.08
        if data.pregnancies >= 4: score += 0.05
        method = "rule-based fallback (model unavailable)"
    risk, score = classify(score)
    if not reasons: reasons.append("No additional screening factors flagged")
    return risk, score, reasons, method


@app.get("/health")
def health():
    # Verify that the configured database can answer a lightweight query.
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")

    storage_backend = engine.dialect.name
    return {
        "status": "ok",
        "version": app.version,
        "models": MODEL_STATUS,
        "chat": "openai" if os.getenv("OPENAI_API_KEY") else "local-safe-assistant",
        "storage_backend": storage_backend,
        "persistent_storage": storage_backend in {"postgresql", "postgres"},
        "storage_warning": None if storage_backend in {"postgresql", "postgres"} else (
            "SQLite on this host uses an ephemeral filesystem; accounts and scan history may be lost on restart or redeploy."
        ),
        "image_intake": "validated-upload-only",
        "time": datetime.utcnow().isoformat(),
    }


@app.get("/model-info")
def model_info():
    return {
        "version": app.version,
        "models": MODEL_STATUS,
        "note": "Accuracy is dataset-dependent; no responsible medical model can be guaranteed to be 100% accurate on unseen patients.",
    }


@app.post("/register")
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    email = data.email.lower().strip()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=409, detail="Email already exists")
    user = User(email=email, password=hash_password(data.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already exists")
    return {"message": "User registered successfully"}


@app.post("/login")
def login(data: LoginRequest, db: Session = Depends(get_db)):
    email = data.email.lower().strip()
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(data.password, user.password):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return {"access_token": create_token(user.id, user.email), "token_type": "bearer"}


@app.get("/profile")
def profile(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email}


@app.get("/history")
def history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(HealthHistory).filter(HealthHistory.user_id == user.id).order_by(HealthHistory.created_at.desc()).limit(100).all()
    return [{
        "id": row.id,
        "type": row.prediction_type,
        "risk": row.risk_level,
        "score": row.risk_score,
        "date": row.created_at.isoformat(),
    } for row in rows]


@app.get("/analytics")
def analytics(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    total = db.query(HealthHistory).filter(HealthHistory.user_id == user.id).count()
    counts = dict(
        db.query(HealthHistory.risk_level, func.count(HealthHistory.id))
        .filter(HealthHistory.user_id == user.id)
        .group_by(HealthHistory.risk_level)
        .all()
    )
    return {
        "total_scans": total,
        "low": counts.get("Low", 0),
        "moderate": counts.get("Moderate", 0),
        "high": counts.get("High", 0),
    }


@app.post("/predict")
@app.post("/predict-simple")
def predict(data: SimpleRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    score = 0.05
    reasons = []
    if data.glucose >= 126:
        score += 0.40; reasons.append("elevated glucose")
    elif data.glucose >= 100:
        score += 0.20; reasons.append("borderline glucose")
    if data.bmi >= 30:
        score += 0.20; reasons.append("high BMI")
    elif data.bmi >= 25:
        score += 0.10; reasons.append("elevated BMI")
    if data.bp >= 140:
        score += 0.20; reasons.append("elevated blood pressure")
    elif data.bp >= 130:
        score += 0.10; reasons.append("borderline blood pressure")
    if data.age >= 45:
        score += 0.10; reasons.append("age-related factor")
    risk, score = classify(score)
    save_result(db, user, "Overview", risk, score)
    return {
        "risk_level": risk,
        "risk_score": score,
        "reasons": reasons,
        "method": "deterministic screening",
        "score_explanation": score_explanation("deterministic screening"),
        "disclaimer": "Screening only; not a diagnosis.",
    }


@app.post("/predict-heart")
@app.post("/heart-risk")
def predict_heart(data: HeartRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    risk, score, reasons, method = heart_screen(data)
    save_result(db, user, "Heart", risk, score)
    return {
        "risk_level": risk,
        "risk_score": score,
        "reasons": reasons,
        "method": method,
        "score_explanation": score_explanation(method),
        "disclaimer": "Screening only; not a diagnosis.",
    }


@app.post("/predict-diabetes")
@app.post("/diabetes-risk")
def predict_diabetes(data: DiabetesRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    risk, score, reasons, method = diabetes_screen(data)
    save_result(db, user, "Diabetes", risk, score)
    return {
        "risk_level": risk,
        "risk_score": score,
        "reasons": reasons,
        "method": method,
        "score_explanation": score_explanation(method),
        "disclaimer": "Screening only; not a diagnosis.",
    }


@app.post("/scan-image")
async def scan_image(image: UploadFile = File(...), user: User = Depends(get_current_user)):
    """Validate image bytes only; this endpoint does not perform medical image diagnosis."""
    content_types = {
        "image/jpeg": "JPEG",
        "image/png": "PNG",
        "image/webp": "WEBP",
    }
    expected_format = content_types.get(image.content_type or "")
    if expected_format is None:
        raise HTTPException(status_code=415, detail="Only JPEG, PNG, and WebP images are supported")

    max_bytes = 5 * 1024 * 1024
    content = await image.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail="Image must be 5 MB or smaller")
    if not content:
        raise HTTPException(status_code=400, detail="Empty image")

    try:
        # A MIME header is user-controlled. Decode the bytes and verify the real format.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as uploaded:
                actual_format = uploaded.format
                width, height = uploaded.size
                if actual_format != expected_format:
                    raise HTTPException(status_code=415, detail="Image content does not match its file type")
                if width < 1 or height < 1 or width * height > 20_000_000:
                    raise HTTPException(status_code=413, detail="Image dimensions are too large")
                uploaded.verify()
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid supported image")

    return {
        "status": "received",
        "format": actual_format,
        "width": width,
        "height": height,
        "size_bytes": len(content),
        "prediction": None,
        "confidence": None,
        "message": "Image validated and received. No validated medical vision model is installed, so no diagnosis was generated.",
    }


@app.post("/chat")
def chat(data: ChatRequest, user: User = Depends(get_current_user)):
    history_items = [item.model_dump() for item in data.history]
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return {"reply": local_health_assistant(data.message, history_items), "configured": False, "mode": "local-safe-assistant"}

    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key, timeout=20.0, max_retries=1)
        # The web client includes the current user message in history; avoid sending it twice.
        if history_items and history_items[-1].get("role") == "user" and history_items[-1].get("content") == data.message:
            history_items = history_items[:-1]
        response = client.responses.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            instructions=(
                "You are a health-information assistant, not a doctor. "
                "Give concise general educational information. Never diagnose, never invent test results, "
                "and advise professional care for urgent or concerning symptoms."
            ),
            input=[
                {"role": item.get("role"), "content": item.get("content", "")}
                for item in history_items[-7:]
                if item.get("role") in {"user", "assistant"} and item.get("content")
            ] + [{"role": "user", "content": data.message}],
            max_output_tokens=500,
        )
        reply = (response.output_text or "").strip()
        if not reply:
            raise ValueError("The AI assistant returned an empty response.")
        return {"reply": reply, "configured": True, "mode": "openai"}
    except Exception:
        logger.exception("AI chat request failed; using the local safe fallback.")
        return {"reply": local_health_assistant(data.message, history_items), "configured": True, "mode": "safe-fallback"}


@app.get("/account/export")
def export_account_data(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = (
        db.query(HealthHistory)
        .filter(HealthHistory.user_id == user.id)
        .order_by(HealthHistory.created_at.desc())
        .limit(10000)
        .all()
    )
    payload = {
        "exported_at": datetime.utcnow().isoformat(),
        "account": {"email": user.email},
        "screening_history": [
            {
                "id": row.id,
                "type": row.prediction_type,
                "risk_level": row.risk_level,
                "screening_score": row.risk_score,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        "notice": "This export contains the account email and saved screening summaries. Raw health measurements are not stored by this application.",
    }
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": 'attachment; filename="ai-health-scanner-data.json"', "Cache-Control": "no-store"},
    )


@app.delete("/account")
def delete_account(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.delete(user)
    db.commit()
    return {"message": "Account and saved screening history deleted."}


@app.get("/")
def serve_app():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/{path:path}")
def static_files(path: str):
    candidate = (FRONTEND_DIR / path).resolve()
    frontend_root = FRONTEND_DIR.resolve()
    if candidate.is_file() and candidate.is_relative_to(frontend_root):
        if any(part.startswith(".") for part in Path(path).parts):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Not found")
