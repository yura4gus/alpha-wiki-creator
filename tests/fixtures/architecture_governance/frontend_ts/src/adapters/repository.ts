import type { Order } from "../domain/model.js";
import type { OrderRepository } from "../ports/repository.js";

export class MemoryOrderRepository implements OrderRepository {
  private readonly items = new Map<string, Order>();

  get(id: string): Order | undefined {
    return this.items.get(id);
  }
}
