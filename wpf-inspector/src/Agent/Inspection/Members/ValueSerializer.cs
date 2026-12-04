using System;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Contracts;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    internal static class ValueSerializer
    {
        internal static string? ErrorMessage(Exception exception)
        {
            if (exception is SecurityException) return null;
            // An application's own Message override is arbitrary code; the framework's (e.g. ArgumentException adding the parameter name) is trusted.
            Type? owner = exception.GetType().GetProperty(nameof(Exception.Message))?.GetMethod?.DeclaringType;
            if (owner == null || (owner != typeof(Exception) && !MethodCatalog.IsFrameworkAssembly(owner.Assembly.GetName().Name ?? string.Empty))) return null;
            string text;
            try { text = exception.Message; }
            catch (Exception) { return null; }
            var result = new StringBuilder();
            for (int index = 0; index < text.Length && result.Length < 512; index++)
            {
                char character = text[index];
                if (char.IsHighSurrogate(character) && index + 1 < text.Length && char.IsLowSurrogate(text[index + 1]))
                {
                    if (result.Length + 2 > 512) break;
                    result.Append(character).Append(text[++index]);
                }
                else if (character == '\r' || character == '\n' || character == '\t') result.Append(character);
                else if (char.IsSurrogate(character) || char.IsControl(character)) result.Append('\uFFFD');
                else result.Append(character);
            }
            return result.ToString();
        }
        internal static ValueDto Serialize(object? value, Type declared, IObjectRegistry registry, Dispatcher dispatcher)
        {
            string declaredName = Declaration.TypeName(declared);
            var result = new ValueDto { Status = ValueStatus.Ok, DeclaredType = declaredName, RuntimeType = value == null ? "" : Declaration.TypeName(value.GetType()) };
            if (value == null) { result.Kind = ValueKind.Null; result.Scalar = JsonNullNode.Instance; return result; }
            Type type = value.GetType();
            if (value is Exception || value is SecureString || value is SafeHandle || value is IntPtr || value is UIntPtr || value is System.Reflection.Pointer || type.IsPointer || type.Assembly == typeof(Dispatcher).Assembly && type.Namespace == typeof(Dispatcher).Namespace || Marshal.IsComObject(value))
            { result.Status = ValueStatus.Unsupported; result.Kind = ValueKind.Unavailable; return result; }
            if (value is Type described) return String(result, described.FullName ?? described.Name);
            if (value is string text) return String(result, text);
            if (value is char ch) return String(result, ch.ToString());
            if (value is bool boolean) { result.Kind = ValueKind.Boolean; result.Scalar = new JsonBoolNode(boolean); return result; }
            if (type.IsEnum)
            {
                result.Kind = ValueKind.Enum;
                result.Scalar = new JsonStringNode(FormatEnum(type, value));
                result.NumericValue = Convert.ToString(Convert.ChangeType(value, Enum.GetUnderlyingType(type), CultureInfo.InvariantCulture), CultureInfo.InvariantCulture);
                return result;
            }
            switch (Type.GetTypeCode(type))
            {
                case TypeCode.SByte: case TypeCode.Byte: case TypeCode.Int16: case TypeCode.UInt16: case TypeCode.Int32: case TypeCode.UInt32: case TypeCode.Int64: case TypeCode.UInt64:
                    string integer = Convert.ToString(value, CultureInfo.InvariantCulture)!;
                    decimal n = Convert.ToDecimal(value, CultureInfo.InvariantCulture);
                    result.Kind = ValueKind.Integer;
                    result.Scalar = n >= -9007199254740991m && n <= 9007199254740991m ? (JsonNode)new JsonNumberNode(integer) : new JsonStringNode(integer);
                    if (n < -9007199254740991m || n > 9007199254740991m) result.NumericValue = integer;
                    return result;
                case TypeCode.Decimal:
                    result.Kind = ValueKind.Number; string number = ((decimal)value).ToString(CultureInfo.InvariantCulture); result.Scalar = new JsonStringNode(number); result.NumericValue = number; return result;
                case TypeCode.Single: case TypeCode.Double:
                    double floating = Convert.ToDouble(value, CultureInfo.InvariantCulture); result.Kind = ValueKind.Number;
                    result.Scalar = double.IsNaN(floating) ? (JsonNode)new JsonStringNode("NaN") : double.IsPositiveInfinity(floating) ? new JsonStringNode("Infinity") : double.IsNegativeInfinity(floating) ? new JsonStringNode("-Infinity") : JsonNumberNode.From(floating); return result;
                case TypeCode.DateTime: return String(result, ((DateTime)value).ToString("O", CultureInfo.InvariantCulture));
            }
            if (value is DateTimeOffset offset) return String(result, offset.ToString("O", CultureInfo.InvariantCulture));
            if (value is TimeSpan span) return String(result, span.ToString("c", CultureInfo.InvariantCulture));
            if (value is Guid guid) return String(result, guid.ToString("D"));
            result.Kind = value is Array ? ValueKind.Array : ValueKind.Object;
            result.TypeInfo = TypeInfoBuilder.Build(type);
            result.Object = registry.Register(value, dispatcher, result.TypeInfo);
            if (value is Array array) { result.ArrayRank = array.Rank; result.ArrayLength = array.LongLength; }
            return result;
        }
        private static ulong Bits(object value, Type underlying)
        {
            if (underlying == typeof(sbyte)) return unchecked((byte)Convert.ToSByte(value, CultureInfo.InvariantCulture));
            if (underlying == typeof(short)) return unchecked((ushort)Convert.ToInt16(value, CultureInfo.InvariantCulture));
            if (underlying == typeof(int)) return unchecked((uint)Convert.ToInt32(value, CultureInfo.InvariantCulture));
            if (underlying == typeof(long)) return unchecked((ulong)Convert.ToInt64(value, CultureInfo.InvariantCulture));
            return Convert.ToUInt64(value, CultureInfo.InvariantCulture);
        }
        private static string FormatEnum(Type type, object value)
        {
            string current = Enum.Format(type, value, "G");
            if (type.IsDefined(typeof(FlagsAttribute), false) || Enum.IsDefined(type, value)) return current;
            Type underlying = Enum.GetUnderlyingType(type);
            ulong remaining = Bits(value, underlying);
            if (remaining == 0) return current;
            var names = new System.Collections.Generic.SortedDictionary<ulong, string>();
            foreach (var member in Enum.GetValues(type)) { ulong bit = Bits(member, underlying); if (bit != 0 && (bit & (bit - 1)) == 0 && !names.ContainsKey(bit)) names.Add(bit, Enum.GetName(type, member)!); }
            var parts = new System.Collections.Generic.List<string>();
            foreach (var pair in names) if ((remaining & pair.Key) != 0) { remaining &= ~pair.Key; parts.Add(pair.Value); }
            return remaining == 0 ? string.Join(", ", parts) : current;
        }
        private static ValueDto String(ValueDto result, string text)
        {
            for (int index = 0; index < text.Length; index++)
            {
                if (!char.IsSurrogate(text[index])) continue;
                if (char.IsHighSurrogate(text[index]) && index + 1 < text.Length && char.IsLowSurrogate(text[index + 1])) { index++; continue; }
                result.Status = ValueStatus.Unsupported;
                result.Kind = ValueKind.Unavailable;
                return result;
            }
            string prefix = ScalarText.Prefix(text, ProtocolLimits.MaxScalarChars, out int length);
            result.Kind = ValueKind.String; result.Scalar = new JsonStringNode(prefix);
            if (length > ProtocolLimits.MaxScalarChars) { result.Status = ValueStatus.Truncated; result.TruncatedAt = length; }
            return result;
        }
    }
}
