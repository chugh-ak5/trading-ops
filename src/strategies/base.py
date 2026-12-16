from abc import ABC, abstractmethod
from typing import Dict, List, Optional
import structlog

from src.core.models import Tick, Order, OrderSide, OrderType

logger = structlog.get_logger()

class BaseStrategy(ABC):
    @abstractmethod
    def on_tick(self, tick: Tick) -> List[Dict[str, any]]:
        """Process incoming tick and return desired quote/order actions."""
        pass
