import type { Identity } from './api';

let applied: string | undefined;

type FontCoverage = { loaded: Set<string>; pending: Map<string, Promise<void>> };
const coverageByFontSet = new WeakMap<FontFaceSet, Map<number, FontCoverage>>();
const measurementCanvases = new WeakMap<Document, CanvasRenderingContext2D>();

export function textMeasurementContext() {
  let context = measurementCanvases.get(document);
  if (!context) {
    context = document.createElement('canvas').getContext('2d') ?? undefined;
    if (context) measurementCanvases.set(document, context);
  }
  return context;
}

export function collectTextFonts() {
  const fonts = document.fonts;
  let byWeight = coverageByFontSet.get(fonts);
  if (!byWeight) coverageByFontSet.set(fonts, byWeight = new Map());
  const coverage = byWeight;
  const groups = new Map<number, { checked: Map<string, boolean>; missing: Set<string> }>();
  return {
    add(text: string, weight: number) {
      let group = groups.get(weight);
      if (!group) groups.set(weight, group = { checked: new Map(), missing: new Set() });
      const known = group.checked.get(text);
      if (known !== undefined) return known;
      const chars = coverage.get(weight)?.loaded;
      let ready = true;
      for (const char of text) {
        if (chars?.has(char)) continue;
        group.missing.add(char);
        ready = false;
      }
      group.checked.set(text, ready);
      return ready;
    },
    async load() {
      await Promise.all([...groups].map(async ([weight, { missing }]) => {
        let weightCoverage = coverage.get(weight);
        if (!weightCoverage) coverage.set(weight, weightCoverage = { loaded: new Set(), pending: new Map() });
        const {loaded, pending} = weightCoverage;
        const sample: string[] = [], waiting = new Set<Promise<void>>();
        for (const char of missing) {
          if (loaded.has(char)) continue;
          const loading = pending.get(char);
          if (loading) waiting.add(loading);
          else sample.push(char);
        }
        if (sample.length) {
          const font = `${weight} 14px MiSans`;
          const loading = (async () => {
            try {
              await fonts.load(font, sample.join(''));
              for (const char of sample) loaded.add(char);
            } catch {
              if (fonts.status !== 'loading') return;
              const results = await Promise.allSettled(sample.map(async char => {
                if (!fonts.check(font, char)) await fonts.load(font, char);
              }));
              results.forEach((result, index) => { if (result.status === 'fulfilled') loaded.add(sample[index]!); });
            }
          })().finally(() => { for (const char of sample) pending.delete(char); });
          for (const char of sample) pending.set(char, loading);
          waiting.add(loading);
        }
        await Promise.all(waiting);
      }));
    },
  };
}

export async function loadTextFonts(text: string, weights: readonly number[] = [400, 500, 600]) {
  const fonts = collectTextFonts();
  for (const weight of weights) fonts.add(text, weight);
  await fonts.load();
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

export async function loadElementFonts(root: HTMLElement) {
  const fonts = collectTextFonts();
  const weights = new Map<Element, number>();
  const weightOf = (element: Element) => {
    const cached = weights.get(element);
    if (cached !== undefined) return cached;
    const weight = Number(getComputedStyle(element).fontWeight) || 400;
    weights.set(element, weight);
    return weight;
  };
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode, parent = node.parentElement;
    if (!parent || !node.textContent?.trim() || parent.closest('style,script,[hidden]')) continue;
    fonts.add(node.textContent, weightOf(parent));
  }
  for (const input of root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('input,textarea')) {
    fonts.add(input.value, weightOf(input));
    fonts.add(input.placeholder, weightOf(input));
  }
  await fonts.load();
}
