# trading-ops

A production-pattern monorepo for **market making, quant strategy research, execution operations, and AI-assisted risk monitoring** — built around an event-driven architecture with explicit message contracts between ingestion, strategy, execution, and observability tiers.

> **Design philosophy:** every component communicates through typed events and clean interfaces. Producers and consumers are swappable (synthetic feed → live Alpaca feed, in-memory OMS → broker adapter) without touching each other. The replay engine is simply "publish historical events into the same pipeline," which makes backtesting, paper trading, and live operation structurally identical.

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                            trading-ops                                │
│                                                                       │
│   ┌─────────────┐     ┌──────────────┐     ┌───────────────────────┐  │
│   │  Feed Layer  │     │  Event Bus   │     │     Strategy Layer     │ │
│   │              │     │              │     │                        │ │
│   │ synthetic ───┼────▶│ Redis        │────▶│ BaseStrategy (ABC)     │ │
│   │ Alpaca WS ───┼────▶│ Streams      │     │  ├─ Avellaneda-        │ │
│   │              │     │ (consumer    │     │  │  Stoikov MM         │ │
│   │ replay ◀─────┼─────│  groups)     │     │  └─ Stat Arb (roadmap) │ │
│   └─────────────┘     └──────┬───────┘     └───────────┬────────────┘ │
│                              │                         │ quote intents │
│                              │                         ▼               │
│                              │              ┌────────────────────┐     │
│                              │              │  Risk Gate          │     │
│                              │              │  max size / pos cap │     │
│                              │              │  fat-finger check   │     │
│                              │              └──────────┬─────────┘     │
│                              │                         │ approved      │
│                              │                         ▼               │
│                              │              ┌────────────────────┐     │
│                              │              │   Execution Layer   │     │
│                              │              │  OMS state machine  │     │
│                              │              │  fill reconciliation│     │
│                              │              │  broker adapters    │     │
│                              │              └──────────┬─────────┘     │
│                              ▼                         ▼               │
│   ┌─────────────────────────────────────────────────────────────────┐  │
│   │                        Storage Layer                             │  │
│   │   TimescaleDB (ticks/orders/fills hypertables)  ·  Redis (hot)  │  │
│   └─────────────────────────────────────────────────────────────────┘  │
│                                                                       │
│   ┌─────────────────────┐  ┌──────────────────┐  ┌──────────────────┐  │
│   │  Analytics Tier      │  │  Agent Tier      │  │  Observability   │  │
│   │  microstructure      │  │  OpsSentinel     │  │  Prometheus      │  │
│   │  spread / adverse    │  │  inventory &     │  │  metrics         │  │
│   │  selection           │  │  drawdown risk   │  │  exporter        │  │
│   │  TCA: slippage,      │  │  alerts          │  │                  │  │
│   │  impl. shortfall     │  │                  │  │                  │  │
│   └─────────────────────┘  └──────────────────┘  └──────────────────┘  │
└──────────────────────────────────────────────────────────────────────┘
```

### Event flow (one full cycle)

1. **Ingestion** — `SyntheticFeedGenerator` or `AlpacaConnector.stream_quotes()` emits normalized `Tick` events.
2. **Bus** — events land on Redis Streams; strategy consumers use consumer groups for at-least-once delivery and horizontal scaling.
3. **Strategy** — the strategy consumes ticks, computes target quotes (e.g., inventory-adjusted reservation price for the MM).
4. **Risk gate** — every proposed order passes the pre-trade risk engine (size caps, position caps, fat-finger deviation).
5. **Execution** — the OMS assigns ids, manages the order state machine, and reconciles fills.
6. **Persistence & analytics** — ticks/orders/fills persist to TimescaleDB hypertables; TCA and microstructure analyzers consume them downstream.

---

## Module Reference

### `src/core/` — Canonical data models
Pydantic v2 models with strict typing and timezone-aware UTC timestamps everywhere:

| Model | Purpose |
| :--- | :--- |
| `Tick` | Normalized quote snapshot (bid/ask/size, last trade) |
| `Bar` | OHLCV aggregate with VWAP |
| `Order` | Order with `OrderSide`, `OrderType`, and a 6-state lifecycle (`NEW → PENDING → PARTIALLY_FILLED → FILLED`, plus `CANCELED`/`REJECTED`) |
| `Fill` | Execution record keyed back to its parent order |

Timezone discipline is deliberate: exchange timestamps, bus events, and DB rows are all UTC-aware, which is a prerequisite for correct multi-venue reconciliation later.

### `src/connectors/` — Feed & broker adapters
- **`synthetic.py`** — GBM random-walk tick generator with configurable volatility and spread. Runs fully offline; every downstream component (strategy, OMS, replay, analytics) is testable without credentials or network.
- **`alpaca_live.py`** — Alpaca Paper/Live adapter:
  - WebSocket quote streaming normalized into `Tick` objects
  - REST order submission / cancellation / status (`httpx.AsyncClient`)
  - Account and position queries
  - Configurable feed tier (`iex` free tier / `sip` consolidated)

### `src/bus/redis_bus.py` — Redis Streams event bus
Consumer-group based pub/sub (`XADD` / `XREADGROUP` / `XACK`) for decoupled microservices: ingestion, strategies, and OMS can run as separate processes sharing only the stream contract.

### `src/execution/` — Order management & risk
- **`oms.py`** — Order Management System with idempotent order creation (client order IDs), state transitions, and fill reconciliation.
- **`risk_limits.py`** — Pre-trade risk gate acting as a circuit breaker between strategy intent and order placement:
  - Maximum order size
  - Maximum aggregate position (per-side inventory caps)
  - Fat-finger check: rejects orders deviating >5% from the touch mid

### `src/strategies/` — Strategy layer
- **`base.py`** — `BaseStrategy` ABC: the single interface every strategy implements (`on_tick(tick) -> actions`).
- **`market_maker.py`** — Avellaneda-Stoikov style market maker:
  - Reservation price = mid − (inventory × risk aversion × mid), so quotes skew *away* from accumulating risk
  - Configurable target spread and order size
  - Inventory tracking updated on every fill

### `src/replay/engine.py` — Deterministic backtest & replay
Replays historical `Tick` sequences through any strategy with a simplified passive-fill model (a resting buy quote fills when the quote crosses the ask; mirrored for sells). Returns a `ReplayResult` with fill log, final inventory, and realized PnL — the same code path serves offline research and live debugging.

### `src/analytics/` — Quantitative analysis
- **`microstructure.py`** — Realized spread vs. quoted spread and adverse-selection proxies, the first diagnostics for "are my quotes capturing spread or getting picked off?"
- **`tca.py`** — Transaction Cost Analysis:
  - **Slippage** in basis points vs. arrival price, signed correctly per side
  - **Implementation shortfall** in currency terms
  - Aggregate summary (average slippage, total shortfall)

### `src/agents/ops_sentinel.py` — AI risk & SRE sentinel
Monitoring agent that watches operational risk invariants:
- Inventory-limit breaches (per-symbol net position vs. max)
- Intraday drawdown circuit breaker (configurable % threshold)
- Feed heartbeat tracking (staleness detection, extension point for LLM-driven incident summaries)

Emits structured `SentinelAlert` records (`INFO` / `WARNING` / `CRITICAL`) consumable by alerting sinks (Slack/Discord/webhook).

### `src/observability/metrics.py` — Prometheus exporter
Instrumentation for ops dashboards:

| Metric | Type | Labels |
| :--- | :--- | :--- |
| `trading_ticks_total` | Counter | `symbol` |
| `trading_active_orders` | Gauge | — |
| `trading_inventory_position` | Gauge | `symbol` |
| `trading_latency_seconds` | Histogram | — |
| `trading_errors_total` | Counter | `component` |

Degrades gracefully to no-op mode when `prometheus_client` is absent.

### `src/storage/client.py` — TimescaleDB persistence
Async PostgreSQL/TimescaleDB client (`psycopg3`) that provisions hypertables for `ticks` (time-partitioned) and tables for `orders`/`fills`. Continuous aggregates make server-side candle construction a migration away.

---

## Infrastructure

`docker-compose.yml` provisions the runtime stack:

| Service | Image | Role |
| :--- | :--- | :--- |
| `timescaledb` | `timescale/timescaledb:latest-pg16` | Time-series storage (ticks, orders, fills) |
| `redis` | `redis:7.2-alpine` | Event bus (Streams) + hot state |

```bash
docker compose up -d
```

---

## Getting Started

### Prerequisites
- Python ≥ 3.12 (developed on 3.14)
- Docker (for TimescaleDB + Redis)

### Installation

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"
```

