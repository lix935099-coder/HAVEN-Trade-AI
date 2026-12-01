import { expect, it } from 'vitest';
import { costBasis, simulate, sweep } from './twoPeriod';
const cost = [p=>p-400,p=>p-400];
const plan = [{price:1000,demand:4,arrivals:10},{price:1000,demand:8,arrivals:1}];
const calc = p=>simulate(p,0,cost,400);
it('carries unsold stock forward and caps sales by availability',()=>{
  const r=calc(plan);
  expect(r.periods[0]).toMatchObject({sold:4,stock:6,capital:2400});
  expect(r.periods[1]).toMatchObject({sold:7,lost:1,stock:0});
  expect(r.total).toBe(6600);
});
it('detects a discrete crossing and an unreachable target at the inventory cap',()=>{
  const r=sweep(plan,1,'demand',0,20,calc,5500);
  expect(r.crossings).toEqual([{x:6,y:6000}]);
  expect(sweep(plan,1,'demand',0,20,calc,7000).best).toBe(6600);
});
it('keeps negative contribution and rounds percentage fees separately',()=>{
  const unit=costBasis({revenue:{amount:'1.00'},contribution_profit:{amount:'-0.20'}},{platform_fee_rate:'0.10',ad_fee_rate:'0.10'});
  expect(unit(100)).toBe(-20);
  expect(unit(105)).toBe(-17);
});
