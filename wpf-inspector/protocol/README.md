# Inspector pipe protocol

The Python package (`wintestkit.inspector`) talks to the agent it injects into a WPF process over
a local named pipe. `inspector.schema.json` is the source of truth for every message shape; this
page records the behaviour, limits and security rules the schema cannot express. The current
protocol is **2.0**.

`fixtures/valid/<name>.json` and `fixtures/invalid/<name>.json` hold golden messages, each
`{"schema": "<definition name>", "instance": ...}`. Both the C# and the Python parsers must accept
every valid fixture and reject every invalid one.

## Attach

**Process identity** is `(pid, creationTimeUtc)`, never a bare PID. Attach and status take the full
identity, so a PID reused between Spy's confirmation and the launch fails with `processReused`.
Python probes architecture, runtime and WPF modules, user SID, session, integrity level and
executable before launching; unreadable facts fail explicitly. It never elevates, enables debug
privileges or alters either process token.

**Session states:** `detached -> probing -> attaching -> ready -> detaching -> detached`. Failures
become `faulted`, target exit becomes `exited`, and only an explicit attach leaves those states.
Python keeps one registry entry per process identity and concurrent callers share one attempt. A
new session reuses the loaded agent assembly with a fresh session and empty registries, and only
the same agent version may do so.

**Concurrent sessions.** Several controllers (WinTestKit processes) can each hold a session in the
same target, up to 16. Each session has its own pipe, token, object registry, snapshots,
subscriptions and write rate, and holds one slot of the named semaphore
`Local\WinTestKit.Inspector.Sessions.<pid>`; an agent with no free slot exits without a pipe.
While any session runs, the agent also keeps `Local\WinTestKit.Inspector.Agent.<pid>` open
without acquiring it. Older agents held that name as a mutex for their only session, so older
controllers keep reporting `alreadyAttached` instead of loading a second agent.

Controllers take turns to attach (`Local\WinTestKit.Attach.<pid>.<hash of creation time>`). Holding
that lock, Python counts the target's sessions from the semaphore (`NtQuerySemaphore`, which takes no
slot) before injecting. It attaches while there are fewer than the user's limit
(`inspector.max_connections`, 4 by default). At the limit, or with the old name but no semaphore (an
older agent with a live session), it gives `alreadyAttached` after a 1 s grace for a session that is
still closing. The user's limit is kept by the controller because a semaphore's size is fixed while
it exists; nothing races the count because sessions only start under the lock.

Sessions share each Dispatcher's scheduling: a UI thread runs one item from any session at a time,
and work that overran its deadline makes that Dispatcher `dispatcherUnavailable` to every session
until it finishes. Actions and writes from different sessions therefore never overlap on a UI
thread, but nothing stops one controller acting between another's requests.

**Launcher.** Python runs the Snoop launcher matching the target architecture, hidden, with an
argument array (no shell), the launcher's own directory as working directory, and no inherited
handles:

```
<launcher exe> --targetPID <pid> --assembly <absolute agent dll>
  --className WinTestKit.Inspector.Agent.EntryPoint --methodName Start
  --settingsFile <absolute bootstrap file>
```

The loader uses `CreateRemoteThread`, so `EntryPoint.Start` runs on a loader thread, not a UI
thread. Its exit code is not trustworthy: readiness is only the authenticated handshake. Payload
hashes are verified against the manifest before launch; there is no runtime download, current
directory DLL search or payload path outside the manifest root.

**Bootstrap file.** Python writes UTF-8 JSON to
`%LOCALAPPDATA%\WinTestKit\inspector\bootstrap\<sessionId>\<32 random hex>.json` (user-only ACL,
exclusive creation): `schemaVersion`, `protocolMajor`, `protocolMinor`, `sessionId`, `process`,
`pipeName`, `token` (base64 of 32 random bytes), `clientSid`, `expiresUtc` (30 seconds),
`requestTimeoutMs`, `idleTimeoutMs`, `agentVersion` and `writeAllowlist`. The agent rejects unknown
keys, reparse points, oversized files, a wrong identity and paths outside that directory, and
deletes the file after reading it; every launcher failure path deletes it too. The token never
appears in arguments, logs, reports, extension messages or committed configuration.

**Pipe.** `WinTestKit.Inspector.<pid>.<sessionId>`. The agent is the server, with an ACL that allows
only the initiating user; it rejects remote clients and verifies the connecting SID. The client
verifies the server's PID and creation time. ACLs and the token stop accidental cross-session
access, not a hostile process running as the same user.