### Running the test suite

```bash
PYTHONPATH=. .venv/bin/pytest
```

Current coverage: synthetic feed generation, OMS lifecycle (create → fill → cancel), market-maker quoting & inventory skew, replay engine end-to-end, pre-trade risk gate (size/position/fat-finger), and TCA computation (slippage sign conventions + summaries).

### Configuration
Infrastructure endpoints are constructor-injected with sensible local defaults (`localhost:5432`, `localhost:6379`); Alpaca credentials are passed explicitly to `AlpacaConnector` — nothing secret lives in the repo. A `pydantic-settings` based config layer is on the roadmap for environment-file driven setup.

---

## Design Decisions & Trade-offs

| Decision | Rationale |
| :--- | :--- |
| **Synthetic feed first** | Entire pipeline is verifiable offline; live connectors are swap-ins, not prerequisites |
| **Redis Streams over Kafka (v1)** | One dependency covers bus + hot state; consumer groups give the scaling story without Kafka's operational weight. Migration path is documented, not needed yet |
| **Passive-fill model in replay** | Honest simplicity: a simplified fill model beats a fake queue-position model. Queue simulation is the natural next upgrade once depth data is available |
| **Risk gate between strategy and OMS** | Mirrors production trading stacks: strategy intent never reaches the broker without risk approval |
| **UTC-aware datetimes end-to-end** | Eliminates an entire class of reconciliation bugs before multi-venue data exists |
| **Agents propose, humans approve** | The sentinel raises alerts and risk assessments; it does not autonomously alter orders |

