using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using WinTestKit.Inspector.Protocol;
using WinTestKit.Inspector.Agent.Mapping;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    internal sealed class RedactionPolicy
    {
        private static readonly string[] BuiltIn = { "password", "passwd", "pwd", "secret", "token", "credential", "connectionstring", "apikey", "privatekey" };
        private const int MaxMatches = 4096;
        private readonly string[] rules;
        // Every read asks about the names on its path, so the same few names come up again and again.
        private readonly Dictionary<string, string?> matches = new Dictionary<string, string?>(StringComparer.Ordinal);
        internal RedactionPolicy(IEnumerable<string> additional)
        {
            var all = new List<string>(BuiltIn);
            int count = 0;
            foreach (string name in additional)
            {
                if (++count > 32 || string.IsNullOrEmpty(name)) throw new ArgumentException("Invalid redaction policy");
                int length = 0;
                for (int index = 0; index < name.Length; index++)
                {
                    if (char.IsHighSurrogate(name[index]))
                    {
                        if (++index >= name.Length || !char.IsLowSurrogate(name[index])) throw new ArgumentException("Invalid redaction policy");
                    }
                    else if (char.IsLowSurrogate(name[index])) throw new ArgumentException("Invalid redaction policy");
                    length++;
                }
                if (length > 128) throw new ArgumentException("Invalid redaction policy");
                all.Add(name);
            }
            rules = all.ToArray();
        }
        internal string? Match(string name)
        {
            lock (matches) { if (matches.TryGetValue(name, out string? known)) return known; }
            string? found = Find(name);
            lock (matches)
            {
                if (matches.Count >= MaxMatches) matches.Clear();
                matches[name] = found;
            }
            return found;
        }
        private string? Find(string name)
        {
            name = ReflectionCatalog.BackingPropertyName(name) ?? name;
            foreach (string rule in rules)
                if (name.IndexOf(rule, StringComparison.OrdinalIgnoreCase) >= 0) return rule;
            return null;
        }
        internal static bool IsPasswordIdentity(Type declaringType, string name) =>
            declaringType == typeof(PasswordBox) && ((ReflectionCatalog.BackingPropertyName(name) ?? name) == "Password" || (ReflectionCatalog.BackingPropertyName(name) ?? name) == "SecurePassword");

        internal static bool IsAllowedOnProtected(IReadOnlyList<PathSegment> path, Declaration? declaration)
        {
            if (path.Count != 1) return false;
            PathSegment segment = path[0];
            if (segment.Kind == "type") return segment.Name == "Name" || segment.Name == "FullName" || segment.Name == "AssemblyName" || segment.Name == "AssemblyQualifiedName";
            if (segment.Kind == "property" && declaration?.Property != null && declaration.Name == segment.Name && WinFormsNative.IsAllowedOnProtected(declaration.DeclaringType, segment.Name)) return true;
            if (Array.IndexOf(new[] { "Name", "IsVisible", "IsEnabled", "IsFocused", "IsKeyboardFocused", "IsKeyboardFocusWithin", "IsMouseOver", "IsHitTestVisible", "Visibility", "Opacity", "Width", "Height", "ActualWidth", "ActualHeight" }, segment.Name) < 0) return false;
            Type[] owners = { typeof(DependencyObject), typeof(UIElement), typeof(FrameworkElement), typeof(ContentElement), typeof(FrameworkContentElement) };
            if (segment.Kind == "property") return declaration?.Property != null && declaration.Name == segment.Name && Array.IndexOf(owners, declaration.DeclaringType) >= 0;
            if (segment.Kind == "dependency")
                foreach (Type owner in owners)
                    if (segment.OwnerType == Declaration.TypeName(owner) && segment.OwnerAssembly == Declaration.AssemblyName(owner)) return true;
            return false;
        }

        /// <summary>Only password fields are protected: a PasswordBox, its template parts, an element whose own peer reports IsPassword, or a WinForms password text box.</summary>
        internal static bool IsProtectedIdentity(object target, ObjectTreeCache? cache = null)
        {
            try { return ReadProtectedIdentity(target, cache); } catch (Exception) { return true; }
        }

        internal static bool ReadProtectedIdentity(object target, ObjectTreeCache? cache = null)
        {
            if (WinFormsNative.IsWinFormsObject(target)) return WinFormsNative.IsPasswordText(target);
            if (!(target is DependencyObject dependency)) return false;
            try
            {
                dependency.VerifyAccess();
                if (cache == null ? IsPasswordBoxOrTemplatePart(dependency) : IsPasswordBoxOrTemplatePart(dependency, cache)) return true;
                AutomationPeer? peer = dependency is UIElement element ?
                    UIElementAutomationPeer.FromElement(element) ?? UIElementAutomationPeer.CreatePeerForElement(element) :
                    dependency is ContentElement contentElement ?
                    ContentElementAutomationPeer.FromElement(contentElement) ?? ContentElementAutomationPeer.CreatePeerForElement(contentElement) : null;
                bool owned = peer is UIElementAutomationPeer ui && ReferenceEquals(ui.Owner, dependency) ||
                    peer is ContentElementAutomationPeer content && ReferenceEquals(content.Owner, dependency);
                return owned && peer!.IsPassword();
            }
            catch (Exception) { throw; }
        }

        private const int MaxAncestors = 256;

        private static bool IsPasswordBoxOrTemplatePart(DependencyObject dependency)
        {
            DependencyObject? current = dependency;
            var visited = new HashSet<object>(ReferenceComparer.Instance);
            for (int depth = 0; current != null && depth < MaxAncestors && visited.Add(current); depth++)
            {
                if (IsPasswordBoxOrItsPart(current, out DependencyObject? templated)) return true;
                current = Above(current, templated);
            }
            return false;
        }

        /// <summary>The same answer, taken from the first ancestor that already has one: a traversal reaches an element through its parent.</summary>
        private static bool IsPasswordBoxOrTemplatePart(DependencyObject dependency, ObjectTreeCache cache)
        {
            List<object> climbed = cache.Climbed;
            climbed.Clear();
            DependencyObject? current = dependency;
            bool result = false;
            while (current != null && !cache.PasswordParts.TryGetValue(current, out result))
            {
                // Too deep, or a loop: nothing is known about the elements on the way.
                if (climbed.Count == MaxAncestors) return false;
                climbed.Add(current);
                if (IsPasswordBoxOrItsPart(current, out DependencyObject? templated)) { result = true; break; }
                current = Above(current, templated);
            }
            foreach (object element in climbed) cache.PasswordParts[element] = result;
            return result;
        }

        private static bool IsPasswordBoxOrItsPart(DependencyObject element, out DependencyObject? templated)
        {
            templated = element is FrameworkElement frameworkElement ? frameworkElement.TemplatedParent as DependencyObject :
                element is FrameworkContentElement contentElement ? contentElement.TemplatedParent as DependencyObject : null;
            return element is PasswordBox || templated is PasswordBox;
        }

        private static DependencyObject? Above(DependencyObject element, DependencyObject? templated)
        {
            DependencyObject? parent = element is System.Windows.Media.Visual || element is System.Windows.Media.Media3D.Visual3D ? System.Windows.Media.VisualTreeHelper.GetParent(element) :
                element is ContentElement content ? ContentOperations.GetParent(content) ?? (content as FrameworkContentElement)?.Parent : null;
            return parent ?? templated ?? (element as FrameworkElement)?.Parent ?? LogicalTreeHelper.GetParent(element);
        }
    }
}
