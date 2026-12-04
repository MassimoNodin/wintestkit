using System;
using System.Globalization;
using System.Linq;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Inspection.Members
{
    internal static class InvokeScalarConverter
    {
        private static string TypeName(Type type) => Nullable.GetUnderlyingType(type) is Type inner ? "System.Nullable`1[" + (inner.FullName ?? inner.Name) + "]" : type.FullName ?? type.Name;
        internal static object? CallScalar(JsonNode node, Type expected)
        {
            if (!(node is JsonObjectNode arg)) return Scalar(node, expected);
            if (arg.Members.Count != 2 || arg.Members.Any(item => item.Key != "type" && item.Key != "value" && item.Key != "enum" && item.Key != "null")) throw Invalid();
            if (!(arg.Get("type") is JsonStringNode type) || type.Value != TypeName(expected)) throw Invalid();
            if (arg.TryGet("null", out var nullNode))
            {
                if (!(nullNode is JsonBoolNode nil) || !nil.Value || (expected.IsValueType && Nullable.GetUnderlyingType(expected) == null)) throw Invalid();
                return null;
            }
            if (arg.TryGet("enum", out var enumNode))
            {
                if (!expected.IsEnum) throw Invalid();
                try
                {
                    object result;
                    if (enumNode is JsonStringNode name) result = System.Enum.Parse(expected, name.Value, false);
                    else if (enumNode is JsonNumberNode number && number.TryGetInt64(out long integer)) result = System.Enum.ToObject(expected, Convert.ChangeType(integer, System.Enum.GetUnderlyingType(expected), CultureInfo.InvariantCulture));
                    else throw Invalid();
                    if (!expected.IsDefined(typeof(FlagsAttribute), false) && !System.Enum.IsDefined(expected, result)) throw Invalid();
                    return result;
                }
                catch (ArgumentException) { throw Invalid(); }
                catch (OverflowException) { throw Invalid(); }
            }
            if (!arg.TryGet("value", out var value)) throw Invalid();
            if (expected == typeof(string) || expected == typeof(bool) || expected == typeof(long) || expected == typeof(double))
            {
                if (expected == typeof(double) && value is JsonNumberNode doubleNode && double.TryParse(doubleNode.RawText, NumberStyles.Float, CultureInfo.InvariantCulture, out double dbl) && !double.IsNaN(dbl) && !double.IsInfinity(dbl)) return dbl;
                return Scalar(value, expected);
            }
            if (expected == typeof(int) && value is JsonNumberNode intNode && intNode.TryGetInt64(out long whole) && whole >= int.MinValue && whole <= int.MaxValue) return (int)whole;
            if (expected == typeof(char) && value is JsonStringNode character && character.Value.Length == 1) return character.Value[0];
            if (expected == typeof(float) && value is JsonNumberNode floatNode && float.TryParse(floatNode.RawText, NumberStyles.Float, CultureInfo.InvariantCulture, out float single) && !float.IsNaN(single) && !float.IsInfinity(single)) return single;
            if (expected == typeof(decimal) && value is JsonStringNode text && decimal.TryParse(text.Value, NumberStyles.Float, CultureInfo.InvariantCulture, out decimal dec)) return dec;
            throw Invalid();
        }
        internal static object Scalar(JsonNode node, Type expected)
        {
            object value;
            if (node is JsonStringNode s) value = s.Value;
            else if (node is JsonBoolNode b) value = b.Value;
            else if (node is JsonNumberNode n && n.RawText.IndexOfAny(new[] { '.', 'e', 'E' }) < 0 && n.TryGetInt64(out long integer)) value = integer;
            else if (node is JsonNumberNode d && d.RawText.IndexOfAny(new[] { '.', 'e', 'E' }) >= 0 && double.TryParse(d.RawText, NumberStyles.Float, CultureInfo.InvariantCulture, out double number) && !double.IsNaN(number) && !double.IsInfinity(number)) value = number;
            else throw Invalid();
            if (value.GetType() != expected) throw Invalid();
            return value;
        }
        private static ProtocolException Invalid() => new ProtocolException(ErrorCodes.InvalidParams, "Invalid scalar.");
    }
}
