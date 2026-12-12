import * as net from "node:net";
import type { RunEvent } from "../protocol/generated";
import { LineSplitter } from "../server/jsonrpc";

/** The largest single event read; a test's captured output is sent as one. */
export const MAX_EVENT_BYTES = 8 * 1024 * 1024;

export class EventServer {
  private readonly server = net.createServer((socket) => this.accept(socket));
  private socket?: net.Socket;
  private accepted = false;
  private disposed = false;
  private resolveDrain?: () => void;
  private readonly drained = new Promise<void>((resolve) => {
    this.resolveDrain = resolve;
  });
  constructor(
    private readonly event: (event: RunEvent) => void,
    private readonly error: (error: unknown) => void,
    /** An event too large to read was dropped; the run goes on. */
    private readonly skipped?: (message: string) => void,
  ) {}
  async listen(): Promise<string> {
    await new Promise<void>((resolve, reject) => {
      this.server.once("error", reject);
      this.server.listen(0, "127.0.0.1", () => {
        this.server.removeListener("error", reject);
        resolve();
      });
    });
    this.server.on("error", this.error);
    const address = this.server.address();
    if (!address || typeof address === "string")
      throw new Error("Event listener has no TCP address");
    return "tcp://127.0.0.1:" + address.port;
  }
  private accept(socket: net.Socket): void {
    if (this.accepted || this.disposed) {
      socket.destroy();
      return;
    }
    this.accepted = true;
    this.socket = socket;
    let bytes = 0;
    const splitter = new LineSplitter((line) => {
      try {
        const value: unknown = JSON.parse(line);
        if (
          !value ||
          typeof value !== "object" ||
          !("event" in value) ||
          typeof value.event !== "string"
        )
          throw new Error("Invalid test event");
        this.event(value as RunEvent);
      } catch (error) {
        this.error(error);
      }
    });
    // One oversized event, usually a test's captured output, is skipped up to its newline; the
    // events after it, such as that test's result, still arrive.
    let skipping = false;
    socket.on("data", (chunk: Buffer) => {
      let start = 0;
      while (start < chunk.length) {
        const newline = chunk.indexOf(10, start);
        const end = newline < 0 ? chunk.length : newline + 1;
        if (skipping) {
          if (newline >= 0) skipping = false;
        } else if (bytes + (end - start) > MAX_EVENT_BYTES) {
          splitter.discard();
          bytes = 0;
          skipping = newline < 0;
          this.skipped?.(`A test event over ${MAX_EVENT_BYTES / 1024 / 1024} MiB was skipped, usually because a test printed too much output.`);
        } else {
          splitter.push(chunk.subarray(start, end));
          bytes = newline >= 0 ? 0 : bytes + (end - start);
        }
        start = end;
      }
    });
    socket.on("error", this.error);
    socket.on("end", () => splitter.end());
    socket.on("close", () => this.resolveDrain?.());
  }
  async drain(): Promise<void> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    await Promise.race([
      this.drained,
      new Promise<void>((resolve) => {
        timer = setTimeout(resolve, 250);
      }),
    ]);
    if (timer) clearTimeout(timer);
  }
  dispose(): void {
    this.disposed = true;
    this.socket?.destroy();
    if (this.server.listening) this.server.close();
    this.resolveDrain?.();
  }
}
