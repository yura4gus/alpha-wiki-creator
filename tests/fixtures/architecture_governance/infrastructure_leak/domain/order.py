import sqlite3

from adapters.sqlite_repository import SqliteOrderRepository


class Order:
    def fresh_repository(self) -> SqliteOrderRepository:
        sqlite3.connect(":memory:")
        return SqliteOrderRepository(":memory:")
