using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Agent.Contracts;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Writes
{
    internal sealed class WriteEngine
    {
        private readonly DispatcherExecutor executor;
        private readonly WriteAllowlist allowlist;
        private readonly RedactionPolicy redaction;
        internal WriteEngine(DispatcherExecutor executor, WriteAllowlist allowlist, IEnumerable<string> rules)
        { this.executor = executor; this.allowlist = allowlist; redaction = new RedactionPolicy(rules); }

        internal async Task<WriteCallResult> ExecuteWithResultAsync(Dispatcher dispatcher, object target, string operation, string key, IReadOnlyList<JsonNode> values, DateTime deadline, int timeoutMs, CancellationToken ct, IObjectRegistry registry, ObjectRef? targetRef = null)
        {
            string typeName = target.GetType().FullName ?? target.GetType().Name;
            string name = MemberName(key, operation);
            string? rule = redaction.Match(name);
            // Until the owning Dispatcher has checked an object's identity, do not expose
            // a member key for a dependency object in timeout or admission errors.
            string auditKey = rule ?? (target is DependencyObject ? "identity" : key);
            string? authorization = null;
            WriteAudit Audit(string outcome, string? reason = null) => new WriteAudit { Operation = operation, TypeFullName = typeName, MemberKey = auditKey, Outcome = outcome, TimestampUtc = DateTime.UtcNow.ToString("O", CultureInfo.InvariantCulture), Reason = reason, Authorization = outcome == "denied" ? null : authorization };
            DateTime end = DateTime.UtcNow.AddMilliseconds(timeoutMs);
            if (deadline < end) end = deadline;
            int remaining = (int)Math.Max(0, (end - DateTime.UtcNow).TotalMilliseconds);
            if (remaining == 0) throw Error(ErrorCodes.Timeout, Audit("failed", "timeout"));
            using (var timed = CancellationTokenSource.CreateLinkedTokenSource(ct))
            {
                timed.CancelAfter(remaining);
                try
                {
                    return await executor.ExecuteAsync(dispatcher, token =>
                    {
                        token.ThrowIfCancellationRequested();
                        if (rule != null) throw Error(ErrorCodes.WriteDenied, Audit("denied", "redacted"));
                        if (RedactionPolicy.IsProtectedIdentity(target)) { auditKey = "identity"; throw Error(ErrorCodes.WriteDenied, Audit("denied", "protectedIdentity")); }
                        auditKey = key;
                        string resolvedKey = key;
                        MethodInfo? selected = null;
                        object?[]? handleValues = null;
                        if (operation == "call")
                        {
                            handleValues = ResolveHandles(values, registry, dispatcher, targetRef);
                            if (handleValues.Any(value => value != null && RedactionPolicy.IsProtectedIdentity(value)))
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "protectedArgument"));
                            var matches = ResolveCall(target.GetType(), key, values, handleValues);
                            if (matches.Length != 1)
                            {
                                if (!handleValues.Any(h => h != null)) throw Error(ErrorCodes.WriteDenied, Audit("denied", "notAllowlisted"));
                                throw Error(matches.Length == 0 ? ErrorCodes.MemberNotFound : ErrorCodes.MemberAmbiguous, Audit("failed", matches.Length == 0 ? "memberNotFound" : "memberAmbiguous"));
                            }
                            selected = matches[0];
                            resolvedKey = MethodKey(selected);
                            if (allowlist.Methods.Any(e => e.TypeFullName == typeName && e.MemberKey == resolvedKey)) authorization = "allowlist";
                            else if (selected.IsPublic && !selected.IsStatic && !selected.IsGenericMethod && selected.GetCustomAttributesData().Any(a => a.AttributeType.Name == "PureAttribute")) authorization = "pure";
                            else throw Error(ErrorCodes.WriteDenied, Audit("denied", "notAllowlisted"));
                        }
                        else
                        {
                            if (!allowlist.Properties.Any(e => e.TypeFullName == typeName && e.MemberName == name))
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "notAllowlisted"));
                            authorization = "allowlist";
                            var declarations = ReflectionCatalog.MostDerived(ReflectionCatalog.Get(target.GetType()).Where(d => d.Property != null && d.Name == name).ToArray());
                            var dependencies = target is DependencyObject dep ? DependencyCatalog.Discover(dep, _ => { }, false).Where(d => d.Property.Name == name && (!d.IsAttached && d.Descriptor?.IsAttached != true || d.HasLocalValue)).ToArray() : Array.Empty<DependencyEntry>();
                            if (declarations.Length > 1 || dependencies.Length > 1)
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "ambiguous"));
                            var declaration = declarations.FirstOrDefault();
                            var dependency = dependencies.FirstOrDefault();
                            if (declaration != null && dependency != null && (dependency.Descriptor == null || dependency.Descriptor.IsAttached || declaration.ValueType != dependency.Property.PropertyType || !declaration.DeclaringType.IsAssignableFrom(target.GetType()) || !dependency.Property.OwnerType.IsAssignableFrom(declaration.DeclaringType)))
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "ambiguous"));
                            var setter = declaration?.Property?.GetSetMethod(true);
                            if (dependency != null ? dependency.Property.ReadOnly : setter == null || !setter.IsPublic || setter.IsStatic || declaration!.Property!.GetIndexParameters().Length != 0)
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "notFound"));
                            if (key != declaration?.Key && key != dependency?.Key)
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "notAllowlisted"));
                            if (declaration != null && RedactionPolicy.IsPasswordIdentity(declaration.DeclaringType, name))
                                throw Error(ErrorCodes.WriteDenied, Audit("denied", "redacted"));
                            if (dependency != null && !dependency.Property.ReadOnly) resolvedKey = dependency.Key;
                        }
                        object? returned; Type declared;
                        try { returned = Perform(target, operation, resolvedKey, values, selected, handleValues, out declared); }
                        catch (ProtocolException e) { throw Error(e.Code, Audit(e.Code == ErrorCodes.WriteDenied ? "denied" : "failed", e.Code)); }
                        catch (Exception e)
                        {
                            var actual = e is TargetInvocationException invocation && invocation.InnerException != null ? invocation.InnerException : e;
                            throw Error(ErrorCodes.InternalError, Audit("failed", actual.GetType().Name));
                        }
                        var result = returned != null && RedactionPolicy.IsProtectedIdentity(returned)
                            ? new ValueDto { Status = "redacted", Kind = "unavailable", RedactionRule = "identity" }
                            : ValueSerializer.Serialize(returned, declared, registry, dispatcher);
                        return new WriteCallResult { Audit = Audit("performed"), Result = result };
                    }, timed.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException) when (!ct.IsCancellationRequested) { throw Error(ErrorCodes.Timeout, Audit("failed", "timeout")); }
                catch (ProtocolException e) when (e.Details == null || !e.Details.TryGet("audit", out _))
                { throw Error(e.Code, Audit("failed", DateTime.UtcNow >= end ? "timeout" : e.Code)); }
            }
        }

        internal async Task<WriteAudit> ExecuteAsync(Dispatcher dispatcher, object target, string operation, string key, IReadOnlyList<JsonNode> values, DateTime deadline, int timeoutMs, CancellationToken ct)
        {
            using (var registry = new ObjectRegistry("write", executor))
                return (await ExecuteWithResultAsync(dispatcher, target, operation, key, values, deadline, timeoutMs, ct, registry).ConfigureAwait(false)).Audit;
        }

        private static string MemberName(string key, string operation)
        {
            if (operation == "call") { int index = key.IndexOf('('); return index < 0 ? key : key.Substring(0, index); }
            var parts = key.Split('|'); return parts.Length > 3 ? parts[3] : key;
        }

        // Method keys are metadata names plus exact CLR parameter names, e.g. Refresh(System.Boolean,System.Int64).
        private static MethodInfo[] ResolveMethods(Type type, string key)
        {
            var matches = type.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic).Where(m => MethodKey(m) == key).ToArray();
            return matches.Where(candidate => !matches.Any(other => candidate != other && candidate.DeclaringType != other.DeclaringType && candidate.DeclaringType!.IsAssignableFrom(other.DeclaringType!))).ToArray();
        }
        private static object?[] ResolveHandles(IReadOnlyList<JsonNode> values, IObjectRegistry registry, Dispatcher dispatcher, ObjectRef? targetRef)
        {
            var result = new object?[values.Count];
            for (int i = 0; i < values.Count; i++)
            {
                if (!(values[i] is JsonObjectNode arg) || !arg.TryGet("handle", out var node)) continue;
                var reference = ObjectRef.FromJson(node);
                if (targetRef == null || reference.SessionId != targetRef.SessionId) throw new ProtocolException(ErrorCodes.SessionStale, "Session mismatch.");
                if (!registry.TryGet(reference.ObjectId, reference.Generation, out var value, out var actualDispatcher) || actualDispatcher != dispatcher || reference.DispatcherId != targetRef.DispatcherId)
                    throw new ProtocolException(ErrorCodes.ObjectStale, "Unknown or stale object handle.");
                result[i] = value;
            }
            return result;
        }
        private static MethodInfo[] ResolveCall(Type type, string key, IReadOnlyList<JsonNode> values, object?[] handles)
        {
            if (!handles.Any(h => h != null)) return ResolveMethods(type, key);
            int open = key.IndexOf('(');
            if (open < 1 || !key.EndsWith(")", StringComparison.Ordinal)) return Array.Empty<MethodInfo>();
            var candidates = type.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)
                .Where(m => m.Name == key.Substring(0, open) && m.GetParameters().Length == values.Count)
                .Where(m => {
                    var parameters = m.GetParameters(); var names = new string[values.Count];
                    for (int i = 0; i < names.Length; i++)
                    {
                        if (handles[i] == null) { names[i] = TypeName(parameters[i].ParameterType); continue; }
                        Type actual = handles[i]!.GetType();
                        var arg = (JsonObjectNode)values[i];
                        string name = arg.TryGet("type", out var explicitNode) && explicitNode is JsonStringNode explicitType ? explicitType.Value : TypeName(actual);
                        var declared = parameters[i].ParameterType;
                        Type? requested = actual;
                        if (name != TypeName(actual)) requested = actual.GetInterfaces().Concat(Ancestors(actual)).FirstOrDefault(t => TypeName(t) == name);
                        if (requested == null || !declared.IsAssignableFrom(requested)) return false;
                        names[i] = name;
                    }
                    return m.Name + "(" + string.Join(",", names) + ")" == key;
                }).ToArray();
            return candidates.Where(candidate => !candidates.Any(other => candidate != other && candidate.DeclaringType != other.DeclaringType && candidate.DeclaringType!.IsAssignableFrom(other.DeclaringType!))).ToArray();
        }
        private static IEnumerable<Type> Ancestors(Type type)
        {
            for (Type? current = type.BaseType; current != null; current = current.BaseType) yield return current;
        }
        private static string MethodKey(MethodInfo method) => method.Name + "(" + string.Join(",", method.GetParameters().Select(p => TypeName(p.ParameterType))) + ")";
        private static string TypeName(Type type) => Nullable.GetUnderlyingType(type) is Type inner ? "System.Nullable`1[" + (inner.FullName ?? inner.Name) + "]" : type.FullName ?? type.Name;
        private static object? Perform(object target, string operation, string key, IReadOnlyList<JsonNode> values, MethodInfo? selected, object?[]? handleValues, out Type declared)
        {
            declared = typeof(void);
            if (operation == "setProperty")
            {
                if (target is DependencyObject dependency)
                {
                    var dp = DependencyCatalog.Discover(dependency, _ => { }, false).FirstOrDefault(e => e.Key == key);
                    if (dp != null)
                    {
                        if (dp.Property.ReadOnly) throw Denied();
                        dependency.SetCurrentValue(dp.Property, InvokeScalarConverter.Scalar(values[0], dp.Property.PropertyType)); return null;
                    }
                }
                var declaration = ReflectionCatalog.Get(target.GetType()).FirstOrDefault(d => d.Key == key && d.Property != null);
                var property = declaration?.Property;
                var setter = property?.GetSetMethod(true);
                if (property == null || setter == null || !setter.IsPublic || setter.IsStatic || property.GetIndexParameters().Length != 0) throw Denied();
                if (RedactionPolicy.IsPasswordIdentity(declaration!.DeclaringType, declaration.Name)) throw Denied();
                property.SetValue(target, InvokeScalarConverter.Scalar(values[0], property.PropertyType), null); return null;
            }
            var method = selected ?? throw Denied(); var parameters = method.GetParameters();
            if (method.IsStatic || method.IsGenericMethod || parameters.Any(p => p.ParameterType.IsByRef || p.IsOut || p.IsDefined(typeof(ParamArrayAttribute), false))) throw Denied();
            if (parameters.Length != values.Count || values.Count > 16) throw Invalid();
            var args = new object[values.Count];
            for (int i = 0; i < args.Length; i++) args[i] = handleValues?[i] ?? InvokeScalarConverter.CallScalar(values[i], parameters[i].ParameterType)!;
            declared = method.ReturnType;
            return method.Invoke(target, args);
        }
        internal static object? CallScalar(JsonNode node, Type expected) => InvokeScalarConverter.CallScalar(node, expected);
        private static ProtocolException Denied() => new ProtocolException(ErrorCodes.WriteDenied, "Write denied.");
        private static ProtocolException Invalid() => new ProtocolException(ErrorCodes.InvalidParams, "Invalid scalar.");
        private static ProtocolException Error(string code, WriteAudit audit) { var details = new JsonObjectNode(); details.Add("audit", audit.ToJson()); return new ProtocolException(code, "Write failed.", details); }
    }
}
