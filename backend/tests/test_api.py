import sys
import uuid
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main


TEST_ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestSession = sessionmaker(bind=TEST_ENGINE, autocommit=False, autoflush=False)
main.Base.metadata.create_all(bind=TEST_ENGINE)


def override_get_db():
    db = TestSession()
    try:
        yield db
    finally:
        db.close()


main.app.dependency_overrides[main.get_db] = override_get_db
client = TestClient(main.app)


def test_health_reports_model_status():
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert "heart" in data["models"]
    assert "diabetes" in data["models"]


def test_protected_route_requires_authentication():
    response = client.get("/profile")
    assert response.status_code == 401


def test_registration_login_screening_and_history():
    email = f"test-{uuid.uuid4().hex}@example.com"
    registration = client.post("/register", json={"email": email, "password": "safe-test-password"})
    assert registration.status_code == 200
    assert client.post("/register", json={"email": email, "password": "safe-test-password"}).status_code == 409

    login = client.post("/login", json={"email": email, "password": "safe-test-password"})
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    profile = client.get("/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["email"] == email

    screening = client.post(
        "/predict-simple",
        headers=headers,
        json={"age": 30, "glucose": 90, "bp": 115, "bmi": 22.5},
    )
    assert screening.status_code == 200
    result = screening.json()
    assert result["risk_level"] in {"Low", "Moderate", "High"}
    assert 0 <= result["risk_score"] <= 1

    heart = client.post(
        "/heart-risk",
        headers=headers,
        json={"age": 35, "sex": 1, "trestbps": 120, "chol": 190, "thalach": 160, "oldpeak": 0.2},
    )
    assert heart.status_code == 200
    assert heart.json()["risk_level"] in {"Low", "Moderate", "High"}

    diabetes = client.post(
        "/diabetes-risk",
        headers=headers,
        json={
            "pregnancies": 0, "glucose": 90, "blood_pressure": 75, "skin_thickness": 20,
            "insulin": 80, "bmi": 22.5, "diabetes_pedigree": 0.2, "age": 30,
        },
    )
    assert diabetes.status_code == 200
    assert diabetes.json()["risk_level"] in {"Low", "Moderate", "High"}

    history = client.get("/history", headers=headers)
    assert history.status_code == 200
    assert len(history.json()) == 3
    assert {item["type"] for item in history.json()} == {"Overview", "Heart", "Diabetes"}


def test_invalid_screening_values_are_rejected():
    email = f"invalid-{uuid.uuid4().hex}@example.com"
    assert client.post(
        "/register",
        json={"email": email, "password": "safe-test-password"},
    ).status_code == 200
    login = client.post("/login", json={"email": email, "password": "safe-test-password"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    response = client.post("/predict-simple", headers=headers, json={"age": 30})
    assert response.status_code == 422

def test_image_intake_validates_real_image_bytes():
    email = f"image-{uuid.uuid4().hex}@example.com"
    assert client.post(
        "/register",
        json={"email": email, "password": "safe-test-password"},
    ).status_code == 200
    login = client.post("/login", json={"email": email, "password": "safe-test-password"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    image_buffer = BytesIO()
    Image.new("RGB", (2, 2), color="white").save(image_buffer, format="PNG")
    png_bytes = image_buffer.getvalue()

    valid = client.post(
        "/scan-image",
        headers=headers,
        files={"image": ("tiny.png", png_bytes, "image/png")},
    )
    assert valid.status_code == 200
    assert valid.json()["format"] == "PNG"
    assert valid.json()["prediction"] is None

    spoofed = client.post(
        "/scan-image",
        headers=headers,
        files={"image": ("fake.jpg", png_bytes, "image/jpeg")},
    )
    assert spoofed.status_code == 415

    malformed = client.post(
        "/scan-image",
        headers=headers,
        files={"image": ("broken.png", b"not-an-image", "image/png")},
    )
    assert malformed.status_code == 400


def test_chat_history_validation_and_account_export_delete():
    email = f"privacy-{uuid.uuid4().hex}@example.com"
    assert client.post(
        "/register",
        json={"email": email, "password": "safe-test-password"},
    ).status_code == 200
    login = client.post("/login", json={"email": email, "password": "safe-test-password"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    oversized_history = client.post(
        "/chat",
        headers=headers,
        json={"message": "hello", "history": [{"role": "user", "content": "x" * 2001}]},
    )
    assert oversized_history.status_code == 422

    scan = client.post(
        "/predict-simple",
        headers=headers,
        json={"age": 30, "glucose": 90, "bp": 115, "bmi": 22.5},
    )
    assert scan.status_code == 200

    exported = client.get("/account/export", headers=headers)
    assert exported.status_code == 200
    assert exported.headers["cache-control"] == "no-store"
    exported_data = exported.json()
    assert exported_data["account"]["email"] == email
    assert len(exported_data["screening_history"]) == 1

    deleted = client.delete("/account", headers=headers)
    assert deleted.status_code == 200
    assert client.get("/profile", headers=headers).status_code == 401
    assert client.get("/history", headers=headers).status_code == 401


def test_login_rate_limit_returns_retry_after():
    # Keep this test deterministic even if earlier tests used the same test-client IP.
    main._rate_limit_buckets.clear()
    for _ in range(main.RATE_LIMITS["/login"][0]):
        response = client.post("/login", json={"email": "nobody@example.com", "password": "wrong"})
        assert response.status_code == 401
    limited = client.post("/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1


def test_cors_allows_account_deletion_from_configured_frontend():
    response = client.options(
        "/account",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    assert "DELETE" in response.headers.get("access-control-allow-methods", "")