## Framing and envelope

- Each frame is a 4-byte unsigned little-endian length followed by UTF-8 JSON, at most 1,048,576
  bytes. Oversized lengths are rejected before allocation. EOF mid-frame fails the session.
- Invalid UTF-8, duplicate keys, JSON depth over 32, unknown fields and unknown methods are rejected.
  All objects are closed; optional fields are absent, never null, unless the schema says so.
- Requests are `{id, method, params}` with positive, strictly increasing ids that are never reused.
  Responses are `{id, result}` or `{id, error: {code, message, details}}`.
- The first request is `session.hello` `{protocolMajor, protocolMinor, sessionId, token, process}`;
  it returns `{agentVersion, tfm, architecture, runtimeVersion, features, process, agentPath?,
  agentSha256?}`. No values are sent before authentication. A different major is rejected; a minor
  is accepted only when every required feature is present.
- Requests for a feature the agent did not advertise fail `unsupportedTarget`. Required features:
  `typeMetadata`, `clrMembers`, `dependencyProperties`, `bindings`, `exactUiaMapping`,
  `batchReads`, `query`, `geometry`, `actions`, `virtualItems`, `hitTest`, `waits`, `events`.
  `writes` is optional, and advertising it does not enable writes: an empty allowlist denies
  them. The `members.items`, `members.styling`, `members.resource` and `members.events` features
  gate Spy's collection, style, resource and event panes.
- No remote CLR type name ever causes type loading or polymorphic deserialization.

## Limits

These are protocol constants. Configuration may lower request and attach deadlines; it cannot raise
a resource ceiling.

| Limit | Value |
| --- | --- |
| Attach readiness | 10 s; no automatic retry |
| Normal request | 2 s, bounded by the caller's remaining deadline; `timeoutMs` is 1–2000 |
| Dispatcher queue wait | 500 ms; cancelled if not yet running |
| Traversal slice | 10 ms or 10,000 objects, then yield |
| Tree, mapping or query scan | 10,000 objects and 2 s |
| Result page | default 100, maximum 200 |
| Explicit read batch | 32 paths and 32 UIA candidates |
| Scalar string | 4,096 Unicode scalar values, then `truncated` |
| Strong handle leases | 256 handles, 30 s idle, least recently used evicted |
| Weak object registry | 10,000 entries, dead entries pruned first |
| Graph path | 8 segments, 1,024 UTF-8 bytes |
| Page snapshots | 16 per session, 30 s token expiry |
| Sessions per process | 16, and by default 4 (`inspector.max_connections`); another one gives `alreadyAttached` |
| Queued / active work | 16 queued (`busy` beyond); 1 per Dispatcher across all sessions, 4 per session |
| Response size | 1 MiB; a partial page is returned before exceeding it |
| Regex match | 50 ms each (`regexTimeout`), within the request deadline |
| Item enumeration | 10,000 items per request |
| Writes and calls | 10 attempts per session per rolling second (`writeRateExceeded`) |
| Idle session | dropped after 5 minutes without a request |

## Scheduling

Pipe I/O and serialization run off the UI thread. Each object is read on its own Dispatcher (never
assume `Application.Current.Dispatcher` owns every window); ordinary CLR objects reached through a
UI object use that traversal's Dispatcher. Work is queued asynchronously at Background priority:
no synchronous `Dispatcher.Invoke` from pipe threads, no nested message loops, and no registry or
transport lock held while target code runs.

A running getter, action or call cannot be aborted. At the deadline the agent discards the late
result, marks that Dispatcher unresponsive and rejects later work there with
`dispatcherUnavailable`; other Dispatchers stay usable. It never aborts a thread or terminates the
target. A timeout while still waiting for admission carries only `details: {dispatcherBusy: true}`;
clients may retry safe reads and single-dispatch actions within their original deadline (not
`act.realizeItem`, which can span several dispatches). A `limitExceeded` caused by a deadline
carries `details: {deadline: true}` and maps to Python `InspectorDeadlineError`; one caused by a cap
has no details.

`request.cancel {requestId}` returns `{accepted}`: queued work is removed and running work has its
response suppressed. `session.close {}` returns `{closed: true}`; detach also cancels queued work,
unsubscribes events and clears registries, but cannot unload assemblies or undo getter side
effects.

## Objects and values

