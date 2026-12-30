/**
 * A setting that shows a new value at once and goes back to the last saved value
 * when saving fails. Several saves can overlap, for example while a slider moves:
 * the newest value stays visible until all of them are done.
 */
export class SavedSetting<T> {
  private saved: T;
  private shown: T;
  private onShow: (value: T) => void;
  private pending = 0;
  private lastSaveId = 0;
  private savedBySaveId = 0;

  constructor(initial: T, onShow: (value: T) => void) {
    this.saved = initial;
    this.shown = initial;
    this.onShow = onShow;
  }

  private show(value: T): void {
    this.shown = value;
    this.onShow(value);
  }

  /**
   * Takes over a value that is already saved, such as one loaded from the daemon. A function
   * gets the last saved value. While a save is running, the newest edit stays visible.
   */
  load(value: T | ((saved: T) => T)): void {
    this.saved = value instanceof Function ? value(this.saved) : value;
    if (this.pending === 0) this.show(this.saved);
  }

  /**
   * `persist` resolves to false when the value could not be saved. A function for `next` gets the
   * visible value, so quick edits build on each other.
   */
  async save(next: T | ((shown: T) => T), persist: (value: T) => Promise<boolean>): Promise<void> {
    const value = next instanceof Function ? next(this.shown) : next;
    const saveId = ++this.lastSaveId;
    this.pending += 1;
    this.show(value);
    try {
      const ok = await persist(value);
      // Replies can arrive out of order: an older save must not replace a newer one.
      if (ok && saveId > this.savedBySaveId) {
        this.saved = value;
        this.savedBySaveId = saveId;
      }
    } finally {
      this.pending -= 1;
      if (this.pending === 0) this.show(this.saved);
    }
  }
}
