from fastapi.testclient import TestClient
from cyberlife.config import Settings
from cyberlife.main import create_app


def test_static_ui_same_origin(tmp_path):
    ui = tmp_path / "dist"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<html>CyberLife test</html>", encoding="utf-8")
    (ui / "assets" / "main.js").write_text("console.log('test')", encoding="utf-8")
    with TestClient(create_app(Settings(tmp_path / "home"), ui_dir=ui),
                    base_url="http://127.0.0.1:8765") as c:
        assert "CyberLife test" in c.get("/").text
        assert "console.log" in c.get("/assets/main.js").text
        assert c.get("/api/v1/health").json()["provider"] == "mock"
        assert c.get("/api/v1/unknown").status_code == 404
        assert c.get("/assets/unknown.js").status_code == 404
        assert c.get("/api/v1/characters").status_code == 401
        assert c.get("/api/v1/session", headers={"Origin": "https://evil.example"}).status_code == 403
        token = c.get("/api/v1/session").json()["token"]
        assert c.get("/api/v1/characters", headers={"X-Session-Token":token}).json()["items"] == []
        assert c.get("/", headers={"Host":"evil.example"}).status_code == 400
