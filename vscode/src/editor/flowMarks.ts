import * as vscode from "vscode";
import { normalizedPath } from "../projects";
import type { FlowFailure } from "../protocol/generated";
import { failureMark } from "./flowFailure";
import type { FlowRuns } from "./flowRuns";

/** VS Code clamps a column past the end of a line to the end of that line. */
const END_OF_LINE = Number.MAX_SAFE_INTEGER;

interface Mark {
  file: string;
  line: number;
  text: string;
  hover: string;
}

/**
 * Puts `✕ stopped here` at the end of the line where a flow stopped. The mark goes when the flow
 * runs again, when that file is edited and when it closes.
 */
export class FlowFailureMarks implements vscode.Disposable {
  private readonly style = vscode.window.createTextEditorDecorationType({
    after: { color: new vscode.ThemeColor("editorCodeLens.foreground") },
  });
  /** Failures whose mark was dismissed by an edit or a close; they stay off while the result stays. */
  private readonly dismissed = new WeakSet<FlowFailure>();
  private readonly subscriptions: vscode.Disposable[];
  constructor(private readonly flows: FlowRuns) {
    this.subscriptions = [
      flows.onDidChange(() => this.update()),
      vscode.window.onDidChangeVisibleTextEditors(() => this.update()),
      vscode.workspace.onDidChangeTextDocument((event) => {
        if (event.contentChanges.length) this.dismiss(event.document.uri.fsPath);
      }),
      vscode.workspace.onDidCloseTextDocument((document) => this.dismiss(document.uri.fsPath)),
    ];
  }
  private dismiss(file: string): void {
    let changed = false;
    for (const status of this.flows.states.values()) {
      if (status.status !== "failed" || !status.failure?.file) continue;
      if (normalizedPath(status.failure.file) !== normalizedPath(file)) continue;
      if (this.dismissed.has(status.failure)) continue;
      this.dismissed.add(status.failure);
      changed = true;
    }
    if (changed) this.update();
  }
  /** One mark per line, from every failed flow whose failure names a line and is not dismissed. */
  marks(): Mark[] {
    const marks: Mark[] = [];
    for (const status of this.flows.states.values()) {
      if (status.status !== "failed" || !status.failure) continue;
      const { failure } = status;
      if (!failure.file || !failure.line || this.dismissed.has(failure)) continue;
      marks.push({ file: failure.file, line: failure.line, text: failureMark(failure), hover: failure.summary });
    }
    return marks;
  }
  private update(): void {
    const marks = this.marks();
    for (const editor of vscode.window.visibleTextEditors) {
      const here = normalizedPath(editor.document.uri.fsPath);
      const options: vscode.DecorationOptions[] = [];
      for (const mark of marks) {
        if (normalizedPath(mark.file) !== here) continue;
        const line = Math.min(mark.line, editor.document.lineCount) - 1;
        options.push({
          range: new vscode.Range(line, END_OF_LINE, line, END_OF_LINE),
          hoverMessage: mark.hover,
          renderOptions: { after: { contentText: "  " + mark.text } },
        });
      }
      editor.setDecorations(this.style, options);
    }
  }
  dispose(): void {
    this.subscriptions.forEach((subscription) => subscription.dispose());
    this.style.dispose();
  }
}
