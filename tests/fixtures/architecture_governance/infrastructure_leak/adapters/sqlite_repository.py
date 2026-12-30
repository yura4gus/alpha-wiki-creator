import sqlite3


class SqliteOrderRepository:
    def __init__(self, path: str) -> None:
        self.connection = sqlite3.connect(path)
