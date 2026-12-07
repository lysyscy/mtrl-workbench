import { useEffect, useRef, useState } from 'react';
import type { DragEvent } from 'react';
import type { SaveOutcome } from './cell-save';
import { oilArchiveOrder } from './oilcard-api';
import type { OilArchives } from './oilcard-api';

export type OilOrderScope = { kind: 'account' | 'primary'; parentId: null } | { kind: 'secondary'; parentId: number | null };
export type OilOrderChange = OilOrderScope & { previous: number[]; order: number[] };
export const primaryOrder = { kind: 'primary', parentId: null } satisfies OilOrderScope;
export const accountOrder = { kind: 'account', parentId: null } satisfies OilOrderScope;

export function moveOilArchive(previous: number[], siblings: number[], from: number, to: number, after?: boolean) {
  const visible = new Set(siblings);
  const group = previous.filter(id => visible.has(id));
  const fromIndex = group.indexOf(from), toIndex = group.indexOf(to);
  if (from === to || fromIndex < 0 || toIndex < 0) return previous;
  group.splice(fromIndex, 1);
  group.splice(group.indexOf(to) + Number(after ?? fromIndex < toIndex), 0, from);
  let index = 0;
  return previous.map(id => visible.has(id) ? group[index++] ?? id : id);
}

type OrderItem = { scope: OilOrderScope; id: number; siblings: number[]; label: string };
const sameGroup = (a: OrderItem, b: OrderItem) => a.scope.kind === b.scope.kind &&
  a.scope.parentId === b.scope.parentId && a.siblings.includes(b.id) && b.siblings.includes(a.id);

export type SaveOilOrder = (change: OilOrderChange) => Promise<SaveOutcome>;

export function useOilArchiveOrder(archives: OilArchives, enabled: boolean, filtered: boolean, save: SaveOilOrder) {
  const source = useRef<OrderItem | null>(null);
  const [target, setTarget] = useState<{ item: OrderItem; after: boolean } | null>(null);
  const saving = useRef(false);
  const [receipt, setReceipt] = useState<{ text: string } | null>(null);
  useEffect(() => {
    if (!receipt) return;
    const timer = window.setTimeout(() => setReceipt(null), 2700);
    return () => window.clearTimeout(timer);
  }, [receipt]);
  function end() { source.current = null; setTarget(null); }
  async function move(from: OrderItem, to: number, after?: boolean) {
    if (saving.current) return;
    const previous = oilArchiveOrder(archives, from.scope.kind, from.scope.parentId);
    const order = moveOilArchive(previous, from.siblings, from.id, to, after);
    if (order.every((id, index) => id === previous[index])) return;
    saving.current = true;
    setReceipt(null);
    try {
      if (await save({ ...from.scope, previous, order }) === 'saved') {
        const position = order.filter(id => from.siblings.includes(id)).indexOf(from.id) + 1;
        setReceipt({ text: `${from.label}已移至第 ${position} 位，顺序已保存` });
      }
    } finally {
      saving.current = false;
    }
  }
  function row(item: OrderItem) {
    if (item.siblings.length < 2) return {};
    const accepts = () => enabled && !filtered && source.current && source.current.id !== item.id && sameGroup(source.current, item);
    const isAfter = (event: DragEvent<HTMLElement>) => {
      const bounds = event.currentTarget.getBoundingClientRect();
      return event.clientY >= bounds.top + bounds.height / 2;
    };
    return {
      'data-drop-edge': target && sameGroup(target.item, item) && target.item.id === item.id ? target.after ? 'after' : 'before' : undefined,
      onDragOver(event: DragEvent<HTMLElement>) {
        if (!accepts()) { if (source.current) setTarget(null); return; }
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        const after = isAfter(event);
        setTarget(current => current && current.item.id === item.id && sameGroup(current.item, item) && current.after === after ? current : { item, after });
      },
      onDragLeave(event: DragEvent<HTMLElement>) {
        if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
        setTarget(current => current && sameGroup(current.item, item) && current.item.id === item.id ? null : current);
      },
      onDrop(event: DragEvent<HTMLElement>) {
        const from = source.current;
        if (!from || !accepts()) return;
        event.preventDefault();
        void move(from, item.id, isAfter(event));
        end();
      },
    };
  }
  function handle(item: OrderItem) {
    if (!filtered && item.siblings.length < 2) return null;
    const available = enabled && !filtered;
    return <button type="button" className="oilcard-order-handle" aria-label={`移动${item.label}`} aria-disabled={!available}
      aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown" tabIndex={available || filtered ? 0 : -1}
      title={filtered ? '清空搜索后可调整顺序' : '拖动调整顺序，也可按 Alt + 上下方向键'} draggable={available}
      onDragStart={event => {
        if (!available) { event.preventDefault(); return; }
        source.current = item;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', String(item.id));
        const row = event.currentTarget.parentElement;
        if (row) event.dataTransfer.setDragImage(row, 12, row.offsetHeight / 2);
      }} onDragEnd={end} onKeyDown={event => {
        if (!available || !event.altKey || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
        event.preventDefault();
        const to = item.siblings[item.siblings.indexOf(item.id) + (event.key === 'ArrowUp' ? -1 : 1)];
        if (to !== undefined) void move(item, to);
      }}><span aria-hidden="true" /></button>;
  }
  return { row, handle, receipt: receipt?.text ?? '' };
}
