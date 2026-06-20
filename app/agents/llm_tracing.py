import newrelic.agent

_PROVIDER_PATTERNS = (
    ("claude", "anthropic"),
    ("gemini", "google"),
    ("ollama", "ollama"),
    ("groq",   "groq"),
)

_PROVIDER_ENDPOINTS = {
    "anthropic": "https://api.anthropic.com",
    "google":    "https://generativelanguage.googleapis.com",
    "ollama":    "http://localhost:11434",
    "groq":      "https://api.groq.com",
}


def detect_provider(model: str) -> str:
    for needle, provider in _PROVIDER_PATTERNS:
        if needle in model:
            return provider
    return "unknown"


def llm_endpoint(model: str) -> str:
    return _PROVIDER_ENDPOINTS.get(detect_provider(model), "unknown")


def record_llm_attributes(model: str, response) -> None:
    usage = response.usage
    newrelic.agent.add_custom_attributes([
        ("llm.model",             model),
        ("llm.provider",          detect_provider(model)),
        ("llm.finish_reason",     response.choices[0].finish_reason),
        ("llm.total_tokens",      usage.total_tokens if usage else 0),
        ("llm.prompt_tokens",     usage.prompt_tokens if usage else 0),
        ("llm.completion_tokens", usage.completion_tokens if usage else 0),
    ])
