from typing import Protocol

from domain.order import Order


class OrderWriter(Protocol):
    def save(self, order: Order) -> None: ...
    def delete(self, order_id: str) -> None: ...
