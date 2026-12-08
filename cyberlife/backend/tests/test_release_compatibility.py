"""Stable-v1 compatibility baseline: legacy public fields and safe local defaults."""
from fastapi.testclient import TestClient

from cyberlife.config import Settings
from cyberlife.main import create_app, UI_CONTRACT


LEGACY_HEALTH_FLAGS = """
privacy_governance role_exchange companion_policy character_evolution
memory_lineage structured_memory life_events persona_versions channel_retention
channel_governance channel_scheduled_drafts channel_model_drafts channel_mock_drafts
bilibili_article_workflow x_protocol_sandbox qq_protocol_sandbox channel_accounts
local_file_assets image_resource_policy comfyui_image_generation live_image_generation
mock_image_generation mock_vision_attachments vision_chat_completions image_library
local_avatar_assets audio_resources tts_playback auto_speech media_foundation
stt_recording model_gateway group_chat memory social provider_presets private_context
ai_drafts scheduled_tasks proactive_tasks channel_review
""".split()


def test_legacy_health_and_session_contract(tmp_path):
    with TestClient(create_app(Settings(tmp_path)),
                    base_url="http://127.0.0.1:8765") as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        health = response.json()
        assert isinstance(health["version"], str) and health["version"]
        assert health["readiness"] == "ready"
        assert type(health["db_schema"]) is int and health["db_schema"] == 46
        assert health["provider"] == "mock"
        assert health["ui_contract"] == health["version"] + "/1"
        # Additive fields are allowed. Flags denote available code, not live grants.
        assert all(health[name] is True for name in LEGACY_HEALTH_FLAGS)
        assert client.get("/api/v1/characters").status_code == 401
        assert client.get("/api/v1/session", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.get("/api/v1/health", headers={"Host": "evil.example"}).status_code == 400
        token = client.get("/api/v1/session").json()["token"]
        assert isinstance(token, str) and token
        assert client.get("/api/v1/characters", headers={"X-Session-Token": token}).json()["items"] == []


def test_old_minimal_config_keeps_local_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("CYBERLIFE_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text("[server]\nport = 18800\n", encoding="utf-8")
    settings = Settings.load()
    assert settings.data_dir == tmp_path.resolve()
    assert settings.port == 18800
    assert settings.trusted_lan_base_urls == ()
    assert settings.deepseek_fetch_enabled is False
    assert settings.max_parallel_runs == 2
    assert settings.queue_capacity == 32


def test_browser_contract_blocks_old_writes_but_preserves_legacy_native_clients(tmp_path):
    with TestClient(create_app(Settings(tmp_path)),
                    base_url="http://127.0.0.1:8765") as c:
        token = c.get("/api/v1/session").json()["token"]
        c.headers["X-Session-Token"] = token
        browser = {"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"}
        stale = {**browser, "X-CyberLife-UI": "0.8.0-rc.1/1"}
        same_version_old_contract = {**browser, "X-CyberLife-UI": UI_CONTRACT.split("/")[0]+"/0"}
        path = "/api/v1/characters"
        for headers in (browser, stale, same_version_old_contract, {"X-CyberLife-UI": ""}):
            r = c.post(path, json={"name": "must not be created"}, headers=headers)
            assert r.status_code == 409
            assert r.json()["error"]["code"] == "UI_VERSION_MISMATCH"
        assert c.get(path, headers=browser).json()["items"] == []
        # Binary uploads are checked before decoding or touching asset storage.
        r = c.post("/api/v1/media/files", content=b"fixture", headers={
            **stale, "Content-Type": "application/octet-stream"})
        assert r.status_code == 409
        r = c.post("/api/v1/runtime/pause", json={"paused": False}, headers=stale)
        assert r.status_code == 409
        # Native authenticated clients without browser headers remain compatible.
        native = c.post(path, json={"name": "native fixture"})
        assert native.status_code in (200, 201)
        matched = c.post(path, json={"name": "current UI"}, headers={
            **browser, "X-CyberLife-UI": UI_CONTRACT})
        assert matched.status_code in (200, 201)
        assert len(c.get(path).json()["items"]) == 2
        assert c.post(path, json={"name": "bad token"}, headers={
            **browser, "X-CyberLife-UI": UI_CONTRACT, "X-Session-Token": "bad"}).status_code == 401


def test_stale_browser_can_cancel_existing_run(tmp_path):
    from uuid import uuid4
    with TestClient(create_app(Settings(tmp_path)),
                    base_url="http://127.0.0.1:8765") as c:
        c.headers["X-Session-Token"] = c.get("/api/v1/session").json()["token"]
        # Unknown run must reach normal handler (not the version gate).
        r = c.post("/api/v1/runs/"+str(uuid4())+"/cancel", json={},
                   headers={"Sec-Fetch-Site": "same-origin", "X-CyberLife-UI": "old"})
        assert r.status_code == 404
        assert r.json()["error"]["code"] != "UI_VERSION_MISMATCH"
