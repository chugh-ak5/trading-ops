from dataclasses import dataclass
from typing import Dict, List
from src.core.models import Tick, Order, OrderSide

class PreTradeRiskEngine:
    def __init__(self, max_order_size: float = 1000.0, max_position: float = 5000.0, max_price_deviation: float = 0.05):
        self.max_order_size = max_order_size
        self.max_position = max_position
        self.max_price_deviation = max_price_deviation

    def validate_order(self, order: Order, tick: Tick, current_position: float) -> bool:
        # Check max order size
        if order.size > self.max_order_size:
            return False
            
        # Check max position limits
        new_position = current_position + order.size if order.side == OrderSide.BUY else current_position - order.size
        if abs(new_position) > self.max_position:
            return False
            
        # Fat finger check (price deviation from mid)
        mid_price = (tick.bid_price + tick.ask_price) / 2
        if abs(order.price - mid_price) / mid_price > self.max_price_deviation:
            return False
            
        return True
