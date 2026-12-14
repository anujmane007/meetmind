from datetime import timedelta

import jwt
import pytest

from app.config import get_settings
from app.models import utcnow

CREDENTIALS = {"email": "Asha@Example.com", "password": "correct horse"}


async def test_register_and_login(client):
    response = await client.post("/auth/register", json=CREDENTIALS)
    assert response.status_code == 201
    assert response.json()["email"] == "asha@example.com"
    assert "password" not in response.text

    response = await client.post("/auth/login", json=CREDENTIALS)
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    assert (await client.get("/meetings", headers=headers)).status_code == 200


async def test_duplicate_email_is_rejected(client):
    await client.post("/auth/register", json=CREDENTIALS)
    response = await client.post("/auth/register", json=CREDENTIALS)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"


@pytest.mark.parametrize(
    "body", [{"email": "nope", "password": "long enough"}, {"email": "a@b.co", "password": "short"}]
)
async def test_register_validation(client, body):
    response = await client.post("/auth/register", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("email", ["asha@example.com", "unknown@example.com"])
async def test_wrong_credentials(client, email):
    await client.post("/auth/register", json=CREDENTIALS)
    response = await client.post("/auth/login", json={"email": email, "password": "wrong one"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/meetings"),
        ("POST", "/meetings"),
        ("GET", "/action-items"),
        ("GET", "/meetings/00000000-0000-0000-0000-000000000000"),
    ],
)
async def test_auth_is_required(client, method, path):
    response = await client.request(method, path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_expired_and_forged_tokens_are_rejected(client):
    user = (await client.post("/auth/register", json=CREDENTIALS)).json()
    secret = get_settings().jwt_secret
    tokens = [
        jwt.encode({"sub": user["id"], "exp": utcnow() - timedelta(minutes=1)}, secret, "HS256"),
        jwt.encode({"sub": user["id"], "exp": utcnow() + timedelta(hours=1)}, "x" * 32, "HS256"),
        "garbage",
    ]
    for token in tokens:
        response = await client.get("/meetings", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
