using System.Collections.Generic;
namespace WinTestKit.Inspector.Protocol
{
    public sealed class PointDto
    {
        public double X { get; set; } public double Y { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); o.Add("x",JsonNumberNode.From(X)); o.Add("y",JsonNumberNode.From(Y)); FromJson(o); return o; }
        public static PointDto FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"x","y"); return new PointDto { X = QueryHelpers.Number(o.Get("x")), Y = QueryHelpers.Number(o.Get("y")) }; }
    }
    public sealed class RectDto
    {
        public double X { get; set; } public double Y { get; set; } public double Width { get; set; } public double Height { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); o.Add("x",JsonNumberNode.From(X)); o.Add("y",JsonNumberNode.From(Y)); o.Add("width",JsonNumberNode.From(Width)); o.Add("height",JsonNumberNode.From(Height)); FromJson(o); return o; }
        public static RectDto FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"x","y","width","height"); var x = new RectDto { X = QueryHelpers.Number(o.Get("x")), Y = QueryHelpers.Number(o.Get("y")), Width = QueryHelpers.Number(o.Get("width")), Height = QueryHelpers.Number(o.Get("height")) }; if (x.Width < 0 || x.Height < 0) throw DtoHelpers.Invalid("Invalid bounds"); return x; }
    }
    public sealed class PartGeometry
    {
        public string Name { get; set; } = ""; public string Role { get; set; } = ""; public RectDto? Bounds { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); DtoHelpers.Add(o,"name",Name); DtoHelpers.Add(o,"role",Role); o.Add("bounds",(JsonNode?)Bounds?.ToJson() ?? JsonNullNode.Instance); FromJson(o); return o; }
        public static PartGeometry FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"name","role","bounds"); var b = o.Get("bounds"); var x = new PartGeometry { Name = DtoHelpers.Required(o,"name"), Role = DtoHelpers.Required(o,"role"), Bounds = b is JsonNullNode ? null : RectDto.FromJson(b) }; DtoHelpers.OneOf(x.Role,"expanderToggle","comboDropDown","scrollThumb","scrollDecrement","scrollIncrement","scrollTrack","treeItemExpander","gridColumnHeader","gridRowHeader","templatePart"); return x; }
    }
    public sealed class ElementState
    {
        public ObjectRef Handle { get; set; } = new ObjectRef(); public long? WindowHandle { get; set; } public long? HostedWindowHandle { get; set; } public RectDto? Bounds { get; set; } public RectDto? VisibleBounds { get; set; } public PointDto? ClickPoint { get; set; } public PointDto Dpi { get; set; } = new PointDto(); public bool Visible { get; set; } public bool Clipped { get; set; } public bool Offscreen { get; set; } public bool Enabled { get; set; } public bool Focused { get; set; } public bool IsKeyboardFocusable { get; set; } public IReadOnlyList<PartGeometry> Parts { get; set; } = new List<PartGeometry>(); public IReadOnlyList<int>? UiaRuntimeId { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); o.Add("handle",Handle.ToJson()); o.Add("windowHandle",WindowHandle.HasValue ? (JsonNode)JsonNumberNode.From(WindowHandle.Value) : JsonNullNode.Instance); if (HostedWindowHandle.HasValue) o.Add("hostedWindowHandle",JsonNumberNode.From(HostedWindowHandle.Value)); o.Add("bounds",(JsonNode?)Bounds?.ToJson() ?? JsonNullNode.Instance); o.Add("visibleBounds",(JsonNode?)VisibleBounds?.ToJson() ?? JsonNullNode.Instance); o.Add("clickPoint",(JsonNode?)ClickPoint?.ToJson() ?? JsonNullNode.Instance); o.Add("dpi",Dpi.ToJson()); o.Add("visible",new JsonBoolNode(Visible)); o.Add("clipped",new JsonBoolNode(Clipped)); o.Add("offscreen",new JsonBoolNode(Offscreen)); o.Add("enabled",new JsonBoolNode(Enabled)); o.Add("focused",new JsonBoolNode(Focused)); o.Add("isKeyboardFocusable",new JsonBoolNode(IsKeyboardFocusable)); var a = new JsonArrayNode(); foreach (var p in Parts) a.Add(p.ToJson()); o.Add("parts",a); if (UiaRuntimeId != null) o.Add("uiaRuntimeId",ResultHelpers.RuntimeId(UiaRuntimeId)); FromJson(o); return o; }
        public static ElementState FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"handle","windowHandle","hostedWindowHandle","bounds","visibleBounds","clickPoint","dpi","visible","clipped","offscreen","enabled","focused","isKeyboardFocusable","parts","uiaRuntimeId"); var w = o.Get("windowHandle"); var b = o.Get("bounds"); var vb = o.Get("visibleBounds"); var cp = o.Get("clickPoint"); var ps = new List<PartGeometry>(); foreach (var p in DtoHelpers.Array(o.Get("parts"),int.MaxValue).Items) ps.Add(PartGeometry.FromJson(p)); var x = new ElementState { Handle = ObjectRef.FromJson(o.Get("handle")), WindowHandle = w is JsonNullNode ? (long?)null : DtoHelpers.Integer(w,long.MinValue), HostedWindowHandle = o.TryGet("hostedWindowHandle",out var hw) && !(hw is JsonNullNode) ? DtoHelpers.Integer(hw,long.MinValue) : (long?)null, Bounds = b is JsonNullNode ? null : RectDto.FromJson(b), VisibleBounds = vb is JsonNullNode ? null : RectDto.FromJson(vb), ClickPoint = cp is JsonNullNode ? null : PointDto.FromJson(cp), Dpi = PointDto.FromJson(o.Get("dpi")), Visible = DtoHelpers.Boolean(o.Get("visible")), Clipped = DtoHelpers.Boolean(o.Get("clipped")), Offscreen = DtoHelpers.Boolean(o.Get("offscreen")), Enabled = DtoHelpers.Boolean(o.Get("enabled")), Focused = DtoHelpers.Boolean(o.Get("focused")), IsKeyboardFocusable = DtoHelpers.Boolean(o.Get("isKeyboardFocusable")), Parts = ps, UiaRuntimeId = o.TryGet("uiaRuntimeId",out var id) ? ResultHelpers.RuntimeId(id) : null }; if (x.Dpi.X <= 0 || x.Dpi.Y <= 0) throw DtoHelpers.Invalid("Invalid dpi"); return x; }
    }
    public sealed class StateGetResult
    {
        public ElementState State { get; set; } = new ElementState();
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); o.Add("state",State.ToJson()); FromJson(o); return o; }
        public static StateGetResult FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"state"); return new StateGetResult { State = ElementState.FromJson(o.Get("state")) }; }
    }
    public sealed class HitTestParams
    {
        public long NativeWindowHandle { get; set; } public PointDto Point { get; set; } = new PointDto(); public int TimeoutMs { get; set; } /// <summary>Null walks the hit path in the visual tree; "objects" in the object tree (template parts hidden, a hit on one snaps to its nearest visible ancestor).</summary>
        public bool IncludePath { get; set; } public string? Tree { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); o.Add("nativeWindowHandle",JsonNumberNode.From(NativeWindowHandle)); o.Add("point",Point.ToJson()); o.Add("timeoutMs",JsonNumberNode.From(TimeoutMs)); if (IncludePath) o.Add("includePath",new JsonBoolNode(true)); DtoHelpers.Add(o,"tree",Tree); FromJson(o); return o; }
        public static HitTestParams FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"nativeWindowHandle","point","timeoutMs","includePath","tree"); string? tree = null; if (o.TryGet("tree",out var t)) { tree = DtoHelpers.String(t); DtoHelpers.OneOf(tree,"objects"); } return new HitTestParams { NativeWindowHandle = DtoHelpers.Integer(o.Get("nativeWindowHandle"),long.MinValue), Point = PointDto.FromJson(o.Get("point")), TimeoutMs = (int)DtoHelpers.Integer(o.Get("timeoutMs"),1,2000), IncludePath = o.TryGet("includePath",out var p) && DtoHelpers.Boolean(p), Tree = tree }; }
    }
    public sealed class InnerElementDto
    {
        public string Type { get; set; } = ""; public string? Text { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); DtoHelpers.Add(o,"type",Type); DtoHelpers.Add(o,"text",Text); FromJson(o); return o; }
        public static InnerElementDto FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"type","text"); return new InnerElementDto { Type = DtoHelpers.Required(o,"type",1024), Text = DtoHelpers.Optional(o,"text",128,true) }; }
    }
    public sealed class HitTestResult
    {
        public ObjectRef Handle { get; set; } = new ObjectRef(); public IReadOnlyList<ManagedNodeDto>? Path { get; set; } public InnerElementDto? InnerElement { get; set; }
        public JsonObjectNode ToJson() { var o = new JsonObjectNode(); o.Add("handle",Handle.ToJson()); if (Path != null) { var a = new JsonArrayNode(); foreach (var node in Path) a.Add(node.ToJson()); o.Add("path",a); } if (InnerElement != null) o.Add("innerElement",InnerElement.ToJson()); FromJson(o); return o; }
        public static HitTestResult FromJson(JsonNode n) { var o = DtoHelpers.Object(n,"handle","path","innerElement"); var x = new HitTestResult { Handle = ObjectRef.FromJson(o.Get("handle")) }; if (o.TryGet("path",out var p)) { var a = new List<ManagedNodeDto>(); foreach (var node in DtoHelpers.Array(p,256).Items) a.Add(ManagedNodeDto.FromJson(node)); x.Path = a; } if (o.TryGet("innerElement",out var inner)) x.InnerElement = InnerElementDto.FromJson(inner); return x; }
    }
}
