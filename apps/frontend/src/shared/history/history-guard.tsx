import { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useIsPresent } from 'motion/react';
import type { ReactNode } from 'react';

type ReplayStatus = { busy: boolean; uncertain: boolean; setBusy: (value: boolean) => void; setUncertain: (value: boolean) => void };
const ReplayState = createContext<ReplayStatus>({ busy: false, uncertain: false, setBusy: () => {}, setUncertain: () => {} });
export const useHistoryState = () => useContext(ReplayState);

export function HistoryGate({ children }: { children: ReactNode }) {
  const { busy, uncertain } = useHistoryState();
  return <div className="history-gate" inert={busy || uncertain} aria-busy={busy}>{children}</div>;
}

export type GuardAction = 'history' | 'reload';
export type Guard = (action: GuardAction) => string;
export const HistoryGuards = createContext<Map<string, Guard> | null>(null);

export function guardReason(guards: Map<string, Guard> | null, action: GuardAction) {
  for (const reason of guards?.values() ?? []) { const text = reason(action); if (text) return text; }
  return '';
}

export function useReloadProtection() {
  const guards = useContext(HistoryGuards);
  const { busy, uncertain } = useHistoryState();
  return () => busy ? '操作历史正在处理，请稍候。' : uncertain ? '操作历史结果待核实，请先重读核对。' : guardReason(guards, 'reload');
}

export function useHistoryGuard(name: string, reason: Guard) {
  const guards = useContext(HistoryGuards), id = useId(), present = useIsPresent();
  const current = useRef(reason); current.current = present ? reason : () => '';
  useEffect(() => { const key = `${name}:${id}`; guards?.set(key, action => current.current(action)); return () => { guards?.delete(key); }; }, [guards, name, id]);
}

export function HistoryScope({ children, workspaceGuard = '' }: { children: ReactNode; workspaceGuard?: string }) {
  const currentWorkspaceGuard = useRef(workspaceGuard); currentWorkspaceGuard.current = workspaceGuard;
  const [guards] = useState(() => new Map<string, Guard>([['workspace', () => currentWorkspaceGuard.current]]));
  const [busy, setBusy] = useState(false), [uncertain, setUncertain] = useState(false);
  const state = useMemo(() => ({ busy, uncertain, setBusy, setUncertain }), [busy, uncertain]);
  return <ReplayState.Provider value={state}><HistoryGuards.Provider value={guards}>{children}</HistoryGuards.Provider></ReplayState.Provider>;
}
