"""Product analytics events."""

from typing import Any

from dsr_pipeline.connectors.base import Connector


class AnalyticsConnector(Connector):
    store_id = "analytics"
    key_column = "event_id"

    def excerpt(self, row: dict[str, Any]) -> str:
        return f"{row['event_name']} on {row['occurred_at'][:10]}"
