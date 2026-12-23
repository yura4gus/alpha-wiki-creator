export interface Order {
  id: string;
  totalCents: number;
}

export function total(a: number, b: number): number {
  return a + b;
}
