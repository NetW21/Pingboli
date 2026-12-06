import os
from dataclasses import dataclass
from typing import Dict
from dotenv import load_dotenv

load_dotenv()

PRIORITY_MAP: Dict[str, Dict[str, object]] = {
    "P1": {
        "label": "Critical",
        "jira": "Highest",
        "servicenow": {"impact": "1", "urgency": "1"},
        "webhook": "P1",
    },
    "P2": {
        "label": "High",
        "jira": "High",
        "servicenow": {"impact": "2", "urgency": "2"},
        "webhook": "P2",
    },
    "P3": {
        "label": "Medium",
        "jira": "Medium",
        "servicenow": {"impact": "2", "urgency": "3"},
        "webhook": "P3",
    },
    "P4": {
        "label": "Low",
        "jira": "Low",
        "servicenow": {"impact": "3", "urgency": "3"},
        "webhook": "P4",
    },
}


def _float_env(name: str, default: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _int_env(name: str, default: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _is_real_secret(value: str) -> bool:
    if not value:
        return False
    placeholders = {"MY_GEMINI_API_KEY", "YOUR_API_KEY", "CHANGEME", "REPLACE_ME"}
    return value.strip() not in placeholders


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_live_model: str
    gemini_api_version: str
    gemini_voice_name: str
    db_path: str
    backend_port: int
    price_input_token_per_1m: float
    price_output_token_per_1m: float
    price_audio_input_per_min: float
    price_audio_output_per_min: float

    # Ticketing provider selection & reliability
    ticket_provider: str
    ticket_http_timeout_sec: float
    ticket_max_retries: int

    # Jira Cloud REST v3
    jira_base_url: str
    jira_email: str
    jira_api_token: str
    jira_project_key: str
    jira_issue_type: str

    # ServiceNow Table API
    servicenow_instance_url: str
    servicenow_username: str
    servicenow_password: str
    servicenow_oauth_token: str
    servicenow_caller_id: str
    servicenow_assignment_group: str

    # Generic Webhook stub
    webhook_ticket_url: str
    webhook_auth_token: str

    @property
    def live_enabled(self) -> bool:
        return _is_real_secret(self.gemini_api_key) and bool(self.gemini_live_model.strip())

    def secret_values(self) -> list[str]:
        return [
            s
            for s in (
                self.gemini_api_key,
                self.jira_api_token,
                self.servicenow_password,
                self.servicenow_oauth_token,
                self.webhook_auth_token,
            )
            if s and _is_real_secret(s)
        ]


def load_settings() -> Settings:
    provider = (os.getenv("TICKET_PROVIDER", "mock").strip().lower() or "mock")
    if provider not in {"mock", "jira", "servicenow", "webhook"}:
        provider = "mock"

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_live_model=os.getenv("GEMINI_LIVE_MODEL", "").strip(),
        gemini_api_version=os.getenv("GEMINI_API_VERSION", "v1beta").strip() or "v1beta",
        gemini_voice_name=os.getenv("GEMINI_VOICE_NAME", "Kore").strip() or "Kore",
        db_path=os.getenv("PINGBOLI_DB_PATH", "backend/pingboli.db").strip() or "backend/pingboli.db",
        backend_port=_int_env("BACKEND_PORT", 8001) or 8001,
        price_input_token_per_1m=_float_env("PRICE_INPUT_TOKEN_PER_1M", 0.0),
        price_output_token_per_1m=_float_env("PRICE_OUTPUT_TOKEN_PER_1M", 0.0),
        price_audio_input_per_min=_float_env("PRICE_AUDIO_INPUT_PER_MIN", 0.0),
        price_audio_output_per_min=_float_env("PRICE_AUDIO_OUTPUT_PER_MIN", 0.0),
        ticket_provider=provider,
        ticket_http_timeout_sec=max(1.0, _float_env("TICKET_HTTP_TIMEOUT_SEC", 5.0)),
        ticket_max_retries=max(0, _int_env("TICKET_MAX_RETRIES", 2)),
        jira_base_url=os.getenv("JIRA_BASE_URL", "").strip().rstrip("/"),
        jira_email=os.getenv("JIRA_EMAIL", "").strip(),
        jira_api_token=os.getenv("JIRA_API_TOKEN", "").strip(),
        jira_project_key=os.getenv("JIRA_PROJECT_KEY", "NOC").strip() or "NOC",
        jira_issue_type=os.getenv("JIRA_ISSUE_TYPE", "Task").strip() or "Task",
        servicenow_instance_url=os.getenv("SERVICENOW_INSTANCE_URL", "").strip().rstrip("/"),
        servicenow_username=os.getenv("SERVICENOW_USERNAME", "").strip(),
        servicenow_password=os.getenv("SERVICENOW_PASSWORD", "").strip(),
        servicenow_oauth_token=os.getenv("SERVICENOW_OAUTH_TOKEN", "").strip(),
        servicenow_caller_id=os.getenv("SERVICENOW_CALLER_ID", "").strip(),
        servicenow_assignment_group=os.getenv("SERVICENOW_ASSIGNMENT_GROUP", "").strip(),
        webhook_ticket_url=os.getenv("WEBHOOK_TICKET_URL", "").strip(),
        webhook_auth_token=os.getenv("WEBHOOK_AUTH_TOKEN", "").strip(),
    )