**Handles** (`ObjectRef`: `sessionId`, `objectId`, `generation`, `type`, `dispatcherId`) are a
session UUID plus a monotonic counter, never addresses or hash codes, and ids are never recycled.
Objects are held weakly; a handle handed out in a response holds a strong lease until released,
evicted or idle (see limits). Expired, collected, released or other-session handles fail
`objectStale`. Paths are re-read on every operation, so a changed DataContext is never served from
cache. The agent never calls application `Equals`, `GetHashCode` or `ToString`.

**Discovery** starts from live `PresentationSource` roots on each Dispatcher, including open
popups, combines visual and logical children with reference de-duplication, and never calls
`ApplyTemplate`, `UpdateLayout`, `ScrollIntoView` or container generation. Node labels are the type
name.

**Members.** `members` lists metadata only and never runs a getter; `read` is the only operation
that evaluates values. Member keys are metadata identifiers:
`clrProperty|<assembly>|<declaringType>|<name>|<indexParameterTypes>`,
`clrField|<assembly>|<declaringType>|<name>`, `dependencyProperty|<ownerAssembly>|<ownerType>|<name>`,
and `type:Name`, `type:FullName`, `type:AssemblyName`, `type:AssemblyQualifiedName`,
`type:BaseTypes` (the `type:FullName` row carries the `ClrFullClassName` compatibility alias).
Attributes come from `CustomAttributeData`, never attribute instances; their argument literals are
`{kind, value}` objects with at most one array level. Dependency metadata gives `isAttached` as
`true`, `false` or `unknown`. Custom `TypeDescriptor` providers can still run application code
during discovery.

**Paths** are typed segment arrays, never code: property or field `{kind, name, declaringType?,
memberKey?}`, `{kind: "dependency", ownerType, ownerAssembly?, name}`, or `{kind: "type", name}`
(type segments only on their own). A `memberKey` must match the current object's catalog. An
ambiguous unqualified name fails `memberAmbiguous`. Owner assemblies are never loaded on demand.

**Value** carries `status`, `kind`, `declaredType`, `runtimeType` and, by variant, `scalar`,
`object`, `message`, `truncatedAt`, `cycleTo`, `failedSegment`, `dependencySource`,
`numericValue`, `typeInfo`, `arrayRank`, `arrayLength`, `redactionRule`.

- Statuses: `ok`, `notRead`, `notReadable`, `nullIntermediate`, `exception`, `stale`, `redacted`,
  `truncated`, `cycle`, `timeout`, `unsupported`. Kinds: `null`, `string`, `boolean`, `integer`,
  `number`, `enum`, `object`, `array`, `type`, `unavailable`.
- Every status except `ok`, `cycle` and `truncated` uses kind `unavailable` with no data.
  `truncated` carries the bounded prefix and `truncatedAt` (original length) for display; locators
  treat it as unusable. `nullIntermediate` and `exception` carry the zero-based `failedSegment`.
  Exceptions report the type only, never the message or stack. One bad path never discards the
  others in a batch.
- Serialization: strings and chars up to the string limit; integers outside ±9,007,199,254,740,991
  and decimals as invariant decimal strings; NaN and infinities as strings; enums as name plus
  `numericValue`; date, time, offset, span and GUID values in invariant round-trip form; `Type` as
  `typeInfo`; arrays as a handle with rank and length; every other object, including collections,
  tasks, lazies, streams and delegates, as a handle only (no iteration inside `read`). A repeated
  reference on one path returns `cycle` with the ancestor handle.

**Redaction.** A member is redacted before its getter runs, and no handle is created for its value,
when any member on the path contains (ordinal, case-insensitive) `password`, `passwd`, `pwd`,
`secret`, `token`, `credential`, `connectionstring`, `apikey` or `privatekey`, or a name added by
`inspector.redact_names` (at most 32 names of up to 128 characters across all configuration
layers; configuration can only add). `PasswordBox.Password`, `SecurePassword` and UIA `IsPassword`
are always redacted. `redactionRule` names the matched rule. Values stay in session memory: never
in replay, screenshots, captures, telemetry or failure dumps, and logs record ids and timings only.

**Protected identities** expose only type identity and single-segment reads of `Name`,
`IsVisible`, `IsEnabled`, `IsFocused`, `IsKeyboardFocused`, `IsKeyboardFocusWithin`, `IsMouseOver`,
`IsHitTestVisible`, `Visibility`, `Opacity`, `Width`, `Height`, `ActualWidth` and `ActualHeight`,
declared exactly on `DependencyObject`, `UIElement`, `FrameworkElement`, `ContentElement` or
`FrameworkContentElement`. Bindings on them stay denied.

