# Trading Ops Platform

An integrated platform for quant trading, market making, execution operations, and AI agent monitoring.

## What is Built (v0.1.0)

- **Core Data Models**: Pydantic models for `Tick`, `Bar`, `Order`, and `Fill` with timezone-aware UTC timestamps.
- **Synthetic Feed Generator**: High-frequency Geometric Brownian Motion (GBM) tick generator for offline backtesting and strategy development.
- **Order Management System (OMS)**: Idempotent order state machine (`NEW`, `FILLED`, `CANCELED`), client order ID tracking, and fill reconciliation.
- **Market Making Strategy**: Avellaneda-Stoikov inventory-skewed quoting model adjusting bid/ask spreads based on net inventory risk.
- **TimescaleDB Persistence**: Database client and hypertable schema initialization for time-series tick and order data.

## Roadmap & Upcoming Features

- **Alpaca Connector**: Real-time websocket & REST connector for Alpaca Paper / Live trading.
- **Redis Streams Event Bus**: Low-latency event-driven pub/sub backbone connecting ingestion, OMS, and strategies.
- **Statistical Arbitrage / Pairs Strategy**: Cointegration-based trading strategy sharing the unified strategy interface.
- **AI Ops & Risk Agents**: LLM-powered monitoring agents watching system health, inventory risk, and operational runbooks.

## Project Structure

```
ops/
├── docker-compose.yml              # TimescaleDB + Redis infrastructure stack
├── pyproject.toml                  # Python dependencies & build config
├── README.md                       # Project documentation
├── src/
│   ├── core/                       # Shared data models & configuration
│   ├── connectors/                 # Synthetic feed generator (Alpaca upcoming)
│   ├── storage/                    # TimescaleDB async client & schema init
│   ├── execution/                  # OMS order lifecycle & broker adapters
│   └── strategies/                 # Unified strategy interface (Market Making & Stat Arb)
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
