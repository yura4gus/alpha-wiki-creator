from adapters.sqlite_repository import SqliteOrderRepository
from application.service import OrderService
from domain.money import Money
from domain.order import Order


def main() -> None:
    repository = SqliteOrderRepository(":memory:")
    service = OrderService(repository, repository)
    service.place(Order("o-1", Money(100)))
