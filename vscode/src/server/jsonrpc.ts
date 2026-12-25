import { StringDecoder } from "node:string_decoder";
import { randomBytes } from "node:crypto";

/** A validated JSON number whose original text must survive JavaScript serialization. */
export class RpcNumber {
  constructor(readonly text: string) {
    if (text.length > 4096 || !/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(text)) throw new Error("Invalid number");
  }
}
function serialize(value: unknown): string {
  const prefix = `__wtk_number_${randomBytes(16).toString("hex")}_`;
  const numbers: string[] = [];
  const json = JSON.stringify(value, (_key, item: unknown) => {
    if (!(item instanceof RpcNumber)) return item;
    const marker = prefix + numbers.length + "__";
    numbers.push(item.text);
    return marker;
  });
  return json.replace(new RegExp(`"${prefix}(\\d+)__"`, "g"), (_match, index: string) => numbers[Number(index)]);
}

export interface Disposable {
  dispose(): void;
}
/** The JSON-RPC code of a request the caller stopped waiting for. */
export const REQUEST_CANCELLED = -32800;

/** Asks a request to stop: VS Code's CancellationToken fits this shape. */
export interface CancellationSignal {
  readonly isCancellationRequested: boolean;
  onCancellationRequested(listener: () => void): Disposable;
}

export class RpcError extends Error {
  constructor(
    public readonly code: number,
    message: string,
    public readonly data?: unknown,
  ) {
    super(message);
    this.name = "RpcError";
  }
}

/** The Python exception behind a request that failed, such as `ElevationError`. */
export function errorType(error: unknown): unknown {
  return error instanceof RpcError ? (error.data as { type?: unknown } | undefined)?.type : undefined;
}

export class LineSplitter {
  private readonly decoder = new StringDecoder("utf8");
  /** The pieces of the line read so far. Only new text is searched, so a long line costs its length once. */
  private pieces: string[] = [];
  constructor(private readonly onLine: (line: string) => void) {}
  push(chunk: Buffer | string): void {
    const text = typeof chunk === "string" ? chunk : this.decoder.write(chunk);
    let start = 0;
    for (let newline = text.indexOf("\n"); newline >= 0; newline = text.indexOf("\n", start)) {
      this.pieces.push(text.slice(start, newline));
      start = newline + 1;
      this.deliver();
    }
    if (start < text.length) this.pieces.push(text.slice(start));
  }
  end(): void {
    this.push(this.decoder.end());
    this.deliver();
  }
  /** Forgets the line read so far, without delivering it. */
  discard(): void {
    this.decoder.end();
    this.pieces = [];
  }
  private deliver(): void {
    const line = this.pieces.join("").replace(/\r$/, "");
    this.pieces = [];
    if (line.trim()) this.onLine(line);
  }
}

interface Pending {
  resolve: (result: unknown) => void;
  reject: (error: unknown) => void;
  timer: ReturnType<typeof setTimeout>;
  background: boolean;
}

export interface RequestOptions {
  /** Low-priority work: it is not a user action, so other background work does not wait for it. */
  background?: boolean;
  /**
   * Stops waiting at once when cancelled: the request rejects with REQUEST_CANCELLED and the
   * server is told to drop it (work it already started may stop early or finish unseen).
   */
  cancellation?: CancellationSignal;
}

