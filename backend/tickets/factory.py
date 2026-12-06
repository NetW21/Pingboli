from typing import Optional

import httpx

from backend.config import Settings
from backend.db import Database
from backend.tickets.base import TicketProvider
from backend.tickets.jira_provider import JiraProvider
from backend.tickets.mock_provider import MockProvider
from backend.tickets.servicenow_provider import ServiceNowProvider
from backend.tickets.webhook_provider import WebhookProvider


def build_ticket_provider(
    settings: Settings,
    db: Database,
    client: Optional[httpx.Client] = None,
) -> TicketProvider:
    p = (settings.ticket_provider or "mock").strip().lower()
    if p == "jira":
        return JiraProvider(settings, client=client)
    if p == "servicenow":
        return ServiceNowProvider(settings, client=client)
    if p == "webhook":
        return WebhookProvider(settings, client=client)
    return MockProvider(db)
