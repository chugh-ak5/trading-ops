import asyncio
import random
from datetime import datetime, timezone
from typing import AsyncGenerator
import structlog

from src.core.models import Tick

logger = structlog.get_logger()

class SyntheticFeedGenerator:
    def __init__(self, symbol: str = "AAPL", base_price: float = 175.0, volatility: float = 0.001):
        self.symbol = symbol
        self.price = base_price
        self.volatility = volatility

    async def generate_ticks(self, interval_seconds: float = 0.1) -> AsyncGenerator[Tick, None]:
        logger.info("Starting synthetic tick generator", symbol=self.symbol, base_price=self.price)
        while True:
            return_pct = random.gauss(0, self.volatility)
            self.price = max(1.0, self.price * (1.0 + return_pct))
            
            spread = max(0.01, round(self.price * 0.0005, 2))
            mid = round(self.price, 2)
            bid = round(mid - spread / 2, 2)
            ask = round(mid + spread / 2, 2)
            
            tick = Tick(
                symbol=self.symbol,
                timestamp=datetime.now(timezone.utc),
                bid_price=bid,
                ask_price=ask,
                bid_size=round(random.uniform(100, 1000), 2),
                ask_size=round(random.uniform(100, 1000), 2),
                last_price=mid,
                last_size=round(random.uniform(10, 200), 2)
            )
            
            yield tick
            await asyncio.sleep(interval_seconds)
