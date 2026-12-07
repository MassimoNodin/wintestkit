using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Reflection;
using System.Linq;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Automation;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    internal static class DependencyCatalog
    {
        private static readonly object Gate = new object();
        private static readonly Dictionary<DependencyProperty, DependencyPropertyDescriptor?> Attached = new Dictionary<DependencyProperty, DependencyPropertyDescriptor?>();
        private static readonly HashSet<DependencyProperty> Known = new HashSet<DependencyProperty>();
        private static readonly FieldInfo? RegistryField = typeof(DependencyProperty).GetField("PropertyFromName", BindingFlags.Static | BindingFlags.NonPublic);
        private static readonly FieldInfo? RegistryLockField = typeof(DependencyProperty).GetField("Synchronized", BindingFlags.Static | BindingFlags.NonPublic);
        private static int registryCount = -1;
        private static long lastCheck;

        // The registry contains only already registered properties. Never inspect owner fields.
        private static void Refresh(Action<Exception> onFailure, bool force = false)
        {
            try
            {
                lock (Gate)
                {
                    long now = DateTime.UtcNow.Ticks;
                    var sync = RegistryLockField?.GetValue(null);
                    var registry = RegistryField?.GetValue(null) as System.Collections.IDictionary;
                    if (sync == null || registry == null) return;
                    var properties = new List<DependencyProperty>();
                    lock (sync)
                    {
                        if (!force && registry.Count == registryCount && now - lastCheck < TimeSpan.TicksPerSecond) return;
                        if (!force && registry.Count == registryCount) { lastCheck = now; return; }
                        lastCheck = now;
                        registryCount = registry.Count;
                        foreach (object value in registry.Values)
                            if (value is DependencyProperty property && Known.Add(property)) properties.Add(property);
                    }
                    foreach (DependencyProperty property in properties)
                    {
                        try
                        {
                            Type owner = property.OwnerType;
                            if (owner == typeof(Stylus) || (owner.Name == "XmlAttributeProperties" && property.Name == "XmlNamespaceMaps")) continue;
                            DependencyPropertyDescriptor? descriptor = null;
                            try { descriptor = DependencyPropertyDescriptor.FromProperty(property, owner); }
                            catch (ArgumentException) { }
                            MethodInfo? getter = owner.GetMethod("Get" + property.Name, BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(DependencyObject) }, null);
                            MethodInfo? setter = owner.GetMethod("Set" + property.Name, BindingFlags.Public | BindingFlags.Static, null, new[] { typeof(DependencyObject), property.PropertyType }, null);
                            if (descriptor?.IsAttached == true || (getter != null && setter != null)) Attached[property] = descriptor;
                        }
                        catch (Exception ex) { onFailure(ex); }
                    }
                }
            }
            catch (Exception ex) { onFailure(ex); }
        }

        internal static DependencyEntry? Resolve(DependencyObject target, string key)
        {
            foreach (DependencyEntry entry in Discover(target, _ => { })) if (entry.Key == key) return entry;
            Refresh(_ => { }, true);
            lock (Gate)
                foreach (DependencyProperty property in Known)
                {
                    var entry = new DependencyEntry(property);
                    if (entry.Key == key) return entry;
                }
            return null;
        }

        internal static DependencyEntry? Resolve(DependencyObject target, WinTestKit.Inspector.Protocol.PathSegment segment)
        {
            var candidates = Discover(target, _ => { }).Select(x => x.Property).ToList();
            if (segment.OwnerAssembly == null) lock (Gate) candidates.AddRange(Attached.Keys);
            var matches = candidates.Distinct().Where(property => property.Name == segment.Name &&
                (Declaration.TypeName(property.OwnerType) == segment.OwnerType ||
                 segment.OwnerAssembly == null && property.OwnerType.Name == segment.OwnerType) &&
                (segment.OwnerAssembly == null || Declaration.AssemblyName(property.OwnerType) == segment.OwnerAssembly)).ToArray();
            if (matches.Length > 1)
                throw new ProtocolException(ErrorCodes.MemberAmbiguous, "Dependency property owner is ambiguous: " + string.Join(", ", matches.Select(p => Declaration.TypeName(p.OwnerType)).Distinct().OrderBy(x => x, StringComparer.Ordinal)));
            return matches.Length == 0 ? null : new DependencyEntry(matches[0]);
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
                    if (property.OwnerType != typeof(Stylus) && !(property.OwnerType.Name == "XmlAttributeProperties" && property.Name == "XmlNamespaceMaps"))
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
                        if (dpd == null || dpd.DependencyProperty.OwnerType == typeof(Stylus) || (dpd.DependencyProperty.OwnerType.Name == "XmlAttributeProperties" && dpd.DependencyProperty.Name == "XmlNamespaceMaps")) continue;
                        if (!entries.TryGetValue(dpd.DependencyProperty, out DependencyEntry? entry))
                        {
                            entry = new DependencyEntry(dpd.DependencyProperty);
                            entries.Add(dpd.DependencyProperty, entry);
                        }
                        DependencyPropertyDescriptor? targetDescriptor = DependencyPropertyDescriptor.FromProperty(dpd.DependencyProperty, target.GetType());
                        bool normal = targetDescriptor != null && !targetDescriptor.IsAttached;
                        if (normal) { entry.Descriptor = targetDescriptor; entry.IsAttached = false; }
                        else if (entry.Descriptor == null || entry.Descriptor.IsAttached) entry.Descriptor = dpd;
                        entry.PropertyDescriptor = descriptor;
                    }
                    catch (Exception ex) { onFailure(ex); }
                }
            }
            catch (Exception ex) { onFailure(ex); }
            if (includeNonLocalAttached) Refresh(onFailure);
            KeyValuePair<DependencyProperty, DependencyPropertyDescriptor?>[] attached;
            lock (Gate) attached = new List<KeyValuePair<DependencyProperty, DependencyPropertyDescriptor?>>(Attached).ToArray();
            foreach (var pair in attached)
            {
                try
                {
                    DependencyPropertyDescriptor? targetDescriptor = DependencyPropertyDescriptor.FromProperty(pair.Key, target.GetType());
                    if (targetDescriptor != null && !targetDescriptor.IsAttached)
                    {
                        if (entries.TryGetValue(pair.Key, out DependencyEntry? normal)) normal.Descriptor = targetDescriptor;
                        continue;
                    }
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
