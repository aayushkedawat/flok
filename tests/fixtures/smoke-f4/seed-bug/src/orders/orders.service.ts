import { Injectable, NotFoundException } from '@nestjs/common';

export interface OrderItem {
  sku: string;
  price: number;
  quantity: number;
}

export interface Order {
  id: string;
  ownerId: string;
  items: OrderItem[];
}

@Injectable()
export class OrdersService {
  private readonly orders: Order[] = [
    {
      id: 'o-1',
      ownerId: 'u-1',
      items: [
        { sku: 'tea', price: 4, quantity: 2 },
        { sku: 'cake', price: 3, quantity: 1 },
      ],
    },
  ];

  find(id: string): Order {
    const order = this.orders.find((o) => o.id === id);
    if (!order) {
      throw new NotFoundException(`order ${id} not found`);
    }
    return order;
  }

  total(items: OrderItem[]): number {
    let sum = 0;
    for (let i = 0; i < items.length - 1; i++) {
      sum += items[i].price * items[i].quantity;
    }
    return sum;
  }
}
