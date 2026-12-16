import asyncio
from dataclasses import dataclass, field
from typing import List, AsyncGenerator, Dict, Any, Optional
from datetime import datetime, timezone
import structlog

from src.core.models import Tick, Order, Fill, OrderSide, OrderType, OrderStatus

logger = structlog.get_logger()

@dataclass
class ReplayFill:
    order: Order
    fill_price: float
    fill_size: float

@dataclass
class ReplayResult:
    symbol: str
    fills: List[ReplayFill] = field(default_factory=list)
    final_inventory: float = 0.0
    realized_pnl: float = 0.0
    ticks_processed: int = 0

class ReplayEngine:
    """
    Deterministic event replay engine.
    
    Replays historical tick data through strategies and OMS,
    simulating fill matching and generating trade logs.
    """
    def __init__(self, speed_multiplier: float = 1.0):
        self.speed_multiplier = speed_multiplier
        self.ticks: List[Tick] = []

    def load_ticks(self, ticks: List[Tick]):
        self.ticks = sorted(ticks, key=lambda t: t.timestamp)
        logger.info("Loaded ticks for replay", count=len(self.ticks))

    async def run(
        self,
        strategy,
        on_quote_callback=None
    ) -> ReplayResult:
        """
        Replay all loaded ticks through the given strategy.
        
        Args:
            strategy: Strategy instance with on_tick() method
            on_quote_callback: Optional callback for quote events
            
        Returns:
            ReplayResult with fills, inventory, and PnL
        """
        result = ReplayResult(symbol="REPLAY")
        
        for tick in self.ticks:
            result.ticks_processed += 1
            
            # Get quotes from strategy
            quotes = strategy.on_tick(tick)
            
            if on_quote_callback:
                on_quote_callback(quotes, tick)
            
            # Simple fill simulation: if our bid >= tick ask, we get filled as buyer
            # If our ask <= tick bid, we get filled as seller
            for quote in quotes:
                if quote.get("action") == "QUOTE":
                    side = quote["side"]
                    price = quote["price"]
                    size = quote["size"]
                    
                    if side == OrderSide.BUY and price >= tick.ask_price:
                        fill = ReplayFill(
                            order=Order(
                                order_id=f"replay-{result.ticks_processed}",
                                client_order_id=f"replay-cl-{result.ticks_processed}",
                                symbol=tick.symbol,
                                side=OrderSide.BUY,
                                order_type=OrderType.LIMIT,
                                price=price,
                                size=size,
                                status=OrderStatus.FILLED
                            ),
                            fill_price=tick.ask_price,
                            fill_size=size
                        )
                        result.fills.append(fill)
                        result.final_inventory += size
                        strategy.update_inventory(OrderSide.BUY, size)
                        
                    elif side == OrderSide.SELL and price <= tick.bid_price:
                        fill = ReplayFill(
                            order=Order(
                                order_id=f"replay-{result.ticks_processed}",
                                client_order_id=f"replay-cl-{result.ticks_processed}",
                                symbol=tick.symbol,
                                side=OrderSide.SELL,
                                order_type=OrderType.LIMIT,
                                price=price,
                                size=size,
                                status=OrderStatus.FILLED
                            ),
                            fill_price=tick.bid_price,
                            fill_size=size
                        )
                        result.fills.append(fill)
                        result.final_inventory -= size
                        strategy.update_inventory(OrderSide.SELL, size)
        
        # Calculate realized PnL (simplified)
        if result.fills:
            avg_buy = sum(f.fill_price for f in result.fills if f.order.side == OrderSide.BUY)
            avg_sell = sum(f.fill_price for f in result.fills if f.order.side == OrderSide.SELL)
            result.realized_pnl = avg_sell - avg_buy
        
        logger.info(
            "Replay complete",
            ticks=result.ticks_processed,
            fills=len(result.fills),
            final_inventory=result.final_inventory,
            realized_pnl=result.realized_pnl
        )
        
        return result

    async def replay_from_db(self, db_client, symbol: str, start_time: datetime, end_time: datetime) -> ReplayResult:
        """Load ticks from database and replay them."""
        # This would query TimescaleDB for historical ticks
        # For now, return empty result
        logger.info("Would replay from DB", symbol=symbol, start=start_time, end=end_time)
        return ReplayResult(symbol=symbol)