---

## Roadmap

- [ ] **Redis Streams wiring** — connect the synthetic feed → bus → strategy → OMS as separate consumer-group processes
- [ ] **Statistical arbitrage / pairs strategy** — cointegration-based (ADF/Engle-Granger) strategy behind the same `BaseStrategy` interface
- [ ] **Exchange session calendar** — NYSE sessions, halts, and auction awareness in ingestion
- [ ] **Queue-position fill model** — upgrade the replay engine with depth-based queue simulation
- [ ] **Corporate actions handling** — raw prices + adjustment factors kept separately for survivorship-safe research
- [ ] **LLM-powered incident summaries** — OpsSentinel generating human-readable incident reports and runbook proposals
- [ ] **Grafana dashboards** — desk-facing views over the Prometheus exporter (inventory, spread capture, latency)
- [ ] **Alpaca paper-trading integration test** — full loop against the paper environment

---

## Repository Layout

```
trading-ops/
├── docker-compose.yml          # TimescaleDB + Redis stack
├── pyproject.toml              # Dependencies & packaging (editable install)
├── .gitignore
├── src/
│   ├── core/models.py          # Tick / Bar / Order / Fill (Pydantic v2)
│   ├── bus/redis_bus.py        # Redis Streams event bus
│   ├── connectors/
│   │   ├── synthetic.py        # GBM tick generator
│   │   └── alpaca_live.py      # Alpaca REST + WebSocket adapter
│   ├── storage/client.py       # TimescaleDB async client & hypertables
│   ├── execution/
│   │   ├── oms.py              # Order state machine & fills
│   │   └── risk_limits.py      # Pre-trade risk gate
│   ├── strategies/
│   │   ├── base.py             # BaseStrategy ABC
│   │   └── market_maker.py     # Avellaneda-Stoikov MM
│   ├── replay/engine.py        # Deterministic replay & fill simulation
│   ├── analytics/
│   │   ├── microstructure.py   # Spread / adverse selection
│   │   └── tca.py              # Slippage & implementation shortfall
│   ├── agents/ops_sentinel.py  # Risk & ops monitoring agent
│   └── observability/metrics.py# Prometheus exporter
└── tests/
    ├── test_synthetic.py
    ├── test_trading_system.py  # OMS + market maker
    └── test_new_modules.py     # Replay + risk limits + TCA
```

---

## References & Prior Art

- Avellaneda, M. & Lee, J.-H. (2010). *Statistical Arbitrage in the U.S. Equities Market.* Quantitative Finance.
- Stoikov, S. — inventory-risk reservation pricing in market making.
- Perold, A. (1988). *The Implementation Shortfall: Paper versus Reality.* Journal of Portfolio Management.
- Alpaca Markets API documentation — paper trading & market data feeds.

---

**Status:** v0.1.0 — foundation complete, test suite green. Active development; see roadmap above.
