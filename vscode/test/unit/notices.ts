import { vi } from "vitest";

/** A pop-up the extension opened with `openNotice`, as the user sees it. */
export interface ShownNotice {
  text: string;
  buttons: string[];
  closed: boolean;
  /** Clicks one of its links. */
  choose(button: string): void;
  dismiss(): void;
}

type Report = { message: string; increment?: number };
type Task = (progress: { report(value: Report): void }, token: { onCancellationRequested(listener: () => void): void }) => Promise<void>;

/** Stands in for the parts of `vscode` that the pop-ups use, and keeps what was shown. */
export function fakeNotices() {
  const shown: ShownNotice[] = [];
  let run: (id: number, button: string) => void = () => undefined;
  return {
    shown,
    open: () => shown.filter((notice) => !notice.closed),
    ProgressLocation: { Notification: 15 },
    registerCommand: vi.fn((_command: string, action: typeof run) => {
      run = action;
      return { dispose() {} };
    }),
    withProgress: vi.fn((_options: unknown, task: Task) => {
      let cancel = () => {};
      let links: [string, number][] = [];
      const notice: ShownNotice = {
        text: "", buttons: [], closed: false,
        choose: (button) => run(links.find(([label]) => label === button)![1], button),
        dismiss: () => cancel(),
      };
      shown.push(notice);
      const report = ({ message }: Report) => {
        const found = [...message.matchAll(/\[([^\]]+)\]\(command:wintestkit\.noticeAction\?([^)]*)\)/g)];
        links = found.map((link) => [link[1], (JSON.parse(decodeURIComponent(link[2])) as [number])[0]]);
        notice.buttons = links.map(([label]) => label);
        notice.text = message.slice(0, found[0]?.index).trim();
      };
      return task({ report }, { onCancellationRequested: (listener) => { cancel = listener; } }).then(() => { notice.closed = true; });
    }),
  };
}
