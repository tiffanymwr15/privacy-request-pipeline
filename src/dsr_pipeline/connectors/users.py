"""Account directory.

Keyed by email, so the account number is never copied into the request
database.
"""

from typing import Any

from dsr_pipeline.connectors.base import Connector


class UsersConnector(Connector):
    store_id = "users"
    key_column = "email"
    opt_out_values = {"sale_opt_out": "true", "share_opt_out": "true"}

    def excerpt(self, row: dict[str, Any]) -> str:
        return f"{row['status']} account, {row['plan']} plan, region {row['region']}"
