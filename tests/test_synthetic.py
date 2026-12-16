import pytest
import asyncio
from src.connectors.synthetic import SyntheticFeedGenerator

@pytest.mark.asyncio
async def test_synthetic_feed():
    generator = SyntheticFeedGenerator(symbol="TEST", base_price=100.0)
    ticks = []
    async for tick in generator.generate_ticks(interval_seconds=0.01):
        ticks.append(tick)
        if len(ticks) >= 5:
            break
            
    assert len(ticks) == 5
    for t in ticks:
        assert t.symbol == "TEST"
        assert t.bid_price < t.ask_price
        assert t.last_price is not None
