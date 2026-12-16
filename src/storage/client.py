import asyncio
from datetime import datetime
import psycopg
import structlog
from typing import List, Optional

from src.core.models import Tick, Order, Fill

logger = structlog.get_logger()

class TimescaleDBClient:
    def __init__(self, dsn: str = "postgresql://trading:tradingpassword@localhost:5432/trading_db"):
        self.dsn = dsn

    async def connect(self):
        self.conn = await psycopg.AsyncConnection.connect(self.dsn)
        logger.info("Connected to TimescaleDB")
        await self.init_schema()

    async def close(self):
        if self.conn:
            await self.conn.close()
            logger.info("Closed TimescaleDB connection")

    async def init_schema(self):
        async with self.conn.cursor() as cur:
            # Create ticks hypertable schema
            await cur.execute("""
                CREATE TABLE IF NOT EXISTS ticks (
                    symbol VARCHAR(32) NOT NULL,
                    timestamp TIMESTAMPTZ NOT NULL,
                    bid_price DOUBLE PRECISION NOT NULL,
                    ask_price DOUBLE PRECISION NOT NULL,
                    bid_size DOUBLE PRECISION NOT NULL,
                    ask_size DOUBLE PRECISION NOT NULL,
                    last_price DOUBLE PRECISION,
                    last_size DOUBLE PRECISION
                );
            """)
            # Create hypertables if not already converted
            await cur.execute("""
                SELECT create_hypertable('ticks', 'timestamp', if_not_exists => TRUE);
            """)

            # Create orders table
            await cur.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    order_id VARCHAR(64) PRIMARY KEY,
                    client_order_id VARCHAR(64) NOT NULL,
                    symbol VARCHAR(32) NOT NULL,
                    side VARCHAR(16) NOT NULL,
                    order_type VARCHAR(16) NOT NULL,
                    price DOUBLE PRECISION NOT NULL,
                    size DOUBLE PRECISION NOT NULL,
                    status VARCHAR(32) NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL
                );
            """)

            # Create fills table
            await cur.execute("""
                CREATE TABLE IF NOT EXISTS fills (
                    fill_id VARCHAR(64) PRIMARY KEY,
                    order_id VARCHAR(64) NOT NULL,
                    symbol VARCHAR(32) NOT NULL,
                    side VARCHAR(16) NOT NULL,
                    price DOUBLE PRECISION NOT NULL,
                    size DOUBLE PRECISION NOT NULL,
                    timestamp TIMESTAMPTZ NOT NULL
                );
            """)
            await self.conn.commit()
            logger.info("Database schema initialized successfully")

    async def insert_tick(self, tick: Tick):
        async with self.conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO ticks (symbol, timestamp, bid_price, ask_price, bid_size, ask_size, last_price, last_size)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    tick.symbol,
                    tick.timestamp,
                    tick.bid_price,
                    tick.ask_price,
                    tick.bid_size,
                    tick.ask_size,
                    tick.last_price,
                    tick.last_size,
                ),
            )
            await self.conn.commit()
