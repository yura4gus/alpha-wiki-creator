import { total } from "../domain/model.js";
import type { OrderRepository } from "../ports/repository.js";

export class OrderService {
  constructor(private readonly repository: OrderRepository) {}

  compute(a: number, b: number): number {
    return total(a, b);
  }
}
