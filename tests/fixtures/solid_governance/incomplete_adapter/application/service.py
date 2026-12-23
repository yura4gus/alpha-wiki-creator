from domain.order import Order
from ports.repository import OrderRepository


class OrderService:
    def __init__(self, repository: OrderRepository) -> None:
        self.repository = repository

    def place(self, order: Order) -> None:
        self.repository.save(order)
