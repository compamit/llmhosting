import asyncio
import io
import os
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import create_async_engine

from app.evidence.extract import extract
from app.evidence.worker import process_one
from app.main import create_app
from test_foundation import ORIGIN, settings
from visual_fixtures import raster


def test_optional_vision_keeps_interpretation_separate_from_transcription(monkeypatch):
    def analyze(url, **kwargs):
        assert url == "https://api.openai.com/v1/chat/completions"
        content = kwargs["json"]["messages"][1]["content"]
        assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
        assert "Expected active users: 60" in content[0]["text"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {
            "content": '{"category":"screenshot","summary":"Screenshot of a staffing entry.","observations":["One text label"]}',
        }}]})

    monkeypatch.setattr("app.evidence.vision.httpx.post", analyze)
    config = settings().model_copy(update={"vision_enabled": True, "vision_model": "fixture-vision",
                                          "vision_api_key": SecretStr("fixture-key")})
    visual, line = extract(".png", raster("Expected active users: 60"), config)
    assert visual.quote is None
    assert visual.claim["interpretation"]["summary"] == "Screenshot of a staffing entry."
    assert visual.claim["status"] == "pending_confirmation"
    assert line.quote == "Expected active users: 60" and line.claim["kind"] == "ocr_text"
    assert line.locator["image_box"][2] > line.locator["image_box"][0]
    with Image.open(io.BytesIO(visual.preview)) as preview:
        assert preview.format == "PNG"


def test_vision_failure_retains_local_ocr(monkeypatch):
    def unavailable(*args, **kwargs):
        raise httpx.ConnectError("Fixture vision provider unavailable")

    monkeypatch.setattr("app.evidence.vision.httpx.post", unavailable)
    config = settings().model_copy(update={"vision_enabled": True, "vision_model": "fixture-vision",
                                          "vision_api_key": SecretStr("fixture-key")})
    visual, line = extract(".png", raster("Expected active users: 60"), config)
    assert visual.claim["vision_status"] == "provider_unavailable"
    assert line.quote == "Expected active users: 60"


def test_vision_upload_publishes_reviewable_citation_and_scoped_preview(monkeypatch, tmp_path):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Disposable PostgreSQL is unavailable")
    config = settings(database_url).model_copy(update={
        "storage_root": tmp_path, "vision_enabled": True,
        "vision_model": "fixture-vision", "vision_api_key": SecretStr("fixture-key"),
    })

    def analyze(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {
            "content": '{"category":"chart","summary":"Staffing volume chart.","observations":["Visible staffing label"]}',
        }}]})

    monkeypatch.setattr("app.evidence.vision.httpx.post", analyze)
    app = create_app(config)
    headers = {"Origin": ORIGIN}

    def login(client):
        username = f"vision-{uuid4().hex}"
        account = {"username": username, "password": "fixture-password-456"}
        assert client.post("/api/v1/auth/register", json={**account, "email": f"{username}@example.test"}).status_code == 201
        assert client.post("/api/v1/auth/login", json=account).status_code == 200

    async def run_worker():
        engine = create_async_engine(database_url)
        try:
            assert await process_one(engine, app.state.storage, settings=config)
        finally:
            await engine.dispose()

    with TestClient(app, headers=headers) as reviewer, TestClient(create_app(config), headers=headers) as outsider:
        login(reviewer)
        login(outsider)
        created = reviewer.post("/graphql", json={"query": """
            mutation { createWorkspace(input:{desiredSolution:"Review staffing evidence"}) { id } }
        """}).json()["data"]["createWorkspace"]
        prefix = f"/api/v1/workspaces/{created['id']}/artifacts"
        upload = reviewer.post(prefix, files={"file": ("figure.png", raster("Expected active users: 60"), "image/png")})
        assert upload.status_code == 202
        asyncio.run(run_worker())
        endpoint = f"{prefix}/{upload.json()['artifact_id']}/references"
        visual, transcription = reviewer.get(endpoint).json()
        assert visual["extracted_claim"]["interpretation"]["category"] == "chart"
        assert visual["extracted_quote"] is None
        assert transcription["extracted_quote"] == "Expected active users: 60"
        preview = f"{endpoint}/{transcription['id']}/preview"
        response = reviewer.get(preview)
        assert response.status_code == 200 and response.content.startswith(b"\x89PNG")
        assert outsider.get(preview).status_code == 404
