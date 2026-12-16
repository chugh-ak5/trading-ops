from dataclasses import dataclass, field
from typing import Dict, List, Optional
from datetime import datetime, timezone
import structlog

from src.core.models import Order, Fill, OrderSide

logger = structlog.get_logger()

@dataclass
class TCAResult:
    order_id: str
    symbol: str
    side: OrderSide
    expected_price: float
    execution_price: float
    size: float
    slippage_bps: float
    implementation_shortfall: float
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

class TransactionCostAnalyzer:
    """
    Transaction Cost Analysis (TCA) engine.
    
    Measures:
    - Slippage: Difference between expected limit/arrival price and actual fill price.
    - Implementation Shortfall: Total execution cost compared to arrival price.
    """
    def __init__(self):
        self.results: List[TCAResult] = []

    def analyze_fill(
        self,
        order: Order,
        fill: Fill,
        arrival_price: float
    ) -> TCAResult:
        """
        Analyze execution cost for an order fill against arrival price.
        """
        exec_price = fill.price
        
        # Slippage in basis points
        if order.side == OrderSide.BUY:
            slippage_bps = ((exec_price - arrival_price) / arrival_price) * 10000.0
        else:
            slippage_bps = ((arrival_price - exec_price) / arrival_price) * 10000.0
            
        # Implementation shortfall
        if order.side == OrderSide.BUY:
            shortfall = (exec_price - arrival_price) * fill.size
        else:
            shortfall = (arrival_price - exec_price) * fill.size
            
        result = TCAResult(
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            expected_price=arrival_price,
            execution_price=exec_price,
            size=fill.size,
            slippage_bps=round(slippage_bps, 2),
            implementation_shortfall=round(shortfall, 4)
        )
        self.results.append(result)
        logger.info(
            "TCA analysis completed",
            order_id=order.order_id,
            slippage_bps=result.slippage_bps,
            shortfall=result.implementation_shortfall
        )
        return result

    def get_summary(self) -> Dict[str, float]:
        if not self.results:
            return {"avg_slippage_bps": 0.0, "total_shortfall": 0.0}
            
        avg_slippage = sum(r.slippage_bps for r in self.results) / len(self.results)
        total_shortfall = sum(r.implementation_shortfall for r in self.results)
        
        return {
            "avg_slippage_bps": round(avg_slippage, 2),
            "total_shortfall": round(total_shortfall, 4)
        }
