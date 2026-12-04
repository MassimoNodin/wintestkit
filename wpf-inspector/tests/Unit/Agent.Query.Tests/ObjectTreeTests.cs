#if !NET48
#pragma warning disable CS0436
#endif
using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Data;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Agent.Query;
using WinTestKit.Inspector.Protocol;
using Xunit;
using PathSegment = WinTestKit.Inspector.Protocol.PathSegment;

namespace WinTestKit.Inspector.Agent.Query.Tests
{
    [Collection("Wpf windows")]
    public sealed class ObjectTreeTests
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

        private sealed class Labelled { public override string ToString() => "label"; }
        private sealed class Bare { }
        private sealed class Throws { public override string ToString() => throw new InvalidOperationException("boom"); }
        private sealed class ApiKeyHolder { public override string ToString() => "key-text"; }
        private sealed class ApiKeyBare { }

        // A control template of a border around one presenter, the way most controls are styled.
        private static ControlTemplate Chrome(Type control, Type presenter)
        {
            var border = new FrameworkElementFactory(typeof(Border));
            border.AppendChild(new FrameworkElementFactory(presenter));
            return new ControlTemplate(control) { VisualTree = border };
        }

        private static void Layout(FrameworkElement element)
        {
            element.ApplyTemplate();
            element.Measure(new Size(400, 400));
            element.Arrange(new Rect(0, 0, 400, 400));
        }

        private static IEnumerable<DependencyObject> Visual(DependencyObject root)
        {
            for (int index = 0; index < VisualTreeHelper.GetChildrenCount(root); index++)
            {
                DependencyObject child = VisualTreeHelper.GetChild(root, index);
                yield return child;
                foreach (DependencyObject descendant in Visual(child)) yield return descendant;
            }
        }

        private static ValueDto Value(object root, string name = "Text", RedactionPolicy? policy = null, CancellationToken token = default(CancellationToken))
        {
            using (var registry = new ObjectRegistry("text", new DispatcherExecutor()))
                return ObjectTreeValues.Read(root, name, policy ?? new RedactionPolicy(new string[0]), registry, Dispatcher.CurrentDispatcher, token, null);
        }

