using System;
using System.Linq;
using System.Collections.Generic;
using WinTestKit.Inspector.Agent.Contracts;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Agent.Writes;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace WinTestKit.Inspector.Agent.Writes.Tests
{
    [Trait("Category", "Unit")]
    public sealed class WriteEngineTests
    {
        public enum Choice { First = 1, Second = 2 }
        public sealed class Target
        {
            public string Text { get; set; } = "";
            public string ReadOnly => "";
            public int Calls;
            public void All(string s, bool b, long i, double d) { Calls++; Text = s; }
            public void Typed(int i, long l, float f, double d, decimal m, string s, bool b, Choice e, int? nullable) { Calls++; }
            [System.Diagnostics.Contracts.Pure] public string PureValue() => "pure-result";
            [System.Diagnostics.Contracts.Pure] public void PureGeneric<T>() { }
            public string ReturnText() => "result";
            public string Join(long kind, Derived column, Derived row) => kind + ":" + column.Text + ":" + row.Text;
            public Base Identity(Base value) => value;
            public string Reveal(object value) { Calls++; return value.ToString()!; }
            public string Pick(Base value) => "base";
            public string Pick(Derived value) => "derived";
            public int ReturnNumber() => 42;
            public void ReturnVoid() { }
            public object ReturnProtected() => new PasswordBox();
            public void Throw() { throw new InvalidOperationException("sensitive value"); }
            public string PrivateSetter { get; private set; } = "";
            public static string StaticProperty { get; set; } = "";
            public string CustomerMarker { get; set; } = "";
            public void Ref(ref long value) { }
            public void Out(out long value) { value = 0; }
            public void Params(params long[] value) { }
            public void Generic<T>() { }
            public static void Static() { }
            public string this[long index] { get => ""; set { } }
        }
        public sealed class ProtectedTarget : System.Windows.Controls.Button
        {
            [System.Diagnostics.Contracts.Pure] public string PureValue() => "secret";
            protected override System.Windows.Automation.Peers.AutomationPeer OnCreateAutomationPeer() => new PasswordPeer(this);
            private sealed class PasswordPeer : System.Windows.Automation.Peers.ButtonAutomationPeer
            {
                public PasswordPeer(ProtectedTarget owner) : base(owner) { }
                protected override bool IsPasswordCore() => true;
            }
        }
        public class Base { public string Text { get; set; } = ""; }
        public interface IText { string Text { get; set; } }
        public sealed class Derived : Base, IText { }
        public sealed class Hiding : Base { public new string Text { get; set; } = ""; }
        public sealed class Blocking
        {
            public readonly ManualResetEventSlim Entered = new ManualResetEventSlim();
            public readonly ManualResetEventSlim Release = new ManualResetEventSlim();
            public void Wait() { Entered.Set(); Release.Wait(); }
        }
        private sealed class CountingRegistry : IObjectRegistry
        {
            private readonly IObjectRegistry inner;
            internal int Registrations;
            internal CountingRegistry(IObjectRegistry inner) { this.inner = inner; }
            public ObjectRef Register(object target, Dispatcher dispatcher, TypeInfoDto type) { Registrations++; return inner.Register(target, dispatcher, type); }
            public bool TryGet(string id, long generation, out object target, out Dispatcher dispatcher) => inner.TryGet(id, generation, out target, out dispatcher);
            public ReleaseResult Release(IReadOnlyList<ReleaseItem> items) => inner.Release(items);
        }
        private sealed class Ui : IDisposable
        {
            private readonly Thread thread;
            internal Dispatcher Dispatcher { get; }
            internal Ui() { var ready = new TaskCompletionSource<Dispatcher>(); thread = new Thread(() => { ready.SetResult(Dispatcher.CurrentDispatcher); Dispatcher.Run(); }) { IsBackground = true }; thread.SetApartmentState(ApartmentState.STA); thread.Start(); Dispatcher = ready.Task.GetAwaiter().GetResult(); }
            public void Dispose() { Dispatcher.BeginInvokeShutdown(DispatcherPriority.Send); thread.Join(); }
        }
        private static string Key(string name) => ReflectionCatalog.Get(typeof(Target)).Single(d => d.Name == name && d.Property != null).Key;
        private static WriteEngine Engine(params string[] methods) => new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(Target).FullName!, "Text"), new PropertyAllowEntry(typeof(Target).FullName!, "ReadOnly") }, methods.Select(m => new AllowEntry(typeof(Target).FullName!, m))), Array.Empty<string>());
        private static async Task<WriteAudit> Run(Ui ui, WriteEngine engine, Target target, string op, string key, params JsonNode[] values)
        { await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task; return await engine.ExecuteAsync(ui.Dispatcher, target, op, key, values, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None); }
        private static WriteAudit Audit(ProtocolException error) => WriteAudit.FromJson(error.Details!.Get("audit"));

        [Fact]
        public async Task HandlesResolveForCallsAndReturnedObjects()
        {
            using (var ui = new Ui())
            using (var registry = new ObjectRegistry("test", new DispatcherExecutor()))
            using (var foreign = new ObjectRegistry("other", new DispatcherExecutor()))
            {
                var target = new Target(); var column = new Derived { Text = "column" }; var row = new Derived { Text = "row" };
                var info = new ObjectInspector(Array.Empty<string>()).DescribeType(typeof(Derived));
                var c = registry.Register(column, ui.Dispatcher, info); var r = registry.Register(row, ui.Dispatcher, info);
                var owner = registry.Register(target, ui.Dispatcher, new ObjectInspector(Array.Empty<string>()).DescribeType(typeof(Target)));
                JsonObjectNode Arg(ObjectRef reference, string? type = null) { var a = new JsonObjectNode(); a.Add("handle", reference.ToJson()); if (type != null) a.Add("type", new JsonStringNode(type)); return a; }
                string derived = typeof(Derived).FullName!; string parent = typeof(Base).FullName!;
                var engine = Engine("Join(System.Int64," + derived + "," + derived + ")", "Identity(" + parent + ")", "Pick(" + parent + ")", "Pick(" + derived + ")");
                Task<WriteCallResult> Call(string key, params JsonNode[] args) => engine.ExecuteWithResultAsync(ui.Dispatcher, target, "call", key, args, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None, registry, owner);
                var counting = new CountingRegistry(registry);
                var result = await engine.ExecuteWithResultAsync(ui.Dispatcher, target, "call", "Join(System.Int64," + derived + "," + derived + ")", new JsonNode[] { JsonNumberNode.From(1), Arg(c), Arg(r) }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None, counting, owner);
                Assert.Equal(0, counting.Registrations);
                Assert.Equal("1:column:row", ((JsonStringNode)result.Result.Scalar!).Value);
                var selected = await Call("Pick(" + parent + ")", Arg(c, parent));
                Assert.Equal("base", ((JsonStringNode)selected.Result.Scalar!).Value);
                var returned = await Call("Identity(" + derived + ")", Arg(c));
                Assert.NotNull(returned.Result.Object);
                Assert.True(registry.TryGet(returned.Result.Object!.ObjectId, returned.Result.Object.Generation, out var resolved, out _));
                Assert.Same(column, resolved);
                var read = await ui.Dispatcher.InvokeAsync(() => new ObjectInspector(Array.Empty<string>()).ReadPath(resolved, new[] { new PathSegment { Kind = "property", Name = "Text" } }, registry, ui.Dispatcher, CancellationToken.None)).Task;
                Assert.Equal("column", ((JsonStringNode)read.Scalar!).Value);
                var reused = await Call("Identity(" + derived + ")", Arg(returned.Result.Object));
                Assert.Equal(returned.Result.Object.ObjectId, reused.Result.Object!.ObjectId);
                var password = await ui.Dispatcher.InvokeAsync(() => new PasswordBox { Password = "private" }).Task;
                var protectedRef = registry.Register(password, ui.Dispatcher, new ObjectInspector(Array.Empty<string>()).DescribeType(typeof(PasswordBox)));
                var protectedEngine = Engine("Reveal(System.Object)");
                var protectedError = await Assert.ThrowsAsync<ProtocolException>(() => protectedEngine.ExecuteWithResultAsync(ui.Dispatcher, target, "call", "Reveal(System.Object)", new[] { Arg(protectedRef, "System.Object") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None, registry, owner));
                Assert.Equal(ErrorCodes.WriteDenied, protectedError.Code);
                Assert.Equal("protectedArgument", Audit(protectedError).Reason);
                Assert.Equal(0, target.Calls);

                Assert.Equal(ErrorCodes.MemberAmbiguous, (await Assert.ThrowsAsync<ProtocolException>(() => Call("Pick(" + derived + ")", Arg(c)))).Code);
                var wrong = registry.Register(new object(), ui.Dispatcher, new ObjectInspector(Array.Empty<string>()).DescribeType(typeof(object)));
                Assert.Equal(ErrorCodes.MemberNotFound, (await Assert.ThrowsAsync<ProtocolException>(() => Call("Identity(System.Object)", Arg(wrong)))).Code);
                var deniedEngine = Engine();
                var denied = await Assert.ThrowsAsync<ProtocolException>(() => deniedEngine.ExecuteWithResultAsync(ui.Dispatcher, target, "call", "Identity(" + derived + ")", new[] { Arg(c) }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None, registry, owner));
                Assert.Equal(ErrorCodes.WriteDenied, denied.Code);
                var other = foreign.Register(row, ui.Dispatcher, info);
                Assert.Equal(ErrorCodes.SessionStale, (await Assert.ThrowsAsync<ProtocolException>(() => Call("Identity(" + derived + ")", Arg(other)))).Code);
                var stale = ObjectRef.FromJson(c.ToJson()); stale.Generation++;
                Assert.Equal(ErrorCodes.ObjectStale, (await Assert.ThrowsAsync<ProtocolException>(() => Call("Identity(" + derived + ")", Arg(stale)))).Code);
            }
        }
        [Fact]
        public async Task LibraryCanCallAllowlistedProtectedAndPublicFrameworkMethods()
        {
            using (var ui = new Ui())
            {
                var button = await ui.Dispatcher.InvokeAsync(() => new Button());
                var allowlist = new WriteAllowlist(Array.Empty<PropertyAllowEntry>(), new[] { new AllowEntry(typeof(Button).FullName!, "OnClick()"), new AllowEntry(typeof(Button).FullName!, "UpdateLayout()") });
                var engine = new WriteEngine(new DispatcherExecutor(), allowlist, Array.Empty<string>());
                foreach (string key in new[] { "OnClick()", "UpdateLayout()" })
                    Assert.Equal("performed", (await engine.ExecuteAsync(ui.Dispatcher, button, "call", key, Array.Empty<JsonNode>(), DateTime.UtcNow.AddSeconds(10), 2000, CancellationToken.None)).Outcome);
            }
        }
        [Fact]
        public async Task PureCallsRequireNoAllowlist()
        {
            using (var ui = new Ui())
            using (var registry = new ObjectRegistry("test", new DispatcherExecutor()))
            {
                var target = new Target();
                var engine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(), Array.Empty<string>());
                var result = await engine.ExecuteWithResultAsync(ui.Dispatcher, target, "call", "PureValue()", Array.Empty<JsonNode>(), DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None, registry);
                Assert.Equal("pure", result.Audit.Authorization);
                Assert.Equal("pure-result", ((JsonStringNode)result.Result.Scalar!).Value);
                var denied = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "call", "ReturnText()"));
                Assert.Equal(ErrorCodes.WriteDenied, denied.Code);
                Assert.Null(Audit(denied).Authorization);
                var protectedTarget = await ui.Dispatcher.InvokeAsync(() => new ProtectedTarget());
                var protectedError = await Assert.ThrowsAsync<ProtocolException>(() => engine.ExecuteAsync(ui.Dispatcher, protectedTarget, "call", "PureValue()", Array.Empty<JsonNode>(), DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None));
                Assert.Equal(ErrorCodes.WriteDenied, protectedError.Code);
                Assert.Equal("protectedIdentity", Audit(protectedError).Reason);
                var generic = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "call", "PureGeneric()"));
                Assert.Equal(ErrorCodes.WriteDenied, generic.Code);
                Assert.Equal("allowlist", (await Run(ui, Engine("ReturnText()"), target, "call", "ReturnText()")).Authorization);
            }
        }
        [Fact]
        public async Task CallResultsUseReadEncodingAndProtectIdentities()
        {
            using (var ui = new Ui())
            using (var registry = new ObjectRegistry("test", new DispatcherExecutor()))
            {
                var target = new Target();
                var engine = Engine("ReturnText()", "ReturnNumber()", "ReturnVoid()", "ReturnProtected()");
                async Task<ValueDto> Call(string key) => (await engine.ExecuteWithResultAsync(ui.Dispatcher, target, "call", key, Array.Empty<JsonNode>(), DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None, registry)).Result;
                var text = await Call("ReturnText()"); Assert.Equal("string", text.Kind); Assert.Equal("result", ((JsonStringNode)text.Scalar!).Value);
                var number = await Call("ReturnNumber()"); Assert.Equal("integer", number.Kind); Assert.Equal("42", ((JsonNumberNode)number.Scalar!).RawText);
                Assert.Equal("null", (await Call("ReturnVoid()")).Kind);
                Assert.Equal("redacted", (await Call("ReturnProtected()")).Status);
            }
        }
        [Fact]
        public async Task WritesAndCallsUseExactScalarsAndNeverAuditValues()
        {
            using (var ui = new Ui())
            {
                var target = new Target(); var engine = Engine("All(System.String,System.Boolean,System.Int64,System.Double)");
                var audit = await Run(ui, engine, target, "setProperty", Key("Text"), new JsonStringNode("sensitive value"));
                Assert.Equal("performed", audit.Outcome);
                Assert.Equal("performed", (await Run(ui, engine, target, "call", "All(System.String,System.Boolean,System.Int64,System.Double)", new JsonStringNode("sensitive value"), new JsonBoolNode(true), new JsonNumberNode("3"), new JsonNumberNode("1.5"))).Outcome);
                Assert.Equal(1, target.Calls);
                Assert.DoesNotContain("sensitive value", System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(audit.ToJson())));
                var invalid = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "setProperty", Key("Text"), JsonNullNode.Instance));
                Assert.Equal(ErrorCodes.InvalidParams, invalid.Code); Assert.Equal("failed", Audit(invalid).Outcome);
                var denied = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "setProperty", Key("ReadOnly"), new JsonStringNode("x")));
                Assert.Equal(ErrorCodes.WriteDenied, denied.Code); Assert.Equal("denied", Audit(denied).Outcome);
            }
        }
        [Fact]
        public async Task TargetExceptionIsAuditedWithoutItsMessage()
        {
            using (var ui = new Ui())
            {
                var target = new Target(); var engine = Engine("Throw()");
                var error = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "call", "Throw()"));
                Assert.Equal("InvalidOperationException", Audit(error).Reason);
                Assert.DoesNotContain("sensitive value", System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(error.Details!)));
            }
        }
        [Fact]
        public async Task DependencyPropertyWriteUsesCatalogKey()
        {
            using (var ui = new Ui())
            {
                var box = await ui.Dispatcher.InvokeAsync(() => new TextBox()).Task;
                string key = await ui.Dispatcher.InvokeAsync(() => DependencyCatalog.Discover(box, _ => { }).Single(e => e.Property == TextBox.TextProperty).Key).Task;
                var engine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(TextBox).FullName!, "Text") }, Array.Empty<AllowEntry>()), Array.Empty<string>());
                await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task;
                var audit = await engine.ExecuteAsync(ui.Dispatcher, box, "setProperty", key, new JsonNode[] { new JsonStringNode("example") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None);
                Assert.Equal("performed", audit.Outcome);
                Assert.Equal("example", await ui.Dispatcher.InvokeAsync(() => box.Text).Task);
            }
        }
        [Fact]
        public async Task RedactionAndNonPublicSetterAreDenied()
        {
            using (var ui = new Ui())
            {
                var target = new Target();
                var allow = new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(Target).FullName!, "PrivateSetter"), new PropertyAllowEntry(typeof(Target).FullName!, "CustomerMarker") }, Array.Empty<AllowEntry>());
                var engine = new WriteEngine(new DispatcherExecutor(), allow, new[] { "CustomerMarker" });
                var redacted = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "setProperty", Key("CustomerMarker"), new JsonStringNode("x")));
                Assert.Equal(ErrorCodes.WriteDenied, redacted.Code); Assert.Equal("CustomerMarker", Audit(redacted).MemberKey);
                var denied = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "setProperty", Key("PrivateSetter"), new JsonStringNode("x")));
                Assert.Equal(ErrorCodes.WriteDenied, denied.Code);
            }
        }
        [Theory]
        [InlineData("Ref(System.Int64&)")]
        [InlineData("Out(System.Int64&)")]
        [InlineData("Params(System.Int64[])")]
        [InlineData("Generic()")]
        [InlineData("Static()")]
        public async Task UnsupportedMethodsAreDenied(string key)
        {
            using (var ui = new Ui())
            {
                var error = await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, Engine(key), new Target(), "call", key));
                Assert.Equal(ErrorCodes.WriteDenied, error.Code); Assert.Equal("denied", Audit(error).Outcome);
            }
        }
        [Fact]
        public async Task RuntimeTypeOverloadIndexerAndScalarTypesAreEnforced()
        {
            using (var ui = new Ui())
            {
                var inheritedKey = ReflectionCatalog.Get(typeof(Derived)).Single(d => d.Name == "Text" && d.Property != null).Key;
                var target = new Derived();
                await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task;
                foreach (var type in new[] { typeof(Base), typeof(IText) })
                {
                    var engine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(type.FullName!, "Text") }, Array.Empty<AllowEntry>()), Array.Empty<string>());
                    var e = await Assert.ThrowsAsync<ProtocolException>(() => engine.ExecuteAsync(ui.Dispatcher, target, "setProperty", inheritedKey, new JsonNode[] { new JsonStringNode("x") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None));
                    Assert.Equal(ErrorCodes.WriteDenied, e.Code);
                }
                var ordinary = new Target();
                var index = Key("Item");
                var allow = new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(Target).FullName!, "Item"), new PropertyAllowEntry(typeof(Target).FullName!, "Text") }, new[] { new AllowEntry(typeof(Target).FullName!, "All(System.String)") });
                var write = new WriteEngine(new DispatcherExecutor(), allow, Array.Empty<string>());
                Assert.Equal(ErrorCodes.WriteDenied, (await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, write, ordinary, "setProperty", index, new JsonStringNode("x")))).Code);
                Assert.Equal(ErrorCodes.InvalidParams, (await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, write, ordinary, "setProperty", Key("Text"), new JsonNumberNode("1")))).Code);
                Assert.Equal(ErrorCodes.WriteDenied, (await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, write, ordinary, "call", "All(System.String)", new JsonStringNode("x")))).Code);
                var staticKey = Key("Text").Replace("|Text|", "|StaticProperty|");
                var staticEngine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(Target).FullName!, "StaticProperty") }, Array.Empty<AllowEntry>()), Array.Empty<string>());
                Assert.Equal(ErrorCodes.WriteDenied, (await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, staticEngine, ordinary, "setProperty", staticKey, new JsonStringNode("x")))).Code);
            }
        }
        [Fact]
        public async Task InheritedAndHiddenNamesResolveAndMissingNamesAreDenied()
        {
            using (var ui = new Ui())
            {
                var target = new Derived();
                var key = ReflectionCatalog.Get(typeof(Derived)).Single(d => d.Name == "Text" && d.Property != null).Key;
                var allow = new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(Derived).FullName!, "Text"), new PropertyAllowEntry(typeof(Hiding).FullName!, "Text"), new PropertyAllowEntry(typeof(Derived).FullName!, "Missing") }, Array.Empty<AllowEntry>());
                var engine = new WriteEngine(new DispatcherExecutor(), allow, Array.Empty<string>());
                await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task;
                Assert.Equal("performed", (await engine.ExecuteAsync(ui.Dispatcher, target, "setProperty", key, new JsonNode[] { new JsonStringNode("ok") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None)).Outcome);
                Assert.Equal("ok", target.Text);
                var hiddenKey = ReflectionCatalog.Get(typeof(Hiding)).First(d => d.Name == "Text" && d.Property != null).Key;
                var hidden = new Hiding();
                Assert.Equal("performed", (await engine.ExecuteAsync(ui.Dispatcher, hidden, "setProperty", hiddenKey, new JsonNode[] { new JsonStringNode("x") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None)).Outcome);
                Assert.Equal("x", hidden.Text);
                var missing = await Assert.ThrowsAsync<ProtocolException>(() => engine.ExecuteAsync(ui.Dispatcher, target, "setProperty", "clrProperty|A|T|Missing|", new JsonNode[] { new JsonStringNode("x") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None));
                Assert.Equal("notFound", Audit(missing).Reason);
            }
        }
        [Fact]
        public void TypedCharacterArgumentsRequireOneCharacter()
        {
            JsonObjectNode Arg(string type, string field, JsonNode value) { var result = new JsonObjectNode(); result.Add("type", new JsonStringNode(type)); result.Add(field, value); return result; }
            Assert.Equal('x', WriteEngine.CallScalar(Arg("System.Char", "value", new JsonStringNode("x")), typeof(char)));
            Assert.Throws<ProtocolException>(() => WriteEngine.CallScalar(Arg("System.Char", "value", new JsonStringNode("")), typeof(char)));
            Assert.Throws<ProtocolException>(() => WriteEngine.CallScalar(Arg("System.Char", "value", new JsonStringNode("xy")), typeof(char)));
        }

        [Fact]
        public async Task TypedCallsValidateDeclaredTypesAndValues()
        {
            using (var ui = new Ui())
            {
                string enumName = typeof(Choice).FullName!;
                string key = "Typed(System.Int32,System.Int64,System.Single,System.Double,System.Decimal,System.String,System.Boolean," + enumName + ",System.Nullable`1[System.Int32])";
                var target = new Target(); var engine = Engine(key);
                JsonObjectNode Arg(string type, string field, JsonNode value) { var result = new JsonObjectNode(); result.Add("type", new JsonStringNode(type)); result.Add(field, value); return result; }
                JsonNode[] values = { Arg("System.Int32", "value", new JsonNumberNode("1")), Arg("System.Int64", "value", new JsonNumberNode("2")), Arg("System.Single", "value", new JsonNumberNode("1.5")), Arg("System.Double", "value", new JsonNumberNode("2.5")), Arg("System.Decimal", "value", new JsonStringNode("1.25")), Arg("System.String", "value", new JsonStringNode("hello")), Arg("System.Boolean", "value", new JsonBoolNode(true)), Arg(enumName, "enum", new JsonStringNode("Second")), Arg("System.Nullable`1[System.Int32]", "null", new JsonBoolNode(true)) };
                Assert.Equal("performed", (await Run(ui, engine, target, "call", key, values)).Outcome);
                values[0] = Arg("System.Int64", "value", new JsonNumberNode("1"));
                Assert.Equal(ErrorCodes.InvalidParams, (await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "call", key, values))).Code);
                values[0] = Arg("System.Int32", "value", new JsonNumberNode("1"));
                values[7] = Arg(enumName, "enum", new JsonNumberNode("3"));
                Assert.Equal(ErrorCodes.InvalidParams, (await Assert.ThrowsAsync<ProtocolException>(() => Run(ui, engine, target, "call", key, values))).Code);
            }
        }
        [Fact]
        public async Task WrapperAndDependencyKeysPreserveBinding()
        {
            using (var ui = new Ui())
            {
                var box = await ui.Dispatcher.InvokeAsync(() => { var item = new TextBox(); BindingOperations.SetBinding(item, TextBox.TextProperty, new Binding("Text") { Source = new Target { Text = "initial" }, Mode = BindingMode.OneWay }); return item; }).Task;
                var dpKey = await ui.Dispatcher.InvokeAsync(() => DependencyCatalog.Discover(box, _ => { }).Single(d => d.Property == TextBox.TextProperty).Key).Task;
                var clrKey = ReflectionCatalog.Get(typeof(TextBox)).Single(d => d.Name == "Text" && d.Property != null).Key;
                var engine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(TextBox).FullName!, "Text") }, Array.Empty<AllowEntry>()), Array.Empty<string>());
                await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task;
                foreach (var key in new[] { clrKey, dpKey })
                {
                    Assert.Equal("performed", (await engine.ExecuteAsync(ui.Dispatcher, box, "setProperty", key, new JsonNode[] { new JsonStringNode("changed") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None)).Outcome);
                    Assert.True(await ui.Dispatcher.InvokeAsync(() => BindingOperations.IsDataBound(box, TextBox.TextProperty)).Task);
                }
            }
        }
        [Fact]
        public async Task ProtectedIdentityIsDeniedWithIdentityRule()
        {
            using (var ui = new Ui())
            {
                var element = await ui.Dispatcher.InvokeAsync(() => new PasswordBox()).Task;
                var key = ReflectionCatalog.Get(typeof(PasswordBox)).Single(d => d.Name == "Width" && d.Property != null).Key;
                var engine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(FrameworkElement).FullName!, "Width") }, Array.Empty<AllowEntry>()), Array.Empty<string>());
                await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task;
                var error = await Assert.ThrowsAsync<ProtocolException>(() => engine.ExecuteAsync(ui.Dispatcher, element, "setProperty", key, new JsonNode[] { new JsonNumberNode("12.5") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None));
                Assert.Equal(ErrorCodes.WriteDenied, error.Code);
                Assert.Equal("identity", Audit(error).MemberKey);
                Assert.Equal("protectedIdentity", Audit(error).Reason);
            }
        }
        [Fact]
        public async Task PasswordAndDeadlineDoNotExposeValues()
        {
            using (var ui = new Ui())
            {
                var box = await ui.Dispatcher.InvokeAsync(() => new PasswordBox()).Task;
                var key = ReflectionCatalog.Get(typeof(PasswordBox)).Single(d => d.Name == "Password" && d.Property != null).Key;
                var engine = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(new[] { new PropertyAllowEntry(typeof(PasswordBox).FullName!, "Password") }, Array.Empty<AllowEntry>()), Array.Empty<string>());
                await ui.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle).Task;
                var denied = await Assert.ThrowsAsync<ProtocolException>(() => engine.ExecuteAsync(ui.Dispatcher, box, "setProperty", key, new JsonNode[] { new JsonStringNode("private") }, DateTime.UtcNow.AddSeconds(60), 2000, CancellationToken.None));
                Assert.Equal(ErrorCodes.WriteDenied, denied.Code); Assert.Equal("password", Audit(denied).MemberKey);
                var target = new Blocking(); var slow = new WriteEngine(new DispatcherExecutor(), new WriteAllowlist(Array.Empty<PropertyAllowEntry>(), new[] { new AllowEntry(typeof(Blocking).FullName!, "Wait()") }), Array.Empty<string>());
                try
                {
                    var task = slow.ExecuteAsync(ui.Dispatcher, target, "call", "Wait()", Array.Empty<JsonNode>(), DateTime.UtcNow.AddSeconds(60), 100, CancellationToken.None);
                    Assert.True(target.Entered.Wait(3000));
                    var elapsed = System.Diagnostics.Stopwatch.StartNew();
                    var error = await Assert.ThrowsAsync<ProtocolException>(() => task);
                    Assert.True(elapsed.Elapsed < TimeSpan.FromSeconds(1));
                    Assert.Equal("failed", Audit(error).Outcome); Assert.Equal("timeout", Audit(error).Reason);
                }
                finally { target.Release.Set(); }
            }
        }
    }
}
