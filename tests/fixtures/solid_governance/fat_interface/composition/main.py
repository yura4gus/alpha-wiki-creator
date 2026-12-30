from adapters.sqlite_repository import SqliteOrderStore
from application.service import OrderService
from domain.money import Money
from domain.order import Order


def main() -> None:
    store = SqliteOrderStore(":memory:")
    service = OrderService(store)
    service.place(Order("o-1", Money(100)))
