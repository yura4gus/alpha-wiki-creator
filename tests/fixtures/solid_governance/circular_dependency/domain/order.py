from domain.a import flag_a
from domain.money import Money


class Order:
    def __init__(self, order_id: str, total: Money) -> None:
        self.order_id = order_id
        self.total = total

    def describe(self) -> str:
        return flag_a()
