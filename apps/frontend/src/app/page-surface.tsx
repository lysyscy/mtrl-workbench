import { useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { MotionStyle } from 'motion/react';
import { PageActivity } from '@/shared/ui/page-activity';
import { motion } from 'motion/react';
import { useWorkspaceReducedMotion, workspaceSpring } from '@/shared/ui/workspace-motion';

const retainedBox: MotionStyle = { display: 'block', position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 0 };

export function PageSurface({ active, direction, position, title, children }: { active: boolean; direction: number; position: number; title: string; children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null), complete = useRef(false);
  const [ready, setReady] = useState(false);
  const reduced = useWorkspaceReducedMotion();
  useLayoutEffect(() => {
    const node = root.current;
    if (!active || complete.current || !node) return;
    let frame = 0;
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (node.querySelector('[data-page-loading]')) return;
        complete.current = true;
        observer.disconnect();
        setReady(true);
      });
    };
    const observer = new MutationObserver(schedule);
    observer.observe(node, { childList: true, subtree: true });
    schedule();
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, [active]);
  return <>
    {active && !ready && <div className="page-loading" role="status">正在读取{title}…</div>}
    <motion.div ref={root} className="page-view" hidden={!active} inert={!active || !ready} aria-hidden={active ? undefined : true}
      initial={{ opacity: 0, y: reduced ? 0 : direction * 18, visibility: 'hidden' }}
      animate={active && ready ? { opacity: 1, y: 0, visibility: 'visible' } : { opacity: 0, y: reduced ? 0 : (position || direction) * 18, visibility: 'hidden' }}
      transition={reduced ? { duration: 0 } : { ...workspaceSpring, opacity: { duration: active ? .2 : .12 } }}
      style={active ? { position: 'relative', zIndex: 1 } : retainedBox}><PageActivity.Provider value={active}>{children}</PageActivity.Provider></motion.div>
  </>;
}
