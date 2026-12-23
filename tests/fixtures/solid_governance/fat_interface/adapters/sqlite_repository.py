import sqlite3

from domain.order import Order
from ports.repository import OrderStore


class SqliteOrderStore(OrderStore):
    def __init__(self, path: str) -> None:
        self.connection = sqlite3.connect(path)

    def get(self, order_id: str) -> Order | None:
        return None

    def list_all(self) -> list[Order]:
        return []

    def save(self, order: Order) -> None:
        self.connection.execute("select 1")

    def delete(self, order_id: str) -> None:
        return None

    def count(self) -> int:
        return 0

    def clear(self) -> None:
        return None
