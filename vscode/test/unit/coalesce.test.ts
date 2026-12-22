import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Coalesced } from "../../src/coalesce";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("coalesced work", () => {
  it("runs once for a burst of calls, as soon as it is over", () => {
    const work = vi.fn();
    const coalesced = new Coalesced(work);
    for (let call = 0; call < 100; call++) coalesced.schedule();
    expect(work).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(work).toHaveBeenCalledOnce();
    vi.advanceTimersByTime(1000);
    expect(work).toHaveBeenCalledOnce();
  });
  it("takes at most a fifth of the time while calls keep coming", () => {
    let runs = 0;
    const coalesced = new Coalesced(() => {
      runs++;
      vi.setSystemTime(Date.now() + 100);
      vi.advanceTimersByTime(100);
    });
    const from = performance.now();
    while (performance.now() - from < 10_000) {
      coalesced.schedule();
      vi.advanceTimersByTime(10);
    }
    expect(runs).toBeGreaterThan(10);
    expect(runs * 100).toBeLessThanOrEqual((performance.now() - from) / 5 + 100);
  });
  it("runs now when asked, and has nothing left for the scheduled run", () => {
    const work = vi.fn();
    const coalesced = new Coalesced(work);
    coalesced.schedule();
    coalesced.run();
    vi.advanceTimersByTime(1000);
    expect(work).toHaveBeenCalledOnce();
  });
  it("does nothing after it is disposed", () => {
    const work = vi.fn();
    const coalesced = new Coalesced(work);
    coalesced.schedule();
    coalesced.dispose();
    coalesced.schedule();
    vi.advanceTimersByTime(1000);
    expect(work).not.toHaveBeenCalled();
  });
});
