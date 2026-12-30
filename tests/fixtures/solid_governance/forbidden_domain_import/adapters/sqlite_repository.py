import sqlite3

from ports.repository import OrderRepository


class SqliteOrderRepository(OrderRepository):
    def __init__(self, path: str) -> None:
        self.connection = sqlite3.connect(path)

    def get(self, order_id: str) -> object | None:
        return None

    def save(self, order: object) -> None:
        self.connection.execute("select 1")
