using System;
using System.Collections.Generic;
using System.Reflection;
using System.Linq;
using System.Threading;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Media.Media3D;
using System.Windows.Threading;
using System.Windows.Data;
using System.Globalization;
using WinTestKit.Inspector.Agent.Contracts;
using WinTestKit.Inspector.Agent.Mapping;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    /// <summary>
    /// The object tree of the migration model: the WPF visual tree without the elements a control's templates and its items panel
    /// create. An element is hidden when its TemplatedParent is a Control (ControlTemplate parts) or an ItemsPresenter (ItemsPanel
    /// instances), or a ContentPresenter for string or null content. Non-UI visuals are hidden too.
    /// Visible descendants of a hidden element belong to its nearest visible ancestor, in visual order.
    /// </summary>
    internal static class ObjectTree
    {
        internal static bool Hidden(DependencyObject value)
        {
            object? parent = (value as FrameworkElement)?.TemplatedParent ?? (value as FrameworkContentElement)?.TemplatedParent;
            return !(value is UIElement) ||
                value.GetType().FullName == "System.Windows.Controls.TextBoxView" ||
                parent is Control || parent is ItemsPresenter ||
                parent is ContentPresenter presenter && !(value is Control) && (presenter.Content == null || presenter.Content is string);
        }

        /// <summary>The object-tree children of <paramref name="parent"/> in visual order.</summary>
        internal static IEnumerable<DependencyObject> Children(DependencyObject parent)
        {
            foreach (DependencyObject child in VisualChildren(parent))
            {
                if (!Hidden(child)) yield return child;
                else foreach (DependencyObject descendant in Children(child)) yield return descendant;
            }
        }

        /// <summary>The nearest visible visual ancestor, or null for a root.</summary>
        internal static DependencyObject? Parent(DependencyObject value)
        {
            DependencyObject? parent = VisualParent(value);
            while (parent != null && Hidden(parent)) parent = VisualParent(parent);
            return parent;
        }

        /// <summary>The 1-based position among the object-tree siblings of the same runtime type; 1 for a root.</summary>
        internal static int Ordinal(DependencyObject value) => Ordinals(value).Ordinal(value);

        internal static OrdinalMap Ordinals(DependencyObject value)
        {
            // A hidden element has no object-tree position; its own visual siblings stand in for them.
            if (Hidden(value))
            {
                DependencyObject? visualParent = VisualParent(value);
                return new OrdinalMap(visualParent, VisualChildren(visualParent));
            }
            DependencyObject? parent = Parent(value);
            return new OrdinalMap(parent, parent == null ? null : Children(parent));
        }

        private static IEnumerable<DependencyObject> VisualChildren(DependencyObject? parent)
        {
            if (parent == null || !(parent is Visual || parent is Visual3D)) yield break;
            int count = VisualTreeHelper.GetChildrenCount(parent);
            for (int index = 0; index < count; index++) yield return VisualTreeHelper.GetChild(parent, index);
        }

        private static DependencyObject? VisualParent(DependencyObject value) =>
            value is Visual || value is Visual3D ? VisualTreeHelper.GetParent(value) : null;

        /// <summary>The same-type ordinals of one parent's children, computed in one pass.</summary>
        internal sealed class OrdinalMap
        {
            private readonly Dictionary<object, int> ordinals = new Dictionary<object, int>(ReferenceComparer.Instance);
            internal OrdinalMap(DependencyObject? parent, IEnumerable<DependencyObject>? children)
            {
                Parent = parent;
                if (children == null) return;
                var counts = new Dictionary<Type, int>();
                foreach (DependencyObject child in children)
                {
                    counts.TryGetValue(child.GetType(), out int count);
                    counts[child.GetType()] = ++count;
                    ordinals[child] = count;
                }
            }
            internal DependencyObject? Parent { get; }
            internal int Ordinal(DependencyObject value) => ordinals.TryGetValue(value, out int ordinal) ? ordinal : 1;
        }
    }

    /// <summary>
    /// What the objects of one traversal slice have in common. The application cannot run between two objects of a slice, so an answer
    /// found for one holds for the next. Cleared for every slice.
    /// </summary>
    internal sealed class ObjectTreeCache
    {
        // Ordinals of the last parent that was asked about; a traversal asks about siblings one after another.
        private DependencyObject? parent;
        private ObjectTree.OrdinalMap? map;
        // The peer of the last element; the traversal and each predicate ask for the same one.
        private DependencyObject? peerOwner;
        private AutomationPeer? peer;
        private readonly Dictionary<object, ItemPeerMap> itemPeers = new Dictionary<object, ItemPeerMap>(ReferenceComparer.Instance);

        /// <summary>Which elements are a password box or a part of one; an element shares the answer of the ancestors above it.</summary>
        internal Dictionary<object, bool> PasswordParts { get; } = new Dictionary<object, bool>(ReferenceComparer.Instance);
        /// <summary>Scratch space for the elements whose answer is being looked up.</summary>
        internal List<object> Climbed { get; } = new List<object>();

        internal void Clear()
        {
            parent = null;
            map = null;
            peerOwner = null;
            peer = null;
            itemPeers.Clear();
            PasswordParts.Clear();
            Climbed.Clear();
        }

        internal AutomationPeer? Peer(DependencyObject target)
        {
            if (ReferenceEquals(target, peerOwner)) return peer;
            AutomationPeer? found = PeerIdentity.GetPeer(target, this);
            peer = found;
            peerOwner = target;
            return found;
        }

        internal ItemPeerMap ItemPeers(ItemsControlAutomationPeer owner)
        {
            if (!itemPeers.TryGetValue(owner, out ItemPeerMap? found)) itemPeers.Add(owner, found = new ItemPeerMap(owner));
            return found;
        }

        internal int Ordinal(DependencyObject value)
        {
            if (ObjectTree.Hidden(value)) return ObjectTree.Ordinal(value);
            DependencyObject? actual = ObjectTree.Parent(value);
            if (actual == null) return 1;
            if (map == null || !ReferenceEquals(parent, actual))
            {
                map = ObjectTree.Ordinals(value);
                parent = actual;
            }
            return map.Ordinal(value);
        }
    }

    /// <summary>
    /// The managed keys <c>wpf:Text</c> and <c>wpf:Ordinal</c>. Text reads execute application code (getters and ToString overrides), so
    /// they follow the rules of any managed read: protected identities and redacted member or type names give a redacted result, a
    /// throwing getter gives an unreadable result with the sanitized error, and the request token ends a read that runs too long.
    /// </summary>
    internal static class ObjectTreeValues
    {
        internal static ValueDto Read(object root, string name, RedactionPolicy redaction, IObjectRegistry registry, Dispatcher dispatcher, CancellationToken ct, ObjectTreeCache? cache, IReadOnlyList<PathArgument>? arguments = null)
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                if (name == "ItemText" || name == "ItemSelected" || name == "TabCaption" || name == "ItemInformation" || name == "ColumnHeader" || name == "CellText")
                    return ReadIndexed(root, name, arguments, redaction, registry, dispatcher, ct);
                if (name == "Ordinal" || name == "OrdinalNo")
                {
                    if (WinFormsNative.IsWinFormsObject(root)) return ValueSerializer.Serialize(WinFormsNative.Ordinal(root), typeof(int), registry, dispatcher);
                    if (!(root is DependencyObject element)) return new ValueDto { Status = "unavailable", Kind = "unavailable" };
                    int ordinal = name == "OrdinalNo" && element is DataGridCell cell && cell.Column != null ? cell.Column.DisplayIndex + 1 :
                        name == "OrdinalNo" && element is DataGridColumnHeader header && header.Column != null ? header.Column.DisplayIndex + 1 :
                        cache != null ? cache.Ordinal(element) : ObjectTree.Ordinal(element);
                    return ValueSerializer.Serialize(ordinal, typeof(int), registry, dispatcher);
                }
                if (name == "AutomationId")
                {
                    if (!(root is DependencyObject element)) return new ValueDto { Status = "unavailable", Kind = "unavailable" };
                    if (RedactionPolicy.IsProtectedIdentity(element, cache)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
                    return ValueSerializer.Serialize(Guard(() => System.Windows.Automation.AutomationProperties.GetAutomationId(element)) ?? string.Empty, typeof(string), registry, dispatcher);
                }
                if (name == "ItemTexts" || name == "SelectedIndices")
                {
                    if (!(root is ItemsControl items)) return new ValueDto { Status = "unavailable", Kind = "unavailable" };
                    if (RedactionPolicy.IsProtectedIdentity(items)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
                    if (name == "SelectedIndices")
                    {
                        if (!(items is ListBox list)) return new ValueDto { Status = "unavailable", Kind = "unavailable" };
                        string indices = string.Join(",", list.SelectedItems.Cast<object>().Select(item => list.Items.IndexOf(item).ToString()).ToArray());
                        return ValueSerializer.Serialize(indices, typeof(string), registry, dispatcher);
                    }
                    var texts = new List<string>();
                    int count = Math.Min(items.Items.Count, 1000);
                    for (int i = 0; i < count; i++)
                    {
                        ct.ThrowIfCancellationRequested();
                        object item = items.Items[i];
                        string value = ItemText(item, redaction, ct);
                        texts.Add(Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(value)));
                    }
                    string encoded = (items.Items.Count > count ? "1" : "0") + "\n" + string.Join("\n", texts);
                    return ValueSerializer.Serialize(encoded, typeof(string), registry, dispatcher);
                }
                if (name != "Text" && name != "NameText") throw new ProtocolException(ErrorCodes.MemberNotFound, "Member was not found");
                string text = Text(root, redaction, ct, name == "NameText", cache);
                return ValueSerializer.Serialize(text, typeof(string), registry, dispatcher);
            }
            catch (Unreadable unreadable) { return unreadable.Value; }
        }

        /// <summary>
        /// The <c>Text</c> or <c>NameText</c> of an object as plain text, or null and why it cannot be read: what <see cref="Read"/> gives,
        /// without the envelope that a query would throw away for every object it passes.
        /// </summary>
        internal static string? ReadText(object root, bool nameText, RedactionPolicy redaction, CancellationToken ct, ObjectTreeCache cache, out ValueDto? unreadable)
        {
            ct.ThrowIfCancellationRequested();
            unreadable = null;
            try { return Text(root, redaction, ct, nameText, cache); }
            catch (Unreadable error) { unreadable = error.Value; return null; }
        }

        private static string ItemText(object? item, RedactionPolicy redaction, CancellationToken ct) =>
            Member("Text", redaction, ct, () => item, false);

        private static ValueDto Error(string message) => new ValueDto { Status = "error", Kind = "unavailable", Message = message };

        private static readonly PropertyInfo DataGridColumnsProperty = typeof(DataGrid).GetProperty(nameof(DataGrid.Columns))!;

        /// <summary>A grid's columns, read by reflection: the property's ObservableCollection type would add an assembly reference the bundled agent must not have.</summary>
        private static System.Collections.IList GridColumns(DataGrid grid) => (System.Collections.IList)DataGridColumnsProperty.GetValue(grid)!;

        private static ValueDto ReadIndexed(object root, string name, IReadOnlyList<PathArgument>? args, RedactionPolicy redaction, IObjectRegistry registry, Dispatcher dispatcher, CancellationToken ct)
        {
            int required = name == "CellText" ? 2 : 1;
            if ((args?.Count ?? 0) != required) return Error(name + " needs " + required + " arguments.");
            var indices = new int[required];
            for (int i = 0; i < required; i++)
                if (args![i].Kind != "value" || !int.TryParse(args[i].Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out indices[i]))
                    return Error("Argument " + (i + 1) + " must be an integer.");
            string type = name == "ItemText" ? "ItemsControl" : name == "ItemSelected" ? "Selector" : name == "TabCaption" ? "TabControl" : name == "ItemInformation" ? "MenuBase or Ribbon" : "DataGrid";
            if (!(root is ItemsControl items) || (name == "ItemSelected" && !(root is Selector)) || (name == "TabCaption" && !(root is TabControl)) || (name == "ItemInformation" && !SupportsItemInformation(root.GetType())) || ((name == "ColumnHeader" || name == "CellText") && !(root is DataGrid)))
                return Error(name + " applies to " + type + " only.");
            if (RedactionPolicy.IsProtectedIdentity(root)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
            bool ribbon = name == "ItemInformation" && HasType(root.GetType(), "System.Windows.Controls.Ribbon.Ribbon");
            object? applicationMenu = ribbon ? Guard(() => root.GetType().GetProperty("ApplicationMenu")?.GetValue(root, null)) : null;
            object? quickAccess = ribbon ? Guard(() => root.GetType().GetProperty("QuickAccessToolBar")?.GetValue(root, null)) : null;
            var ribbonItems = ribbon ? RibbonItems(items, applicationMenu, quickAccess) : null;
            int count = name == "ColumnHeader" ? GridColumns((DataGrid)root).Count : ribbonItems?.Count ?? items.Items.Count;
            string? problem = Range(indices[0], count, name == "CellText" ? "Row" : "Index");
            if (problem != null) return Error(problem);
            if (name == "CellText") { problem = Range(indices[1], GridColumns((DataGrid)root).Count, "Column"); if (problem != null) return Error(problem); }
            object? result;
            if (name == "ItemSelected")
            {
                var selector = (Selector)root;
                result = selector is ListBox list && list.SelectionMode != SelectionMode.Single ? list.SelectedItems.Contains(items.Items[indices[0]]) : selector.SelectedIndex == indices[0];
            }
            else if (name == "ItemText") result = ItemText(items.Items[indices[0]], redaction, ct);
            else if (name == "TabCaption")
            {
                object item = items.Items[indices[0]];
                object? container = items.ItemContainerGenerator.ContainerFromIndex(indices[0]);
                result = HeaderCaption(container is TabItem ? container : item, redaction, ct);
            }
            else if (name == "ItemInformation")
            {
                object item = ribbonItems != null ? ribbonItems[indices[0]] : items.ItemContainerGenerator.ContainerFromIndex(indices[0]) ?? items.Items[indices[0]];
                string caption;
                if (ribbon && ReferenceEquals(item, applicationMenu))
                {
                    string? rule = redaction.Match("Label");
                    if (rule != null) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = rule });
                    caption = Guard(() => item.GetType().GetProperty("Label")?.GetValue(item, null)) as string ?? "";
                    if (caption.Length == 0) caption = HeaderCaption(item, redaction, ct);
                    if (caption.Length == 0) caption = "Application Button";
                }
                else caption = HeaderCaption(item, redaction, ct);
                if (ribbon && caption.Length == 0) caption = "[" + indices[0].ToString(CultureInfo.InvariantCulture) + "]";
                result = (item.GetType().FullName ?? item.GetType().Name) + " : " + caption;
            }
            else if (name == "ColumnHeader")
            {
                string? headerRule = redaction.Match("Header");
                if (headerRule != null) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = headerRule });
                object? header = Guard(() => ((DataGridColumn)GridColumns((DataGrid)root)[indices[0]]!).Header);
                result = header is UIElement ? Text(header, redaction, ct, false) : Member("Header", redaction, ct, () => header, false);
            }
            else
            {
                var grid = (DataGrid)root; var column = (DataGridColumn)GridColumns(grid)[indices[1]]!; object item = grid.Items[indices[0]];
                if (grid.ItemContainerGenerator.ContainerFromIndex(indices[0]) is DataGridRow row)
                {
                    var content = column.GetCellContent(row);
                    if (content != null && RedactionPolicy.IsProtectedIdentity(content)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
                    result = content is TextBox box ? Member("Text", redaction, ct, () => box.Text, false) : Text(content, redaction, ct, false);
                }
                else
                {
                    var binding = (column as DataGridBoundColumn)?.Binding as Binding;
                    if (binding?.Path == null) binding = column.ClipboardContentBinding as Binding;
                    if (RedactionPolicy.IsProtectedIdentity(item)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
                    result = binding?.Path == null ? "" : Member("Text", redaction, ct, () => BoundText(item, binding), false);
                }
            }
            return ValueSerializer.Serialize(result, result is bool ? typeof(bool) : typeof(string), registry, dispatcher);
        }

        private static string? Range(int index, int count, string label) => count == 0 ? "There are no items." : index < 0 || index >= count ? label + " " + index + " is out of range (0?" + (count - 1) + ")." : null;

        private static List<object> RibbonItems(ItemsControl items, object? applicationMenu, object? quickAccess)
        {
            var result = new List<object>();
            if (applicationMenu != null) result.Add(applicationMenu);
            for (int i = 0; i < items.Items.Count; i++)
                result.Add(items.ItemContainerGenerator.ContainerFromIndex(i) ?? items.Items[i]);
            if (quickAccess != null) result.Add(quickAccess);
            return result;
        }

        private static bool HasType(Type type, string fullName)
        {
            for (Type? current = type; current != null; current = current.BaseType)
                if (current.FullName == fullName) return true;
            return false;
        }

        private static bool SupportsItemInformation(Type type) => HasType(type, "System.Windows.Controls.Primitives.MenuBase") || HasType(type, "System.Windows.Controls.Ribbon.Ribbon");

        private static string HeaderCaption(object item, RedactionPolicy redaction, CancellationToken ct)
        {
            string? rule = redaction.Match("Header");
            if (rule != null) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = rule });
            object? header = item is HeaderedContentControl content ? Guard(() => content.Header) : item is HeaderedItemsControl items ? Guard(() => items.Header) : item;
            ct.ThrowIfCancellationRequested();
            if (header == null) return string.Empty;
            if (header is string text) return text;
            if (RedactionPolicy.IsProtectedIdentity(header)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
            if (header is UIElement) return Text(header, redaction, ct, false);
            Type type = header.GetType();
            MethodInfo? method = Guard(() => type.GetMethod(nameof(ToString), Type.EmptyTypes));
            if (method == null || method.DeclaringType == typeof(object)) return string.Empty;
            rule = redaction.Match(type.Name);
            if (rule != null) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = rule });
            return Guard(() => header.ToString()) ?? string.Empty;
        }

        private static string BoundText(object item, Binding binding)
        {
            // A detached target evaluates the binding without realizing a row container.
            var target = new TextBlock();
            var copy = new Binding { Source = item, Path = binding.Path, Converter = binding.Converter, ConverterParameter = binding.ConverterParameter, ConverterCulture = binding.ConverterCulture, StringFormat = binding.StringFormat, Mode = BindingMode.OneWay };
            BindingOperations.SetBinding(target, TextBlock.TextProperty, copy);
            string result = target.Text ?? "";
            BindingOperations.ClearBinding(target, TextBlock.TextProperty);
            return result;
        }

        private static string Text(object? value, RedactionPolicy redaction, CancellationToken ct, bool nameText, ObjectTreeCache? cache = null)
        {
            ct.ThrowIfCancellationRequested();
            if (value == null) return string.Empty;
            if (WinFormsNative.IsWinFormsObject(value))
            {
                if (RedactionPolicy.IsProtectedIdentity(value)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
                return Member("Text", redaction, ct, () => WinFormsNative.Text(value), nameText);
            }
            if (value is UIElement || value is ContentElement)
            {
                var element = (DependencyObject)value;
                if (RedactionPolicy.IsProtectedIdentity(element, cache)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
                return ElementText(element, redaction, ct, nameText);
            }
            return string.Empty;
        }

        private static string ElementText(DependencyObject element, RedactionPolicy redaction, CancellationToken ct, bool nameText)
        {
            if (element is TextBlock block) return Member("Text", redaction, ct, () => block.Text, nameText);
            if (element is AccessText accessText) return Member("Text", redaction, ct, () => accessText.Text, nameText);
            if (element is Window window) return Member("Title", redaction, ct, () => window.Title, nameText);
            if (element is HeaderedContentControl headeredContent)
            {
                string header = Member("Header", redaction, ct, () => headeredContent.Header, nameText);
                return header.Length != 0 ? header : Member("Content", redaction, ct, () => headeredContent.Content, nameText);
            }
            if (element is HeaderedItemsControl headeredItems) return Member("Header", redaction, ct, () => headeredItems.Header, nameText);
            if (element is ContentControl control) return Member("Content", redaction, ct, () => control.Content, nameText);
            if (element is ContentPresenter presenter) return nameText ? string.Empty : Member("Content", redaction, ct, () => presenter.Content, false);
            return string.Empty;
        }

        private static string Member(string memberName, RedactionPolicy redaction, CancellationToken ct, Func<object?> read, bool nameText)
        {
            string? rule = redaction.Match(memberName);
            if (rule != null) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = rule });
            object? value = Guard(read);
            ct.ThrowIfCancellationRequested();
            if (value == null) return string.Empty;
            if (value is string text) return text;
            if (RedactionPolicy.IsProtectedIdentity(value)) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" });
            if (value is TextBlock block) return Member("Text", redaction, ct, () => block.Text, nameText);
            return nameText ? string.Empty : Rendered(value, redaction);
        }

        /// <summary>ToString() of a value whose runtime type overrides it (declared anywhere but System.Object); empty otherwise.</summary>
        private static string Rendered(object value, RedactionPolicy redaction)
        {
            Type type = value.GetType();
            MethodInfo? method = Guard(() => type.GetMethod(nameof(ToString), Type.EmptyTypes));
            if (method == null || method.DeclaringType == typeof(object)) return string.Empty;
            string? rule = redaction.Match(type.Name);
            if (rule != null) throw new Unreadable(new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = rule });
            string rendered = Guard(() => value.ToString()) ?? string.Empty;
            return rendered == type.FullName || rendered == type.Name ? string.Empty : rendered;
        }

        /// <summary>Runs application code; a failure becomes an unreadable result that carries the sanitized error.</summary>
        private static T Guard<T>(Func<T> action)
        {
            try { return action(); }
            catch (OperationCanceledException) { throw; }
            catch (Exception ex)
            {
                Exception actual = ex is TargetInvocationException invocation && invocation.InnerException != null ? invocation.InnerException : ex;
                throw new Unreadable(new ValueDto { Status = "exception", Kind = "unavailable", DeclaredType = "System.String", Message = actual.GetType().FullName, ErrorMessage = ValueSerializer.ErrorMessage(actual), FailedSegment = 0 });
            }
        }

        private sealed class Unreadable : Exception
        {
            internal Unreadable(ValueDto value) { Value = value; }
            internal ValueDto Value { get; }
        }
    }
}
