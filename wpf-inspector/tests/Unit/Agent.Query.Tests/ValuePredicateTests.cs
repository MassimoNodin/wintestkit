using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Agent.Query;
using WinTestKit.Inspector.Protocol;
using PathSegment = WinTestKit.Inspector.Protocol.PathSegment;
using Xunit;

namespace WinTestKit.Inspector.Agent.Query.Tests
{
    [CollectionDefinition("Wpf windows", DisableParallelization = true)]
    public sealed class WpfWindowsCollection { }

    [Collection("Wpf windows")]
    public sealed class ValuePredicateTests
    {
        public enum Sample { First = 1, Second = 2 }
        public sealed class Model : Button
        {
            public string TextValue => "Hello\nWorld";
            public bool BoolValue => true;
            public int IntValue => 1;
            public double DoubleValue => 1.0;
            public Sample EnumValue => Sample.Second;
            public object? EmptyValue => null;
            public object BrokenValue => throw new InvalidOperationException();
            public Brush BrushValue => Brushes.Red;
            public string SecretValue => "not disclosed";
            public string LongValue => new string('a', 4000) + "!";
        }
        private class HiddenBaseButton : Button { public int HiddenValue => 1; }
        private sealed class HiddenButton : HiddenBaseButton { public new int HiddenValue => 2; }
        [Trait("Category", "Unit")]
        [Fact]
        public void QueryUsesMostDerivedMember()
        {
            WithPredicate((inspector, registry, context) =>
                Assert.True(PredicateFactory.Create(Equal("HiddenValue", JsonNumberNode.From(2)), inspector, registry).Matches(new HiddenButton(), context)));
        }
        private sealed class BareFieldButton : Button
        {
            public int FieldOnly = 7;
            public object ViewModel { get; } = new BareFieldModel();
        }
        private sealed class BareFieldModel { public int _x = 8; }

        [Trait("Category", "Unit")]
        [Fact]
        public void QueryReadsBareFieldsAtEachPathStep()
        {
            WithPredicate((inspector, registry, context) =>
            {
                var target = new BareFieldButton();
                Assert.True(PredicateFactory.Create(Equal("FieldOnly", JsonNumberNode.From(7)), inspector, registry).Matches(target, context));
                var nested = new Predicate { Kind = "equals", Path = new[] { Segment("ViewModel"), Segment("_x") }, Value = JsonNumberNode.From(8) };
                Assert.True(PredicateFactory.Create(nested, inspector, registry).Matches(target, context));
            });
        }

        private sealed class EmptyIdButton : Button
        {
            protected override AutomationPeer OnCreateAutomationPeer() => new EmptyIdPeer(this);
        }
        private sealed class EmptyIdPeer : ButtonAutomationPeer
        {
            internal EmptyIdPeer(Button owner) : base(owner) { }
            protected override string GetAutomationIdCore() => string.Empty;
        }
        private sealed class ProtectedButton : Button
        {
            protected override AutomationPeer OnCreateAutomationPeer() => new ProtectedPeer(this);
        }
        private sealed class ProtectedPeer : ButtonAutomationPeer
        {
            internal ProtectedPeer(Button owner) : base(owner) { }
            protected override bool IsPasswordCore() => true;
        }
        private static PathSegment Segment(string name, string kind = "property") => new PathSegment { Kind = kind, Name = name };
        private static Predicate Equal(string name, JsonNode value, string kind = "property") => new Predicate { Kind = "equals", Path = new[] { Segment(name, kind) }, Value = value };
        private static Predicate Regex(string name, string pattern, params string[] flags) => new Predicate { Kind = "regex", Path = new[] { Segment(name) }, Pattern = pattern, Flags = flags };
        private static void OnSta(Action action)
        {
            Exception? failure = null;
            var thread = new Thread(() => { try { action(); } catch (Exception error) { failure = error; } });
            thread.SetApartmentState(ApartmentState.STA); thread.Start(); thread.Join();
            if (failure != null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();
        }
        private static void WithPredicate(Action<ObjectInspector, ObjectRegistry, QueryPredicateContext> action)
        {
            OnSta(() =>
            {
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("values", executor))
                    action(new ObjectInspector(), registry, new QueryPredicateContext(DateTime.UtcNow.AddSeconds(60)));
            });
        }
        public sealed class LargeButton : Button
        {
            public string Group => "shared";
            public string Key { get; set; } = "";
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void LargeManagedQueriesComplete() => RunLargeManagedQueries(false);

        [Trait("Category", "Performance")]
        [Fact]
        public void LargeManagedQueriesMedian() => RunLargeManagedQueries(true);

