using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;
using System.Reflection;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Automation;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    // Snapshots use public static dependency-property fields and descriptors; the private
    // global dependency-property registry is never accessed.
    internal static class DependencyCatalog
    {
        private static readonly object Gate = new object();
        private static readonly Queue<Assembly> Pending = new Queue<Assembly>();
        private static readonly HashSet<Assembly> Seen = new HashSet<Assembly>();
        private static readonly Dictionary<DependencyProperty, DependencyPropertyDescriptor?> Attached = new Dictionary<DependencyProperty, DependencyPropertyDescriptor?>();
        private static bool scanning;
        private static Task scanTask = Task.CompletedTask;
        internal static Action? BeforeScanForTest { get; set; }
        private static bool incomplete;
        private static Exception? scanFailure;
        private static Type?[]? currentTypes;
        private static int currentIndex;
        internal static int ScanThreadId;
        internal static int ScanCount;
        internal static bool ScanIsIncomplete { get { lock (Gate) return scanning || incomplete || Pending.Count > 0; } }
        internal static void QueueScanForTest(Assembly assembly)
        {
            lock (Gate) { Seen.Remove(assembly); Pending.Enqueue(assembly); incomplete = true; }
        }

        static DependencyCatalog()
        {
            foreach (Type owner in new[] { typeof(Grid), typeof(Canvas), typeof(DockPanel), typeof(Panel), typeof(AutomationProperties), typeof(KeyboardNavigation), typeof(ToolTipService), typeof(ContextMenuService), typeof(ScrollViewer), typeof(Validation), typeof(TextOptions), typeof(RenderOptions), typeof(VirtualizingPanel), typeof(VirtualizingStackPanel), typeof(FocusManager), typeof(InputMethod), typeof(SpellCheck), typeof(TextSearch), typeof(Selector), typeof(Stylus), typeof(NameScope), typeof(Storyboard) })
                ScanType(owner, _ => { });
            AppDomain.CurrentDomain.AssemblyLoad += (_, args) => { lock (Gate) Pending.Enqueue(args.LoadedAssembly); };
            lock (Gate)
                foreach (Assembly assembly in AppDomain.CurrentDomain.GetAssemblies()) Pending.Enqueue(assembly);
        }

        internal static bool CanDeclareDependencyProperties(Assembly assembly)
        {
            try
            {
                if (assembly.IsDynamic || IsFramework(assembly)) return false;
                foreach (AssemblyName reference in assembly.GetReferencedAssemblies())
                    if (reference.Name == "WindowsBase") return true;
            }
            catch (Exception) { }
            return false;
        }

        internal static bool IsFramework(Assembly assembly)
        {
            byte[]? token = assembly.GetName().GetPublicKeyToken();
            string key = token == null ? "" : BitConverter.ToString(token).Replace("-", "");
            return key == "B77A5C561934E089" || key == "B03F5F7F11D50A3A" || key == "31BF3856AD364E35" || key == "7CEC85D7BEA7798E" || key == "CC7B13FFCD2DDD51";
        }

        internal static Task EnsureScanStarted()
        {
            lock (Gate)
            {
                if (!scanning && (incomplete || Pending.Count > 0))
                {
                    scanning = true;
                    scanTask = Task.Run((Action)ScanPending);
                }
                return scanTask;
            }
        }

        internal static async Task WaitForScanAsync(CancellationToken token)
        {
            Task scan = EnsureScanStarted();
            await Task.WhenAny(scan, Task.Delay(750, token)).ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
        }

        // Each background pass is bounded. Preserve the current assembly and offset when
        // the cap is reached, so a later request can continue without losing types.
        internal static void RecordScanFailure(Exception error)
        {
            lock (Gate) { if (scanFailure == null) scanFailure = error; }
        }

        private static void ScanPending()
        {
            Interlocked.Increment(ref ScanCount);
            ScanThreadId = Thread.CurrentThread.ManagedThreadId;
            int remaining = ProtocolLimits.ScanTotalMaxObjects;
            try
            {
                BeforeScanForTest?.Invoke();
                while (remaining > 0)
                {
                    if (currentTypes == null)
                    {
                        Assembly? assembly = null;
                        lock (Gate)
                        {
                            while (Pending.Count > 0 && assembly == null)
                            {
                                Assembly candidate = Pending.Dequeue();
                                if (Seen.Add(candidate)) assembly = candidate;
                            }
                        }
                        if (assembly == null) break;
                        if (!CanDeclareDependencyProperties(assembly)) continue;
                        try { currentTypes = assembly.GetTypes(); }
                        catch (ReflectionTypeLoadException ex) { currentTypes = ex.Types; RecordScanFailure(ex); }
                        catch (Exception ex) { RecordScanFailure(ex); continue; }
                        currentIndex = 0;
                    }
                    while (currentIndex < currentTypes.Length && remaining > 0)
                    {
                        Type? type = currentTypes[currentIndex++];
                        remaining--;
                        if (type != null) ScanType(type, RecordScanFailure);
                    }
                    if (currentIndex == currentTypes.Length) currentTypes = null;
                }
            }
            finally
            {
                lock (Gate)
                {
                    incomplete = currentTypes != null || Pending.Count > 0;
                    scanning = false;
                }
            }
        }

        // Retained for focused error and limit tests; production scans run in ScanPending.
        internal static int ScanAssembly(Assembly assembly, Action<Exception> onFailure, int maxObjects, int maxMilliseconds)
        {
            var watch = Stopwatch.StartNew();
            Type?[] types;
            try { types = assembly.GetTypes(); }
            catch (ReflectionTypeLoadException ex) { types = ex.Types; onFailure(ex); }
            catch (Exception ex) { onFailure(ex); return 0; }
            int count = 0;
            foreach (Type? type in types)
            {
                if (count >= maxObjects || watch.ElapsedMilliseconds >= maxMilliseconds)
                {
                    onFailure(new TimeoutException("Attached-property discovery scan limit reached."));
                    break;
                }
                count++;
                if (type != null) ScanType(type, onFailure);
            }
            return count;
        }

        private static void ScanType(Type owner, Action<Exception> onFailure)
        {
            // Static fields on an open generic type cannot be read.
            if (owner.ContainsGenericParameters) return;
            try
            {
                foreach (FieldInfo field in owner.GetFields(BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly))
                {
                    if (field.FieldType != typeof(DependencyProperty)) continue;
                    try
                    {
                        if (!(field.GetValue(null) is DependencyProperty property)) continue;
                        DependencyPropertyDescriptor? descriptor = null;
                        try { descriptor = DependencyPropertyDescriptor.FromProperty(property, owner); }
                        catch (ArgumentException) { }
                        string name = property.Name;
                        MethodInfo? getter = owner.GetMethod("Get" + name, BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(DependencyObject) }, null);
                        MethodInfo? setter = owner.GetMethod("Set" + name, BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(DependencyObject), property.PropertyType }, null);
                        if (descriptor?.IsAttached == true || (getter != null && setter != null))
                            lock (Gate) Attached[property] = descriptor;
                    }
                    catch (Exception ex) { onFailure(ex); }
                }
            }
            catch (Exception ex) { onFailure(ex); }
        }

        internal static DependencyEntry? Resolve(DependencyObject target, string key)
        {
            string[] parts = key.Split('|');
            if (parts.Length != 4 || parts[0] != "dependencyProperty") return null;
            foreach (Assembly assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (assembly.GetName().Name != parts[1]) continue;
                Type? owner = assembly.GetType(parts[2], false);
                if (owner == null) continue;
                FieldInfo? field = owner.GetField(parts[3] + "Property", BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly);
                if (field?.FieldType != typeof(DependencyProperty)) return null;
                if (!(field.GetValue(null) is DependencyProperty property)) return null;
                var entry = new DependencyEntry(property);
                if (entry.Key != key) return null;
                return entry;
            }
            return null;
        }

        internal static IReadOnlyList<DependencyEntry> Discover(DependencyObject target, Action<Exception> onFailure, bool includeNonLocalAttached = true)
        {
            var entries = new Dictionary<DependencyProperty, DependencyEntry>();
            try
            {
                LocalValueEnumerator local = target.GetLocalValueEnumerator();
                while (local.MoveNext())
                {
                    DependencyProperty property = local.Current.Property;
                    entries[property] = new DependencyEntry(property) { HasLocalValue = true };
                }
            }
            catch (Exception ex) { onFailure(ex); }
            try
            {
                foreach (PropertyDescriptor descriptor in TypeDescriptor.GetProperties(target))
                {
                    try
                    {
                        DependencyPropertyDescriptor? dpd = DependencyPropertyDescriptor.FromProperty(descriptor);
                        if (dpd == null) continue;
                        if (!entries.TryGetValue(dpd.DependencyProperty, out DependencyEntry? entry))
                        {
                            entry = new DependencyEntry(dpd.DependencyProperty);
                            entries.Add(dpd.DependencyProperty, entry);
                        }
                        entry.Descriptor = dpd;
                        entry.PropertyDescriptor = descriptor;
                    }
                    catch (Exception ex) { onFailure(ex); }
                }
            }
            catch (Exception ex) { onFailure(ex); }
            KeyValuePair<DependencyProperty, DependencyPropertyDescriptor?>[] attached;
            bool partial;
            Exception? failure;
            if (includeNonLocalAttached) EnsureScanStarted();
            lock (Gate)
            {
                partial = includeNonLocalAttached && (scanning || incomplete || Pending.Count > 0);
                failure = includeNonLocalAttached ? scanFailure : null;
                if (includeNonLocalAttached) scanFailure = null;
                attached = new List<KeyValuePair<DependencyProperty, DependencyPropertyDescriptor?>>(Attached).ToArray();
            }
            if (failure != null) onFailure(failure);
            if (partial) onFailure(new TimeoutException("Attached-property discovery scan limit reached."));
            foreach (var pair in attached)
            {
                try
                {
                    if (entries.TryGetValue(pair.Key, out DependencyEntry? existing))
                    {
                        existing.IsAttached = true;
                        if (existing.Descriptor == null) existing.Descriptor = pair.Value;
                    }
                    else if (includeNonLocalAttached && DependencyPropertyHelper.GetValueSource(target, pair.Key).BaseValueSource != BaseValueSource.Default)
                        entries.Add(pair.Key, new DependencyEntry(pair.Key) { Descriptor = pair.Value, IsAttached = true });
                }
                catch (Exception ex) { onFailure(ex); }
            }
            return new List<DependencyEntry>(entries.Values);
        }
    }

    internal sealed class DependencyEntry
    {
        internal DependencyEntry(DependencyProperty property) { Property = property; }
        internal DependencyProperty Property { get; }
        internal bool HasLocalValue { get; set; }
        internal bool IsAttached { get; set; }
        internal DependencyPropertyDescriptor? Descriptor { get; set; }
        internal PropertyDescriptor? PropertyDescriptor { get; set; }
        internal JsonObjectNode Metadata(Type targetType)
        {
            var result = new JsonObjectNode();
            result.Add("ownerType", new JsonStringNode(Declaration.TypeName(Property.OwnerType)));
            result.Add("ownerAssembly", new JsonStringNode(Declaration.AssemblyName(Property.OwnerType)));
            result.Add("propertyType", new JsonStringNode(Declaration.TypeName(Property.PropertyType)));
            result.Add("readOnly", new JsonBoolNode(Property.ReadOnly));
            result.Add("hasLocalValue", new JsonBoolNode(HasLocalValue));
            result.Add("isAttached", new JsonStringNode(IsAttached || Descriptor?.IsAttached == true ? "true" : Descriptor == null ? "unknown" : "false"));
            var flags = new JsonArrayNode();
            if (Property.GetMetadata(targetType) is FrameworkPropertyMetadata metadata)
            {
                if (metadata.AffectsMeasure) flags.Add(new JsonStringNode("AffectsMeasure"));
                if (metadata.AffectsArrange) flags.Add(new JsonStringNode("AffectsArrange"));
                if (metadata.AffectsParentMeasure) flags.Add(new JsonStringNode("AffectsParentMeasure"));
                if (metadata.AffectsParentArrange) flags.Add(new JsonStringNode("AffectsParentArrange"));
                if (metadata.AffectsRender) flags.Add(new JsonStringNode("AffectsRender"));
                if (metadata.Inherits) flags.Add(new JsonStringNode("Inherits"));
                if (metadata.OverridesInheritanceBehavior) flags.Add(new JsonStringNode("OverridesInheritanceBehavior"));
                if (!metadata.IsDataBindingAllowed) flags.Add(new JsonStringNode("NotDataBindable"));
                if (metadata.BindsTwoWayByDefault) flags.Add(new JsonStringNode("BindsTwoWayByDefault"));
                if (metadata.Journal) flags.Add(new JsonStringNode("Journal"));
                if (metadata.SubPropertiesDoNotAffectRender) flags.Add(new JsonStringNode("SubPropertiesDoNotAffectRender"));
            }
            result.Add("metadataFlags", flags);
            return result;
        }
        internal string Key => "dependencyProperty|" + Declaration.AssemblyName(Property.OwnerType) + "|" + Declaration.TypeName(Property.OwnerType) + "|" + Property.Name;
    }
}
