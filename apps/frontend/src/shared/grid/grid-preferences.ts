export type GridStorage = () => Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

type Listener = (reset: boolean) => void;

export function preferenceChannels<T>(options: {
  empty: () => T;
  parse: (raw: string) => T;
  serialize: (value: T) => string;
  errors: { read: string; save: string; reset: string };
}) {
  const channels = new Map<string, ReturnType<typeof open>>();

  function open(key: string, storage: GridStorage) {
    const listeners = new Set<Listener>();
    let revision = 0;
    let value = options.empty();
    let error = '';

    function read() {
      try {
        const raw = storage().getItem(key);
        value = raw ? options.parse(raw) : options.empty();
        error = '';
      } catch {
        value = options.empty();
        error = options.errors.read;
      }
    }
    read();

    function publish(reset: boolean) {
      revision++;
      for (const listener of listeners) listener(reset);
    }

    function write(next: T, reset: boolean) {
      value = next;
      try {
        if (reset) storage().removeItem(key);
        else storage().setItem(key, options.serialize(next));
        error = '';
      } catch {
        error = reset ? options.errors.reset : options.errors.save;
      }
      publish(reset);
    }

    const channel = {
      key,
      getSnapshot: () => revision,
      getValue: () => value,
      getError: () => error,
      subscribe: (listener: Listener) => {
        channels.set(key, channel);
        listeners.add(listener);
        return () => {
          listeners.delete(listener);
          if (!listeners.size && channels.get(key) === channel) channels.delete(key);
        };
      },
      save: (next: T) => write(next, false),
      reset: () => write(options.empty(), true),
      reloadFromStorage() { read(); publish(false); },
    };
    return channel;
  }

  return (key: string, storage: GridStorage) => {
    const channel = channels.get(key) ?? open(key, storage);
    channels.set(key, channel);
    return channel;
  };
}
