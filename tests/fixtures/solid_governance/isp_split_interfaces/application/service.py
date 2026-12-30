from domain.order import Order
from ports.order_reader import OrderReader
from ports.order_writer import OrderWriter


class OrderService:
    def __init__(self, reader: OrderReader, writer: OrderWriter) -> None:
        self.reader = reader
        self.writer = writer

    def place(self, order: Order) -> None:
        self.writer.save(order)

    def find(self, order_id: str) -> Order | None:
        return self.reader.get(order_id)
