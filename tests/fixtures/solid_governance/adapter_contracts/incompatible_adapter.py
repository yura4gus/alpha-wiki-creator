"""Incompatible OrderRepository adapter fixtures for LSP/OCP regression coverage."""


class LossyOrderRepository:
    def __init__(self) -> None:
        self._orders = {}

    def get(self, order_id: str):
        return None

    def save(self, order) -> None:
        # Regression: accepts save but silently drops the order.
        return None


class GetOnlyRepository:
    def get(self, order_id: str):
        return None
