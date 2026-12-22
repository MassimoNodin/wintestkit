using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Agent.Query;
using WinTestKit.Inspector.Protocol;
using Xunit;
using PathSegment = WinTestKit.Inspector.Protocol.PathSegment;

namespace WinTestKit.Inspector.Agent.Query.Tests
{
    /// <summary>What a traversal shares between elements must give the answers it would give without sharing, at a cost that does not grow per element.</summary>
    [Collection("Wpf windows")]
    public sealed class TraversalCacheTests
    {
        private static void OnSta(Action action)
        {
            Exception? failure = null;
            var thread = new Thread(() => { try { action(); } catch (Exception error) { failure = error; } });
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
            thread.Join();
            if (failure != null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();
        }

        private static T Pump<T>(Task<T> task)
        {
            var frame = new DispatcherFrame();
            task.ContinueWith(_ => frame.Continue = false, TaskScheduler.Default);
            Dispatcher.PushFrame(frame);
            return task.GetAwaiter().GetResult();
        }

        private static void Layout(FrameworkElement element)
        {
            element.ApplyTemplate();
            element.Measure(new Size(400, 400));
            element.Arrange(new Rect(0, 0, 400, 400));
        }

        // An items control makes its containers once a window shows it.
        private static void InWindow(FrameworkElement element, Action check)
        {
            VirtualizingPanel.SetIsVirtualizing(element, false);
            var window = new Window { Content = element, Width = 300, Height = 300, ShowActivated = false, ShowInTaskbar = false };
            window.Show();
            try { window.UpdateLayout(); check(); }
            finally { window.Close(); }
        }

        private static IEnumerable<DependencyObject> Visual(DependencyObject root)
        {
            yield return root;
            for (int index = 0; index < VisualTreeHelper.GetChildrenCount(root); index++)
                foreach (DependencyObject descendant in Visual(VisualTreeHelper.GetChild(root, index))) yield return descendant;
        }

        private static Predicate Equal(string kind, string name, string value) =>
            new Predicate { Kind = "equals", Path = new[] { new PathSegment { Kind = kind, Name = name } }, Value = new JsonStringNode(value) };

        private static Locator Under(ObjectRegistry registry, DependencyObject root, string tree, params Predicate[] predicates) => new Locator
        {
            Scope = new Scope { Kind = "object", Handle = registry.Register(root, root.Dispatcher, TypeInfoBuilder.Build(root.GetType())) },
            Tree = tree, DepthMode = "tree", Depth = 256, Limit = 200, Predicates = predicates
        };

        private sealed class EqualItem
        {
            private readonly string text;
            internal EqualItem(string text) { this.text = text; }
            public override string ToString() => text;
            public override bool Equals(object? other) => other is EqualItem;
            public override int GetHashCode() => 1;
        }

        public static IEnumerable<object[]> Lists() => new[]
        {
            new object[] { "plain" }, new object[] { "equal" }, new object[] { "duplicates" }, new object[] { "containers" }
        };

        private static object Item(string kind, int index)
        {
            switch (kind)
            {
                case "equal": return new EqualItem("item " + index);
                case "duplicates": return "item " + index % 3;
                case "containers": return new ListBoxItem { Content = "item " + index };
                default: return "item " + index;
            }
        }

        [Trait("Category", "Unit")]
        [Theory]
        [MemberData(nameof(Lists))]
        public void AnItemGetsThePeerASearchOfItsListFinds(string kind)
        {
            OnSta(() =>
            {
                var list = new ListBox();
                for (int index = 0; index < 12; index++) list.Items.Add(Item(kind, index));
                InWindow(list, () =>
                {
                    var cache = new ObjectTreeCache();
                    DependencyObject[] elements = Visual(list).ToArray();
                    Assert.Equal(12, elements.OfType<ListBoxItem>().Count());
                    foreach (DependencyObject element in elements)
                    {
                        AutomationPeer? expected = PeerIdentity.GetPeer(element);
                        Assert.Same(expected, PeerIdentity.GetPeer(element, cache));
                        Assert.Same(expected, cache.Peer(element));
                        // The second answer comes from the cache.
                        Assert.Same(expected, cache.Peer(element));
                    }
                });
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void ANestedTreeItemGetsThePeerASearchOfItsTreeFinds()
        {
            OnSta(() =>
            {
                var tree = new TreeView();
                for (int outer = 0; outer < 3; outer++)
                {
                    var parent = new TreeViewItem { Header = "group " + outer, IsExpanded = true };
                    for (int inner = 0; inner < 3; inner++) parent.Items.Add(new TreeViewItem { Header = "leaf " + inner });
                    tree.Items.Add(parent);
                }
                InWindow(tree, () =>
                {
                    var cache = new ObjectTreeCache();
                    TreeViewItem[] items = Visual(tree).OfType<TreeViewItem>().ToArray();
                    Assert.Equal(12, items.Length);
                    foreach (TreeViewItem item in items) Assert.Same(PeerIdentity.GetPeer(item), cache.Peer(item));
                });
            });
        }

        private static DependencyObject Nested(int levels, UIElement innermost)
        {
            UIElement current = innermost;
            for (int level = 0; level < levels; level++) current = new Border { Child = current };
            return current;
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void SharedPasswordAnswersAreTheOnesEachElementGetsAlone()
        {
            OnSta(() =>
            {
                var inner = new FrameworkElementFactory(typeof(Border));
                inner.AppendChild(new FrameworkElementFactory(typeof(TextBlock)));
                var password = new PasswordBox { Template = new ControlTemplate(typeof(PasswordBox)) { VisualTree = inner } };
                var open = new TextBox { Text = "open" };
                var root = new StackPanel();
                root.Children.Add(open);
                root.Children.Add((UIElement)Nested(40, password));
                root.Children.Add((UIElement)Nested(40, new Button { Content = "after" }));
                Layout(root);
                Layout(password);
                DependencyObject[] elements = Visual(root).ToArray();
                Assert.Contains(elements, element => !(element is PasswordBox) && RedactionPolicy.IsProtectedIdentity(element));
                // In any order: from the root down as a traversal goes, and from the leaves up.
                foreach (DependencyObject[] order in new[] { elements, elements.Reverse().ToArray() })
                {
                    var cache = new ObjectTreeCache();
                    foreach (DependencyObject element in order)
                        Assert.Equal(RedactionPolicy.IsProtectedIdentity(element), RedactionPolicy.IsProtectedIdentity(element, cache));
                }
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void AnElementBelowAPasswordBoxStaysProtectedHoweverDeepItIs()
        {
            OnSta(() =>
            {
                var leaf = new TextBlock { Text = "typed" };
                var template = new ControlTemplate(typeof(PasswordBox)) { VisualTree = new FrameworkElementFactory(typeof(Border)) };
                var password = new PasswordBox { Template = template };
                Layout(password);
                ((Border)VisualTreeHelper.GetChild(password, 0)).Child = (UIElement)Nested(400, leaf);
                var cache = new ObjectTreeCache();
                // The traversal passes every element on the way down.
                foreach (DependencyObject element in Visual(password)) Assert.True(RedactionPolicy.IsProtectedIdentity(element, cache));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void NothingIsRememberedOnceTheCacheIsCleared()
        {
            OnSta(() =>
            {
                var list = new ListBox();
                list.Items.Add("first");
                InWindow(list, () =>
                {
                    var cache = new ObjectTreeCache();
                    var item = (ListBoxItem)list.ItemContainerGenerator.ContainerFromIndex(0);
                    Assert.Same(PeerIdentity.GetPeer(item), cache.Peer(item));
                    Assert.False(RedactionPolicy.IsProtectedIdentity(item, cache));
                    Assert.NotEmpty(cache.PasswordParts);
                    list.Items.Insert(0, "earlier");
                    list.UpdateLayout();
                    cache.Clear();
                    Assert.Empty(cache.PasswordParts);
                    var earlier = (ListBoxItem)list.ItemContainerGenerator.ContainerFromIndex(0);
                    Assert.Equal("earlier", cache.Peer(earlier)!.GetName());
                });
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void EveryKindOfPredicateFindsTheItemsOfALongList()
        {
            OnSta(() =>
            {
                var list = new ListBox();
                for (int index = 0; index < 300; index++)
                {
                    var box = new TextBlock { Text = "text " + index, Name = "Box" + index };
                    System.Windows.Automation.AutomationProperties.SetAutomationId(box, "id-" + index);
                    list.Items.Add(new ListBoxItem { Content = box, Name = "Row" + index });
                }
                InWindow(list, () =>
                {
                    var executor = new DispatcherExecutor();
                    using (var registry = new ObjectRegistry("long", executor))
                    {
                        var engine = new QueryEngine(executor, registry);
                        object? Only(string tree, params Predicate[] predicates)
                        {
                            QueryFindAllResult found = Pump(engine.FindAllAsync(Under(registry, list, tree, predicates), DateTime.UtcNow.AddSeconds(60), 2000, null, CancellationToken.None));
                            ObjectRef match = Assert.Single(found.Matches);
                            Assert.True(found.Complete);
                            Assert.True(registry.TryGet(match.ObjectId, match.Generation, out object target, out _));
                            return target;
                        }
                        foreach (int index in new[] { 0, 150, 299 })
                        {
                            var row = (ListBoxItem)list.Items[index];
                            Assert.Same(row, Only("visual", Equal("property", "Name", "Row" + index)));
                            Assert.Same(row.Content, Only("visual", Equal("uia", "automation_id", "id-" + index)));
                            Assert.Same(row.Content, Only("objects", Equal("object", "Text", "text " + index), Equal("type", "Name", "TextBlock")));
                            Assert.Same(row, Only("objects", new Predicate { Kind = "equals", Path = new[] { new PathSegment { Kind = "object", Name = "Ordinal" } }, Value = JsonNumberNode.From(index + 1) }, Equal("type", "Name", "ListBoxItem")));
                        }
                        GC.KeepAlive(list);
                    }
                });
            });
        }

        private sealed class ComparedItem
        {
            internal static int Comparisons;
            public override bool Equals(object? other) { Comparisons++; return ReferenceEquals(this, other); }
            public override int GetHashCode() => System.Runtime.CompilerServices.RuntimeHelpers.GetHashCode(this);
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void SearchingAListComparesItsItemsAConstantNumberOfTimesEach()
        {
            OnSta(() =>
            {
                double Each(int count)
                {
                    var list = new ListBox();
                    for (int index = 0; index < count; index++) list.Items.Add(new ComparedItem());
                    InWindow(list, () =>
                    {
                        DependencyObject[] elements = Visual(list).ToArray();
                        Assert.Equal(count, elements.OfType<ListBoxItem>().Count());
                        var cache = new ObjectTreeCache();
                        ComparedItem.Comparisons = 0;
                        foreach (DependencyObject element in elements) cache.Peer(element);
                    });
                    return (double)ComparedItem.Comparisons / count;
                }
                double small = Each(50), large = Each(800);
                // One search per item compares half the list with each: 25 against 400.
                Assert.InRange(large, 0, Math.Max(small * 2, 8));
            });
        }

        private sealed class SlowButton : Button
        {
            protected override AutomationPeer OnCreateAutomationPeer() => new SlowPeer(this);
        }

        private sealed class SlowPeer : ButtonAutomationPeer
        {
            internal SlowPeer(Button owner) : base(owner) { }
            protected override string GetAutomationIdCore() { Thread.Sleep(5); return "slow"; }
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void ALongSearchLetsTheApplicationWorkInBetween()
        {
            OnSta(() =>
            {
                var panel = new StackPanel();
                for (int index = 0; index < 40; index++) panel.Children.Add(new SlowButton());
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("yield", executor))
                {
                    var engine = new QueryEngine(executor, registry);
                    int turns = 0;
                    bool searching = true;
                    // The application's own work, queued again each time it has run.
                    void Turn() { turns++; if (searching) panel.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(Turn)); }
                    Task<QueryFindAllResult> search = engine.FindAllAsync(Under(registry, panel, "logical", Equal("uia", "automation_id", "other")), DateTime.UtcNow.AddSeconds(60), 2000, null, CancellationToken.None);
                    panel.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(Turn));
                    QueryFindAllResult result = Pump(search);
                    searching = false;
                    Assert.True(result.Complete);
                    Assert.Empty(result.Matches);
                    // 200 ms of reading in slices of 10 ms.
                    Assert.True(turns >= 5, "turns: " + turns);
                    GC.KeepAlive(panel);
                }
            });
        }
    }
}
