"""
Shared pytest configuration.

Forces Redis to an unreachable port so every test module uses SQLite for
deduplication and caching instead of a shared Redis instance that would leak
state between test functions.
"""
import os

# Override any setdefault that individual test files may have already set.
# Port 19999 is unused by convention — Redis will fail immediately and the
# DedupStore / RedisCache will fall back to their SQLite / in-memory paths.
os.environ["REDIS_URL"] = "redis://127.0.0.1:19999/15"

# Environment variables outrank .env in pydantic-settings. Without these, a test
# module that forgets its own setdefault() would use the developer's real
# database, API keys and tracing account. Values match .github/workflows/ci.yml.
os.environ.setdefault("DATABASE_URL_SYNC", "sqlite:///./test.db")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test.db")
for _key in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "REED_API_KEY", "TAVILY_API_KEY"):
    os.environ.setdefault(_key, "")
os.environ.setdefault("GEMINI_API_KEY", "test_key_not_real")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
os.environ.setdefault("ENVIRONMENT", "development")
# Never message the owner from a test, whatever the developer's .env holds.
for _key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ[_key] = ""
