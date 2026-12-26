import {
  NAVIGATION_SCRIPT,
  NAVIGATION_STYLE,
  navigationMarkup,
} from "./navigationDocument";
import type { NavigationSection } from "./navigationModel";

/**
 * The one page behind the sidebar: Test Target on top, Pages & Flows below it. They share a page,
 * not two views, because only a page can keep a part from being squeezed out; see `setup.css`.
 *
 * Both parts post to the extension and are told apart there by the shape of the message. The
 * Pages & Flows script comes first because it takes the page's single `acquireVsCodeApi()` handle.
 * Pages & Flows stays hidden until Test Target says the workspace is set up enough to have one.
 */
export function sidebarDocument(options: {
  cspSource: string;
  nonce: string;
  iconsHref: string;
  /** The stylesheet and script of the Test Target part. */
  stylesHref: string;
  scriptHref: string;
  /** The stylesheet and script the Page Tree and Flows share with the Spy's object tree. */
  treeStylesHref: string;
  treeScriptHref: string;
  section: NavigationSection;
  treeHtml: string;
  search?: string;
}): string {
  const { nonce } = options;
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src ${options.cspSource} 'nonce-${nonce}'; font-src ${options.cspSource}; script-src 'nonce-${nonce}'" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<link rel="stylesheet" href="${options.iconsHref}" />
<link rel="stylesheet" href="${options.stylesHref}" />
<link rel="stylesheet" href="${options.treeStylesHref}" />
<style nonce="${nonce}">${NAVIGATION_STYLE}</style>
<title>WinTestKit</title>
</head>
<body>
<main id="test-target">
<div id="card" aria-live="polite"><p class="muted loading">Loading…</p></div>
<aside id="setup-guide" aria-live="polite" aria-label="WinTestKit setup instructions"></aside>
<div id="target-notices" aria-live="polite"></div>
</main>
<button id="target-fold" type="button" aria-controls="card" hidden><span class="codicon codicon-chevron-up" aria-hidden="true"></span></button>
<section id="pages" aria-label="Pages and Flows" hidden>
${navigationMarkup({ section: options.section, treeHtml: options.treeHtml, search: options.search })}
</section>
<script nonce="${nonce}">${NAVIGATION_SCRIPT}</script>
<script nonce="${nonce}" src="${options.treeScriptHref}"></script>
<script nonce="${nonce}" src="${options.scriptHref}"></script>
</body>
</html>`;
}