**Bindings** report what WPF has already resolved, from `BindingOperations`: no converter, getter,
`UpdateTarget`/`UpdateSource` or forced source resolution. Multi and priority bindings nest at most
8 deep and 32 entries. Value-bearing fields are omitted when a redaction rule matches.

## UIA mapping

`element.resolve` and `element.readBatch` map a UIA element to a managed object by comparing the
**complete** runtime-ID integer array from the element's automation peer (`AutomationPeer`'s
nonpublic `GetRuntimeId()`, isolated in `PeerRuntimeIdAdapter`) within the target process. HWND,
bounds, automation ID, name and class may narrow the search but are never proof of identity, and
there is no coordinate or name fallback.

- Only peers with a documented owner (`UIElementAutomationPeer.Owner`,
  `ContentElementAutomationPeer.Owner`) map; data-item proxies give `unsupportedPeer`. Peers are
  created only for the node being resolved, since peer creation can run application code.
- A top-level window's UIA element comes from the HWND host provider, so its runtime ID is
  HWND-based (two components) and never equals a peer runtime ID. When the element is its HWND's
  own element, the client sends `nativeWindowHandle` and the agent maps it through
  `HwndSource.FromHwnd` to its `RootVisual`, after checking the HWND is live and owned by the
  target process.
- Statuses: `exact`, `notFound`, `ambiguous`, `unsupportedPeer`, `stale`, `limitExceeded` (never
  `notFound` for an exhausted scan). Only `exact` carries a handle; the closest candidate is never
  returned as exact.
- `element.readBatch` takes 1–32 candidates and 1–32 paths, builds one runtime-ID index per
  Dispatcher per batch, and returns values only for `exact` mappings.

## Queries

`query.find`, `query.findAll`, `wait.until` and item searches take a `Locator`: `{scope, tree,
predicates, depth, depthMode, index?, limit}`.

- **Scope** is `allRoots`, `window` or `object`; the scope root is depth 0. Traversal is depth-first
  pre-order with roots in `PresentationSource` order. `combined` visits visual children before
  logical-only children, de-duplicated by identity.
- **Bounds:** 0–32 predicates (ANDed), depth 0–256, index 0–9999 (applied after filtering), limit
  1–200. In `tree` mode depth counts edges; in `peers` mode it counts automation-peer-bearing
  objects, so `depth=` means the same on the UIA and WPF backends.
- **Predicates:** `equals` (type-aware; booleans never equal numbers), `regex`, or `assignableTo`
  (uses loaded type metadata, never loads a type). A path whose first member does not exist on the
  object's runtime type does not match. Null and `nullIntermediate` do not match. Any other
  unreadable value (redacted, truncated, unavailable, getter failed, unsupported) fails the query
  with `valueUnreadable`.
- **Regex subset**, matched with Python `re.search` semantics: literals (Unicode allowed), escaped
  metacharacters, `.`, `^`, `$` (also before a final newline), `\z` (strict end, Python `\Z`),
  ASCII classes and ranges with negation, `(...)`, `(?:...)`, `|`, `*`, `+`, `?`, `{m}`, `{m,}`,
  `{m,n}` (bounds ≤ 10000) and their lazy forms. Flags: `ignoreCase` (ASCII folding only),
  `multiline`, `singleline`. Anything else, including inline flags, shorthand classes, lookaround,
  backreferences and named groups, fails `invalidParams`. Python rejects an ignore-case pattern
  with a non-ASCII letter, because it would fold differently.
- **UIA-equivalent paths** are one segment `{kind: "uia", name}`: `automation_id`
  (`AutomationProperties.AutomationId`, then `x:Name`), `name` and `control_type` from the peer,
  `class_name` (the short runtime type name), plus `supported_patterns` (comma-separated), `value`,
  `is_read_only`, `toggle_state`, `is_selected`, `expand_state`, `range_value`, `document_text`,
  `is_password`, `selection_count`, `selection_name_N`, `item_count` and `item_name_N`. A missing
  peer makes them unavailable (in a predicate: no match, not an error).
- `query.find` returns the first match plus `{code: "multipleMatches", count}` when more matched
  (count may be a lower bound; Python logs it); zero matches is `notFound`. `query.findAll` returns
  up to `limit` matches with `complete: false` when capped, and `count` only after a full traversal.

