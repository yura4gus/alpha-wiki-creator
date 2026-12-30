from typing import Protocol

from domain.order import Order


class OrderReader(Protocol):
    def get(self, order_id: str) -> Order | None: ...
    def list_all(self) -> list[Order]: ...
