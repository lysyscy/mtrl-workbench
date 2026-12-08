type FieldOutcome = 'saved' | 'rejected' | 'pause';

interface FieldTask {
  run: () => Promise<FieldOutcome>;
  interrupt: () => void;
  settle: (saved: boolean) => void;
}

export function createInlineFieldQueue(onStart: () => void, onFinish: () => void) {
  const pending = new Map<string, FieldTask>();
  let running = false;

  function interruptPending() {
    for (const task of pending.values()) {
      task.interrupt();
      task.settle(false);
    }
    pending.clear();
  }

  async function drain() {
    try {
      for (const [key, task] of pending) {
        pending.delete(key);
        let outcome: FieldOutcome;
        try {
          outcome = await task.run();
        } catch {
          task.interrupt();
          outcome = 'pause';
        }
        task.settle(outcome === 'saved');
        if (outcome === 'pause') {
          interruptPending();
          break;
        }
      }
    } finally {
      running = false;
      onFinish();
    }
  }

  return {
    get running() { return running; },
    push(key: string, run: FieldTask['run'], interrupt: FieldTask['interrupt']) {
      return new Promise<boolean>(settle => {
        pending.get(key)?.settle(false);
        pending.set(key, { run, interrupt, settle });
        if (running) return;
        running = true;
        onStart();
        void drain();
      });
    },
    interruptPending,
  };
}
