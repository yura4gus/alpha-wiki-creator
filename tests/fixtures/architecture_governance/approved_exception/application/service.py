from adapters.sqlite_repository import SqliteOrderRepository
from domain.order import Order
from ports.repository import OrderRepository


class OrderService:
    def __init__(self, repository: OrderRepository) -> None:
        self.repository = repository

    def place(self, order: Order) -> None:
        self.repository.save(order)

    def default_repository(self) -> SqliteOrderRepository:
        return SqliteOrderRepository(":memory:")