export class JsonRpcClient implements Disposable {
  private nextId = 0;
  private stopped = false;
  private readonly pending = new Map<number, Pending>();
  private foreground = 0;
  private readonly idlers = new Set<() => void>();
  private readonly notifications = new Map<
    string,
    Set<(params: unknown) => void>
  >();
  constructor(private readonly write: (line: string) => void) {}
  request<Result>(
    method: string,
    params: unknown = {},
    timeoutMs = 30000,
    options: RequestOptions = {},
  ): Promise<Result> {
    if (this.stopped) return Promise.reject(new RpcError(-1, "server stopped"));
    if (options.cancellation?.isCancellationRequested)
      return Promise.reject(new RpcError(REQUEST_CANCELLED, `request cancelled: ${method}`));
    const requestId = ++this.nextId;
    return new Promise<Result>((resolveRequest, rejectRequest) => {
      // Assigned once the request is written; settling disposes it.
      let cancelled: Disposable | undefined = undefined;
      const resolve = (value: unknown): void => {
        cancelled?.dispose();
        resolveRequest(value as Result);
      };
      const reject = (error: unknown): void => {
        cancelled?.dispose();
        rejectRequest(error);
      };
      // Stops waiting for a request and asks the server to drop it; a late answer is ignored.
      const abandon = (error: RpcError): void => {
        if (!this.forget(requestId)) return;
        clearTimeout(timer);
        try {
          this.write(serialize({ jsonrpc: "2.0", method: "$/cancelRequest", params: { id: requestId } }) + "\n");
        } catch { /* The timeout or cancellation remains the relevant error if the transport is closed. */ }
        reject(error);
      };
      const timer = setTimeout(() => abandon(new RpcError(-1, `request timed out: ${method}`)), timeoutMs);
      const background = options.background === true;
      this.pending.set(requestId, { resolve, reject, timer, background });
      if (!background) this.foreground++;
      try {
        this.write(
          serialize({ jsonrpc: "2.0", id: requestId, method, params }) +
            "\n",
        );
      } catch (error) {
        clearTimeout(timer);
        this.forget(requestId);
        reject(error);
        return;
      }
      cancelled = options.cancellation?.onCancellationRequested(() =>
        abandon(new RpcError(REQUEST_CANCELLED, `request cancelled: ${method}`)),
      );
      // A transport that answers while writing has already settled the request.
      if (!this.pending.has(requestId)) cancelled?.dispose();
    });
  }
  /** Requests a user action is still waiting for (anything not sent as background work). */
  get foregroundPending(): number {
    return this.foreground;
  }
  /** Wait until no user-action request is pending, at most `maxMs`; resolves with the time waited. */
  foregroundIdle(maxMs: number): Promise<number> {
    if (this.foreground === 0) return Promise.resolve(0);
    const started = Date.now();
    return new Promise<number>((resolve) => {
      const done = (): void => {
        clearTimeout(timer);
        this.idlers.delete(done);
        resolve(Date.now() - started);
      };
      const timer = setTimeout(done, maxMs);
      this.idlers.add(done);
    });
  }
  private forget(requestId: number): Pending | undefined {
    const pending = this.pending.get(requestId);
    if (!pending) return undefined;
    this.pending.delete(requestId);
    if (!pending.background && --this.foreground === 0)
      for (const done of [...this.idlers]) done();
    return pending;
  }
  handleLine(line: string): void {
    let message: unknown;
    try {
      message = JSON.parse(line);
    } catch {
      return;
    }
    if (!message || typeof message !== "object" || Array.isArray(message))
      return;
    const response = message as Record<string, unknown>;
    if (response.jsonrpc !== "2.0") return;
    if (typeof response.id === "number") {
      const pending = this.forget(response.id);
      if (!pending) return;
      clearTimeout(pending.timer);
      if (response.error && typeof response.error === "object") {
        const error = response.error as Record<string, unknown>;
        pending.reject(
          new RpcError(
            typeof error.code === "number" ? error.code : -32603,
            String(error.message ?? "RPC error"),
            error.data,
          ),
        );
      } else if ("result" in response) pending.resolve(response.result);
      else pending.reject(new RpcError(-32603, "invalid RPC response"));
    } else if (typeof response.method === "string") {
      for (const handler of this.notifications.get(response.method) ?? []) {
        try {
          handler(response.params);
        } catch {
          continue;
        }
      }
    }
  }
  onNotification(
    method: string,
    handler: (params: unknown) => void,
  ): Disposable {
    const handlers = this.notifications.get(method) ?? new Set();
    this.notifications.set(method, handlers);
    handlers.add(handler);
    return {
      dispose: () => {
        handlers.delete(handler);
        if (!handlers.size) this.notifications.delete(method);
      },
    };
  }
  dispose(): void {
    this.stopped = true;
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(new RpcError(-1, "server stopped"));
    }
    this.pending.clear();
    this.foreground = 0;
    for (const done of [...this.idlers]) done();
    this.notifications.clear();
  }
}
