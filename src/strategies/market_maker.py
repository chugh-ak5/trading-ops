from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import structlog

from src.core.models import Tick, Order, OrderSide, OrderType

logger = structlog.get_logger()

class BaseStrategy(ABC):
    @abstractmethod
    def on_tick(self, tick: Tick) -> List[Dict[str, Any]]:
        """Process incoming tick and return desired quote/order actions."""
        pass

class AvellanedaStoikovMarketMaker(BaseStrategy):
    def __init__(
        self,
        symbol: str,
        target_spread: float = 0.05,
        inventory_risk_gamma: float = 0.01,
        order_size: float = 100.0
    ):
        self.symbol = symbol
        self.target_spread = target_spread
        self.gamma = inventory_risk_gamma
        self.order_size = order_size
        self.inventory = 0.0  # Net inventory position

    def on_tick(self, tick: Tick) -> List[Dict[str, Any]]:
        """
        Calculate reservation price adjusted for inventory risk,
        then place bid and ask quotes around reservation price.
        """
        mid_price = tick.last_price or ((tick.bid_price + tick.ask_price) / 2.0)
        
        # Reservation price adjustment: R = S - q * gamma * sigma^2 * t
        # Simplified inventory skew: shift quotes down if long inventory (q > 0), up if short (q < 0)
        reservation_price = mid_price - (self.inventory * self.gamma * mid_price)
        
        half_spread = self.target_spread / 2.0
        bid_quote = round(reservation_price - half_spread, 2)
        ask_quote = round(reservation_price + half_spread, 2)

        actions = [
            {
                "action": "QUOTE",
                "symbol": self.symbol,
                "side": OrderSide.BUY,
                "price": bid_quote,
                "size": self.order_size
            },
            {
                "action": "QUOTE",
                "symbol": self.symbol,
                "side": OrderSide.SELL,
                "price": ask_quote,
                "size": self.order_size
            }
        ]
        
        return actions

    def update_inventory(self, fill_side: OrderSide, size: float):
        if fill_side == OrderSide.BUY:
            self.inventory += size
        else:
            self.inventory -= size
        logger.info("Inventory updated", symbol=self.symbol, new_inventory=self.inventory)
