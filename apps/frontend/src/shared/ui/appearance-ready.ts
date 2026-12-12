import type { Identity } from '@/shared/api/api';

let applied: string | undefined;

const measurementCanvases = new WeakMap<Document, CanvasRenderingContext2D>();

export function textMeasurementContext() {
  let context = measurementCanvases.get(document);
  if (!context) {
    context = document.createElement('canvas').getContext('2d') ?? undefined;
    if (context) measurementCanvases.set(document, context);
  }
  return context;
}

export async function prepareAppearance(me: Identity | null, signal: AbortSignal) {
  const key = `${me?.account ?? ''}:${me?.theme ?? ''}`;
  const current = document.querySelector<HTMLLinkElement>('#user-theme');
  if (!current?.sheet || (applied !== undefined && applied !== key)) {
    const replacement = document.createElement('link');
    replacement.rel = 'stylesheet'; replacement.media = 'not all';
    replacement.href = `/static/theme.css?surface=react&identity=${encodeURIComponent(me?.account ?? '')}&theme=${encodeURIComponent(me?.theme ?? '')}`;
    await new Promise<void>((resolve, reject) => {
      const clean = () => { signal.removeEventListener('abort', abort); replacement.onload = null; replacement.onerror = null; };
      const abort = () => { clean(); replacement.remove(); reject(new DOMException('Aborted', 'AbortError')); };
      replacement.onload = () => { clean(); resolve(); };
      replacement.onerror = () => { clean(); replacement.remove(); reject(new Error('主题加载失败，请重试。')); };
      signal.addEventListener('abort', abort, { once: true });
      document.head.append(replacement);
    });
    if (signal.aborted) { replacement.remove(); return; }
    current?.remove(); replacement.id = 'user-theme'; replacement.media = 'all';
  }
  if (signal.aborted) return;
  document.documentElement.style.setProperty('--fscale', me?.ui_scale_css ?? '1');
  applied = key;
}
