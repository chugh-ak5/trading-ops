from dataclasses import dataclass
from typing import Dict, List
from src.core.models import Tick

@dataclass
class MicrostructureMetrics:
    symbol: str
    spread_capture: float
    realized_spread: float
    adverse_selection: float
    inventory_pnl: float

class MicrostructureAnalyzer:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.ticks: List[Tick] = []

    def add_tick(self, tick: Tick):
        self.ticks.append(tick)

    def calculate_metrics(self) -> Dict[str, float]:
        if len(self.ticks) < 2:
            return {}

        spreads = [t.ask_price - t.bid_price for t in self.ticks]
        avg_spread = sum(spreads) / len(spreads)
        
        # Simplified adverse selection proxy: price movement post-spread widening
        adverse_selection = abs(self.ticks[-1].last_price - self.ticks[0].last_price)
        
        return {
            "realized_spread": avg_spread,
            "adverse_selection": adverse_selection
        }
