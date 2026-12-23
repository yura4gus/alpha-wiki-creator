import sqlite3

from domain.order import Order
from ports.repository import OrderRepository


class SqliteOrderRepository(OrderRepository):
    def __init__(self, path: str) -> None:
        self.connection = sqlite3.connect(path)

    def get(self, order_id: str) -> Order | None:
        return None

    def save(self, order: Order) -> None:
        self.connection.execute("select 1")
