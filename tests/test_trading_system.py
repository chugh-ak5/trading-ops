import pytest
from datetime import datetime, timezone
from src.core.models import Tick, OrderSide, OrderType, OrderStatus
from src.execution.oms import OrderManagementSystem
from src.strategies.market_maker import AvellanedaStoikovMarketMaker

def test_oms_workflow():
    oms = OrderManagementSystem()
    order = oms.create_order(
        symbol="AAPL",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        price=174.50,
        size=100.0
    )
    
    assert order.status == OrderStatus.NEW
    assert order.order_id in oms.orders
    
    fill = oms.add_fill(order.order_id, price=174.50, size=100.0)
    assert fill.size == 100.0
    assert order.status == OrderStatus.FILLED
    assert len(oms.fills) == 1

def test_market_maker_strategy():
    mm = AvellanedaStoikovMarketMaker(symbol="AAPL", target_spread=0.10, inventory_risk_gamma=0.01)
    
    tick = Tick(
        symbol="AAPL",
        timestamp=datetime.now(timezone.utc),
        bid_price=174.95,
        ask_price=175.05,
        bid_size=500.0,
        ask_size=500.0,
        last_price=175.00,
        last_size=100.0
    )
    
    quotes = mm.on_tick(tick)
    assert len(quotes) == 2
    
    bid_action = quotes[0]
    ask_action = quotes[1]
    
    assert bid_action["side"] == OrderSide.BUY
    assert ask_action["side"] == OrderSide.SELL
    assert bid_action["price"] < ask_action["price"]
    
    # Test inventory skew
    mm.update_inventory(OrderSide.BUY, 1000.0) # Long inventory
    skewed_quotes = mm.on_tick(tick)
    assert skewed_quotes[0]["price"] < bid_action["price"]
