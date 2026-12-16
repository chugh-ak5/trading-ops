import pytest
from datetime import datetime, timezone
from src.core.models import Tick, Order, OrderSide, OrderType, OrderStatus, Fill
from src.replay.engine import ReplayEngine
from src.strategies.market_maker import AvellanedaStoikovMarketMaker
from src.execution.risk_limits import PreTradeRiskEngine
from src.analytics.tca import TransactionCostAnalyzer

@pytest.mark.asyncio
async def test_replay_engine():
    engine = ReplayEngine()
    
    ticks = [
        Tick(
            symbol="AAPL",
            timestamp=datetime.now(timezone.utc),
            bid_price=174.95,
            ask_price=175.05,
            bid_size=100.0,
            ask_size=100.0,
            last_price=175.00,
            last_size=50.0
        ),
        Tick(
            symbol="AAPL",
            timestamp=datetime.now(timezone.utc),
            bid_price=175.00,
            ask_price=175.10,
            bid_size=100.0,
            ask_size=100.0,
            last_price=175.05,
            last_size=50.0
        )
    ]
    
    engine.load_ticks(ticks)
    strategy = AvellanedaStoikovMarketMaker(symbol="AAPL", target_spread=0.02)
    
    result = await engine.run(strategy)
    assert result.ticks_processed == 2
    assert result.symbol == "REPLAY"

def test_pre_trade_risk_engine():
    risk_engine = PreTradeRiskEngine(max_order_size=500.0, max_position=1000.0, max_price_deviation=0.05)
    
    tick = Tick(
        symbol="AAPL",
        timestamp=datetime.now(timezone.utc),
        bid_price=174.95,
        ask_price=175.05,
        bid_size=100.0,
        ask_size=100.0,
        last_price=175.00,
        last_size=50.0
    )
    
    # Valid order
    valid_order = Order(
        order_id="ord-1",
        client_order_id="cl-1",
        symbol="AAPL",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=175.00,
        size=100.0
    )
    assert risk_engine.validate_order(valid_order, tick, current_position=0.0) is True
    
    # Invalid order (exceeds max size)
    too_large_order = Order(
        order_id="ord-2",
        client_order_id="cl-2",
        symbol="AAPL",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=175.00,
        size=1000.0
    )
    assert risk_engine.validate_order(too_large_order, tick, current_position=0.0) is False
    
    # Invalid order (fat finger price deviation)
    fat_finger_order = Order(
        order_id="ord-3",
        client_order_id="cl-3",
        symbol="AAPL",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=200.00, # way above mid 175.00
        size=100.0
    )
    assert risk_engine.validate_order(fat_finger_order, tick, current_position=0.0) is False

def test_transaction_cost_analyzer():
    tca = TransactionCostAnalyzer()
    
    order = Order(
        order_id="ord-tca-1",
        client_order_id="cl-tca-1",
        symbol="AAPL",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=175.00,
        size=100.0
    )
    
    fill = Fill(
        fill_id="fill-1",
        order_id="ord-tca-1",
        symbol="AAPL",
        side=OrderSide.BUY,
        price=175.05, # slightly higher than expected arrival price
        size=100.0
    )
    
    result = tca.analyze_fill(order, fill, arrival_price=175.00)
    assert result.slippage_bps > 0.0
    assert result.implementation_shortfall > 0.0
    
    summary = tca.get_summary()
    assert summary["avg_slippage_bps"] == result.slippage_bps
    assert summary["total_shortfall"] == result.implementation_shortfall
