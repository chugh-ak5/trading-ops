import asyncio
import json
from typing import AsyncGenerator, Optional, Dict, Any
from datetime import datetime, timezone
import httpx
import websockets
import structlog

from src.core.models import Tick, Order, Fill, OrderSide, OrderType, OrderStatus

logger = structlog.get_logger()

class AlpacaConnector:
    """
    Alpaca broker & data adapter for Paper/Live trading.
    
    Supports:
    - Real-time market data via WebSocket
    - Order submission via REST API
    - Account & position queries
    """
    
    PAPER_BASE_URL = "https://paper-api.alpaca.markets"
    DATA_BASE_URL = "https://data.alpaca.markets"
    PAPER_WS_URL = "wss://paper-api.alpaca.markets/v2/stream"
    DATA_WS_URL = "wss://data.alpaca.markets/v2/stream"
    
    def __init__(
        self,
        api_key: str,
        secret_key: str,
        paper: bool = True,
        data_feed: str = "iex"  # "iex" (free) or "sip" (paid)
    ):
        self.api_key = api_key
        self.secret_key = secret_key
        self.paper = paper
        self.data_feed = data_feed
        self.base_url = self.PAPER_BASE_URL if paper else "https://api.alpaca.markets"
        self.ws_url = self.DATA_WS_URL if data_feed == "sip" else "wss://data.alpaca.markets/v2/stream"
        self._client: Optional[httpx.AsyncClient] = None
        
    async def connect(self):
        """Initialize HTTP client."""
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "APCA-API-KEY-ID": self.api_key,
                "APCA-API-SECRET-KEY": self.secret_key,
                "Content-Type": "application/json"
            },
            timeout=30.0
        )
        logger.info("Alpaca connector initialized", paper=self.paper, feed=self.data_feed)
        
    async def close(self):
        if self._client:
            await self._client.aclose()
            
    async def stream_quotes(self, symbols: list[str]) -> AsyncGenerator[Tick, None]:
        """
        Stream real-time quotes from Alpaca WebSocket.
        
        Args:
            symbols: List of ticker symbols to subscribe to
            
        Yields:
            Tick objects normalized from Alpaca feed
        """
        ws_url = f"{self.ws_url}?feeds={self.data_feed}"
        
        async with websockets.connect(ws_url) as ws:
            # Subscribe to quotes
            subscribe_msg = {
                "action": "subscribe",
                "quotes": symbols,
                "trades": symbols
            }
            await ws.send(json.dumps(subscribe_msg))
            logger.info("Subscribed to Alpaca quotes", symbols=symbols)
            
            try:
                async for message in ws:
                    data = json.loads(message)
                    
                    if data.get("type") == "quote":
                        tick = Tick(
                            symbol=data["symbol"],
                            timestamp=datetime.fromisoformat(data["t"].replace("Z", "+00:00")),
                            bid_price=float(data["bp"]),
                            ask_price=float(data["ap"]),
                            bid_size=float(data["bs"]),
                            ask_size=float(data["as"]),
                        )
                        yield tick
                        
            except websockets.exceptions.ConnectionClosed:
                logger.warning("Alpaca WebSocket connection closed")
                
    async def get_account(self) -> Dict[str, Any]:
        """Get account information."""
        if not self._client:
            await self.connect()
            
        response = await self._client.get("/v2/account")
        response.raise_for_status()
        return response.json()
        
    async def get_positions(self) -> list[Dict[str, Any]]:
        """Get current positions."""
        if not self._client:
            await self.connect()
            
        response = await self._client.get("/v2/positions")
        response.raise_for_status()
        return response.json()
        
    async def submit_order(
        self,
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        qty: float,
        limit_price: Optional[float] = None,
        time_in_force: str = "day"
    ) -> Dict[str, Any]:
        """
        Submit an order to Alpaca.
        
        Args:
            symbol: Ticker symbol
            side: BUY or SELL
            order_type: LIMIT or MARKET
            qty: Order quantity
            limit_price: Required for LIMIT orders
            time_in_force: day, gtc, opg, clp, ioc, fok
            
        Returns:
            Order response from Alpaca
        """
        if not self._client:
            await self.connect()
            
        payload = {
            "symbol": symbol,
            "side": side.value.lower(),
            "type": order_type.value.lower(),
            "qty": str(qty),
            "time_in_force": time_in_force
        }
        
        if order_type == OrderType.LIMIT and limit_price:
            payload["limit_price"] = str(limit_price)
            
        response = await self._client.post("/v2/orders", json=payload)
        response.raise_for_status()
        
        order_data = response.json()
        logger.info(
            "Order submitted to Alpaca",
            order_id=order_data.get("id"),
            symbol=symbol,
            side=side.value,
            qty=qty
        )
        return order_data
        
    async def cancel_order(self, order_id: str) -> Dict[str, Any]:
        """Cancel an order."""
        if not self._client:
            await self.connect()
            
        response = await self._client.delete(f"/v2/orders/{order_id}")
        response.raise_for_status()
        return response.json()
        
    async def get_order(self, order_id: str) -> Dict[str, Any]:
        """Get order status."""
        if not self._client:
            await self.connect()
            
        response = await self._client.get(f"/v2/orders/{order_id}")
        response.raise_for_status()
        return response.json()
