from dataclasses import dataclass
from pathlib import Path
import os
import tomllib


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    port: int = 8765
    max_parallel_runs: int = 2
    queue_capacity: int = 32
    daily_token_limit: int = 50000
    monthly_token_limit: int = 1000000
    max_input_chars: int = 8000
    max_output_tokens: int = 2048
    turn_timeout_sec: int = 120
    queue_timeout_sec: int = 60
    run_timeout_sec: int = 300
    trusted_lan_base_urls: tuple[str,...] = ()
    search_provider: str = "brave"
    deepseek_fetch_enabled: bool = False
    daily_search_limit: int = 5
    daily_weather_limit: int = 20

    @classmethod
    def load(cls):
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
        root = Path(os.environ.get("CYBERLIFE_HOME", base / "CyberLife")).expanduser().resolve()
        path = root / "config.toml"
        raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        server = raw.get("server", {})
        if server.get("host", "127.0.0.1") != "127.0.0.1":
            raise ValueError("Only loopback listening is supported")
        if any(raw.get("features", {}).values()):
            raise ValueError("External and proactive features are not implemented")
        runtime, budget = raw.get("runtime", {}), raw.get("budget", {})
        info = raw.get("info", {})
        if not isinstance(info,dict):
            raise ValueError("Invalid info settings")
        values = {}
        for source, key, default, low, high in [
            (server, "port", 8765, 1024, 65535),
            (runtime, "max_parallel_runs", 2, 1, 8),
            (runtime, "queue_capacity", 32, 1, 128),
            (runtime, "max_input_chars", 8000, 1, 8000),
            (runtime, "max_output_tokens", 2048, 128, 2048),
            (runtime, "turn_timeout_sec", 120, 1, 600),
            (runtime, "queue_timeout_sec", 60, 1, 600),
            (runtime, "run_timeout_sec", 300, 1, 1800),
            (info, "daily_search_limit", 5, 0, 1000),
            (info, "daily_weather_limit", 20, 0, 1000),
            (budget, "daily_token_limit", 50000, 1, 1000000000),
            (budget, "monthly_token_limit", 1000000, 1, 1000000000),
        ]:
            v = source.get(key, default)
            if type(v) is not int or not low <= v <= high:
                raise ValueError(f"Invalid setting: {key}")
            values[key] = v
        provider = info.get("search_provider", "brave")
        if provider not in ("brave", "tavily", "deepseek", "off"):
            raise ValueError("Invalid search_provider")
        values["search_provider"] = provider
        fetch = info.get("deepseek_fetch_enabled", False)
        if type(fetch) is not bool:
            raise ValueError("Invalid deepseek_fetch_enabled")
        values["deepseek_fetch_enabled"] = fetch
        from .gateway import normalize_lan_url
        urls=raw.get("gateway",{}).get("trusted_lan_base_urls",[])
        if not isinstance(urls,list) or len(urls)>16 or any(not isinstance(x,str) for x in urls):
            raise ValueError("Invalid trusted_lan_base_urls")
        values["trusted_lan_base_urls"]=tuple(dict.fromkeys(normalize_lan_url(x) for x in urls))
        return cls(root, **values)