        private static string Text(object root, RedactionPolicy? policy = null)
        {
            ValueDto value = Value(root, "Text", policy);
            Assert.Equal("ok", value.Status);
            return ((JsonStringNode)value.Scalar!).Value;
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void ItemTextsAndSelectedIndicesAreBoundedAndRedacted()
        {
            OnSta(() =>
            {
                var list = new ListBox { SelectionMode = SelectionMode.Multiple };
                list.Items.Add("plain"); list.Items.Add(new Labelled()); list.Items.Add(new Bare());
                list.SelectedItems.Add(list.Items[1]);
                Assert.Equal("0\ncGxhaW4=\nbGFiZWw=\n", ((JsonStringNode)Value(list, "ItemTexts").Scalar!).Value);
                Assert.Equal("1", ((JsonStringNode)Value(list, "SelectedIndices").Scalar!).Value);
                Assert.Equal("redacted", Value(list, "ItemTexts", new RedactionPolicy(new[] { "Text" })).Status);
                for (int i = 0; i < 998; i++) list.Items.Add("x");
                Assert.StartsWith("1\n", ((JsonStringNode)Value(list, "ItemTexts").Scalar!).Value);
            });
        }

        private sealed class GridItem { public string Title { get; set; } = "bound"; }
        private static ValueDto Indexed(object root, string name, params string[] indices)
        {
            using (var registry = new ObjectRegistry("indexed", new DispatcherExecutor()))
                return new ObjectInspector().ReadPath(root, new[] { new PathSegment { Kind = "object", Name = name, Arguments = indices.Select(i => new PathArgument { Kind = "value", Text = i }).ToArray() } }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None);
        }
        private static string IndexedText(object root, string name, params string[] indices) => ((JsonStringNode)Indexed(root, name, indices).Scalar!).Value;

        [Fact]
        public void IndexedCaptionsUseOnlyHeaders()
        {
            OnSta(() =>
            {
                var tabs = new TabControl();
                tabs.Items.Add(new TabItem { Header = "plain", Content = "content" });
                tabs.Items.Add(new TabItem { Header = new TextBlock { Text = "text" }, Content = "content" });
                var panel = new StackPanel(); panel.Children.Add(new Image());
                tabs.Items.Add(new TabItem { Header = panel, Content = "content" });
                tabs.Items.Add(new TabItem { Header = null, Content = "content" });
                tabs.Items.Add(new TabItem { Header = new AccessText { Text = "access" }, Content = "content" });
                Assert.Equal("plain", IndexedText(tabs, "TabCaption", "0"));
                Assert.Equal("text", IndexedText(tabs, "TabCaption", "1"));
                Assert.Equal("", IndexedText(tabs, "TabCaption", "2"));
                Assert.Equal("", IndexedText(tabs, "TabCaption", "3"));
                Assert.Equal("access", IndexedText(tabs, "TabCaption", "4"));
            });
        }

        [Fact]
        public void IndexedItemInformationUsesContainerAndHeader()
        {
            OnSta(() =>
            {
                var menu = new Menu();
                menu.Items.Add(new MenuItem { Header = "File" });
                menu.Items.Add(new Separator());
                menu.Items.Add(new MenuItem { Header = new TextBlock { Text = "Edit" } });
                Assert.Equal("System.Windows.Controls.MenuItem : File", IndexedText(menu, "ItemInformation", "0"));
                Assert.Equal("System.Windows.Controls.Separator : ", IndexedText(menu, "ItemInformation", "1"));
                Assert.Equal("System.Windows.Controls.MenuItem : Edit", IndexedText(menu, "ItemInformation", "2"));
                Assert.Equal("Index 3 is out of range (0?2).", Indexed(menu, "ItemInformation", "3").Message);
            });
        }

        [Fact]
        public void RibbonItemInformationIncludesMenuTabsAndQuickAccess()
        {
            OnSta(() =>
            {
                var menu = new System.Windows.Controls.Ribbon.RibbonApplicationMenu();
                var ribbon = new System.Windows.Controls.Ribbon.Ribbon { ApplicationMenu = menu, QuickAccessToolBar = new System.Windows.Controls.Ribbon.RibbonQuickAccessToolBar() };
                ribbon.Items.Add(new System.Windows.Controls.Ribbon.RibbonTab { Header = "Home" });
                Assert.Equal("System.Windows.Controls.Ribbon.RibbonApplicationMenu : Application Button", IndexedText(ribbon, "ItemInformation", "0"));
                Assert.Equal("System.Windows.Controls.Ribbon.RibbonTab : Home", IndexedText(ribbon, "ItemInformation", "1"));
                Assert.Equal("System.Windows.Controls.Ribbon.RibbonQuickAccessToolBar : [2]", IndexedText(ribbon, "ItemInformation", "2"));
                Assert.Equal("Index 3 is out of range (0?2).", Indexed(ribbon, "ItemInformation", "3").Message);
                menu.Label = "File";
                Assert.Equal("System.Windows.Controls.Ribbon.RibbonApplicationMenu : File", IndexedText(ribbon, "ItemInformation", "0"));
                ribbon.ApplicationMenu = null; ribbon.QuickAccessToolBar = null;
                Assert.Equal("System.Windows.Controls.Ribbon.RibbonTab : Home", IndexedText(ribbon, "ItemInformation", "0"));
            });
        }

        [Fact]
        public void IndexedObjectValuesReadControls()
        {
            OnSta(() =>
            {
                var list = new ListBox(); list.Items.Add("plain"); list.Items.Add(new Bare()); list.SelectedIndex = 0;
                Assert.Equal("plain", IndexedText(list, "ItemText", "0")); Assert.Equal("", IndexedText(list, "ItemText", "1"));
                Assert.True(((JsonBoolNode)Indexed(list, "ItemSelected", "0").Scalar!).Value);
                list.SelectionMode = SelectionMode.Multiple; list.SelectedItems.Add(list.Items[1]);
                Assert.True(((JsonBoolNode)Indexed(list, "ItemSelected", "1").Scalar!).Value);
                var tabs = new TabControl(); tabs.Items.Add(new TabItem { Header = "first" }); tabs.Items.Add("second");
                Assert.Equal("first", IndexedText(tabs, "TabCaption", "0")); Assert.Equal("second", IndexedText(tabs, "TabCaption", "1"));
                var grid = new DataGrid { AutoGenerateColumns = false }; grid.Columns.Add(new DataGridTextColumn { Header = "heading", Binding = new Binding("Title") }); grid.Items.Add(new GridItem());
                Assert.Equal("heading", IndexedText(grid, "ColumnHeader", "0")); Assert.Equal("bound", IndexedText(grid, "CellText", "0", "0"));
                var window = new Window { Content = grid, Width = 400, Height = 400 };
                try { window.Show(); Layout(grid); Assert.IsType<DataGridRow>(grid.ItemContainerGenerator.ContainerFromIndex(0)); Assert.Equal("bound", IndexedText(grid, "CellText", "0", "0")); }
                finally { window.Close(); }
                Assert.Equal("Index 3 is out of range (0?1).", Indexed(list, "ItemText", "3").Message);
                Assert.Equal("ItemText applies to ItemsControl only.", Indexed(new Button(), "ItemText", "0").Message);
                Assert.Equal("CellText needs 2 arguments.", Indexed(grid, "CellText", "0").Message);
                Assert.Equal("Argument 1 must be an integer.", Indexed(list, "ItemText", "x").Message);
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void NameTextExcludesRenderedValues()
        {
            OnSta(() =>
            {
                var button = new Button { Content = new Labelled() };
                Assert.Equal("label", Text(button));
                var presenter = new ContentPresenter { Content = "Autosampler" };
                Assert.Equal("Autosampler", ((JsonStringNode)Value(presenter, "Text").Scalar!).Value);
                Assert.Equal("", ((JsonStringNode)Value(presenter, "NameText").Scalar!).Value);
                Assert.Equal("", ((JsonStringNode)Value(button, "NameText").Scalar!).Value);
                button.Content = "plain";
                Assert.Equal("plain", ((JsonStringNode)Value(button, "NameText").Scalar!).Value);
                button.Content = new TextBlock { Text = "nested" };
                Assert.Equal("nested", ((JsonStringNode)Value(button, "NameText").Scalar!).Value);
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void TypeNameRenderingIsEmptyButUsefulOverridesRemain()
        {
            OnSta(() =>
            {
                var button = new Button { Content = new Control() };
                Assert.Equal("", Text(button));
                button.Content = true;
                Assert.Equal("True", Text(button));
                button.Content = new Labelled();
                Assert.Equal("label", Text(button));
            });
        }

        private sealed class NumericSpinner : Control { }

        [Trait("Category", "Unit")]
        [Fact]
        public void PeerlessSpinnerAndPasswordTemplatePartHaveDistinctIdentities()
        {
            OnSta(() =>
            {
                var spinner = new NumericSpinner { Template = Chrome(typeof(NumericSpinner), typeof(TextBox)) };
                Layout(spinner);
                var text = Visual(spinner).OfType<TextBox>().First();
                Assert.False(RedactionPolicy.IsProtectedIdentity(spinner));
                Assert.False(RedactionPolicy.IsProtectedIdentity(text));
                var password = new PasswordBox { Template = Chrome(typeof(PasswordBox), typeof(TextBox)) };
                Layout(password);
                Assert.True(RedactionPolicy.IsProtectedIdentity(Visual(password).OfType<TextBox>().First()));
                using (var registry = new ObjectRegistry("password", new DispatcherExecutor()))
                {
                    var value = new ObjectInspector().ReadPath(spinner, new[] { new PathSegment { Kind = "uia", Name = "is_password" } }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None);
                    Assert.Equal("ok", value.Status);
                    Assert.False(((JsonBoolNode)value.Scalar!).Value);
                }
            });
        }

        private sealed class VisualHost : FrameworkElement
        {
            private readonly Visual child;
            internal VisualHost(Visual child) { this.child = child; AddVisualChild(child); }
            protected override int VisualChildrenCount => 1;
            protected override Visual GetVisualChild(int index) => index == 0 ? child : throw new ArgumentOutOfRangeException(nameof(index));
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void NonUiVisualsReparentTheirUiDescendants()
        {
            OnSta(() =>
            {
                var visual = new ContainerVisual();
                var button = new Button();
                visual.Children.Add(button);
                var host = new VisualHost(visual);
                Assert.True(ObjectTree.Hidden(visual));
                Assert.Same(button, Assert.Single(ObjectTree.Children(host)));
                Assert.Same(host, ObjectTree.Parent(button));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void DecoratorsRemainVisibleAndTextBoxViewIsHidden()
        {
            OnSta(() =>
            {
                var popupRootType = typeof(Popup).Assembly.GetType("System.Windows.Controls.Primitives.PopupRoot", true)!;
                var popupRoot = (DependencyObject)Activator.CreateInstance(popupRootType, true)!;
                var wrapper = VisualTreeHelper.GetChild(popupRoot, 0);
                Assert.IsType<Decorator>(wrapper);
                Assert.False(ObjectTree.Hidden(wrapper));
                Assert.Same(wrapper, Assert.Single(ObjectTree.Children(popupRoot)));
                var inner = new Decorator { Child = new Button() };
                var outer = new Decorator { Child = inner };
                Assert.False(ObjectTree.Hidden(outer));
                Assert.Same(inner, Assert.Single(ObjectTree.Children(outer)));
                var host = new FrameworkElementFactory(typeof(ScrollViewer)) { Name = "PART_ContentHost" };
                var textBox = new TextBox { Text = "text", Template = new ControlTemplate(typeof(TextBox)) { VisualTree = host } };
                Layout(textBox);
                var view = Visual(textBox).First(item => item.GetType().FullName == "System.Windows.Controls.TextBoxView");
                Assert.True(ObjectTree.Hidden(view));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void StringAndNullTemplatesAreHidden()
        {
            OnSta(() =>
            {
                foreach (var value in new object?[] { null, "hello" })
                {
                    var presenter = new ContentPresenter { Content = value, ContentTemplate = new DataTemplate { VisualTree = new FrameworkElementFactory(typeof(Border)) } };
                    Layout(presenter);
                    Assert.Empty(ObjectTree.Children(presenter));
                }
                var controlPresenter = new ContentPresenter { Content = "hello", ContentTemplate = new DataTemplate { VisualTree = new FrameworkElementFactory(typeof(ContentControl)) } };
                Layout(controlPresenter);
                Assert.IsType<ContentControl>(Assert.Single(ObjectTree.Children(controlPresenter)));
                var label = new Label { Content = "hello", Template = Chrome(typeof(Label), typeof(ContentPresenter)) };
                Layout(label);
                Assert.Empty(ObjectTree.Children(label));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void GridOrdinalNoUsesDisplayOrder()
        {
            OnSta(() =>
            {
                var grid = new DataGrid();
                var first = new DataGridTextColumn(); var second = new DataGridTextColumn();
                grid.Columns.Add(first); grid.Columns.Add(second); second.DisplayIndex = 0;
                var cell = new DataGridCell();
                typeof(DataGridCell).GetProperty("Column")!.GetSetMethod(true)!.Invoke(cell, new object[] { first });
                Assert.Equal("2", ((JsonNumberNode)Value(cell, "OrdinalNo").Scalar!).RawText);
                var header = new DataGridColumnHeader();
                typeof(DataGridColumnHeader).GetMethod("PrepareColumnHeader", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!.Invoke(header, new object?[] { "header", first });
                Assert.Equal("2", ((JsonNumberNode)Value(header, "OrdinalNo").Scalar!).RawText);
                Assert.Equal("1", ((JsonNumberNode)Value(cell, "Ordinal").Scalar!).RawText);
                Assert.Equal("1", ((JsonNumberNode)Value(new DataGridColumnHeader(), "OrdinalNo").Scalar!).RawText);
            });
        }

        // ------------------------------------------------------------------ the model

        [Trait("Category", "Unit")]
        [Fact]
        public void ControlTemplatePartsAreHiddenAndTheirContentIsKept()
        {
            OnSta(() =>
            {
                var button = new Button { Content = "content", Template = Chrome(typeof(Button), typeof(ContentPresenter)) };
                Layout(button);
                DependencyObject border = VisualTreeHelper.GetChild(button, 0);
                DependencyObject presenter = VisualTreeHelper.GetChild(border, 0);
                Assert.True(ObjectTree.Hidden(border));
                Assert.True(ObjectTree.Hidden(presenter));
                Assert.Empty(ObjectTree.Children(button));
                Assert.Null(ObjectTree.Parent(button));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void ItemsPanelElementsAreHiddenSoItemsAreChildrenOfTheControl()
        {
            OnSta(() =>
            {
                var list = new ItemsControl { Template = Chrome(typeof(ItemsControl), typeof(ItemsPresenter)) };
                var first = new Button(); var middle = new TextBlock(); var last = new Button();
                list.Items.Add(first); list.Items.Add(middle); list.Items.Add(last);
                Layout(list);
                Panel panel = Visual(list).OfType<Panel>().Single();
                Assert.True(ObjectTree.Hidden(panel));
                Assert.Equal(new DependencyObject[] { first, middle, last }, ObjectTree.Children(list).ToArray());
                Assert.Same(list, ObjectTree.Parent(middle));
                Assert.Equal(new[] { 1, 1, 2 }, new DependencyObject[] { first, middle, last }.Select(ObjectTree.Ordinal).ToArray());
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void DataTemplateContentIsKept()
        {
            OnSta(() =>
            {
                var content = new FrameworkElementFactory(typeof(Border));
                content.AppendChild(new FrameworkElementFactory(typeof(TextBlock)));
                var control = new ContentControl
                {
                    Template = Chrome(typeof(ContentControl), typeof(ContentPresenter)),
                    ContentTemplate = new DataTemplate { VisualTree = content },
                    Content = new Bare()
                };
                Layout(control);
                var border = Assert.IsType<Border>(Assert.Single(ObjectTree.Children(control)));
                Assert.IsType<TextBlock>(Assert.Single(ObjectTree.Children(border)));
                Assert.Same(control, ObjectTree.Parent(border));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void VisibleDescendantsOfNestedHiddenElementsReparentInVisualOrder()
        {
            OnSta(() =>
            {
                // Border > StackPanel > (header presenter, content presenter): two hidden levels above both.
                var stack = new FrameworkElementFactory(typeof(StackPanel));
                var header = new FrameworkElementFactory(typeof(ContentPresenter));
                header.SetValue(ContentPresenter.ContentSourceProperty, "Header");
                stack.AppendChild(header);
                stack.AppendChild(new FrameworkElementFactory(typeof(ContentPresenter)));
                var border = new FrameworkElementFactory(typeof(Border));
                border.AppendChild(stack);
                var group = new GroupBox { Template = new ControlTemplate(typeof(GroupBox)) { VisualTree = border } };
                var headerButton = new Button(); var contentButton = new Button();
                group.Header = headerButton; group.Content = contentButton;
                Layout(group);
                Assert.Equal(new DependencyObject[] { headerButton, contentButton }, ObjectTree.Children(group).ToArray());
                Assert.Same(group, ObjectTree.Parent(contentButton));
                // Same type under one object-tree parent: one sequence, even across the hidden levels.
                Assert.Equal(1, ObjectTree.Ordinal(headerButton));
                Assert.Equal(2, ObjectTree.Ordinal(contentButton));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void NestedTemplatedControlsKeepOneLevelEach()
        {
            OnSta(() =>
            {
                var inner = new Button { Content = "inner", Template = Chrome(typeof(Button), typeof(ContentPresenter)) };
                var outer = new Button { Content = inner, Template = Chrome(typeof(Button), typeof(ContentPresenter)) };
                Layout(outer);
                Assert.Same(inner, Assert.Single(ObjectTree.Children(outer)));
                Assert.Empty(ObjectTree.Children(inner));
                Assert.Same(outer, ObjectTree.Parent(inner));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void OrdinalsCountOnlySameRuntimeTypeInVisualOrder()
        {
            OnSta(() =>
            {
                var root = new StackPanel();
                var first = new Button(); var other = new TextBlock(); var second = new Button(); var subclass = new ToggleButton(); var third = new Button();
                foreach (UIElement child in new UIElement[] { first, other, second, subclass, third }) root.Children.Add(child);
                Assert.Equal(new object[] { first, other, second, subclass, third }, ObjectTree.Children(root).Cast<object>());
                Assert.Equal(new[] { 1, 1, 2, 1, 3 }, new DependencyObject[] { first, other, second, subclass, third }.Select(ObjectTree.Ordinal).ToArray());
                Assert.Equal(1, ObjectTree.Ordinal(root));
                var cache = new ObjectTreeCache();
                foreach (DependencyObject child in new DependencyObject[] { first, other, second, subclass, third, root }) Assert.Equal(ObjectTree.Ordinal(child), cache.Ordinal(child));
                cache.Clear();
                Assert.Equal(3, cache.Ordinal(third));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void AHiddenElementCountsAmongItsOwnVisualSiblings()
        {
            OnSta(() =>
            {
                var button = new Button { Content = "x", Template = Chrome(typeof(Button), typeof(ContentPresenter)) };
                Layout(button);
                DependencyObject border = VisualTreeHelper.GetChild(button, 0);
                Assert.Equal(1, ObjectTree.Ordinal(border));
                Assert.Equal(1, new ObjectTreeCache().Ordinal(border));
            });
        }

        // ------------------------------------------------------------------ text (T3)

        [Trait("Category", "Unit")]
        [Fact]
        public void TextFollowsEachClassBranch()
        {
            OnSta(() =>
            {
                Assert.Equal("text", Text(new TextBlock { Text = "text" }));
                Assert.Equal("", Text(new TextBox { Text = "edit" }));
                Assert.Equal("", Text(new RichTextBox()));
                Assert.Equal("title", Text(new Window { Title = "title", Content = "ignored" }));
                // Header takes precedence over Content.
                Assert.Equal("header", Text(new GroupBox { Content = "content", Header = "header" }));
                Assert.Equal("content", Text(new GroupBox { Content = "content", Header = "" }));
                Assert.Equal("header", Text(new GroupBox { Header = "header" }));
                Assert.Equal("header", Text(new Expander { Content = "", Header = "header" }));
                Assert.Equal("", Text(new TabItem()));
                // HeaderedItemsControl: only the header.
                Assert.Equal("menu", Text(new MenuItem { Header = "menu" }));
                Assert.Equal("node", Text(new TreeViewItem { Header = "node" }));
                // ContentControl and ContentPresenter: the content.
                Assert.Equal("button", Text(new Button { Content = "button" }));
                Assert.Equal("presented", Text(new ContentPresenter { Content = "presented" }));
                // Any other class has no text.
                Assert.Equal("", Text(new Border()));
                Assert.Equal("", Text(new StackPanel()));
                Assert.Equal("", Text(new ListBox { ItemsSource = new[] { "a" } }));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void TextConvertsValuesLikeTheMigrationModel()
        {
            OnSta(() =>
            {
                // Only TextBlock elements are read as text; other values use an override.
                Assert.Equal("nested", Text(new Button { Content = new TextBlock { Text = "nested" } }));
                var nested = new Button { Content = "deep" };
                Assert.Equal(nested.ToString(), Text(new Button { Content = nested }));
                var border = new Border();
                Assert.Equal("", Text(new Button { Content = border }));
                Assert.Equal("", Text(new Button { Content = null }));
                // Other objects: ToString only when the runtime type overrides it.
                Assert.Equal("label", Text(new Button { Content = new Labelled() }));
                Assert.Equal("", Text(new Button { Content = new Bare() }));
                Assert.Equal("42", Text(new Button { Content = 42 }));
                Assert.Equal("Monday", Text(new Button { Content = DayOfWeek.Monday }));
                // A root that is not an element has no control text.
                Assert.Equal("", Text(new Labelled()));
                Assert.Equal("", Text(new Bare()));
                Assert.Equal("", Text("raw"));
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void TextIsSafeToReadFromApplicationCode()
        {
            OnSta(() =>
            {
                // A throwing ToString is an unreadable value that carries the sanitized error, not an exception.
                ValueDto thrown = Value(new Button { Content = new Throws() });
                Assert.Equal("exception", thrown.Status);
                Assert.Equal("System.InvalidOperationException", thrown.Message);
                Assert.Equal("boom", thrown.ErrorMessage);
                Assert.Null(thrown.Scalar);
                // Protected identities have no readable text, directly or nested in another element.
                ValueDto password = Value(new PasswordBox());
                Assert.Equal("redacted", password.Status);
                Assert.Equal("identity", password.RedactionRule);
                Assert.Equal("redacted", Value(new Button { Content = new PasswordBox() }).Status);
                // Redacted member names and type names follow the policy of any managed read.
                var policy = new RedactionPolicy(new[] { "Title" });
                ValueDto title = Value(new Window { Title = "secret title" }, "Text", policy);
                Assert.Equal("redacted", title.Status);
                Assert.Equal("Title", title.RedactionRule);
                Assert.Equal("redacted", Value(new Button { Content = "x" }, "Text", new RedactionPolicy(new[] { "Content" })).Status);
                ValueDto type = Value(new Button { Content = new ApiKeyHolder() });
                Assert.Equal("redacted", type.Status);
                Assert.Equal("apikey", type.RedactionRule);
                // A type without text to show reveals nothing and is not redacted.
                Assert.Equal("", Text(new Button { Content = new ApiKeyBare() }));
                // Long text is shortened like any value, and a read that runs past the request is stopped.
                Assert.Equal("truncated", Value(new TextBlock { Text = new string('a', ProtocolLimits.MaxScalarChars + 1) }).Status);
                using (var cancelled = new CancellationTokenSource())
                {
                    cancelled.Cancel();
                    Assert.Throws<OperationCanceledException>(() => Value(new Button(), "Text", null, cancelled.Token));
                }
            });
        }

        private sealed class RowModel { public string Label { get; set; } = "Copy"; }

        private static DataTemplate LabelTemplate()
        {
            var text = new FrameworkElementFactory(typeof(TextBlock));
            text.SetBinding(TextBlock.TextProperty, new Binding("Label"));
            return new DataTemplate { VisualTree = text };
        }

        [Fact]
        public void TemplatedContentUsesOnlyItsPresenter()
        {
            OnSta(() =>
            {
                var model = new RowModel();
                var header = new FrameworkElementFactory(typeof(ContentPresenter));
                header.SetValue(ContentPresenter.ContentSourceProperty, "Header");
                var gesture = new FrameworkElementFactory(typeof(TextBlock));
                gesture.SetValue(TextBlock.TextProperty, "Ctrl+C");
                var panel = new FrameworkElementFactory(typeof(StackPanel));
                panel.AppendChild(gesture); panel.AppendChild(header);
                var item = new MenuItem { Header = model, HeaderTemplate = LabelTemplate(), InputGestureText = "Ctrl+C", Template = new ControlTemplate(typeof(MenuItem)) { VisualTree = panel } };
                Layout(item);
                Assert.Equal("", Text(item));
                var control = new ContentControl { Content = model, ContentTemplate = LabelTemplate() };
                Layout(control);
                Assert.Equal("", Text(control));
                Assert.Equal("", Text(new ContentControl { Content = model }));
                Assert.Equal("label", Text(new ContentControl { Content = new Labelled(), ContentTemplate = LabelTemplate() }));
                Assert.Equal("ok", Value(control, "Text", new RedactionPolicy(new[] { "Text" })).Status);
            });
        }

        [Fact]
        public void TemplatedContentProtectsPasswordsAndLimitsWalk()
        {
            OnSta(() =>
            {
                var factory = new FrameworkElementFactory(typeof(PasswordBox));
                var control = new ContentControl { Content = new Bare(), ContentTemplate = new DataTemplate { VisualTree = factory } };
                Layout(control);
                Assert.Equal("ok", Value(control).Status);
                var many = new FrameworkElementFactory(typeof(StackPanel));
                for (int i = 0; i < 2001; i++) many.AppendChild(new FrameworkElementFactory(typeof(Border)));
                control = new ContentControl { Content = new Bare(), ContentTemplate = new DataTemplate { VisualTree = many } };
                Layout(control);
                Assert.Equal("", Text(control));
            });
        }

        [Fact]
        public void DataGridRowUsesFirstVisibleColumnText()
        {
            OnSta(() =>
            {
                var grid = new DataGrid { AutoGenerateColumns = false, EnableRowVirtualization = false, CanUserAddRows = false, Template = new ControlTemplate(typeof(DataGrid)) { VisualTree = new FrameworkElementFactory(typeof(ItemsPresenter)) } };
                var rowStyle = new Style(typeof(DataGridRow));
                rowStyle.Setters.Add(new Setter(Control.TemplateProperty, new ControlTemplate(typeof(DataGridRow)) { VisualTree = new FrameworkElementFactory(typeof(DataGridCellsPresenter)) }));
                grid.RowStyle = rowStyle;
                grid.Columns.Add(new DataGridTextColumn { Binding = new Binding("Label"), Visibility = System.Windows.Visibility.Collapsed });
                grid.Columns.Add(new DataGridTextColumn { Binding = new Binding("Label") });
                grid.ItemsSource = new[] { new RowModel { Label = "Row 2" } };
                Layout(grid);
                var row = (DataGridRow)grid.ItemContainerGenerator.ContainerFromIndex(0);
                Assert.NotNull(row);
                foreach (var cell in Visual(row).OfType<DataGridCell>()) cell.Content = new TextBlock { Text = "Row 2" };
                Assert.Equal("", Text(row));
            });
        }

        [Fact]
        public void AutomationIdIsTheEffectiveAttachedValue()
        {
            OnSta(() =>
            {
                var button = new Button { Name = "Named" };
                Assert.Equal("", ((JsonStringNode)Value(button, "AutomationId").Scalar!).Value);
                var style = new Style(typeof(Button));
                style.Setters.Add(new Setter(System.Windows.Automation.AutomationProperties.AutomationIdProperty, "Styled"));
                button.Style = style;
                Assert.Equal("Styled", ((JsonStringNode)Value(button, "AutomationId").Scalar!).Value);
                System.Windows.Automation.AutomationProperties.SetAutomationId(button, "Local");
                Assert.Equal("Local", ((JsonStringNode)Value(button, "AutomationId").Scalar!).Value);
                Assert.Equal("Named", button.Name);
            });
        }

        // ------------------------------------------------------------------ both keys as reads

        [Trait("Category", "Unit")]
        [Fact]
        public void BothKeysReadThroughThePathReader()
        {
            OnSta(() =>
            {
                var panel = new StackPanel();
                var first = new Button { Content = "one" }; var second = new Button { Content = "two" };
                panel.Children.Add(first); panel.Children.Add(second);
                using (var registry = new ObjectRegistry("read", new DispatcherExecutor()))
                {
                    var inspector = new ObjectInspector();
                    ValueDto Read(object target, string name) =>
                        inspector.ReadPath(target, new[] { new PathSegment { Kind = "object", Name = name } }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None);
                    second.Name = "Named";
                    System.Windows.Automation.AutomationProperties.SetAutomationId(second, "Attached");
                    ValueDto name = inspector.ReadPath(second, new[] { new PathSegment { Kind = "property", Name = "Name", DeclaringType = "System.Windows.FrameworkElement" } }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None);
                    Assert.Equal("Named", ((JsonStringNode)name.Scalar!).Value);
                    Assert.Equal("Attached", ((JsonStringNode)Read(second, "AutomationId").Scalar!).Value);
                    ValueDto text = Read(second, "Text");
                    Assert.Equal("ok", text.Status);
                    Assert.Equal("two", ((JsonStringNode)text.Scalar!).Value);
                    ValueDto ordinal = Read(second, "Ordinal");
                    Assert.Equal("integer", ordinal.Kind);
                    Assert.Equal("2", ((JsonNumberNode)ordinal.Scalar!).RawText);
                    Assert.Equal("1", ((JsonNumberNode)Read(first, "Ordinal").Scalar!).RawText);
                    Assert.Equal("unavailable", Read("not an element", "Ordinal").Status);
                    // A password field has an ordinal but no text.
                    Assert.Equal("redacted", Read(new PasswordBox(), "Text").Status);
                    Assert.Equal("ok", Read(new PasswordBox(), "Ordinal").Status);
                    Assert.Equal(ErrorCodes.InvalidParams, Assert.Throws<ProtocolException>(() => inspector.ReadPath(first,
                        new[] { new PathSegment { Kind = "object", Name = "Text" }, new PathSegment { Kind = "property", Name = "Length" } }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None)).Code);
                    Assert.Throws<ProtocolException>(() => Read(first, "Other"));
                }
            });
        }

        // ------------------------------------------------------------------ queries

        private static Predicate Equal(string key, JsonNode value, string kind = "equals") =>
            new Predicate { Kind = kind, Path = new[] { new PathSegment { Kind = "object", Name = key } }, Value = value };
        private static Predicate Regex(string key, string pattern) =>
            new Predicate { Kind = "regex", Path = new[] { new PathSegment { Kind = "object", Name = key } }, Pattern = pattern, Flags = new string[0] };
        private static Predicate OfType<T>() => new Predicate { Kind = "assignableTo", FullName = typeof(T).FullName };

        private static Locator ObjectScope(ObjectRegistry registry, DependencyObject root, int depth = 256, params Predicate[] predicates)
        {
            ObjectRef handle = registry.Register(root, root.Dispatcher, TypeInfoBuilder.Build(root.GetType()));
            return new Locator { Scope = new Scope { Kind = "object", Handle = handle }, Tree = "objects", DepthMode = "tree", Depth = depth, Limit = 200, Predicates = predicates };
        }

        private static Task<QueryFindAllResult> FindAll(QueryEngine engine, Locator locator, string? continuation = null) =>
            engine.FindAllAsync(locator, DateTime.UtcNow.AddSeconds(120), 2000, continuation, CancellationToken.None);

        private static string[] Ids(ObjectRegistry registry, params DependencyObject[] items) =>
            items.Select(item => registry.Register(item, item.Dispatcher, TypeInfoBuilder.Build(item.GetType())).ObjectId).ToArray();

        // A window-like tree: a templated group box (header and content re-parented) holding a templated button.
        private sealed class Tree
        {
            internal GroupBox Group; internal Button Header; internal Button Content; internal TextBlock Caption; internal StackPanel Root;
            internal Tree()
            {
                var stack = new FrameworkElementFactory(typeof(StackPanel));
                var header = new FrameworkElementFactory(typeof(ContentPresenter));
                header.SetValue(ContentPresenter.ContentSourceProperty, "Header");
                stack.AppendChild(header);
                stack.AppendChild(new FrameworkElementFactory(typeof(ContentPresenter)));
                var border = new FrameworkElementFactory(typeof(Border));
                border.AppendChild(stack);
                Group = new GroupBox { Template = new ControlTemplate(typeof(GroupBox)) { VisualTree = border } };
                Header = new Button { Content = "head", Template = Chrome(typeof(Button), typeof(ContentPresenter)) };
                Content = new Button { Content = "body", Template = Chrome(typeof(Button), typeof(ContentPresenter)) };
                Group.Header = Header; Group.Content = Content;
                Caption = new TextBlock { Text = "caption" };
                Root = new StackPanel();
                Root.Children.Add(Group); Root.Children.Add(Caption);
                Layout(Header); Layout(Content); Layout(Group);
            }
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void QueriesVisitTheObjectTreeInPreOrderAndCountItsLevels()
        {
            OnSta(() =>
            {
                var tree = new Tree();
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("objects", executor))
                {
                    var engine = new QueryEngine(executor, registry);
                    // Depth-first: a node, then everything below it, before its next sibling.
                    QueryFindAllResult all = Pump(FindAll(engine, ObjectScope(registry, tree.Root)));
                    Assert.Equal(Ids(registry, tree.Root, tree.Group, tree.Header, tree.Content, tree.Caption), all.Matches.Select(match => match.ObjectId).ToArray());
                    Assert.True(all.Complete);
                    // Levels of the object tree: the template parts do not count.
                    Assert.Equal(Ids(registry, tree.Root), Pump(FindAll(engine, ObjectScope(registry, tree.Root, 0))).Matches.Select(match => match.ObjectId).ToArray());
                    Assert.Equal(Ids(registry, tree.Root, tree.Group, tree.Caption), Pump(FindAll(engine, ObjectScope(registry, tree.Root, 1))).Matches.Select(match => match.ObjectId).ToArray());
                    Assert.Equal(Ids(registry, tree.Root, tree.Group, tree.Header, tree.Content, tree.Caption), Pump(FindAll(engine, ObjectScope(registry, tree.Root, 2))).Matches.Select(match => match.ObjectId).ToArray());
                    // The first match is the pre-order one; Index counts in that order.
                    Locator buttons = ObjectScope(registry, tree.Root, 256, OfType<Button>());
                    Assert.Equal(Ids(registry, tree.Header)[0], Pump(engine.FindAsync(buttons, DateTime.UtcNow.AddSeconds(60), CancellationToken.None)).Match.ObjectId);
                    buttons.Index = 1;
                    Assert.Equal(Ids(registry, tree.Content)[0], Pump(engine.FindAsync(buttons, DateTime.UtcNow.AddSeconds(60), CancellationToken.None)).Match.ObjectId);
                    GC.KeepAlive(tree);
                }
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void TheDefaultTreesAreUnchanged()
        {
            OnSta(() =>
            {
                var tree = new Tree();
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("default", executor))
                {
                    var engine = new QueryEngine(executor, registry);
                    Locator visual = ObjectScope(registry, tree.Root);
                    visual.Tree = "visual";
                    // The visual tree still contains the template parts, so it has more elements than the object tree.
                    int visualCount = Pump(FindAll(engine, visual)).Matches.Count;
                    int objectCount = Pump(FindAll(engine, ObjectScope(registry, tree.Root))).Matches.Count;
                    Assert.True(visualCount > objectCount);
                    GC.KeepAlive(tree);
                }
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void TextAndOrdinalMatchAsPredicates()
        {
            OnSta(() =>
            {
                var tree = new Tree();
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("predicates", executor))
                {
                    var engine = new QueryEngine(executor, registry);
                    string[] Found(params Predicate[] predicates) => Pump(FindAll(engine, ObjectScope(registry, tree.Root, 256, predicates))).Matches.Select(match => match.ObjectId).ToArray();
                    Assert.Equal(Ids(registry, tree.Content), Found(OfType<Button>(), Equal("Text", new JsonStringNode("body"))));
                    Assert.Equal(Ids(registry, tree.Caption), Found(Equal("Text", new JsonStringNode("caption"))));
                    // The group box takes its header value.
                    Assert.Equal(Ids(registry, tree.Content), Found(Equal("Text", new JsonStringNode("body"))));
                    // Regular expressions use the shared grammar.
                    Assert.Equal(Ids(registry, tree.Content), Found(Regex("Text", "^body$")));
                    Assert.Equal(Ids(registry, tree.Header, tree.Content), Found(OfType<Button>(), Regex("Text", "^(head|body)$")));
                    // The ordinal is the position among same-type siblings, whatever the text.
                    Assert.Equal(Ids(registry, tree.Root, tree.Group, tree.Header, tree.Caption), Found(Equal("Ordinal", JsonNumberNode.From(1))));
                    Assert.Equal(Ids(registry, tree.Content), Found(Equal("Ordinal", JsonNumberNode.From(2))));
                    Assert.Equal(Ids(registry, tree.Content), Found(Equal("OrdinalNo", JsonNumberNode.From(2))));
                    Assert.Equal(Ids(registry, tree.Content), Found(Equal("Ordinal", new JsonStringNode("2"), "equalsText")));
                    Assert.Equal(Ids(registry, tree.Content), Found(OfType<Button>(), Equal("Ordinal", JsonNumberNode.From(2)), Equal("Text", new JsonStringNode("body"))));
                    Assert.Empty(Found(OfType<Button>(), Equal("Ordinal", JsonNumberNode.From(3))));
                    GC.KeepAlive(tree);
                }
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void APasswordFieldNeverMatchesTextAndABrokenToStringIsASkippedCandidate()
        {
            OnSta(() =>
            {
                var root = new StackPanel();
                var password = new PasswordBox(); var match = new Button { Content = "ok" };
                root.Children.Add(password); root.Children.Add(match);
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("unreadable", executor))
                {
                    var engine = new QueryEngine(executor, registry);
                    // The password field is skipped instead of failing the whole search.
                    Assert.Equal(Ids(registry, match), Pump(FindAll(engine, ObjectScope(registry, root, 256, Equal("Text", new JsonStringNode("ok"))))).Matches.Select(item => item.ObjectId).ToArray());
                    root.Children.Add(new Button { Content = new Throws() });
                    // An element whose text cannot be read is a non-match too; the search reports how many it skipped.
                    QueryFindAllResult skipped = Pump(FindAll(engine, ObjectScope(registry, root, 256, Equal("Text", new JsonStringNode("ok")))));
                    Assert.Equal(Ids(registry, match), skipped.Matches.Select(item => item.ObjectId).ToArray());
                    Assert.Equal(1, skipped.Unreadable!.Count);
                    Assert.Equal(1, skipped.Unreadable.Reasons["exception"]);
                    GC.KeepAlive(root);
                }
            });
        }

        [Trait("Category", "Unit")]
        [Fact]
        public void ObjectModeScansContinueAcrossRequestsAndEndCompletely()
        {
            OnSta(() =>
            {
                // 24,000 elements need three requests; the continuation keeps pre-order and the per-request cap.
                var root = new StackPanel();
                for (int group = 0; group < 4; group++)
                {
                    var panel = new StackPanel();
                    for (int index = 0; index < 6000; index++) panel.Children.Add(new Button());
                    root.Children.Add(panel);
                }
                var special = new Button { Content = "needle" };
                ((StackPanel)root.Children[3]).Children.Add(special);
                var executor = new DispatcherExecutor();
                using (var registry = new ObjectRegistry("continue", executor))
                {
                    var engine = new QueryEngine(executor, registry);
                    Locator locator = ObjectScope(registry, root, 256, Equal("Text", new JsonStringNode("needle")));
                    QueryFindAllResult result = Pump(FindAll(engine, locator));
                    int requests = 1;
                    Assert.False(result.Complete);
                    Assert.NotNull(result.Continuation);
                    Assert.Equal(1, engine.SuspendedCount);
                    while (result.Continuation != null && requests < 20) { result = Pump(FindAll(engine, locator, result.Continuation)); requests++; }
                    Assert.True(requests >= 3, "requests: " + requests);
                    Assert.True(result.Complete);
                    Assert.Equal(1, result.Count);
                    Assert.True(registry.TryGet(result.Matches[0].ObjectId, result.Matches[0].Generation, out object found, out _));
                    Assert.Same(special, found);
                    Assert.Equal(0, engine.SuspendedCount);
                    // A token belongs to its locator in object mode too.
                    QueryFindAllResult first = Pump(FindAll(engine, locator));
                    Locator other = ObjectScope(registry, root, 256, Equal("Text", new JsonStringNode("other")));
                    Assert.Equal(ErrorCodes.InvalidPageToken, Assert.Throws<ProtocolException>(() => Pump(FindAll(engine, other, first.Continuation))).Code);
                    GC.KeepAlive(root);
                }
            });
        }
    }
}


#if !NET48
namespace System.Windows.Controls.Ribbon
{
    public class Ribbon : ItemsControl
    {
        public object? ApplicationMenu { get; set; }
        public object? QuickAccessToolBar { get; set; }
    }
    public class RibbonApplicationMenu : HeaderedItemsControl { public string? Label { get; set; } }
    public class RibbonTab : HeaderedItemsControl { }
    public class RibbonQuickAccessToolBar : ItemsControl { }
}
#endif
