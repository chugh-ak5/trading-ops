from dataclasses import dataclass, field
from typing import Dict, List, Any
from datetime import datetime, timezone
import structlog

from src.core.models import Tick, Order, Fill, OrderSide

logger = structlog.get_logger()

@dataclass
class SentinelAlert:
    level: str  # "INFO", "WARNING", "CRITICAL"
    message: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

class OpsSentinel:
    """AI-driven Risk & SRE Sentinel Agent."""
    def __init__(self, max_inventory: float = 1000.0, max_drawdown_pct: float = 2.0):
        self.max_inventory = max_inventory
        self.max_drawdown_pct = max_drawdown_pct
        self.alerts: List[SentinelAlert] = []
        self.last_tick_time: datetime | None = None

    def process_tick(self, tick: Tick):
        self.last_tick_time = tick.timestamp
        # Check for feed staleness logic would go here
        pass

    def check_risk(self, inventory: float, current_pnl: float, max_pnl: float) -> List[SentinelAlert]:
        new_alerts = []
        if abs(inventory) > self.max_inventory:
            new_alerts.append(SentinelAlert(level="CRITICAL", message=f"Inventory limit breached: {inventory}"))
            self.alerts.extend(new_alerts)
            
        if max_pnl > 0 and (current_pnl / max_pnl) < -(self.max_drawdown_pct / 100):
            new_alerts.append(SentinelAlert(level="CRITICAL", message=f"Drawdown limit breached: {current_pnl}"))
            self.alerts.extend(new_alerts)
            
        return new_alerts
