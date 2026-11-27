"""Public endpoint templates, not a promise of model availability."""
PRESETS=(
    {"id":"deepseek","label":"DeepSeek 官网","base_url":"https://api.deepseek.com","secret_ref":"CYBERLIFE_API_KEY_DEEPSEEK","include_usage":True},
    {"id":"longcat","label":"LongCat","base_url":"https://api.longcat.chat/openai/v1","secret_ref":"CYBERLIFE_API_KEY_LONGCAT","include_usage":False},
    {"id":"teamorouter","label":"TeamoRouter","base_url":"https://api.teamorouter.com/v1","secret_ref":"CYBERLIFE_API_KEY_TEAMOROUTER","include_usage":False},
    {"id":"openrouter","label":"OpenRouter","base_url":"https://openrouter.ai/api/v1","secret_ref":"CYBERLIFE_API_KEY_OPENROUTER","include_usage":True},
)
