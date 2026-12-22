"""Marketing list."""

from typing import Any

from dsr_pipeline.connectors.base import Connector


class MarketingConnector(Connector):
    store_id = "marketing"
    key_column = "list_id"
    opt_out_values = {"sale_eligible": "false", "share_eligible": "false"}

    def excerpt(self, row: dict[str, Any]) -> str:
        return f"{row['channel']} list, suppressed {row['suppressed']}"
