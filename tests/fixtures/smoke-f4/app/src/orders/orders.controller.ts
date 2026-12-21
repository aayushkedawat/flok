import { Controller, Get, Param } from '@nestjs/common';
import { OrdersService } from './orders.service';

@Controller('orders')
export class OrdersController {
  constructor(private readonly orders: OrdersService) {}

  @Get(':id/total')
  total(@Param('id') id: string): { id: string; total: number } {
    const order = this.orders.find(id);
    return { id, total: this.orders.total(order.items) };
  }
}
