import { Test } from '@nestjs/testing';
import { NotFoundException } from '@nestjs/common';
import { OrdersService } from './orders.service';

describe('OrdersService', () => {
  let service: OrdersService;

  beforeEach(async () => {
    const moduleRef = await Test.createTestingModule({
      providers: [OrdersService],
    }).compile();
    service = moduleRef.get(OrdersService);
  });

  it('finds an order by id', () => {
    expect(service.find('o-1').ownerId).toBe('u-1');
  });

  it('refuses an unknown order', () => {
    expect(() => service.find('nope')).toThrow(NotFoundException);
  });

  it('totals an empty order as zero', () => {
    expect(service.total([])).toBe(0);
  });
});
