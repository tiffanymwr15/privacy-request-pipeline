"""Support tickets. The excerpt leaves out the subject and body."""

from typing import Any

from dsr_pipeline.connectors.base import Connector


class TicketsConnector(Connector):
    store_id = "tickets"
    key_column = "ticket_id"

    def excerpt(self, row: dict[str, Any]) -> str:
        return f"{row['status']} ticket, opened {row['opened_on']}"
