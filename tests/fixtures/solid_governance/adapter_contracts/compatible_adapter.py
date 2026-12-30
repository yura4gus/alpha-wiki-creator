"""Compatible behavioral OrderRepository adapter fixture (no network/secrets)."""


class MemoryOrderRepository:
    def __init__(self) -> None:
        self._orders = {}

    def get(self, order_id: str):
        return self._orders.get(order_id)

    def save(self, order) -> None:
        key = order.get("order_id") if isinstance(order, dict) else getattr(order, "order_id", None)
        if key is None:
            raise ValueError("order_id required")
        self._orders[key] = order
