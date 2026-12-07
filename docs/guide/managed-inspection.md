# Managed inspection

The WPF backend uses an injected agent to search and act on the WPF tree and inspect managed
type, member, dependency-property and binding information. Managed property names also work on
`Window` selectors. They require a WPF window with `backend: auto`; the UIA backend rejects
them. Injection requires no application changes, but is **not zero-impact**. Only attach to
applications you are authorized to instrument.

## Security and endpoint protection

The inspector uses a launcher based on the open-source Snoop injector to load an agent into the
application. The launcher runs during attachment; the agent remains loaded until the application
exits, even after disconnecting. By default attachment occurs after the first WPF window appears;
configuration can defer it or require manual attachment. The connection uses a local named pipe
limited to the same Windows user and session; it does not send inspection data off the machine.

The agent reads the control tree, type and member information and requested values. Reading a
property runs its application getter and can have side effects. Writes and method calls are denied
unless allowed in the repository configuration, except that public instance methods directly marked
`PureAttribute` can be called without an entry and may still have side effects. Attempts are audited
without argument or property values. Password controls are protected identities, and sensitive member
names are redacted; configure additional names as needed. See [redaction](#redaction) and
[managed writes](#writes-and-method-calls) for details.

For antivirus/EDR, AppLocker or WDAC, review and allow the staged launcher and agent under
`<Python environment>\wintestkit-inspector\<version>-<hash>\`; if that location is not writable,
the fallback is `%LOCALAPPDATA%\WinTestKit\inspector\<version>-<hash>\`. Only the files for
the target architecture and runtime are copied and their hashes are verified. Builds may be signed
or unsigned; `wtk doctor` reports signing status. Review these paths and policy with your security team.

## Reading values

Use `element.get("DataContext.Label")` or `element.get("ClrFullClassName")` to read
managed values, including on peerless elements. Configured property aliases also work. Use
`expect(element).to_have_property(name, expected)` or `element.wait_for_property(name, expected)`
to wait for a value; compiled regular expressions match strings. Unqualified names read UIA
properties instead. `ClrInstanceOf` is a locator predicate, not a readable value. Redacted members
cannot be read. As with Spy, reading managed properties executes application getters, which can
have side effects.

Spy lists inherited public and non-public static properties and fields alongside instance members. Public static getters and static fields can be read subject to the same redaction and timeout safeguards.

## Compatibility

Framework-dependent WPF targets include .NET Framework 4.8, .NET 8 and .NET 10 on x86
and x64. Check `wtk doctor --agent` on the actual machine and target.

Spy also attaches to WinForms applications on the same runtimes: it lists the control tree and
shows the members of a control. Tests also read and match WinForms controls by managed keys: see
[WinForms controls](#winforms-controls).

Unsupported targets include ARM64, applications with neither a WPF nor a WinForms UI, NativeAOT, trimmed, self-contained or
single-file applications, multiple WPF runtimes or AppDomains in one process, different
users or Windows sessions, protected processes, and mismatched integrity levels. Unlisted
.NET versions are not assumed compatible. Use an interactive Windows desktop.

With the default `backend: auto`, WPF windows use the agent and non-WPF windows use UIA. A WinForms
window or control uses the agent only when a read or a locator names a managed key (see
[WinForms controls](#winforms-controls)); a plain lookup stays on UIA and never attaches.
Agent failures do not fall back silently: if security software blocks the agent, WPF tests
fail until it is allow-listed. Run `wtk doctor --agent`; use `backend: uia` to opt out.
The default `input_mode: mouse` sends real input on both backends; use `input_mode: pattern`
to request automation-peer or UIA pattern actions instead.

WPF can find hidden descendants of collapsed expanders and peerless elements that UIA may
omit. Peerless elements require mouse actions. DataGrid row/cell reads and counts still use
UIA Grid patterns, and mouse row selection may use a row header or pattern fallback.
The elements `row()`, `cell()` and `find_row()` return come from UIA, but managed reads and
locator conditions on them (`cell.get('DataContext.Name')`, `DataContext.ClrClassName`) go
through the WPF object behind them, like on any other element of a WPF window. An off-screen row,
cell or list item that is realized is scrolled into view through its ScrollItem pattern or its
row's, and otherwise by the agent, even when its peer does not offer the pattern.
A visible irregular region may have no safe click point; unrooted handles may go stale.

## Installation and configuration

Install in the Python environment used by WinTestKit: `pip install 'wintestkit[inspector]'`
or `uv pip install 'wintestkit[inspector]'`. Run `wtk doctor` to check prerequisites.

Before attaching, the inspector copies the launcher and agent that the target needs (its architecture and .NET runtime) outside the installed package and checks their hashes; files for other architectures and runtimes are not read. WinTestKit processes take turns: only one copies files at a time, and only one attaches to a given process at a time, so a second one waits and then reports that the inspector is already attached. The VS Code installer checks both the installed package and these copies for applications holding older inspector files and offers to close them before upgrading. If they do not close, you can choose whether to force close them.
Configure shared defaults in `wintestkit.yaml` and machine-specific overrides in
`wintestkit.local.yaml`:

```yaml
inspector:
  enabled: true
  attach: on-launch
  attach_timeout: 10.0
  request_timeout: 2.0
  redact_names: [account]
```

| Key | Default | Allowed values |
|---|---|---|
| `inspector.enabled` | `true` | Boolean |
| `inspector.attach` | `on-launch` | `manual`, `on-demand`, or `on-launch` |
| `inspector.attach_timeout` | `10.0` | Positive seconds, at most 10 |
| `inspector.request_timeout` | `2.0` | Positive seconds, at most 2 |
| `inspector.redact_names` | `[]` | At most 32 nonempty names, each at most 128 Unicode characters |

Redaction names from configuration layers are additive. There are no inspector environment
variable overrides. By default, the inspector attaches after the first WPF window appears.
An attach that a lookup starts on its own (`on-launch` or `on-demand`) always gets the whole
`attach_timeout`, even when the lookup has less time left, so the first managed lookup of a process
can take up to that long to inject and connect; an explicit attach keeps the deadline it is given.
Waiting for another WinTestKit process, and copying and checking the inspector files, do not count
against either budget; together they can add up to 60 s, and each wait gives up after about 30 s.
If such an attach
times out, later lookups try again, since a slow start can outlast one budget; after three timeouts
in a row, lookups report the last failure until an explicit attach. A launch whose attach times out
still succeeds, with a warning in the log; its first managed lookup attaches again.
If the application restarts itself, the new process is attached when a test touches its window.
Set `attach: on-demand` to attach on the first managed query, `enabled: false` to disable
inspection, or `attach: manual` to require explicit attachment.
Review that authorization with your team. Spy requires workspace trust. It attaches automatically
when you expand a WPF window belonging to the configured app under test: an app launched by
WinTestKit, or the executable identified by the workspace's attach settings. Other applications
require consent once per process run; cancelling leaves the window waiting for attachment.

Attaching loads a small inspector into the application so Spy can show WPF types, `x:Name`,
and properties that Windows UI Automation does not expose. It remains loaded until the app exits
and cannot be removed earlier. Reading properties runs the app's own getters: these can be slow,
hang the app, or have side effects. A timeout cannot safely stop a running getter. Antivirus,
AppLocker or WDAC may flag or block the inspector, and WinTestKit needs the same elevation as the
app. Only your Windows user can connect to the inspector; nothing is sent off the machine.
Only attach to applications you trust and are allowed to test. Tests already attach automatically to the app they launch or attach.

## Spy and reading values

In VS Code Spy, trust the workspace. The configured app under test attaches automatically; expanding another WPF app asks for consent once per process run. Cancelling shows UI Automation children and an Attach action in the window properties. WPF windows use the visual tree with paged children (**Load more**); other windows use UI Automation. Labels combine the type and available `x:Name` or AutomationId. The picker can select peerless WPF elements and popup content. If attachment is blocked, Spy shows the error and its fix instead of silently switching to UI Automation.

Hosted native HWND content appears under its WPF host. UI Automation-only elements elsewhere
outside the visual tree, such as provider-created virtualized placeholders or scrollbar parts
without a visual counterpart, are omitted. WPF popup presentation sources appear as separate
root windows.

The panel may show:

| State | What to do |
|---|---|
| `not enabled` | Enable the inspector in configuration. |
| `not installed` | Install the inspector extra in the selected interpreter. |
| `unsupported target` | Check the target and compatibility above. |
| `blocked by policy` | Trust the workspace if appropriate, or ask your security administrator. |
| `restart required` | Restart the target after an upgrade; check the installed payload. |
| `attach failed` | Check the error, target identity and `wtk doctor`. |
| `mapping unavailable` | Reselect the element and check its UIA peer and member identity. |
| `detached (idle)` | Select a live target and attach again. |
| `ready` | Select an element and inspect it. |
| `not attached to this process` | Attach to the selected element's process. |

General shows available identity, geometry and state. WPF shows CLR type and dependency properties, .NET shows managed members, and UI Automation shows properties when a peer is available.
The panel groups managed type, CLR properties, CLR fields, dependency/attached properties,
and bindings. Member listing is lazy: explicitly read or expand a readable member to fetch
its value. Reading visible values prompts about the risk. Value statuses are `ok`, `notRead`,
`notReadable`, `nullIntermediate`, `exception`, `stale`, `redacted`, `truncated`, `cycle`,
`timeout`, and `unsupported`; they indicate respectively a value, no read yet, unreadable
member, null along a path, getter failure, stale object, withheld value, shortened value,
cycle, timed-out operation, or unsupported value. Getter failures can include a sanitized
exception message of up to 512 characters, omitted for protected or redacted reads.

### Binding details

Under **.NET › Bindings**, each bound property has one row whose value reads `kind; status; path`.
Expand it (the chevron, or **Expand** in the row menu) to see every detail of the binding as
rows named `Property.Detail`:

- **Binding options:** `Mode`, `UpdateSourceTrigger`, `Path`, `XPath`, `ElementName`,
  `RelativeSource` (mode, ancestor type and level), `Source` and `Converter` (type names),
  `ConverterParameter`, `ConverterCulture` (`(invariant)` for the invariant culture),
  `StringFormat`, `FallbackValue`, `TargetNullValue`, `Delay`, `BindingGroupName`, `IsAsync`.
- **Validation:** `NotifyOnSourceUpdated`, `NotifyOnTargetUpdated`, `NotifyOnValidationError`,
  `ValidatesOnDataErrors`, `ValidatesOnExceptions`, `ValidatesOnNotifyDataErrors`,
  `ValidationRules` (type names), `UpdateSourceExceptionFilter` (shown as `set` when present).
- **Resolved state:** `DataItem`, `ResolvedSource` and `ResolvedSourcePropertyName`, `HasError`,
  `HasValidationError` and `Error` (the validation error's type and sanitized message).
- **Composite bindings:** a `MultiBinding` shows its converter and `ConverterParameter`, and a
  `PriorityBinding` shows `ActiveBinding` (the index of the child that supplies the value). Their
  children appear as nested `Property.Bindings[0]`, `Property.Bindings[1]`, ... rows, each opening to
  its own details. The tree is limited to 8 levels and 32 bindings.

`DataItem`, `ResolvedSource`, `ConverterParameter`, `FallbackValue` and `TargetNullValue` are values,
serialized like member values: an object comes back as a handle, so Spy expands it with
**Expand** and lists its members and collection items like any other object row. Those object rows
are not members of the selected element, so they have no locator and cannot be shown in the Basic view.

To keep the list readable, Spy leaves out rows that carry no information: empty strings, absent
values, a `Delay` of 0, flags that are `false` (`IsAsync`, `NotifyOn...`, `ValidatesOnDataErrors`,
`ValidatesOnExceptions`, `HasError`, `HasValidationError`), and `ValidatesOnNotifyDataErrors` while it
has its default value `true`. The protocol itself always reports the flags of a `Binding`.

The agent reads what WPF already holds. It does not call converters, read source getters, update the
target or the source, or force the binding to resolve. Redaction applies as it does to reads:

- a bound property or element that is protected (for example a `PasswordBox`) or whose property name
  is redacted withholds the whole request;
- when the binding path or element name matches a redaction rule, `StringFormat`, `FallbackValue`,
  `TargetNullValue`, `ConverterParameter`, `XPath`, `DataItem`, `ResolvedSource` and
  `ResolvedSourcePropertyName` are omitted (for a `MultiBinding` or `PriorityBinding`, when any
  child binding matches);
- a value whose type name matches a rule, or that is a protected object, is omitted on its own.

### Collection items

Expanding a member whose value is an object also asks the agent for that object's items
(the `members.items` request, advertised as the `membersItems` feature; restart a target that
still runs an older agent). Spy lists them as child rows directly under the object, before
its members:

- `Count`, when the collection reports one (a real `Count` member keeps its own row, and the
  items row is then labelled `Count (items)`);
- `[0]`, `[1]`, ... for arrays, lists and other enumerables, or `[key]` for dictionaries;
- a `Load more items` row when more items follow. Pages hold up to 200 items; a plain
  enumerable that does not report a count is re-walked from the start to reach a later page;
- `Enumeration threw <Type>: <message>` when enumerating failed part-way. The items read
  before the failure stay listed, and the message is sanitized and bounded like getter errors.

An item that is an object can be expanded like any other row, and shows its own members and
items. Strings and protected identities (password controls) list no items, and a value that is not enumerable adds no rows. Enumerating runs application code (an
`IEnumerable` can be lazy, slow or have side effects), so Spy only does it when you expand a row,
never in the automatic read. Item rows cannot be read again or copied as locator paths.

Python code can read the same pages with `InspectorClient.items(object_id, generation,
page_size=..., page_token=..., deadline=...)`, and the extension uses the
`inspect.managed.items` request, which takes `sessionId`, `objectId`, `generation`, and optional
`pageSize` and `pageToken`, and returns `kind` (`array`, `list`, `dictionary`, `enumerable` or
`notEnumerable`), `count`, `items`, `nextPageToken`, `complete` and an optional page `error`.

### Style, templates and resources

Selecting a `FrameworkElement` or `FrameworkContentElement` also asks the agent for its styling
(the `members.styling` request, advertised as the `membersStyling` feature; restart a target that
still runs an older agent). Spy shows it under **.NET > Style and template** and **.NET > Resources**:

- **Style:** the style the element uses with its target type and key. The source says how it was
  found: `local` (set on the element, including by an `ItemContainerStyle`), `implicit` (an
  implicit style found for the element's type), `typeLookup` (the element has no `Style`, so the
  agent looks up the default style key, which finds the theme's default style) or `none`. The key is
  the type for an implicit or looked-up style; otherwise it is the `x:Key` when the style sits in a
  resource dictionary on the way from the element to the application (a bounded search of at most
  1024 entries, so a style stored elsewhere has no key).
- **`Setter <Owner.Property>` rows:** one per setter. A value is shown as it is; markup is *named, not
  evaluated*: `{DynamicResource Key}`, `{Binding Path=..., ElementName=...}`, `{MultiBinding}`,
  `{PriorityBinding}` and `{TemplateBinding Property}`. An object value expands like any other row.
  A setter of a property whose name matches a redaction rule shows a redacted value and no
  expression.
- **`BasedOn[n]` rows:** the chain of styles the style is based on (target type and key per level, at
  most 8 levels), each opening to its own setters and triggers.
- **`Triggers[n]` rows:** `Trigger`, `DataTrigger`, `MultiTrigger`, `MultiDataTrigger` and
  `EventTrigger`, each opening to its conditions (a dependency property or binding path, the value
  compared and, for a template trigger, the part named by `SourceName`), its setters and its
  enter/exit action counts. The active state is `active` or `inactive` only for property triggers
  (`Trigger`, and `MultiTrigger` when every condition can be told): the element's current value is
  compared with the condition value, converting text only for enums and primitives. Data triggers
  and event triggers are `unknown`, as is any condition whose value cannot be compared.
- **Templates:** `ControlTemplate`, `ContentTemplate` (`ContentControl` and `ContentPresenter`),
  `ItemTemplate`, `ItemContainerStyle` and `ItemsPanel` rows, each opening to its triggers and, for
  the control and content templates, the named parts the template built on this element
  (`PART_...`; found among the element's own template visuals and confirmed through
  `Template.FindName`, so a template that is not applied yet lists none). A data template shows its
  `DataType`, an items panel the panel type. A `TemplatedParent` row expands to the control whose
  template created the element. A `ContentPresenter` that got its data template through an implicit
  `DataType` lookup has no `ContentTemplate` to show.
- **Resources:** one row per entry in the element's own `Resources`, named by its key (a type key
  by the type name, a `ComponentResourceKey` or `DataTemplateKey` by what it names). The listing
  names keys only, so each row says `(expand to read)`; expanding it reads that one value (the
  `members.resource` request, see below) and shows its text or, for an object, its members and
  items like any other row. Then the `MergedDictionaries` sources (`(inline)` for a dictionary
  without a `Source`) and an **Application resources** row with the entry count that opens to the
  first 100 keys of `Application.Resources`. An element without resources gets none created.

The agent reads framework properties only: it does not call converters, selectors, application
getters or setters, never evaluates `DynamicResource` or binding markup, and never applies a
template or updates the layout. Listing resources does not instantiate them: a dictionary loaded
from compiled XAML creates its resources only when they are looked up, so the listing enumerates the
dictionary's keys and never reads a value or enumerates the dictionary itself. The same goes for
naming the key of the style or template an element uses: the agent only looks at entries the
application has already created. Because no getter runs, the request does not count against the
automatic read budget and Spy sends it right after the members. Lists are capped: 32 setters, triggers, conditions
and template parts per owner, 8 `BasedOn` levels, 200 local resources, 100 application resources,
with a `...Truncated` flag and a total next to each cut list. A password control, and any object that is
not a framework element, returns an empty, not applicable result.

Python code can read the same result with `InspectorClient.styling(object_id, generation,
deadline=...)`, and the extension uses the `inspect.managed.styling` request, which takes
`sessionId`, `objectId` and `generation` and returns `applicable`, `style`, `templates`,
`resources` and `application`. An entry of `resources` or `application` is `key`, `keyKind` (`string`,
`type`, `componentResourceKey` or `other`) and `index`, the key's position in the dictionary's key order.

#### Reading one resource

Reading a resource's value is a request of its own because it is the one thing that can run
application code: looking a deferred resource up creates it in the target (its constructor runs, and
a resource that is not shared is created again). `members.resource` (the `membersStyling` feature)
takes the object handle plus the reference the listing returned, `scope` (`local` for the element's
own `Resources`, `application` for `Application.Current.Resources`), `key`, `keyKind` and the optional
`index`, and returns `found` with `valueType` and a `value` (an object handle for objects, so the
members and items of the value expand through the usual requests). The agent finds the key at `index`
when it still matches, otherwise the first key with the same text and kind; a key that is gone, a
password control and an object that is not a framework element answer `found: false`. A resource
whose key matches a redaction rule is never read: its value is redacted and its type is not named.
Merged dictionaries are not searched, only the dictionary the key was listed in. Python code uses
`InspectorClient.resource(object_id, generation, scope=..., key=..., key_kind=..., index=...,
deadline=...)`, and the extension uses `inspect.managed.resource`.

### Events

Selecting an object also asks the agent for its events (the `members.events` request, advertised as
the `membersEvents` feature; restart a target that still runs an older agent). Spy shows them under
**.NET > Events**, one row per event, after the members and without spending the automatic read
budget, because only metadata and delegate lists are read: **no handler or subscriber is ever
invoked**.

- **Routed events:** every routed event that applies to the object's type, found with
  `EventManager.GetRoutedEventsForOwner` for the type and each base type (class handlers are not
  listed). A row's value is `routed (Bubble), 2 handlers` (or `Tunnel`, `Direct`). Each event has the
  type that owns it (the first level of the hierarchy that does), the handler type and the
  routing strategy. The instance handlers come from the internal `EventHandlersStore` of
  `UIElement`, `ContentElement` and `UIElement3D`, read by reflection: handlers added in code
  (`+=`, `AddHandler`) and in XAML (`Click="OnClick"`) are listed with the declaring type and name of
  the method they call, and whether they also take events another handler marked handled
  (`handledEventsToo`).
- **CLR events:** the events the type and its base types declare, instance and static, public and
  not (explicit interface events included). A row's value is `CLR, 1 subscriber`. The subscribers
  come from the event's backing delegate field when it can be found (a field named like the event, or
  with `Event` added), each as the declaring type and name of the method it calls, with a static event
  marked. An event written with its own `add` and `remove` accessors, or one the framework keeps in
  a private store, has no field to read.
- **Wrappers are listed once:** a CLR event that only wraps a routed event of the same name and
  handler type (`Button.Click` over `ButtonBase.ClickEvent`) is not listed as a CLR event. The routed
  entry stands for it, so each event appears once.
- **Unknown handlers:** when the framework's private state, or a backing field, cannot be read, the
  row says `handlers unknown` instead of guessing, and the answer never fails because of it. A
  password control lists its event names and nothing about who listens, the same as for its other
  data.
- **Open a row** to see one row per handler or subscriber, `<DeclaringType>.<Method>`, marked
  `handledEventsToo` where it applies. A lambda is a method of the compiler's closure class, so it
  shows that class and a generated method name. At most 32 handlers or subscribers are listed per
  event, with the total and a note when the list was cut.
- **Order:** events somebody handles come first, then the rest, each group by name. Events with
  no handlers stay in the list.

Search and the collapsible **Events** heading work like those of the other sub-groups. Events are
paged like members (up to 200 per page, `pageSize` and `pageToken`); Spy loads up to ten pages. On
the wire a routed event names its list `handlersKnown`, `handlerCount`, `handlersTruncated` and
`handlers`, and a CLR event `subscribersKnown`, `subscriberCount`, `subscribersTruncated` and
`subscribers`, with `kind` (`routed` or `clr`) telling them apart. Python code reads the same page with
`InspectorClient.events(object_id, generation, page_size=..., page_token=..., deadline=...)`, and the
extension uses the `inspect.managed.events` request, which takes `sessionId`, `objectId`, `generation`,
`pageSize` and `pageToken`.

Reading getters, property descriptors, or creating automation peers can execute application
code, change state, or hang the UI. Timeouts bound waiting; they do **not** sandbox code or
stop a getter already executing. Use a disposable test process and avoid unsafe members.
Detach ends the session; it does not unload the injected agent. Restart the target to remove it.

## Redaction

Built-in case-insensitive name rules include `password`, `passwd`, `pwd`, `secret`, `token`,
`credential`, `connectionstring`, `apikey`, and `privatekey`; password controls receive
additional protection. Only password fields are protected objects: a `PasswordBox`, any part of
its template, an element whose own automation peer reports `IsPassword`, and a WinForms text box
with password characters. Other elements, including windows and panels without an automation
peer, are not protected, so their bindings, text and member values are readable unless a
redaction name matches. Add application-specific names with `redact_names`. Matching names
may over-redact benign values, while name-based rules cannot identify every secret. Do not
put secrets in locators, logs, or test data merely because redaction exists.
Non-secret type identity and permitted base members of protected controls remain available;
redaction does not hide every property of a sensitive control.

## Managed locators

Use [written property names](property-matching.md#property-names) observed in Spy:

```python
# pseudo-code
from wintestkit import AsText, Element

order = Element(["AutomationId", "DataContext.Status"], ["Order", "Ready"])
base = Element("ClrInstanceOf", "Example.BaseView")
row = Element("Parent.(Grid.Row)", 2)
amount = Element("DataContext.PersistId", AsText("15"))
```

Paths read properties or fields, accept indexers and attached properties, and can execute
application getters. `ClrInstanceOf` matches the named type or a derived type. Do not guess paths.

### WinForms controls

A WinForms control is read and matched like a WPF element, with the same agent, redaction and time
limits. This is what a suite needs when a control exposes native .NET members (an int such as
`SeriesCount`, a nested object such as `Footer.Text`) that UI Automation does not show:

```python
# pseudo-code
chart = find_child(window, "AutomationId", "chart1")
chart.get("SeriesCount")                  # 3
chart.get("Footer.Text")                  # "Page 1 of 2"
chart.get("Series[1].Title")              # indexers and nested types work as on WPF
chart.get("ClrClassName")                        # "SeriesChartControl"
expect(chart).to_have_property("SeriesCount", 3)
Element(["ClrClassName", "SeriesCount"], ["SeriesChartControl", 5])
```

- **Where it works.** A control found by UI Automation in a WinForms window, in a window that holds it
  through a WPF `WindowsFormsHost`, or by a managed property on either. A UI Automation element is mapped
  by its window handle (`Control.FromHandle`) and its members are read on the thread that owns the
  control. A control without a window handle of its own (a tool strip item, a control drawn by its
  parent) cannot be mapped from a UI Automation element; find it by a managed property from its
  parent instead.
- **Attaching.** The first managed key attaches the agent on demand under the same rules as for a WPF
  process (same user, session and integrity; `inspector.attach: manual` refuses and says to attach
  first). A WinForms process needs no WPF UI; `wtk doctor --agent` checks it. Lookups that use only
  UI Automation properties never attach.
- **Managed matching.** A managed property can be searched by the agent below a window,
  control or `WindowsFormsHost`. Depth counts `Control.Controls` levels in WinForms windows.
- **Names.** `AutomationId` identifies the control; `ClrClassName` and `ClrFullClassName`
  describe its runtime type. `WPFControlText` and `WPFControlOrdinalNo` describe text and position.

- **Safety.** Reads execute the control's getters on its UI thread under the usual time limit; a
  getter that throws is unreadable for that candidate, not a failure of the search. A password text
  box and the names in `inspector.redact` are redacted, and a password box never matches a value.
  Writes and method calls (`set_property`, `call`) need the same allowlist entries, naming the
  control's full type, and are audited. `` keys have no meaning on WinForms.
- **Limits.** The Spy tree does not show a hosted control below its `WindowsFormsHost` node (pick it
  with the pointer), and `parent` of a hosted control stops at the host's container.

### Indexers

A property or field name can end in an indexer, `Name[3]`: the integer applies to the member's
value, and `el.get('DataContext.Rows[3].Value')` and locator conditions read through it.
The index is a 32-bit integer of up to nine digits and counts as part of its segment, so it uses
no extra segment and the eight-segment and 1,024-byte limits are unchanged. The .NET spelling
`Items.Item[0].Name` means `Items[0].Name`. An indexer follows an ordinary member name and takes
one index: `Item[0]` alone is a property named `Item`, and `A[0][1]` is not supported (name the
intermediate member, `A[0].B[1]`).

The value must be an array, an `IList`/`IList<T>`, an object with a default indexer taking one
`int` (such as a `Dictionary<int, V>`), or any other `IEnumerable`, which is enumerated up to
the index (at most 10,000 items, within the request deadline). Multidimensional arrays are not
indexable. A negative or out-of-range index is a read error, `index out of range`, for
`el.get(...)` and a non-match, not an error, in locators. A null collection is a
`nullIntermediate` result in `get()` and a non-match in locators. Redaction applies to the
member name as before.

### The type of a nested value

`DataContext.ClrClassName` and `DataContext.ClrFullClassName` read the runtime type of a nested
value. A null intermediate cannot match. See [property names](property-matching.md#property-names).

### Comparing by text

Ordinary locator values are exactly typed: `15` matches an integer, `'15'` only a string.
`AsText('15')` (`from wintestkit import AsText`) compares the managed value's invariant-culture
text instead, for suites that supply numbers and booleans as strings: `AsText('15')` matches
the integer 15, `AsText('True')` (any case) the boolean true, and an enum matches its name or
its integer text. A decimal or double also matches the same number with other trailing zeros
(`AsText('1.5')` matches `1.50m`); integers do not (`'015'` is not 15). Null never matches, and
objects, collections and truncated strings cannot be compared. It applies to managed values.

### The object tree

Migrated suites address this tree with `WPFObject(...)` calls; see [object labels](migrating-existing-suites.md#object-labels-wpfobject-and-window).
A request for the parent of an object can ask for the object-tree parent (`tree.parent` with `tree: "objects"`), which
is what `el.parent` and `el.full_name` use.

The default search covers the combined WPF tree. Suites migrated from other tools expect a different
tree, which `tree="objects"` selects for any locator (`Element`, `Elements`, typed elements,
`parent.Button(...)`, and the `find_child` helpers do it for you on WPF windows):

```python
# pseudo-code
Element(["AutomationId", "WPFControlText", "WPFControlOrdinalNo"], ["Save", "Save", 2], tree="objects", depth=2)
```

- **The tree.** The WPF visual tree, with every popup as a root of its own. An element is hidden when its
  `TemplatedParent` is a `Control` (the parts of a `ControlTemplate`) or an `ItemsPresenter` (the
  `ItemsPanel` instances). Elements created by a `DataTemplate` (their `TemplatedParent` is a
  `ContentPresenter`) and elements without a `TemplatedParent` stay. The visible descendants of a
  hidden element become children of the nearest visible ancestor, in visual order, so a `DataGridCell`
  is a direct child of its `DataGridRow`, a `ComboBoxItem` of its popup's decorator and a ribbon's tabs
  of the ribbon.
- **Depth** counts levels of that tree below the search root, the first match is the depth-first
  **pre-order** one, and `index` counts in the same order. Above each root visual sits a *window node*
  (the `HwndSource` level, labelled `HwndSource: <root visual x:Name, else type>`, with the window title as its text). From
  an `App`, depth 1 is the window nodes, depth 2 the root visuals and depth 3 their children. From a window or
  a page without a root element, depth 1 is the root visual itself, so it can match. A window node matches
  `ClrClassName`, `WPFControlText` and `WPFControlOrdinalNo` (its place among the window nodes with the same label); any other managed
  key is a member of an element, which a window node is not. A window node and the root visual below it are one element, counted
  once.
- **`WPFControlOrdinalNo`** is the element's 1-based position among its object-tree siblings of the same runtime
  type, in visual order. The text plays no part. It reads as an integer; `AsText('2')` and regular
  expressions work as for any managed value.
- **`WPFControlText`** is the text an element shows: a `TextBlock` (and subclasses) and `TextBoxBase`
  descendants give their `Text`, a `Window` its `Title`, a `HeaderedContentControl` the first non-empty of
  `Content` and `Header`, a `HeaderedItemsControl` its `Header`, a `ContentControl` or `ContentPresenter` its
  `Content`; any other class gives `''`. A value becomes text like this: a string stays as it is, an element
  contributes its own `WPFControlText` (never its `ToString`), null is `''`, and any other object is its
  `ToString()` if its runtime type overrides it (declared on anything but `System.Object`) and `''` otherwise.
  When a content or header value is a non-string, non-element object without a `ToString` override, the first matching content presenter in the visual subtree supplies the first non-empty visible `TextBlock` or `AccessText` text in its template. A `DataGridRow` supplies the first non-empty text from realized cells in column display order, skipping columns that are not visible. The visual walk is limited to 2,000 nodes.

Reading text runs application getters and `ToString` overrides, with the same safeguards as other managed
reads: the per-request time limit, redaction (a protected identity such as a `PasswordBox`, or a member or
type name matching a redaction rule, gives a redacted result instead of text), and exception capture (a throwing
`ToString` is an unreadable value with the sanitized error). A password field never matches a `WPFControlText`
condition, so it does not fail a search that passes it. `WPFControlText` and
`WPFControlOrdinalNo` work in locators, in `el.get(...)` and in aliases.

Agent queries search the combined WPF tree, including elements without UIA peers.
The agent returns at most 200 matches. A traversal that does not fit one request's time and
object budget (2 s and 10,000 elements) pauses and WinTestKit resumes it with further requests,
so very large trees are searched completely; the whole search stays within the locator
timeout, and the agent stops a single search at 250,000 elements. A query therefore either
completes, or raises a limit error when it runs out of time or elements; 200 incomplete matches
are returned because ambiguity is already evident.
Within one search a path such as `DataContext.Status` is evaluated once per distinct
intermediate object (elements sharing a DataContext read it once), type and identity conditions
run before member reads, and per-type member lookups are cached. A path is finite, so an object
met twice on it is not a cycle: an element that is its own DataContext (`DataContext = this`) or a view
model that points back at its view reads normally inside a search. Managed keys require `backend: auto` and a WPF window; they are not supported by the UIA
backend. Equality and regular expressions use the
normal locator matching rules; managed scalar comparison distinguishes booleans from numbers
and supports enum names or integer values. Redacted, unsupported or ambiguous values cannot
be treated as ordinary matches. See [property matching](property-matching.md).

#### Unreadable candidates

A search looks at elements of every type, so some candidates cannot be read: the member is missing,
an index is out of range, an intermediate value is null, a getter throws, the member is not readable or
its value is not comparable, the value is redacted or the element is protected (a password field).
In a search each such candidate is a **non-match**, whatever the other conditions say, and the search
goes on; the value is never compared, so a redacted one cannot leak. A candidate stops at the first
condition that rejects it, cheapest conditions first, so only candidates that reach an unreadable
condition are counted. When nothing matches, the not-found message says how many candidates were
unreadable and why, for example `3 candidates could not be read (exception: 2, unsupported: 1)`; the
reasons are the value statuses above plus `ambiguous`. Reading a value yourself with `el.get(...)` is
not a search: it still raises when the value cannot be read.

## CLI

```powershell
wtk inspect --managed --json
wtk inspect --managed --read-managed 'ClrFullClassName' --json
```

`--managed` explicitly attaches temporarily and lists metadata even in manual mode;
`--read-managed` explicitly reads a qualified path, can be repeated up to 32 times, and
requires `--managed`. `--json` emits JSON. Inspection may expose sensitive data: protect output.

A member name hidden with C# `new` resolves to the declaration on the most-derived class. Use an observed member identity to read a hidden base declaration.

## Troubleshooting

For help investigating an error, [save and review local diagnostics](diagnostics.md).

| Error code | Action |
|---|---|
| `invalidParams`, `invalidPageToken` | Correct the request or refresh the view and retry. |
| `unsupportedProtocol`, `unsupportedTarget` | Use compatible components and a supported target. |
| `accessDenied`, `blockedByPolicy` | Check account, session and integrity; ask your security administrator about a security-product block. Never disable protection to attach. |
| `authenticationFailed` | Retry attachment; investigate local session security if it persists. |
| `payloadMissing`, `payloadMismatch` | Install or repair the matching inspector payload. |
| `injectionFailed` | See `%APPDATA%\Snoop\SnoopLog.txt` and run `wtk doctor --agent`. |
| `injectionStalled` | Retry; restart the application if needed and check security software. |
| `bootstrapRejected` | Retry the attachment; restart the application if it continues to fail. |
| `agentNotStarted` | Restart the application and retry; run `wtk doctor --agent` if needed. |
| `agentVersionMismatch` | Restart the target after upgrading, then attach again. |
| `alreadyAttached` | Another WinTestKit session owns the agent; close that session or restart the application. |
| `inspectorDisabled` | Set `[tool.wintestkit.inspector] enabled = true` in the project config. |
| `notAttached` | Explicitly attach to the target. |
| `attachFailed` | Check target compatibility, permissions and `wtk doctor`. |
| `processExited`, `processReused`, `sessionStale`, `objectStale` | Reselect the live process or element and reattach. |
| `mappingFailed` | Select a UIA element with a supported, unambiguous peer. |
| `memberAmbiguous` | Multiple members cannot be ordered, such as unrelated interface properties or overloaded indexers. Reinspect the element and use the observed member identity. |
| `memberNotFound` | Reinspect the element and use the observed member identity. |
| `dispatcherUnavailable`, `timeout`, `busy` | Dispatcher diagnostics distinguish `queueWait` (the UI thread did not start the request within 500 ms), `workTimeout` (the inspector request started but exceeded its deadline), and `earlierWorkRunning` (a previous overrun is still running). Details can include `queuedMs`, `ranMs`, `runningForMs`, `runningMethod`, `runningObjectId`, `escalated` (raised to normal priority after 250 ms), and `dispatcherBusy`. Client cancellation asks cooperative work to stop; admission remains held until running work finishes, and only an overrun marks the dispatcher unavailable. The attachment remains ready; cancellation cannot stop uncooperative running code. |
| `limitExceeded` | Narrow the locator or request fewer paths. |
| `cancelled` | Retry if the operation is still needed. |
| `internalError` | Collect non-sensitive diagnostics and report the failure. |
## Writes and method calls

Managed writes and method calls are denied by default. To permit specific members, add
an allowlist to the repository's `wintestkit.yaml` (or the shared `pyproject.toml`):

```yaml
inspector:
  writes:
    allow:
      - MyApp.Views.Editor.IsModified
      - MyApp.Views.Editor.SetTitle(System.String)
      - MyApp.Views.Editor.Reset()
```

Use the exact runtime type and property name, or the exact method signature with fully
qualified parameter types and no spaces. Properties inherited by that runtime type may
be listed. Wildcards, generic and array signatures, duplicate entries, and more than
128 properties or 128 methods are rejected. Local configuration cannot enable or replace
this repository policy. Policy changes require a new inspector session; the runtime closes
the old session when the configured policy changes.

Allowlisting grants permission, not a guarantee that a member is writable: the agent
still checks the member, protected identities, redaction rules, and rate limits. Write
attempts are audited without argument or property values. Use the narrowest list possible.

Use `backend: auto` and a WPF element, for example `page.editor.set_property("IsModified", True)`
or `page.editor.call("SetTitle", "Draft")`. `call()` returns the method result (or `None` for void); redacted results raise `ActionError`. Plain arguments map `str` to `System.String`, `bool` to `System.Boolean`, `int` to `System.Int64`, `float` to `System.Double`, and `decimal.Decimal` to `System.Decimal`. Use `Int32`, `Int64`, `Single`, `Double`, `Decimal`, `Enum`, and `Null` from `wintestkit` for explicit types. For example, `call("Overload", Int32(1))` requires `Overload(System.Int32)` in the allowlist; `Enum("Ns.Choice", "First")` requires `TakeEnum(Ns.Choice)`. Pass `Null("System.String")` for null references; nullable value types use ``Null("System.Nullable`1[System.Int32]")`` and the identical spelling in the allowlist. Python enum members and bare `None` are not accepted. Decimal values travel as strings; enum integers must fit in signed 64 bits. Flags enums permit combinations; other enum values must be defined.

| Python argument | CLR type or behavior |
| --- | --- |
| `str`, `bool`, `int`, `float` | `System.String`, `System.Boolean`, `System.Int64`, `System.Double` |
| `decimal.Decimal` | `System.Decimal` |
| `Int32(v)`, `Int64(v)` | `System.Int32`, `System.Int64` |
| `Single(v)`, `Double(v)` | `System.Single`, `System.Double` |
| `Decimal(v)` | `System.Decimal` from a decimal or string |
| `Enum(type, name_or_integer)` | Exact declared enum type |
| `Null(type)` | Null reference or nullable value of the declared type |

Dependency properties, including CLR wrappers of dependency properties, use
`SetCurrentValue` to preserve bindings; ordinary CLR properties use their public setter.
Protected identities (including password controls), redacted names, static, generic,
ref/out and params methods, and unsupported types are denied even if listed. The agent
admits at most 10 write attempts per rolling second per session; denied attempts count too.
The HTML report and `wtk report` show each step's audit and a write summary, without values.
A client failure without an agent audit is recorded as `clientFailure` with an unknown type
and redacted member; the outcome of a request whose response was lost may be unknown.

Pure method calls: public instance methods directly marked with an attribute named `PureAttribute` may be called without an allowlist entry. Signature, redaction, deadline and rate limits still apply; property setters always require an allowlist entry. The attribute is the author's claim, not proof: a method can still have side effects. Value-free audits identify authorization as `pure` or `allowlist`; denied attempts omit it.

### Nested objects and object arguments

Use `get_ref()` to keep a nested object and pass it to a method. For example:

```python
# pseudo-code
from wintestkit import Int32

column = grid.get_ref("GridApi.VisibleColumns.Item[0]")
row = grid.get_ref("GridApi.VisibleRows.Item[0]")
text = grid.call("GridApi.QueryCellText", Int32(1), column, row)
grid.set_property("GridApi.VisibleRows.Item[0].IsIncluded", True)
```

Allowlist the method's declared signature and the row property, for example:

```yaml
inspector:
  writes:
    allow:
      - Example.GridApi.QueryCellText(System.Int32,Example.Column,Example.Row)
      - Example.Row.IsIncluded
```

A `ManagedObject` also has `get`, `get_ref`, `call`, and `set_property`. Its
`type_name` and `full_type_name` identify its runtime type. If an overload declares
a base type or interface, pass `column.as_type("Example.IColumn")` and allowlist
that declared signature. Protected objects cannot be passed as arguments. Handles
belong to their inspector session and are released at the end of the test or when
no longer referenced. Read the object again after the session ends.

Attached properties appear when locally set or exposed by the WPF descriptor provider. In addition, commonly used framework attached properties and public static attached-property fields in application assemblies appear when their effective value source is not Default, including values supplied by styles, templates, or inheritance. Discovery scans are bounded; an incomplete scan reports a discovery diagnostic.
