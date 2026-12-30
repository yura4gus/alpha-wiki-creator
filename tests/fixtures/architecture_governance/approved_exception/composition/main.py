from adapters.sqlite_repository import SqliteOrderRepository
from application.service import OrderService
from domain.order import Order


def main() -> None:
    service = OrderService(SqliteOrderRepository(":memory:"))
    service.place(Order())
