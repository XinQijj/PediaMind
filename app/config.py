"""Settings from environment variables and an optional pediamind/.env file (no extra dependency).

Every external service has a mock default, so the demo runs offline. See .env.example.
"""
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # .../pediamind
APP_DIR = ROOT / "app"


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)               # real environment wins over .env


_load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("PEDIAMIND_DATA_DIR", str(ROOT / "app_data"))))
    # text LLM (OpenAI-compatible chat completions: DeepSeek, DashScope/Qwen, etc.)
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "mock"))
    llm_base_url: str = field(default_factory=lambda: _env("LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL"))
    # reasoning models (e.g. Kimi k3) accept low / high / max; empty = provider default
    llm_reasoning_effort: str = field(default_factory=lambda: _env("LLM_REASONING_EFFORT"))
    # local pediatric model fine-tuned on IMCS-21 (training/), served on this computer with an
    # OpenAI-compatible API, e.g. http://127.0.0.1:8001/v1 ; empty = not used
    local_llm_base_url: str = field(default_factory=lambda: _env("LOCAL_LLM_BASE_URL"))
    local_llm_model: str = field(default_factory=lambda: _env("LOCAL_LLM_MODEL", "pediamind-imcs21"))
    # question model (second adapter on the same local server), used to pick and word A1's follow-ups
    local_ask_model: str = field(default_factory=lambda: _env("LOCAL_ASK_MODEL", "pediamind-ask"))
    # vision LLM for reading medical-record photos (OpenAI-compatible image input)
    ocr_provider: str = field(default_factory=lambda: _env("OCR_PROVIDER", "mock"))
    vlm_base_url: str = field(default_factory=lambda: _env("VLM_BASE_URL"))
    vlm_api_key: str = field(default_factory=lambda: _env("VLM_API_KEY"))
    vlm_model: str = field(default_factory=lambda: _env("VLM_MODEL"))
    vlm_reasoning_effort: str = field(default_factory=lambda: _env("VLM_REASONING_EFFORT"))
    # hospital search (mock | amap)
    hospital_provider: str = field(default_factory=lambda: _env("HOSPITAL_PROVIDER", "mock"))
    amap_key: str = field(default_factory=lambda: _env("AMAP_KEY"))
    # registration (mock | deeplink)
    registration_provider: str = field(default_factory=lambda: _env("REGISTRATION_PROVIDER", "mock"))
    registration_links_file: str = field(default_factory=lambda: _env("REGISTRATION_LINKS_FILE"))
    # e-mail (outbox | smtp)
    email_provider: str = field(default_factory=lambda: _env("EMAIL_PROVIDER", "outbox"))
    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(_env("SMTP_PORT", "465") or 465))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))
    smtp_from: str = field(default_factory=lambda: _env("SMTP_FROM"))
    smtp_ssl: bool = field(default_factory=lambda: _env("SMTP_SSL", "true").lower() != "false")
    # Outlook.com OAuth2 (EMAIL_PROVIDER=outlook_oauth): client id of your Entra app registration
    ms_client_id: str = field(default_factory=lambda: _env("MS_CLIENT_ID"))
    ms_tenant: str = field(default_factory=lambda: _env("MS_TENANT", "consumers"))
    # background jobs inside the web process (weekly diet e-mail, daily reminders)
    scheduler_enabled: bool = field(default_factory=lambda: _env("SCHEDULER_ENABLED", "false").lower() == "true")
    # ---- running as a website (see app/accounts.py and docs/部署指南.md)
    # who may create an account: invite (needs INVITE_CODE) | open | closed (admin creates accounts by CLI)
    signup_mode: str = field(default_factory=lambda: _env("SIGNUP_MODE", "invite").lower())
    invite_code: str = field(default_factory=lambda: _env("INVITE_CODE"))
    session_days: int = field(default_factory=lambda: int(_env("SESSION_DAYS", "30") or 30))
    # auto: Secure cookie when the request came over HTTPS (also behind a proxy that sends X-Forwarded-Proto)
    cookie_secure: str = field(default_factory=lambda: _env("COOKIE_SECURE", "auto").lower())
    # optional: the site's time zone as hours from UTC (e.g. 8 = Beijing). Empty = the computer's own time zone.
    utc_offset_hours: str = field(default_factory=lambda: _env("APP_UTC_OFFSET"))
    # true on a public server: hides the interactive API docs (/docs)
    public_site: bool = field(default_factory=lambda: _env("PUBLIC_SITE", "false").lower() == "true")

    # Per-family data paths live in app/accounts.py (db_path / upload_dir / outbox_dir): each account has
    # its own folder under data_dir/accounts/<id>/. data_dir itself holds auth.sqlite3 and, before the
    # first account exists, the legacy single-user database that the first account adopts.

    def llm_ready(self) -> bool:
        return self.llm_provider == "openai_compatible" and bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    def vlm_ready(self) -> bool:
        return self.ocr_provider == "vlm" and bool(self.vlm_base_url and self.vlm_api_key and self.vlm_model)


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
