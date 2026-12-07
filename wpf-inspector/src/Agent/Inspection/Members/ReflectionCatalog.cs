using System;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Windows;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    // Only immutable reflection declarations are cached. Descriptor and dependency-property
    // discovery are deliberately per instance and must never enter this cache.
    internal static class ReflectionCatalog
    {
        private static readonly ConditionalWeakTable<Type, Declaration[]> Cache = new ConditionalWeakTable<Type, Declaration[]>();

        internal static Declaration[] Get(Type type) => Cache.GetValue(type, Build);

        private static Declaration[] Build(Type type)
        {
            var result = new List<Declaration>();
            var overrides = new Dictionary<MethodInfo, int>();
            for (Type? current = type; current != null; current = current.BaseType)
            {
                const BindingFlags flags = BindingFlags.DeclaredOnly | BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
                foreach (PropertyInfo property in current.GetProperties(flags))
                {
                    if (property.Name.Contains("<") || property.IsDefined(typeof(CompilerGeneratedAttribute), false)) continue;
                    MethodInfo? accessor = property.GetGetMethod(true) ?? property.GetSetMethod(true);
                    if (accessor != null && accessor.IsVirtual)
                    {
                        MethodInfo baseDefinition = accessor.GetBaseDefinition();
                        if (overrides.TryGetValue(baseDefinition, out int index))
                        {
                            Declaration effective = result[index];
                            var bases = new List<PropertyInfo>(effective.BaseProperties) { property };
                            result[index] = new Declaration(effective.Property!, bases.ToArray());
                            continue;
                        }
                        overrides.Add(baseDefinition, result.Count);
                    }
                    result.Add(new Declaration(property));
                }
                foreach (FieldInfo field in current.GetFields(flags))
                {
                    if ((field.Name.Contains("<") || field.IsDefined(typeof(CompilerGeneratedAttribute), false)) && BackingPropertyName(field.Name) == null) continue;
                    if (field.IsStatic && (field.FieldType == typeof(DependencyProperty) || field.FieldType == typeof(DependencyPropertyKey) || field.FieldType == typeof(RoutedEvent))) continue;
                    result.Add(new Declaration(field));
                }
            }
            var candidates = new List<PropertyInfo>();
            foreach (Type contract in type.GetInterfaces())
            {
                InterfaceMapping map;
                try { map = type.GetInterfaceMap(contract); } catch (Exception) { continue; }
                foreach (PropertyInfo property in contract.GetProperties())
                {
                    MethodInfo? getter = property.GetGetMethod();
                    if (getter == null || getter.IsStatic || property.GetIndexParameters().Length != 0) continue;
                    int index = Array.IndexOf(map.InterfaceMethods, getter);
                    if (index >= 0 && !map.TargetMethods[index].IsPublic) candidates.Add(property);
                }
            }
            foreach (PropertyInfo property in candidates)
            {
                if (result.Exists(d => d.Name == property.Name && !d.DeclaringType.IsInterface)) continue;
                result.Add(new Declaration(property));
            }
            return result.ToArray();
        }

        // Class declarations hide declarations on base classes. Declarations at the same
        // level (such as overloaded indexers), or unrelated interfaces, remain ambiguous.
        internal static Declaration[] MostDerived(Declaration[] declarations)
        {
            return Array.FindAll(declarations, candidate => !Array.Exists(declarations, other =>
                candidate != other && !candidate.DeclaringType.IsInterface && !other.DeclaringType.IsInterface &&
                candidate.DeclaringType != other.DeclaringType && candidate.DeclaringType.IsAssignableFrom(other.DeclaringType)));
        }

        internal static string? BackingPropertyName(string name)
        {
            const string suffix = ">k__BackingField";
            if (!name.StartsWith("<", StringComparison.Ordinal) || !name.EndsWith(suffix, StringComparison.Ordinal)) return null;
            string inner = name.Substring(1, name.Length - suffix.Length - 1);
            if (inner.Length == 0 || !(char.IsLetter(inner[0]) || inner[0] == '_' || char.GetUnicodeCategory(inner[0]) == System.Globalization.UnicodeCategory.LetterNumber)) return null;
            for (int i = 1; i < inner.Length; i++)
            {
                var category = char.GetUnicodeCategory(inner[i]);
                if (!(char.IsLetterOrDigit(inner[i]) || category == System.Globalization.UnicodeCategory.LetterNumber || category == System.Globalization.UnicodeCategory.ConnectorPunctuation || category == System.Globalization.UnicodeCategory.NonSpacingMark || category == System.Globalization.UnicodeCategory.SpacingCombiningMark || category == System.Globalization.UnicodeCategory.Format)) return null;
            }
            return inner;
        }
    }

    internal sealed class Declaration
    {
        internal Declaration(PropertyInfo property, PropertyInfo[]? baseProperties = null)
        {
            BaseProperties = Array.AsReadOnly(baseProperties ?? Array.Empty<PropertyInfo>());
            Property = property;
            DeclaringType = property.DeclaringType!;
            Name = property.Name;
            ValueType = property.PropertyType;
            var parameters = property.GetIndexParameters();
            var names = new string[parameters.Length];
            for (int i = 0; i < parameters.Length; i++) names[i] = TypeName(parameters[i].ParameterType);
            Key = "clrProperty|" + AssemblyName(DeclaringType) + "|" + TypeName(DeclaringType) + "|" + Name + "|" + string.Join(",", names);
        }
        internal Declaration(FieldInfo field)
        {
            BaseProperties = Array.Empty<PropertyInfo>();
            Field = field;
            DeclaringType = field.DeclaringType!;
            Name = field.Name;
            ValueType = field.FieldType;
            Key = "clrField|" + AssemblyName(DeclaringType) + "|" + TypeName(DeclaringType) + "|" + Name;
        }
        internal PropertyInfo? Property { get; }
        internal FieldInfo? Field { get; }
        internal IReadOnlyList<PropertyInfo> BaseProperties { get; }
        internal Type DeclaringType { get; }
        internal Type ValueType { get; }
        internal string Name { get; }
        internal string Key { get; }
        internal bool IsStatic => Field?.IsStatic ?? (Property?.GetGetMethod(true) ?? Property?.GetSetMethod(true))?.IsStatic == true;
        internal static string TypeName(Type type) => type.FullName ?? string.Empty;
        internal static string AssemblyName(Type type) => type.Assembly.GetName().Name ?? string.Empty;
        internal static bool Unsupported(Type type)
        {
            if (type.IsPointer || type.IsByRef || type == typeof(TypedReference) || type == typeof(ArgIterator) || type == typeof(RuntimeArgumentHandle)) return true;
#if NET48
            foreach (CustomAttributeData attribute in CustomAttributeData.GetCustomAttributes(type))
                if (attribute.AttributeType.FullName == "System.Runtime.CompilerServices.IsByRefLikeAttribute") return true;
            return false;
#else
            return type.IsByRefLike || type.IsFunctionPointer;
#endif
        }
    }
}
