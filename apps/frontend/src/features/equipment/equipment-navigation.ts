export type RentalTarget = { equipmentId: number; projectId: number | null; projectName: string };

export const equipmentFlashDuration = 1500;

export function whenEquipmentTargetReady(root: HTMLElement, locate: () => boolean) {
  let frame = 0;
  function schedule() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (locate()) observer.disconnect();
    });
  }
  const observer = new MutationObserver(schedule);
  observer.observe(root, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-layout-state'] });
  schedule();
  return () => {
    observer.disconnect();
    cancelAnimationFrame(frame);
  };
}