**ElementState** (`state.get`) gives `bounds` and `parts` in physical screen pixels, `windowHandle`
(the top-level HwndSource HWND), `dpi`, `visible`, `clipped`, `offscreen`, `enabled`, `focused`,
`isKeyboardFocusable`, an optional `uiaRuntimeId`, and `clickPoint`: a safe visible point found by
intersecting ancestor clips and viewports and hit testing, or null. `parts` lists named template
parts (up to 64, scanning at most 4,096 nodes) with roles such as `comboDropDown`,
`expanderToggle`, `scrollThumb` or `gridColumnHeader`. Python checks foreground ownership of
`windowHandle` before any mouse input and refuses to click when the point or part is missing or
unsafe.

**Actions** (`act.focus`, `act.bringIntoView`, `act.invoke`, `act.toggle`, `act.expand`,
`act.collapse`, `act.select`, `act.scrollIntoView`, `act.setValue`, `act.setRange`, `act.scroll`)
return `performed` or `noChange`, never a control value; an unsupported peer pattern fails
`actionUnsupported`. `act.realizeItem` searches item data (by index, or `equals`/`regex` on a path
or on the item peer's `uia` `name`) without realizing candidates, then scrolls to and generates only
the first match.

**Waits** (`wait.until`) recheck `exists`, `visible`, `enabled` or `propertyEquals` on layout and
property changes until the deadline; a timeout returns `satisfied: false`, and an incomplete search
is an error.

**hitTest** checks that the HWND is live and belongs to the target, maps it through
`HwndSource.FromHwnd`, and returns the hit element (`notFound` for no hit, `mappingFailed` for a
non-WPF HWND). With `includePath` it also returns the visual path from the root (at most 256 nodes,
stopping at a popup's root).

**Events.** `events.subscribe` takes 1–3 of `windowOpened`, `windowClosed`, `treeChanged`.
Notifications `{method: "events.event", params: {subscriptionId, sequence, kind, handle?}}` have no
request id; `sequence` starts at 1 and is ordered per subscription. Each subscription buffers 1,024
notifications; on overflow the agent drops them, sends one `overflow`, and the client must rescan.
Subscriptions end with the session; Python resubscribes and rescans after a reconnect.

## Writes and calls

`write.setProperty` and `write.call` need an entry in the bootstrap `writeAllowlist`, which the
repository must opt into (at most 128 entries per list, exact runtime type, no wildcards, static
members or overload inference):

- Properties: `{typeFullName, memberName}`, resolved on the owning Dispatcher including inherited
  declarations. A dependency property and its CLR wrapper are one member and are set with
  `SetCurrentValue`; CLR properties need a public setter. Missing members are denied `notFound`,
  unrelated same-name members `ambiguous`.
- Methods: `{typeFullName, memberKey}` with `memberKey` = `Name(Full.Type,Other.Type)` and no
  whitespace, for example `Refresh(System.Boolean)` or `Reset()`. Only public instance methods, at
  most 16 arguments. Arguments carry a CLR `type` plus one of `value`, `enum` or `null`; decimals are
  strings, enums are names or signed 64-bit integers, null only for references and nullables
  (``System.Nullable`1[System.Int32]``). Plain JSON scalars map exactly: string to `System.String`,
  boolean to `System.Boolean`, integer to `System.Int64`, other finite numbers to `System.Double`.
- Public instance methods marked with an attribute named `PureAttribute` may be called without an
  entry. The attribute is the author's claim, not proof of no side effects. Property setters always
  need an entry.

Every attempt, including denied, failed and rate-limited ones, produces a value-free `WriteAudit`
`{operation, typeFullName, memberKey, outcome, timestampUtc, reason?, authorization?}` where
authorization is `allowlist` or `pure`. At a Dispatcher deadline the audit is written at once as
`failed` / `timeout` and never replaced by a late outcome. Successful responses return it, errors
carry it as `details.audit`, and Python records it in the report. A redacted member is identified
by its redaction rule; an unidentifiable one by `<unknown>`.

## Errors

`invalidParams`, `unsupportedProtocol`, `unsupportedTarget`, `accessDenied`,
`authenticationFailed`, `payloadMissing`, `payloadMismatch`, `alreadyAttached`, `notAttached`,
`attachFailed`, `blockedByPolicy`, `agentVersionMismatch`, `processExited`, `processReused`,
`sessionStale`, `objectStale`, `mappingFailed`, `memberAmbiguous`, `memberNotFound`, `notFound`,
`dispatcherUnavailable`, `timeout`, `busy`, `limitExceeded`, `invalidPageToken`, `cancelled`,
`actionUnsupported`, `regexTimeout`, `valueUnreadable`, `writeDenied`, `writeRateExceeded`,
`internalError`. Messages omit tokens, stack traces and property contents; details carry codes and
identities only. Getter exceptions are Value results, not request failures.