        private static void RunLargeManagedQueries(bool measurePerformance)
        {
            OnSta(() =>
            {
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("large", executor))
                {
                    var panel = new StackPanel();
                    for (int i = 0; i < 1500; i++) panel.Children.Add(new LargeButton { Key = "Large " + i });
                    for (int i = 0; i < 3500; i++) panel.Children.Add(i % 2 == 0 ? (UIElement)new Border() : new TextBlock());
                    var window = new Window { Content = panel };
                    var handle = registry.Register(window, window.Dispatcher, TypeInfoBuilder.Build(window.GetType()));
                    foreach (bool typed in new[] { false, true })
                    {
                        var locator = new Locator
                        {
                            Scope = new Scope { Kind = "window", Handle = handle },
                            Tree = "logical", DepthMode = "tree",
                            Depth = 10,
                            Limit = 2,
                            Predicates = typed ? new[] { Equal("FullName", new JsonStringNode(typeof(LargeButton).FullName!), "type"), Equal("Key", new JsonStringNode("Large 1499")) } :
                                new[] { Equal("Group", new JsonStringNode("shared")), Equal("Key", new JsonStringNode("Large 1499")) }
                        };
                        var samples = new List<long>();
                        for (int iteration = 0; iteration < (measurePerformance ? 11 : 1); iteration++)
                        {
                            var watch = System.Diagnostics.Stopwatch.StartNew();
                            var task = new QueryEngine(executor, registry).FindAllAsync(locator, DateTime.UtcNow.AddSeconds(60), CancellationToken.None);
                            var frame = new DispatcherFrame(); task.ContinueWith(_ => frame.Continue = false, TaskScheduler.Default); Dispatcher.PushFrame(frame);
                            var result = task.GetAwaiter().GetResult();
                            if (iteration > 0) samples.Add(watch.ElapsedMilliseconds);
                            Assert.True(result.Complete); Assert.Single(result.Matches);
                        }
                        GC.KeepAlive(window);
                        if (!measurePerformance) continue;
                        samples.Sort();
                        Console.WriteLine("Large managed typed={0}: median={1} ms, p95={2} ms", typed, (samples[4] + samples[5]) / 2.0, samples[9]);
#if !NET48
                        Assert.True((samples[4] + samples[5]) / 2.0 <= 100);
#endif
                    }
                }
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void QueryAcrossProtectedElementsReadsIsVisible()
        {
            OnSta(() =>
            {
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("protected-query", executor))
                {
                    var panel = new StackPanel();
                    panel.Children.Add(new PasswordBox());
                    panel.Children.Add(new PeerlessElement());
                    var window = new Window { Content = panel };
                    // The first window of a process queues work of its own; the search would wait behind it.
                    window.Dispatcher.Invoke(DispatcherPriority.ContextIdle, new Action(() => { }));
                    var handle = registry.Register(window, window.Dispatcher, TypeInfoBuilder.Build(window.GetType()));
                    var locator = new Locator { Scope = new Scope { Kind = "window", Handle = handle }, Tree = "logical", DepthMode = "tree", Depth = 10, Limit = 20, Predicates = new[] { Equal("IsVisible", new JsonBoolNode(false)) } };
                    var task = new QueryEngine(executor, registry).FindAllAsync(locator, DateTime.UtcNow.AddSeconds(60), CancellationToken.None);
                    var frame = new DispatcherFrame(); task.ContinueWith(_ => frame.Continue = false, TaskScheduler.Default); Dispatcher.PushFrame(frame);
                    Assert.True(task.GetAwaiter().GetResult().Complete);
                    GC.KeepAlive(window);
                }
            });
        }

        private sealed class PeerlessElement : FrameworkElement { }

        [Trait("Category", "Unit")]
        [Fact]
        public void ProtectedPredicatesAllowSafeIdentityOnly()
        {
            WithPredicate((inspector, registry, context) =>
            {
                foreach (var target in new FrameworkElement[] { new PasswordBox(), new ProtectedButton() })
                {
                    bool Match(Predicate predicate) => PredicateFactory.Create(predicate, inspector, registry).Matches(target, context);
                    target.Width = 40; target.Height = 30;
                    foreach (string name in new[] { "Name", "IsVisible", "IsEnabled", "IsFocused", "IsKeyboardFocused", "IsKeyboardFocusWithin", "IsMouseOver", "IsHitTestVisible", "Visibility", "Opacity", "Width", "Height", "ActualWidth", "ActualHeight" })
                    {
                        ValueDto value = inspector.ReadPath(target, new[] { Segment(name) }, registry, target.Dispatcher, CancellationToken.None);
                        Assert.Equal("ok", value.Status);
                        Assert.NotNull(value.Scalar);
                        Assert.True(Match(Equal(name, value.Scalar!)));
                    }
                    Assert.True(Match(new Predicate { Kind = "assignableTo", FullName = typeof(FrameworkElement).FullName }));
                    var nested = new Predicate { Kind = "equals", Path = new[] { Segment("Name"), Segment("Length") }, Value = new JsonNumberNode("0") };
                    Assert.Equal(ErrorCodes.ValueUnreadable, Assert.Throws<ProtocolException>(() => Match(nested)).Code);
                    var restricted = new ObjectInspector(new[] { "Name" });
                    Assert.Equal(ErrorCodes.ValueUnreadable, Assert.Throws<ProtocolException>(() => PredicateFactory.Create(Equal("Name", new JsonStringNode("")), restricted, registry).Matches(target, context)).Code);
                    Assert.True(Match(Equal("FullName", new JsonStringNode(target.GetType().FullName!), "type")));
                    Assert.Equal(ErrorCodes.ValueUnreadable, Assert.Throws<ProtocolException>(() => Match(Equal("Tag", new JsonStringNode("x")))).Code);
                }
                var password = new PasswordBox();
                foreach (string name in new[] { "Password", "SecurePassword" })
                    Assert.Equal(ErrorCodes.ValueUnreadable, Assert.Throws<ProtocolException>(() => PredicateFactory.Create(Equal(name, new JsonStringNode("x")), inspector, registry).Matches(password, context)).Code);
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void ScalarEqualityAndRegexUseReaderValues()
        {
            WithPredicate((inspector, registry, context) =>
            {
                var model = new Model();
                bool Match(Predicate predicate) => PredicateFactory.Create(predicate, inspector, registry).Matches(model, context);
                Assert.True(Match(Equal("TextValue", new JsonStringNode("Hello\nWorld"))));
                Assert.True(Match(Equal("BoolValue", new JsonBoolNode(true))));
                Assert.True(Match(Equal("IntValue", new JsonNumberNode("1.0"))));
                Assert.True(Match(Equal("DoubleValue", new JsonNumberNode("1"))));
                Assert.True(Match(Equal("EnumValue", new JsonNumberNode("2"))));
                Assert.True(Match(Equal("EnumValue", new JsonStringNode("Second"))));
                Assert.False(Match(Equal("BoolValue", new JsonNumberNode("1"))));
                Assert.False(Match(Equal("IntValue", new JsonBoolNode(true))));
                Assert.False(Match(Equal("IntValue", new JsonStringNode("1"))));
                Assert.False(Match(Equal("EnumValue", new JsonNumberNode("2.0"))));
                Assert.True(Match(Regex("TextValue", "^world$", "ignoreCase", "multiline")));
                Assert.True(Match(Regex("TextValue", "Hello.World", "singleline")));
                Assert.True(Match(Regex("EnumValue", "^second$", "ignoreCase")));
                Assert.False(Match(Regex("IntValue", "1")));
                Assert.False(Match(Equal("EmptyValue", new JsonStringNode("anything"))));
                var nested = Equal("EmptyValue", new JsonStringNode("anything"));
                nested.Path = new[] { Segment("EmptyValue"), Segment("Name") };
                Assert.False(Match(nested));
                nested.Path = new[] { Segment("DataContext"), Segment("NoSuchMember") };
                model.DataContext = new object();
                Assert.False(Match(nested));
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void ErrorsAndRedactedPathsNeverLeakValues()
        {
            WithPredicate((inspector, registry, context) =>
            {
                var model = new Model();
                void Check(Predicate predicate, string status, bool hasPath, DependencyObject? target = null, ObjectInspector? reader = null)
                {
                    var error = Assert.Throws<ProtocolException>(() => PredicateFactory.Create(predicate, reader ?? inspector, registry).Matches(target ?? model, context));
                    Assert.Equal(ErrorCodes.ValueUnreadable, error.Code);
                    Assert.Equal(status, ((JsonStringNode)error.Details!.Get("status")).Value);
                    Assert.Equal(hasPath, error.Details.TryGet("path", out _));
                    Assert.DoesNotContain("not disclosed", error.Message);
                }
                Check(Equal("BrokenValue", new JsonStringNode("x")), "exception", true);
                Check(Equal("BrushValue", new JsonStringNode("x")), "unsupported", true);
                Check(Equal("SecretValue", new JsonStringNode("x")), "redacted", false);
                Check(Equal("Content", new JsonStringNode("x")), "redacted", true, new ProtectedButton());
                Check(Equal("TextValue", new JsonStringNode("x")), "redacted", false, reader: new ObjectInspector(new[] { "TextValue" }));
                var predicate = (ValuePredicate)PredicateFactory.Create(Equal("TextValue", new JsonStringNode("x")), inspector, registry);
                Assert.False(predicate.MatchesValue(new ValueDto { Status = "stale", Kind = "unavailable" }, context));
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void UiaPathsAndControlTypes()
        {
            WithPredicate((inspector, registry, context) =>
            {
                var button = new Button { Name = "Named", Content = "Caption" };
                bool Match(DependencyObject target, string name, string value) => PredicateFactory.Create(Equal(name, new JsonStringNode(value), "uia"), inspector, registry).Matches(target, context);
                Assert.True(Match(button, "automation_id", "Named"));
                AutomationProperties.SetAutomationId(button, "explicit");
                Assert.True(Match(button, "automation_id", "explicit"));
                Assert.False(Match(button, "automation_id", "Named"));
                Assert.True(Match(button, "class_name", "Button"));
                Assert.True(Match(button, "name", "Caption"));
                Assert.True(Match(button, "control_type", "Button"));
                var peerlessBorder = new Border { Name = "PeerlessName" };
                Assert.True(Match(peerlessBorder, "automation_id", "PeerlessName"));
                AutomationProperties.SetAutomationId(peerlessBorder, "PeerlessExplicit");
                Assert.True(Match(peerlessBorder, "automation_id", "PeerlessExplicit"));
                Assert.False(Match(peerlessBorder, "automation_id", "PeerlessName"));
                var content = new System.Windows.Documents.Run { Name = "ContentName" };
                Assert.True(Match(content, "automation_id", "ContentName"));
                AutomationProperties.SetAutomationId(content, "ContentExplicit");
                Assert.True(Match(content, "automation_id", "ContentExplicit"));
                Assert.False(Match(content, "automation_id", "ContentName"));
                var redactedPeerless = PredicateFactory.Create(Equal("automation_id", new JsonStringNode("BorderName"), "uia"), new ObjectInspector(new[] { "Name" }), registry);
                Assert.Equal(ErrorCodes.ValueUnreadable, Assert.Throws<ProtocolException>(() => redactedPeerless.Matches(new Border { Name = "BorderName" }, context)).Code);
                var emptyId = new EmptyIdButton { Name = "OnlyXName" };
                Assert.True(Match(emptyId, "automation_id", "OnlyXName"));
                Assert.False(Match(emptyId, "automation_id", "other"));
                var redactedName = PredicateFactory.Create(Equal("automation_id", new JsonStringNode("OnlyXName"), "uia"), new ObjectInspector(new[] { "Name" }), registry);
                Assert.Equal(ErrorCodes.ValueUnreadable, Assert.Throws<ProtocolException>(() => redactedName.Matches(emptyId, context)).Code);
                var emptyIdRegex = new Predicate { Kind = "regex", Path = new[] { Segment("automation_id", "uia") }, Pattern = "^OnlyXName$", Flags = Array.Empty<string>() };
                Assert.True(PredicateFactory.Create(emptyIdRegex, inspector, registry).Matches(emptyId, context));
                var border = new Border { Name = "BorderName" };
                Assert.True(Match(border, "automation_id", "BorderName"));
                Assert.False(Match(border, "class_name", "Border"));
                Assert.False(Match(border, "name", "anything"));
                Assert.False(Match(border, "control_type", "Custom"));
                Assert.False(PredicateFactory.Create(Equal("name", new JsonStringNode("x"), "uia"), new ObjectInspector(new[] { "name" }), registry).Matches(border, context));
                var uiaRegex = new Predicate { Kind = "regex", Path = new[] { Segment("name", "uia") }, Pattern = "^caption$", Flags = new[] { "ignoreCase" } };
                Assert.True(PredicateFactory.Create(uiaRegex, inspector, registry).Matches(button, context));
                Assert.True(Match(new Border(), "automation_id", ""));
                string[] names = { "Button", "Calendar", "CheckBox", "ComboBox", "Edit", "Hyperlink", "Image", "ListItem", "List", "Menu", "MenuBar", "MenuItem", "ProgressBar", "RadioButton", "ScrollBar", "Slider", "Spinner", "StatusBar", "Tab", "TabItem", "Text", "ToolBar", "ToolTip", "Tree", "TreeItem", "Custom", "Group", "Thumb", "DataGrid", "DataItem", "Document", "SplitButton", "Window", "Pane", "Header", "HeaderItem", "Table", "TitleBar", "Separator", "SemanticZoom", "AppBar" };
                Assert.All(Enum.GetValues(typeof(AutomationControlType)).Cast<AutomationControlType>(), type => Assert.Contains(ValuePredicate.ControlTypeName(type), names));
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void RegexTimeoutIsReported()
        {
            WithPredicate((inspector, registry, context) =>
            {
                var predicate = PredicateFactory.Create(Regex("LongValue", "(a+)+$"), inspector, registry);
                Assert.Equal(ErrorCodes.RegexTimeout, Assert.Throws<ProtocolException>(() => predicate.Matches(new Model(), context)).Code);
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void UiaClassNameUsesTheAutomationPeer()
        {
            WithPredicate((inspector, registry, context) =>
            {
                var model = new Model();
                Assert.True(PredicateFactory.Create(Equal("class_name", new JsonStringNode("Button"), "uia"), inspector, registry).Matches(model, context));
                Assert.False(PredicateFactory.Create(Equal("class_name", new JsonStringNode("Model"), "uia"), inspector, registry).Matches(model, context));
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void UiaMismatchSkipsManagedReadsEvenWhenListedSecond()
        {
            OnSta(() =>
            {
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("query", executor))
                {
                    var model = new Model();
                    ObjectRef handle = registry.Register(model, model.Dispatcher, TypeInfoBuilder.Build(model.GetType()));
                    var locator = new Locator
                    {
                        Scope = new Scope { Kind = "object", Handle = handle },
                        Tree = "logical", DepthMode = "tree",
                        Depth = 0,
                        Limit = 1,
                        Predicates = new[] { Equal("SecretValue", new JsonStringNode("x")), Equal("automation_id", new JsonStringNode("other"), "uia") }
                    };
                    var task = new QueryEngine(executor, registry).FindAllAsync(locator, DateTime.UtcNow.AddSeconds(60), CancellationToken.None);
                    var frame = new DispatcherFrame();
                    task.ContinueWith(_ => frame.Continue = false, TaskScheduler.Default);
                    Dispatcher.PushFrame(frame);
                    Assert.Empty(task.GetAwaiter().GetResult().Matches);
                    GC.KeepAlive(model);
                }
            });
        }
        [Trait("Category", "Unit")]
        [Fact]
        public void AnUnreadableValueIsANonMatchThatTheResultCounts()
        {
            OnSta(() =>
            {
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("query", executor))
                {
                    var model = new Model();
                    ObjectRef handle = registry.Register(model, model.Dispatcher, TypeInfoBuilder.Build(model.GetType()));
                    QueryFindAllResult Search(params Predicate[] predicates)
                    {
                        var locator = new Locator
                        {
                            Scope = new Scope { Kind = "object", Handle = handle },
                            Tree = "logical", DepthMode = "tree",
                            Depth = 0,
                            Limit = 1,
                            Predicates = predicates
                        };
                        var task = new QueryEngine(executor, registry).FindAllAsync(locator, DateTime.UtcNow.AddSeconds(60), CancellationToken.None);
                        var frame = new DispatcherFrame();
                        task.ContinueWith(_ => frame.Continue = false, TaskScheduler.Default);
                        Dispatcher.PushFrame(frame);
                        return task.GetAwaiter().GetResult();
                    }
                    // A redacted value is never compared: the candidate does not match and the reason is reported, not the value.
                    QueryFindAllResult unreadable = Search(Equal("SecretValue", new JsonStringNode("not disclosed")));
                    Assert.True(unreadable.Complete);
                    Assert.Empty(unreadable.Matches);
                    Assert.Equal(1, unreadable.Unreadable!.Count);
                    Assert.Equal(1, unreadable.Unreadable.Reasons["redacted"]);
                    Assert.DoesNotContain("not disclosed", Encoding.UTF8.GetString(StrictJson.Serialize(unreadable.ToJson())));
                    // A candidate stops at the first predicate that rejects it (cheapest first), so a mismatch that
                    // comes before the unreadable read is not reported as unreadable.
                    QueryFindAllResult mismatch = Search(Equal("TextValue", new JsonStringNode("mismatch")), Equal("SecretValue", new JsonStringNode("x")), Equal("Name", new JsonStringNode("y")));
                    Assert.Empty(mismatch.Matches);
                    Assert.Null(mismatch.Unreadable);
                    // An unreadable value of an element that would match otherwise still cannot make it match.
                    QueryFindAllResult broken = Search(Equal("BrokenValue", new JsonStringNode("x")));
                    Assert.Empty(broken.Matches);
                    Assert.Equal(1, broken.Unreadable!.Reasons["exception"]);
                    GC.KeepAlive(model);
                }
            });
        }
    }
}
