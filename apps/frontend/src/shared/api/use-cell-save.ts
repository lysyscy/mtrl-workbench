import { useEffect, useRef, useSyncExternalStore } from 'react';
import { CellSaveQueue } from './cell-save';
import type { CellSaveOptions } from './cell-save';

export function useCellSaveQueue<D extends { error: string }, R>(options: CellSaveOptions<D, R>,
) {
  const current = useRef(options); current.current = options;
  const queue = useRef<CellSaveQueue<D, R> | null>(null);
  if (!queue.current) queue.current = new CellSaveQueue(() => current.current);
  const saves = queue.current;
  const snapshot = useSyncExternalStore(saves.subscribe, saves.getSnapshot);
  const canWrite = options.canWrite !== false;
  useEffect(() => { saves.mount(); return saves.dispose; }, [saves]);
  useEffect(() => { if (!options.enabled) saves.pause(); }, [saves, options.enabled]);
  useEffect(() => { if (options.enabled && canWrite) saves.resume(); }, [saves, options.enabled, canWrite]);

  return { ...snapshot, update: saves.update, save: saves.save, run: saves.run, reread: saves.reread,
    confirm: saves.confirm, clearFeedback: saves.clearFeedback, reconcile: saves.reconcile };
}
