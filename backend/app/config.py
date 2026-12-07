from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "TestPilot AI"
    database_url: str = f"sqlite:///{ROOT / 'storage' / 'testpilot.db'}"
    storage_dir: str = str(ROOT / "storage")
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_upload_mb: int = 20
    max_crawl_pages: int = 30
    request_timeout_seconds: int = 20
    figma_access_token: str = ""
    llm_provider: str = "github_cli"
    github_token: str = ""
    github_models_endpoint: str = "https://models.github.ai/inference/chat/completions"
    model_name: str = "openai/gpt-4o-mini"
    github_cli_path: str = "gh"
    github_cli_timeout_seconds: int = 10
    model_config = SettingsConfigDict(env_file=str(ROOT / ".env"), extra="ignore")


settings = Settings()
Path(settings.storage_dir).mkdir(parents=True, exist_ok=True)
