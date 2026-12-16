import uuid
from datetime import datetime, timezone
import structlog
from typing import Dict, List, Optional

from src.core.models import Order, Fill, OrderSide, OrderType, OrderStatus

logger = structlog.get_logger()

class OrderManagementSystem:
    def __init__(self):
        self.orders: Dict[str, Order] = {}
        self.fills: List[Fill] = []

    def create_order(
        self,
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        price: float,
        size: float,
        client_order_id: Optional[str] = None
    ) -> Order:
        order_id = str(uuid.uuid4())
        c_id = client_order_id or f"cl-{uuid.uuid4().hex[:8]}"
        
        order = Order(
            order_id=order_id,
            client_order_id=c_id,
            symbol=symbol,
            side=side,
            order_type=order_type,
            price=price,
            size=size,
            status=OrderStatus.NEW,
            created_at=datetime.now(timezone.utc)
        )
        self.orders[order_id] = order
        logger.info("Order created", order_id=order_id, symbol=symbol, side=side, price=price, size=size)
        return order

    def add_fill(self, order_id: str, price: float, size: float) -> Fill:
        if order_id not in self.orders:
            raise ValueError(f"Order {order_id} not found")
        
        order = self.orders[order_id]
        fill = Fill(
            fill_id=str(uuid.uuid4()),
            order_id=order_id,
            symbol=order.symbol,
            side=order.side,
            price=price,
            size=size,
            timestamp=datetime.now(timezone.utc)
        )
        self.fills.append(fill)
        order.status = OrderStatus.FILLED
        logger.info("Order filled", order_id=order_id, fill_id=fill.fill_id, price=price, size=size)
        return fill

    def cancel_order(self, order_id: str) -> Order:
        if order_id not in self.orders:
            raise ValueError(f"Order {order_id} not found")
        order = self.orders[order_id]
        order.status = OrderStatus.CANCELED
        logger.info("Order canceled", order_id=order_id)
        return order
