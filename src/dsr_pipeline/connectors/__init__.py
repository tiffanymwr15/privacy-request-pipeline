"""One connector per synthetic store, in inventory order.

These read the files in data/synthetic/. They are fixtures standing in for
systems, not production connectors.
"""

from dsr_pipeline.connectors.analytics import AnalyticsConnector
from dsr_pipeline.connectors.base import Connector, Identity, RecordHit, StoreChange
from dsr_pipeline.connectors.marketing import MarketingConnector
from dsr_pipeline.connectors.tickets import TicketsConnector
from dsr_pipeline.connectors.users import UsersConnector

ALL_CONNECTORS: tuple[type[Connector], ...] = (
    UsersConnector,
    AnalyticsConnector,
    TicketsConnector,
    MarketingConnector,
)

__all__ = ["ALL_CONNECTORS", "Connector", "Identity", "RecordHit", "StoreChange"]
