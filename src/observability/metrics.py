from typing import Optional
import structlog

logger = structlog.get_logger()

try:
    from prometheus_client import Counter, Gauge, Histogram, start_http_server
    PROMETHEUS_AVAILABLE = True
except ImportError:
    PROMETHEUS_AVAILABLE = False
    logger.warning("prometheus_client not installed, metrics exporter will be in mock mode")

class MetricsExporter:
    """
    Prometheus metrics exporter for Trading Ops monitoring.
    
    Exposes metrics for:
    - Ticks processed per second
    - Active order count
    - Net inventory position
    - OMS round-trip latency
    - Error rates
    """
    def __init__(self, port: int = 8000):
        self.port = port
        if PROMETHEUS_AVAILABLE:
            self.ticks_counter = Counter("trading_ticks_total", "Total ticks processed", ["symbol"])
            self.active_orders_gauge = Gauge("trading_active_orders", "Number of active orders")
            self.inventory_gauge = Gauge("trading_inventory_position", "Net inventory position", ["symbol"])
            self.latency_histogram = Histogram("trading_latency_seconds", "Round-trip execution latency")
            self.error_counter = Counter("trading_errors_total", "Total operational errors", ["component"])
        else:
            self.ticks_counter = None
            self.active_orders_gauge = None
            self.inventory_gauge = None
            self.latency_histogram = None
            self.error_counter = None

    def start_server(self):
        """Start Prometheus metrics HTTP server."""
        if PROMETHEUS_AVAILABLE:
            start_http_server(self.port)
            logger.info("Prometheus metrics server started", port=self.port)
        else:
            logger.info("Mock metrics server enabled")

    def record_tick(self, symbol: str):
        if PROMETHEUS_AVAILABLE and self.ticks_counter:
            self.ticks_counter.labels(symbol=symbol).inc()

    def set_active_orders(self, count: int):
        if PROMETHEUS_AVAILABLE and self.active_orders_gauge:
            self.active_orders_gauge.set(count)

    def set_inventory(self, symbol: str, inventory: float):
        if PROMETHEUS_AVAILABLE and self.inventory_gauge:
            self.inventory_gauge.labels(symbol=symbol).set(inventory)

    def observe_latency(self, seconds: float):
        if PROMETHEUS_AVAILABLE and self.latency_histogram:
            self.latency_histogram.observe(seconds)

    def record_error(self, component: str):
        if PROMETHEUS_AVAILABLE and self.error_counter:
            self.error_counter.labels(component=component).inc()
