from domain.order import Order
from ports.repository import OrderStore


class OrderService:
    def __init__(self, store: OrderStore) -> None:
        self.store = store

    def place(self, order: Order) -> None:
        self.store.save(order)
