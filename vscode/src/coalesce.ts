/** How many times longer than the last run to leave before the next: work then takes at most a fifth of the time. */
const REST = 4;

/**
 * Runs work once for a burst of calls. While calls keep coming it runs again, but spaced out by how
 * long it takes, so a long stream of small changes never costs more than a fifth of the time.
 */
export class Coalesced {
  private timer?: ReturnType<typeof setTimeout>;
  private readyAt = 0;
  private disposed = false;
  constructor(private readonly work: () => void) {}
  /** Runs the work soon, together with every other call made until then. */
  schedule(): void {
    if (this.disposed || this.timer) return;
    this.timer = setTimeout(() => this.run(), Math.max(0, this.readyAt - performance.now()));
  }
  /** Runs the work now; a run that was scheduled has nothing left to do. */
  run(): void {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (this.disposed) return;
    const started = performance.now();
    try {
      this.work();
    } finally {
      const ended = performance.now();
      this.readyAt = ended + (ended - started) * REST;
    }
  }
  dispose(): void {
    this.disposed = true;
    clearTimeout(this.timer);
    this.timer = undefined;
  }
}
