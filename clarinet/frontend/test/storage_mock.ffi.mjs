// In-memory localStorage for gleeunit. Off-DOM, plinth's storage FFI reports
// no storage at all: it only accepts a `globalThis.localStorage` that is an
// instance of `globalThis.Storage`. Each `install()` call starts empty, so a
// test never sees keys written by an earlier one. The mock stays installed
// for the rest of the test run (gleeunit shares one process), so no test may
// rely on storage being unavailable after a storage test has run.
export function install() {
  class Storage {
    #items = new Map();

    get length() {
      return this.#items.size;
    }

    key(i) {
      return [...this.#items.keys()][i] ?? null;
    }

    getItem(k) {
      return this.#items.has(k) ? this.#items.get(k) : null;
    }

    setItem(k, v) {
      this.#items.set(String(k), String(v));
    }

    removeItem(k) {
      this.#items.delete(k);
    }

    clear() {
      this.#items.clear();
    }
  }

  globalThis.Storage = Storage;
  globalThis.localStorage = new Storage();
  return undefined;
}
