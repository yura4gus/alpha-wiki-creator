import sqlite3

from adapters.sqlite_repository import SqliteOrderRepository
from domain.money import Money


class Order:
    def __init__(self, order_id: str, total: Money) -> None:
        self.order_id = order_id
        self.total = total
        self.infrastructure = sqlite3
        self.adapter = SqliteOrderRepository
