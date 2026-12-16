# Trading Ops Platform

An integrated production-grade platform for quant trading, market making, execution operations, and AI agent monitoring.

## Comprehensive Architecture & Built Modules (v0.1.0)

1. **`src/core/`**: Core Pydantic data models (`Tick`, `Bar`, `Order`, `Fill`) with timezone-aware UTC timestamps and strict typing.
2. **`src/connectors/synthetic.py`**: High-frequency Geometric Brownian Motion (GBM) tick generator for offline backtesting and deterministic strategy development.
3. **`src/connectors/alpaca_live.py`**: Concrete Alpaca Paper/Live REST & WebSocket connector for real-time market data streaming and order submission.
4. **`src/bus/redis_bus.py`**: Redis Streams event bus backing low-latency microservice pub/sub and consumer groups.
5. **`src/execution/oms.py`**: Order Management System (OMS) featuring idempotent order state machines (`NEW`, `FILLED`, `CANCELED`), client order ID tracking, and fill reconciliation.
6. **`src/execution/risk_limits.py`**: Pre-trade risk engine enforcing max order sizes, position position caps, and fat-finger price deviation circuit breakers.
7. **`src/strategies/`**: Unified strategy interface with an **Avellaneda-Stoikov Market Maker** implementation incorporating inventory risk adjustment.
8. **`src/replay/engine.py`**: Deterministic event replay engine for historical tick backtesting and fill simulation.
9. **`src/analytics/microstructure.py` & `src/analytics/tca.py`**: Quantitative microstructure analysis (realized spread vs. adverse selection) and Transaction Cost Analysis (slippage and implementation shortfall).
10. **`src/agents/ops_sentinel.py`**: AI risk & SRE sentinel agent monitoring inventory limits, drawdown thresholds, and operational feed heartbeats.
11. **`src/observability/metrics.py`**: Prometheus metrics exporter (`prometheus_client`) for monitoring ticks per second, active orders, net inventory, and latency.

## Project Structure

```
ops/
├── docker-compose.yml              # TimescaleDB + Redis infrastructure stack
├── pyproject.toml                  # Python dependencies & build config
├── README.md                       # Comprehensive platform documentation
├── src/
│   ├── core/                       # Shared data models & configuration
│   ├── bus/                        # Redis Streams event bus
│   ├── connectors/                 # Alpaca live adapter & synthetic feed generator
│   ├── storage/                    # TimescaleDB async client & schema init
│   ├── execution/                  # OMS order lifecycle & pre-trade risk engine
│   ├── strategies/                 # Unified strategy interface & Market Maker
│   ├── replay/                     # Deterministic tick replay engine
│   ├── analytics/                  # Microstructure analytics & TCA
│   ├── agents/                     # AI risk & SRE sentinel agent
│   └── observability/              # Prometheus metrics exporter
└── tests/                          # Comprehensive pytest unit tests
```

## Quick Start & Testing

1. Install dependencies (requires Python 3.12+):
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -e ".[dev]"
   ```

2. Run test suite:
   ```bash
   PYTHONPATH=. .venv/bin/pytest
   ```
