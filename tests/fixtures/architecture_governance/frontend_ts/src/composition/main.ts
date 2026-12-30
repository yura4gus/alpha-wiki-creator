import { OrderService } from "../application/service.js";
import { MemoryOrderRepository } from "../adapters/repository.js";
import "./main.css";

export function boot(): OrderService {
  return new OrderService(new MemoryOrderRepository());
}
