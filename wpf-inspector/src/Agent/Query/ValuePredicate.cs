using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Query
{
    internal sealed class ValuePredicate : IQueryPredicate
    {
        private readonly IReadOnlyList<PathSegment> path;
        private readonly JsonNode? expected;
        private readonly QueryRegex? regex;
        private readonly ObjectInspector inspector;
        private readonly ObjectRegistry registry;
        private readonly bool loose;
        private readonly bool redacted;
        /// <summary>The identity value the path reads (<c>automation_id</c>), or null when it reads something else.</summary>
        private readonly string? identity;
        /// <summary>The answer for each runtime type, when the path only describes the type.</summary>
        private readonly Dictionary<Type, bool>? typeAnswers;
        private readonly Dictionary<Type, Member> members = new Dictionary<Type, Member>();
        private bool? nameRedacted;
        private readonly ObjectInspector.PathMemo? memo;

        internal ValuePredicate(Predicate predicate, ObjectInspector inspector, ObjectRegistry registry)
        {
            path = predicate.Path!;
            expected = predicate.Value;
            regex = predicate.Kind == "regex" ? new QueryRegex(predicate.Pattern!, predicate.Flags!) : null;
            loose = predicate.Kind == "equalsText";
            memo = path.Count > 1 ? new ObjectInspector.PathMemo() : null;
            this.inspector = inspector;
            this.registry = registry;
            redacted = inspector.IsPathRedacted(path);
            if (path.Count == 1 && path[0].Kind == "uia" && !redacted && PeerIdentity.IsIdentity(path[0].Name)) identity = path[0].Name;
            if (path.Count == 1 && path[0].Kind == "type" && path[0].Name != "BaseTypes") typeAnswers = new Dictionary<Type, bool>();
        }

        /// <summary>What the first member of the path is on one runtime type: found once, not for every element.</summary>
        private sealed class Member
        {
            internal Declaration[] Found = Array.Empty<Declaration>();
            /// <summary>No object of the type has the member.</summary>
            internal bool Missing;
            /// <summary>Why the only declaration cannot be compared (<c>notReadable</c>), or null when it can.</summary>
            internal string? Fault;
            internal bool Password;
            internal bool AllowedOnProtected;
        }

        private Member MemberOf(Type type)
        {
            if (members.TryGetValue(type, out Member? known)) return known;
            PathSegment first = path[0];
            var member = new Member
            {
                Found = ReflectionCatalog.MostDerived(ReflectionCatalog.Get(type).Where(d => d.Name == first.Name &&
                    (first.Kind == "property" ? d.Property != null : d.Field != null) &&
                    (first.MemberKey == null || first.MemberKey == d.Key) &&
                    (first.DeclaringType == null || first.DeclaringType == Declaration.TypeName(d.DeclaringType))).ToArray())
            };
            if (member.Found.Length == 0)
                member.Missing = first.Kind == "field" || !typeof(System.ComponentModel.ICustomTypeDescriptor).IsAssignableFrom(type) &&
                    System.ComponentModel.TypeDescriptor.GetProperties(type)[first.Name] == null && !HasField(type);
            else if (member.Found.Length == 1)
            {
                Declaration d = member.Found[0];
                MethodInfo? getter = d.Property?.GetGetMethod(true);
                member.Password = RedactionPolicy.IsPasswordIdentity(d.DeclaringType, d.Name);
                member.AllowedOnProtected = RedactionPolicy.IsAllowedOnProtected(path, d);
                if (d.Property != null && (getter == null || !getter.IsPublic || d.Property.GetIndexParameters().Length != 0) || d.Field != null && !d.Field.IsPublic) member.Fault = "notReadable";
                else if (Declaration.Unsupported(d.ValueType)) member.Fault = "unsupported";
            }
            members.Add(type, member);
            return member;
        }

        private bool HasField(Type type) => ReflectionCatalog.Get(type).Any(d => d.Name == path[0].Name && d.Field != null);

        /// <summary>Cheapest first: type metadata, then one member, then paths through intermediate objects (indexers and regular expressions cost more).</summary>
        public int Cost => (path[0].Kind == "type" ? 1 : path[0].Kind == "uia" ? 1 : path[0].Kind == "object" ? 2 : 2 + path.Count) + (path.Any(segment => segment.Name.IndexOf('[') >= 0) ? 1 : 0) + (regex != null ? 1 : 0);

        public bool Matches(DependencyObject target, QueryPredicateContext context) => MatchesObject(target, target.Dispatcher, context);

        public bool Matches(object target, Dispatcher dispatcher, QueryPredicateContext context) => MatchesObject(target, dispatcher, context);

        internal bool MatchesObject(object target, Dispatcher dispatcher, QueryPredicateContext context)
        {
            if (context.Remaining <= TimeSpan.Zero) throw ProtocolException.Deadline("Query deadline reached.");
            if (typeAnswers != null)
            {
                if (typeAnswers.TryGetValue(target.GetType(), out bool answer)) return answer;
                answer = Evaluate(target, dispatcher, context);
                if (!context.MemberMissing) typeAnswers.Add(target.GetType(), answer);
                return answer;
            }
            // A WinForms control reads its identity itself (WinFormsNative.ReadUia); only a WPF element has a peer.
            return identity != null && target is DependencyObject element ? MatchesIdentity(element, identity, context) : Evaluate(target, dispatcher, context);
        }

        private bool MatchesIdentity(DependencyObject target, string name, QueryPredicateContext context)
        {
            string? text;
            try { text = PeerIdentity.Identity(target, name, context.Objects); }
            catch (Exception) { throw Unreadable("exception"); }
            if (name == "automation_id" && string.IsNullOrEmpty(text) && (target is FrameworkElement || target is FrameworkContentElement))
            {
                // An element without an automation id is known by its x:Name.
                nameRedacted = nameRedacted ?? inspector.IsPathRedacted(new[] { new PathSegment { Kind = "property", Name = "Name" } });
                if (nameRedacted.Value) throw Unreadable("redacted");
                text = target is FrameworkElement element ? element.Name : ((FrameworkContentElement)target).Name;
            }
            return text != null && MatchesText(text, target.Dispatcher, context);
        }

        /// <summary>Compares a text of the element. One that a read could not send whole is as unreadable to a query.</summary>
        private bool MatchesText(string text, Dispatcher dispatcher, QueryPredicateContext context)
        {
            bool plain = text.Length <= ProtocolLimits.MaxScalarChars;
            for (int index = 0; plain && index < text.Length; index++) plain = !char.IsSurrogate(text[index]);
            if (!plain) return MatchesValue(ValueSerializer.Serialize(text, typeof(string), registry, dispatcher), context);
            return regex != null ? regex.IsMatch(text, Budget(context)) : expected is JsonStringNode wanted && wanted.Value == text;
        }

        private static int Budget(QueryPredicateContext context) => (int)Math.Max(0, Math.Min(int.MaxValue, context.Remaining.TotalMilliseconds));

        private bool Evaluate(object target, Dispatcher dispatcher, QueryPredicateContext context)
        {
            PathSegment first = path[0];
            if (path.Count == 1 && first.Kind == "type" && first.Name == "FullName" && regex == null)
            {
                if (!(expected is JsonStringNode typeName) || target.GetType().FullName != typeName.Value) return false;
                if (redacted) throw Unreadable("redacted");
                return true;
            }
            if (first.Kind == "object" && (first.Name == "Text" || first.Name == "NameText"))
            {
                string? text;
                ValueDto? unreadable;
                try { text = inspector.ReadObjectText(target, first.Name == "NameText", context.Token, context.Objects, out unreadable); }
                catch (OperationCanceledException) { throw ProtocolException.Deadline("Query deadline reached."); }
                // A password field has no text to compare; it never matches instead of failing the whole search.
                if (unreadable != null && unreadable.Status == "redacted" && unreadable.RedactionRule == "identity") return false;
                if (context.Remaining <= TimeSpan.Zero) throw ProtocolException.Deadline("Query deadline reached.");
                return text != null ? MatchesText(text, dispatcher, context) : MatchesValue(unreadable!, context);
            }
            if (first.Kind == "object")
            {
                ValueDto objectValue;
                try { objectValue = inspector.ReadObjectKey(target, first, registry, dispatcher, context.Token, context.Objects); }
                catch (OperationCanceledException) { throw ProtocolException.Deadline("Query deadline reached."); }
                // A password field has no text to compare; it never matches instead of failing the whole search.
                if (objectValue.Status == "redacted" && objectValue.RedactionRule == "identity") return false;
                if (context.Remaining <= TimeSpan.Zero) throw ProtocolException.Deadline("Query deadline reached.");
                return MatchesValue(objectValue, context);
            }
            if ((first.Kind == "property" || first.Kind == "field") && first.Name.IndexOf('[') < 0)
            {
                Type type = target.GetType();
                Member member = MemberOf(type);
                if (member.Missing) return context.NoteMemberMissing();
                // An object that describes its own properties answers for itself.
                if (member.Found.Length == 0 && target is System.ComponentModel.ICustomTypeDescriptor &&
                    System.ComponentModel.TypeDescriptor.GetProperties(target)[first.Name] == null && !HasField(type)) return context.NoteMemberMissing();
                if (member.Found.Length > 1) throw new ProtocolException(ErrorCodes.MemberAmbiguous, "Member is ambiguous");
                if (member.Found.Length == 1 && path.Count == 1 && !(target is System.ComponentModel.ICustomTypeDescriptor))
                {
                    Declaration d = member.Found[0];
                    if (redacted || member.Password || !member.AllowedOnProtected && context.IsProtected(target)) throw Unreadable("redacted");
                    if (member.Fault != null) throw Unreadable(member.Fault);
                    object? raw;
                    try { raw = d.Property != null ? d.Property.GetValue(target, null) : d.Field!.GetValue(target); }
                    catch (Exception) { throw Unreadable("exception"); }
                    if (context.Remaining <= TimeSpan.Zero) throw ProtocolException.Deadline("Query deadline reached.");
                    return raw is string own ? MatchesText(own, dispatcher, context) : MatchesValue(ValueSerializer.Serialize(raw, d.ValueType, registry, dispatcher), context);
                }
            }
            // A WinForms control reads its identity itself (WinFormsNative.ReadUia); only a WPF element needs a peer.
            if (first.Kind == "uia" && first.Name != "automation_id" && !WinFormsNative.IsWinFormsObject(target))
            {
                try { if (!(target is DependencyObject element) || context.Objects.Peer(element) == null) return false; }
                catch (Exception) { throw Unreadable("exception"); }
            }
            {
                ValueDto? value;
                try { value = memo != null ? inspector.ReadPath(target, path, registry, dispatcher, context.Token, ProtectedRoot(target, context), memo) : inspector.ReadPath(target, path, registry, dispatcher, context.Token, ProtectedRoot(target, context)); }
                catch (ProtocolException error) when (error.Code == ErrorCodes.MemberNotFound) { return context.NoteMemberMissing(); }
                catch (OperationCanceledException) { throw ProtocolException.Deadline("Query deadline reached."); }
                if (path.Count == 1 && path[0].Kind == "uia" && path[0].Name == "automation_id" &&
                    (value.Status == "unavailable" || value.Status == "ok" && value.Kind == "string" && value.Scalar is JsonStringNode id && id.Value.Length == 0) &&
                    (target is FrameworkElement || target is FrameworkContentElement))
                {
                    var namePath = new[] { new PathSegment { Kind = "property", Name = "Name" } };
                    if (inspector.IsPathRedacted(namePath))
                        throw Unreadable("redacted");
                    string name = target is FrameworkElement frameworkElement ? frameworkElement.Name : ((FrameworkContentElement)target).Name;
                    value = new ValueDto { Status = "ok", Kind = "string", Scalar = new JsonStringNode(name) };
                }
                if (path[0].Kind == "uia" && value.Status == "unavailable") return false;
                if (value.Status == "exception" && value.Message == "System.IndexOutOfRangeException" && value.ErrorMessage == ObjectInspector.IndexOutOfRangeText) return false;
                return value != null && MatchesValue(value, context);
            }
        }

        internal bool MatchesValue(ValueDto value, QueryPredicateContext context)
        {
            if (value.Status == "nullIntermediate" || value.Status == "ok" && value.Kind == "null") return false;
            // Python skips stale elements rather than failing the query.
            if (value.Status == "stale") return false;
            if (value.Status != "ok") throw Unreadable(value.Status);
            if (value.Kind != "string" && value.Kind != "boolean" && value.Kind != "integer" && value.Kind != "number" && value.Kind != "enum")
                throw Unreadable("unsupported");
            if (regex != null)
                return (value.Kind == "string" || value.Kind == "enum") && value.Scalar is JsonStringNode text &&
                    regex.IsMatch(text.Value, Budget(context));
            if (loose) return LooseEquals(value);
            if (value.Kind == "enum")
            {
                if (expected is JsonStringNode enumName && value.Scalar is JsonStringNode name) return enumName.Value == name.Value;
                if (expected is JsonNumberNode integer && integer.RawText.IndexOfAny(new[] { '.', 'e', 'E' }) < 0) return NumbersEqual(value.NumericValue, integer.RawText);
                return false;
            }
            if (value.Kind == "string") return expected is JsonStringNode wanted && value.Scalar is JsonStringNode actual && wanted.Value == actual.Value;
            if (value.Kind == "boolean") return expected is JsonBoolNode wantedBool && value.Scalar is JsonBoolNode actualBool && wantedBool.Value == actualBool.Value;
            return expected is JsonNumberNode number && NumbersEqual(value.NumericValue ?? NumberText(value.Scalar), number.RawText);
        }

        /// <summary>Compares the value's invariant text with the expected text: "15" matches 15 and "True" matches true; a decimal or double also matches the same number written with other trailing zeros ("1.5" matches 1.50m).</summary>
        private bool LooseEquals(ValueDto value)
        {
            if (!(expected is JsonStringNode wanted)) return false;
            string? text = value.Kind == "boolean" ? (value.Scalar is JsonBoolNode flag ? (flag.Value ? "True" : "False") : null) :
                value.Kind == "string" || value.Kind == "enum" ? (value.Scalar as JsonStringNode)?.Value :
                value.NumericValue ?? NumberText(value.Scalar);
            if (text == null) return false;
            if (value.Kind == "boolean") return string.Equals(text, wanted.Value, StringComparison.OrdinalIgnoreCase);
            if (text == wanted.Value) return true;
            if (value.Kind == "enum") return value.NumericValue != null && value.NumericValue == wanted.Value;
            return value.Kind == "number" && NumbersEqual(text, wanted.Value);
        }

        // Identity reads and type metadata never depend on whether the element is protected, so they skip the (costly) peer check.
        private static bool ProtectedRootNeeded(IReadOnlyList<PathSegment> path) => path[0].Kind != "uia" && path[0].Kind != "object" && !(path.Count == 1 && path[0].Kind == "type" && path[0].Name != "BaseTypes");
        private bool ProtectedRoot(object target, QueryPredicateContext context) => ProtectedRootNeeded(path) && context.IsProtected(target);

        private static string? NumberText(JsonNode? value) => value is JsonNumberNode number ? number.RawText : (value as JsonStringNode)?.Value;
        private static bool NumbersEqual(string? left, string right)
        {
            if (left == null) return false;
            if (decimal.TryParse(left, NumberStyles.Float, CultureInfo.InvariantCulture, out decimal leftDecimal) &&
                decimal.TryParse(right, NumberStyles.Float, CultureInfo.InvariantCulture, out decimal rightDecimal)) return leftDecimal == rightDecimal;
            return double.TryParse(left, NumberStyles.Float, CultureInfo.InvariantCulture, out double leftDouble) &&
                double.TryParse(right, NumberStyles.Float, CultureInfo.InvariantCulture, out double rightDouble) && leftDouble == rightDouble;
        }

        private ProtocolException Unreadable(string status)
        {
            var details = new JsonObjectNode();
            details.Add("status", new JsonStringNode(status));
            if (!redacted)
            {
                var segments = new JsonArrayNode();
                foreach (PathSegment segment in path) segments.Add(segment.ToJson());
                details.Add("path", segments);
            }
            return new ProtocolException(ErrorCodes.ValueUnreadable, "Predicate value is unreadable.", details);
        }

        internal static string ControlTypeName(AutomationControlType controlType) => Enum.GetName(typeof(AutomationControlType), controlType) ?? throw new InvalidOperationException();
    }
}
