import { useSyncExternalStore } from "react";

/** A small per-browser choice (one of a fixed set of strings), stored like the theme.
 *  Components that read it with `use()` re-render when it changes, in this window or another. */
export type PersistedChoice<T extends string> = {
  get(): T;
  set(value: T): void;
  use(): T;
  /** Forget the stored value. For tests and resets. */
  clear(): void;
};

export function createPersistedChoice<T extends string>(key: string, values: readonly T[], fallback: T): PersistedChoice<T> {
  const listeners = new Set<() => void>();
  // Fallback when storage is unavailable, so the choice still holds for the session.
  let memory: T | null = null;

  const isValue = (value: unknown): value is T => (values as readonly unknown[]).includes(value);

  function read(): T {
    try {
      const value = window.localStorage.getItem(key);
      return isValue(value) ? value : fallback;
    } catch {
      return fallback; // No window or storage blocked: use the fallback.
    }
  }

  function snapshot(): T {
    return memory ?? read();
  }

  function notify() {
    listeners.forEach((listener) => listener());
  }

  function subscribe(listener: () => void) {
    listeners.add(listener);
    const onStorage = (event: StorageEvent) => {
      if (event.key === key) listener();
    };
    window.addEventListener("storage", onStorage);
    return () => {
      listeners.delete(listener);
      window.removeEventListener("storage", onStorage);
    };
  }

  return {
    get: snapshot,
    set(value: T) {
      try {
        window.localStorage.setItem(key, value);
        memory = null;
      } catch {
        memory = value;
      }
      notify();
    },
    use() {
      return useSyncExternalStore(subscribe, snapshot, snapshot);
    },
    clear() {
      memory = null;
      try {
        window.localStorage.removeItem(key);
      } catch {
        // Nothing stored.
      }
      notify();
    },
  };
}
