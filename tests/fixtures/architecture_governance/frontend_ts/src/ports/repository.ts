import type { Order } from "../domain/model.js";

export interface OrderRepository {
  get(id: string): Order | undefined;
}
