import assert from 'node:assert/strict';
import test from 'node:test';
import {
  allocateBoundedHeights,
  boundedGridMinHeight,
  estimateBoundedGridHeight,
} from '../../src/shared/grid/bounded-grid-layout.ts';

test('bounded-grid-layout: estimates and minimum floors scale cleanly', () => {
  const short = estimateBoundedGridHeight({ rowCount: 2, pinnedBottomCount: 1, scale: 1 });
  const taller = estimateBoundedGridHeight({ rowCount: 2, pinnedBottomCount: 1, scale: 1.12 });
  const withScroll = estimateBoundedGridHeight({ rowCount: 2, pinnedBottomCount: 1, scale: 1, hasHorizontalScroll: true });
  assert.ok(taller > short);
  assert.ok(withScroll > short);

  const floorShort = boundedGridMinHeight({ minRows: 4, rowCount: 2, pinnedBottomCount: 1, scale: 1 });
  const floorLong = boundedGridMinHeight({ minRows: 4, rowCount: 20, pinnedBottomCount: 1, scale: 1 });
  assert.equal(floorShort, short);
  assert.ok(floorLong > floorShort);
  assert.equal(floorLong, estimateBoundedGridHeight({ rowCount: 4, pinnedBottomCount: 1, scale: 1 }));
});

test('allocateBoundedHeights: hugs short tables, yields surplus, splits 65:35, and preserves floors on tight viewports', () => {
  // Both short -> exact natural heights without empty stretch.
  assert.deepEqual(
    allocateBoundedHeights(600, [
      { id: 'payment', naturalHeight: 200, minHeight: 240, weight: 65 },
      { id: 'terms', naturalHeight: 150, minHeight: 140, weight: 35 },
    ]),
    { payment: 200, terms: 150 },
  );

  // Short payment + long terms -> payment hugs natural height and gives surplus to terms.
  assert.deepEqual(
    allocateBoundedHeights(600, [
      { id: 'payment', naturalHeight: 180, minHeight: 240, weight: 65 },
      { id: 'terms', naturalHeight: 800, minHeight: 140, weight: 35 },
    ]),
    { payment: 180, terms: 420 },
  );

  // Long payment + short terms -> terms hugs natural height and gives surplus to payment.
  assert.deepEqual(
    allocateBoundedHeights(600, [
      { id: 'payment', naturalHeight: 900, minHeight: 240, weight: 65 },
      { id: 'terms', naturalHeight: 120, minHeight: 140, weight: 35 },
    ]),
    { payment: 480, terms: 120 },
  );

  // Both long -> 65:35 split and sum never exceeds budget.
  const split = allocateBoundedHeights(600, [
    { id: 'payment', naturalHeight: 900, minHeight: 240, weight: 65 },
    { id: 'terms', naturalHeight: 800, minHeight: 140, weight: 35 },
  ]);
  assert.equal(split.payment, 390);
  assert.equal(split.terms, 210);
  assert.ok(split.payment + split.terms <= 600);

  // Tight viewport where 35% would dip below terms floor -> terms holds floor, payment takes remainder.
  const floorBound = allocateBoundedHeights(400, [
    { id: 'payment', naturalHeight: 900, minHeight: 240, weight: 65 },
    { id: 'terms', naturalHeight: 800, minHeight: 160, weight: 35 },
  ]);
  assert.equal(floorBound.terms, 160);
  assert.equal(floorBound.payment, 240);

  // Ultra-short viewport -> both keep readable floors so outer modal fallback scroll engages.
  assert.deepEqual(
    allocateBoundedHeights(300, [
      { id: 'payment', naturalHeight: 900, minHeight: 240, weight: 65 },
      { id: 'terms', naturalHeight: 800, minHeight: 160, weight: 35 },
    ]),
    { payment: 240, terms: 160 },
  );
});
