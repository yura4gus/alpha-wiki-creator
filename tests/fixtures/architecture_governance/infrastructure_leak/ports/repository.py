from typing import Protocol

from domain.order import Order


class OrderRepository(Protocol):
    def save(self, order: Order) -> None: ...
