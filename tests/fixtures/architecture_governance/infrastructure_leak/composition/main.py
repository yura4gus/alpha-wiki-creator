from adapters.sqlite_repository import SqliteOrderRepository
from application.service import OrderService


def main() -> None:
    service = OrderService(SqliteOrderRepository(":memory:"))
    _ = service
