using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Pipes;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Data;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Interop;
using System.Windows.Media.Animation;
using System.Windows.Threading;

namespace WinTestKit.Fixture;

public static class Counts
{
    private static readonly ConcurrentDictionary<string, int> Values = new();
    public static void Hit(string name) => Values.AddOrUpdate(name, 1, (_, n) => n + 1);
    public static object Snapshot() => new SortedDictionary<string, int>(Values);
    public static void Reset() => Values.Clear();
}

[AttributeUsage(AttributeTargets.All, AllowMultiple = true)]
public sealed class CountedAttribute : Attribute
{
    public CountedAttribute(string name) { Counts.Hit("attribute." + name); }
}

public class BaseControl : Button
{
    private readonly string _baseOnly = "base";
    [Counted("base")] public virtual string Overridden { get { Counts.Hit("Base.Overridden"); return "base"; } }
    public string Hidden { get { Counts.Hit("Base.Hidden"); return "base"; } }
    public string BaseOnly { get { Counts.Hit("Base.BaseOnly"); return _baseOnly; } }
}
public class MiddleControl : BaseControl
{
    public new string Hidden { get { Counts.Hit("Middle.Hidden"); return "middle"; } }
    public override string Overridden { get { Counts.Hit("Middle.Overridden"); return "middle"; } }
}
public enum WriteChoice { First = 1, Second = 2 }
public sealed class FixtureColumn { public string Name { get; set; } = "Name"; }
public sealed class FixtureRow { public string Name { get; set; } = "Order"; public bool IsIncluded { get; set; } }
public sealed class FixtureGridApi
{
    public List<FixtureColumn> VisibleColumns { get; } = new() { new FixtureColumn() };
    public List<FixtureRow> VisibleRows { get; } = new() { new FixtureRow() };
    public string QueryCellText(int kind, FixtureColumn column, FixtureRow row) => $"{kind}:{column.Name}:{row.Name}";
}

[Counted("fixture")]
public sealed class FixtureControl : MiddleControl, ICustomTypeDescriptor
{
    public static readonly DependencyProperty DefaultValueProperty = DependencyProperty.Register("DefaultValue", typeof(string), typeof(FixtureControl), new PropertyMetadata("default"));
    public static readonly DependencyProperty LocalValueProperty = DependencyProperty.Register("LocalValue", typeof(string), typeof(FixtureControl), new PropertyMetadata("default"));
    public static readonly DependencyProperty CoercedValueProperty = DependencyProperty.Register("CoercedValue", typeof(double), typeof(FixtureControl), new FrameworkPropertyMetadata(0d, null, (_, value) => Math.Min((double)value, 10)));
    public string DefaultValue { get => (string)GetValue(DefaultValueProperty); set => SetValue(DefaultValueProperty, value); }
    public string LocalValue { get => (string)GetValue(LocalValueProperty); set => SetValue(LocalValueProperty, value); }
    public double CoercedValue { get => (double)GetValue(CoercedValueProperty); set => SetValue(CoercedValueProperty, value); }
    public FixtureGridApi GridApi { get; } = new();
    public string WritableText { get; set; } = "initial";
    public string RecordWrite(string value, long number)
    {
        Counts.Hit(nameof(RecordWrite));
        Content = value;
        return value;
    }
    [System.Diagnostics.Contracts.Pure]
    public string DescribeState() => "fixture-ready";
    public string UnlistedMethod() => "unlisted";
    public string Overload(int value) => "int32";
    public string Overload(long value) => "int64";
    public string TakeEnum(WriteChoice value) => value.ToString();
    public string TakeNullable(string? value) => value ?? "null";
    public string TakeDecimal(decimal value) => value.ToString(CultureInfo.InvariantCulture);
    public string PublicField = "public field";
    private string PrivateField = "private field";
    public string WriteOnly { set { Counts.Hit("WriteOnly.set"); PrivateField = value; } }
    public string this[int index] { get { Counts.Hit("Indexer"); return index.ToString(CultureInfo.InvariantCulture); } }
    public override string Overridden { get { Counts.Hit("Fixture.Overridden"); return "fixture"; } }
    public Type TypeValue { get { Counts.Hit(nameof(TypeValue)); return typeof(Customer); } }
    public FixtureFlags Flags { get { Counts.Hit(nameof(Flags)); return FixtureFlags.One | FixtureFlags.Two; } }
    public decimal Decimal { get { Counts.Hit(nameof(Decimal)); return 123.45m; } }
    public long LargeLong { get { Counts.Hit(nameof(LargeLong)); return 9007199254740993L; } }
    public ulong LargeUlong { get { Counts.Hit(nameof(LargeUlong)); return ulong.MaxValue; } }
    public double NaN { get { Counts.Hit(nameof(NaN)); return double.NaN; } }
    public double Infinity { get { Counts.Hit(nameof(Infinity)); return double.PositiveInfinity; } }
    public DateTime Date { get { Counts.Hit(nameof(Date)); return new DateTime(2024, 1, 2, 0, 0, 0, DateTimeKind.Utc); } }
    public DateTimeOffset Offset { get { Counts.Hit(nameof(Offset)); return DateTimeOffset.Parse("2024-01-02T03:04:05+02:00", CultureInfo.InvariantCulture); } }
    public TimeSpan Duration { get { Counts.Hit(nameof(Duration)); return TimeSpan.FromSeconds(42); } }
    public Guid Identifier { get { Counts.Hit(nameof(Identifier)); return Guid.Empty; } }
    public int[] Array { get { Counts.Hit(nameof(Array)); return new[] { 1, 2 }; } }
    public int[,] Matrix { get { Counts.Hit(nameof(Matrix)); return new int[2, 3]; } }
    public List<int> List { get { Counts.Hit(nameof(List)); return new List<int> { 1, 2 }; } }
    public Dictionary<string, int> Dictionary { get { Counts.Hit(nameof(Dictionary)); return new Dictionary<string, int> { ["one"] = 1 }; } }
    public Task Task { get { Counts.Hit(nameof(Task)); return System.Threading.Tasks.Task.CompletedTask; } }
    public Lazy<int> Lazy { get { Counts.Hit(nameof(Lazy)); return new Lazy<int>(() => 42); } }
    public Action Delegate { get { Counts.Hit(nameof(Delegate)); return () => { }; } }
    public object? NullValue { get { Counts.Hit(nameof(NullValue)); return null; } }
    public string Password { get { Counts.Hit(nameof(Password)); return "fixture password"; } }
    public string AccountNumber { get { Counts.Hit(nameof(AccountNumber)); return "fixture account"; } }
    public GuardedControl? Guarded { get { Counts.Hit(nameof(Guarded)); return guarded; } set => guarded = value; }
    private GuardedControl? guarded;
    public string ApiKey { get { Counts.Hit(nameof(ApiKey)); return "fixture key"; } }
    public string ConnectionString { get { Counts.Hit(nameof(ConnectionString)); return "fixture connection"; } }
    public string CancellationToken { get { Counts.Hit(nameof(CancellationToken)); return "fixture token"; } }
    public string AuthToken { get { Counts.Hit(nameof(AuthToken)); return "fixture token"; } }
    public string Throwing { get { Counts.Hit(nameof(Throwing)); throw new InvalidOperationException("fixture exception"); } }
    public string Slow { get { Counts.Hit(nameof(Slow)); Thread.Sleep(FixtureState.Delay); return "slow"; } }
    public string Hanging { get { Counts.Hit(nameof(Hanging)); FixtureState.Hang.Wait(); return "released"; } }
    AttributeCollection ICustomTypeDescriptor.GetAttributes() => TypeDescriptor.GetAttributes(GetType());
    string? ICustomTypeDescriptor.GetClassName() => TypeDescriptor.GetClassName(GetType());
    string? ICustomTypeDescriptor.GetComponentName() => null;
    TypeConverter ICustomTypeDescriptor.GetConverter() => TypeDescriptor.GetConverter(GetType());
    EventDescriptor? ICustomTypeDescriptor.GetDefaultEvent() => null;
    PropertyDescriptor? ICustomTypeDescriptor.GetDefaultProperty() => null;
    object? ICustomTypeDescriptor.GetEditor(Type editorBaseType) => null;
    EventDescriptorCollection ICustomTypeDescriptor.GetEvents() => TypeDescriptor.GetEvents(GetType());
    EventDescriptorCollection ICustomTypeDescriptor.GetEvents(Attribute[]? attributes) => attributes == null ? TypeDescriptor.GetEvents(GetType()) : TypeDescriptor.GetEvents(GetType(), attributes);
    PropertyDescriptorCollection ICustomTypeDescriptor.GetProperties() => Descriptors();
    PropertyDescriptorCollection ICustomTypeDescriptor.GetProperties(Attribute[]? attributes) => Descriptors();
    object ICustomTypeDescriptor.GetPropertyOwner(PropertyDescriptor? pd) => this;
    private PropertyDescriptorCollection Descriptors() { var list = TypeDescriptor.GetProperties(GetType()).Cast<PropertyDescriptor>().ToList(); list.Add(new DynamicDescriptor("DynamicProperty")); list.Add(new DynamicDescriptor("Hidden")); return new PropertyDescriptorCollection(list.ToArray()); }
}
public sealed class DynamicDescriptor : PropertyDescriptor
{
    public DynamicDescriptor(string name) : base(name, null) { }
    public override Type ComponentType => typeof(FixtureControl);
    public override bool IsReadOnly => true;
    public override Type PropertyType => typeof(string);
    public override bool CanResetValue(object component) => false;
    public override object GetValue(object? component) { Counts.Hit("descriptor." + Name); return "dynamic"; }
    public override void ResetValue(object component) { }
    public override void SetValue(object? component, object? value) { }
    public override bool ShouldSerializeValue(object component) => false;
}
[Flags] public enum FixtureFlags { One = 1, Two = 2 }
public static class AttachedOwner
{
    public static readonly DependencyProperty MarkerProperty = DependencyProperty.RegisterAttached("Marker", typeof(string), typeof(AttachedOwner), new PropertyMetadata("unset"));
    public static void SetMarker(DependencyObject target, string value) => target.SetValue(MarkerProperty, value);
    public static string GetMarker(DependencyObject target) => (string)target.GetValue(MarkerProperty);
}
public static class FixtureState { public static int Delay = 1000; public static readonly ManualResetEventSlim Hang = new(false); }
public sealed class UnusedType { static UnusedType() { Counts.Hit("static.UnusedType"); } }
public sealed class Address { public string City { get { Counts.Hit("Address.City"); return "Sydney"; } } }
public sealed class Customer { public Address Address { get { Counts.Hit("Customer.Address"); return address; } } private readonly Address address = new(); }
public sealed class ViewModel
{
    private readonly Customer customer = new();
    public Customer Customer { get { Counts.Hit("ViewModel.Customer"); return customer; } }
    public object SharedA { get { Counts.Hit("ViewModel.SharedA"); return customer; } }
    public object SharedB { get { Counts.Hit("ViewModel.SharedB"); return customer; } }
    public ViewModel Cycle { get { Counts.Hit("ViewModel.Cycle"); return this; } }
    public string Label { get { Counts.Hit("ViewModel.Label"); return label; } set { label = value; } }
    private string label;
    public ViewModel(string label = "fixture") { this.label = label; }
}
public sealed class VirtualItem
{
    public int Id { get; set; }
    public string Name { get; set; } = "";
    public bool Enabled { get; set; }
    public override string ToString() => Name;
}
public sealed class CountingConverter : IValueConverter
{
    public object Convert(object value, Type targetType, object parameter, CultureInfo culture) { Counts.Hit("converter.Convert"); return value; }
    public object ConvertBack(object value, Type targetType, object parameter, CultureInfo culture) { Counts.Hit("converter.ConvertBack"); return value; }
}
public sealed class MultiConverter : IMultiValueConverter
{
    public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture) { Counts.Hit("converter.MultiConvert"); return string.Join(" ", values); }
    public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture) { Counts.Hit("converter.MultiConvertBack"); return targetTypes.Select(_ => Binding.DoNothing).ToArray(); }
}
public sealed class FancyButton : Button { }
public sealed class LargeButton : FrameworkElement
{
    public string Group => "shared";
    public string Key { get; set; } = "";
    protected override AutomationPeer OnCreateAutomationPeer() => new LargeButtonPeer(this);
}
public sealed class LargeButtonPeer : FrameworkElementAutomationPeer
{
    public LargeButtonPeer(LargeButton owner) : base(owner) { }
    protected override AutomationControlType GetAutomationControlTypeCore() => AutomationControlType.Button;
    protected override string GetClassNameCore() => "LargeButton";
}
public sealed class PeerlessClickTarget : FrameworkElement
{
    public PeerlessClickTarget() { Width = 120; Height = 24; }
    protected override AutomationPeer? OnCreateAutomationPeer() => null;
    protected override void OnRender(System.Windows.Media.DrawingContext dc) { dc.DrawRectangle(System.Windows.Media.Brushes.LightBlue, null, new Rect(RenderSize)); }
}
public sealed class NameOnlyButton : Button
{
    protected override AutomationPeer OnCreateAutomationPeer() => new NameOnlyPeer(this);
}
public sealed class NameOnlyPeer : ButtonAutomationPeer
{
    public NameOnlyPeer(Button owner) : base(owner) { }
    protected override string GetAutomationIdCore() => string.Empty;
}
public sealed class PeerlessMarker : FrameworkElement { public string Marker => "peerless"; }
public sealed class PeerControl : Button { protected override AutomationPeer OnCreateAutomationPeer() => new FixturePeer(this); }
public sealed class GuardedControl : Button
{
    public string VisibleValue { get { Counts.Hit("Guarded.VisibleValue"); return "guarded value"; } }
    protected override AutomationPeer OnCreateAutomationPeer() => new GuardedPeer(this);
}
public sealed class GuardedPeer : ButtonAutomationPeer
{
    public GuardedPeer(Button owner) : base(owner) { }
    protected override bool IsPasswordCore() => true;
}
public sealed class FixturePeer : ButtonAutomationPeer
{
    public FixturePeer(Button owner) : base(owner) { }
    protected override string GetClassNameCore() => "FixturePeer";
    protected override List<AutomationPeer> GetChildrenCore() => new() { new ButtonAutomationPeer(new Button { Content = "unowned" }) };
}
public sealed class ChildHost : HwndHost
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] private static extern IntPtr CreateWindowEx(int ex, string cls, string title, int style, int x, int y, int w, int h, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
    [DllImport("user32.dll")] private static extern bool DestroyWindow(IntPtr hwnd);
    protected override HandleRef BuildWindowCore(HandleRef parent) => new(this, CreateWindowEx(0, "STATIC", "Native child", 0x50000000, 0, 0, 100, 25, parent.Handle, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero));
    protected override void DestroyWindowCore(HandleRef hwnd) => DestroyWindow(hwnd.Handle);
}

public sealed class MainWindow : Window
{
    public static string StaticInspectionValue => "fixture-static";
    private readonly Popup popup;
    private readonly ListBox rows;
    private Window? second;
    private Window? hosted;
    private Window? large;
    private Window? controls;
    private readonly StackPanel dynamicTree = new();
    private readonly Button parityDisabled = Id(new Button { Content = "Disabled", IsEnabled = false }, "ParityDisabled");
    private int generation;
    public MainWindow()
    {
        Title = "WinTestKit WPF Fixture"; Width = 700; Height = 800; FontSize = 14;
        AutomationProperties.SetAutomationId(this, "MainWindow");
        DataContext = new ViewModel();
        var panel = Id(new StackPanel(), "MainPanel"); Content = new ScrollViewer { Content = panel };
        var fixture = Id(new FixtureControl { Content = "Fixture control", LocalValue = "local", CoercedValue = 25 }, "FixtureControl");
        var fixtureStyle = new Style(typeof(FixtureControl));
        fixtureStyle.Setters.Add(new Setter(Grid.RowProperty, 3));
        fixture.Style = fixtureStyle;
        AttachedOwner.SetMarker(fixture, "attached");
        fixture.BeginAnimation(OpacityProperty, new DoubleAnimation(0.5, 1, new Duration(TimeSpan.FromHours(1))));
        panel.Children.Add(fixture);
        panel.Children.Add(StylingButton());
        var contentDock = new DockPanel { Name = "_mainWindowDockPanel" };
        contentDock.Children.Add(new TextBlock { Text = "Content" });
        panel.Children.Add(contentDock);
        var pickText = Id(new TextBlock { Name = "PickTextHost" }, "PickTextHost");
        pickText.Inlines.Add(new Run("Save"));
        pickText.Inlines.Add(new Hyperlink(new Run(" Link")));
        panel.Children.Add(pickText);
        var effect = Id(new TextBlock { Text = "Ready" }, "ActionEffect");
        var fancy = Id(new FancyButton { Name = "FancyXName", Content = "Fancy action", Tag = "fancy" }, "FancyAutomationId");
        int clicks = 0; fancy.Click += (_, _) => effect.Text = "Clicked " + ++clicks;
        panel.Children.Add(fancy); panel.Children.Add(effect);
        var clippedButton = Id(new Button { Content = "Clipped button", Height = 80, Width = 120 }, "ParityClippedButton");
        clippedButton.Click += (_, _) => effect.Text = "Clipped clicked";
        var clippedPanel = new StackPanel(); clippedPanel.Children.Add(clippedButton); clippedPanel.Children.Add(new Border { Height = 100 });
        var clippedScroll = new ScrollViewer { Height = 50, Width = 150, Content = clippedPanel, VerticalScrollBarVisibility = ScrollBarVisibility.Hidden };
        clippedScroll.Loaded += (_, _) => clippedScroll.ScrollToVerticalOffset(20);
        panel.Children.Add(clippedScroll);

        var parity = new StackPanel { Orientation = Orientation.Horizontal };
        parity.Children.Add(Id(new CheckBox { Content = "Check" }, "ParityCheck"));
        parity.Children.Add(Id(new RadioButton { Content = "Radio" }, "ParityRadio"));
        var combo = Id(new ComboBox { Width = 110, ItemsSource = new[] { "Alpha", "Beta", "Gamma" } }, "ParityCombo");
        parity.Children.Add(combo);
        var list = Id(new ListBox { Width = 110, Height = 75, ItemsSource = new[] { "Alpha", "Beta", "Gamma" } }, "ParityList");
        parity.Children.Add(list);
        var tree = Id(new TreeView { Width = 90, Height = 75 }, "ParityTree");
        tree.Items.Add(new TreeViewItem { Header = "Tree Alpha" }); parity.Children.Add(tree);
        var tabs = Id(new TabControl { Width = 100, Height = 75 }, "ParityTabs");
        tabs.Items.Add(new TabItem { Header = "Tab Alpha" }); tabs.Items.Add(new TabItem { Header = "Tab Beta" }); parity.Children.Add(tabs);
        var expander = Id(new Expander { Header = "Expand", Content = Id(new TextBlock { Text = "Expanded content" }, "ParityExpandedContent") }, "ParityExpander");
        parity.Children.Add(expander);
        panel.Children.Add(parity);
        panel.Children.Add(parityDisabled);
        panel.Children.Add(Id(new TextBox { Text = "read only", IsReadOnly = true }, "ParityReadOnly"));
        panel.Children.Add(Id(new Expander { Header = "Hidden", Content = Id(new TextBox { Text = "hidden" }, "ParityHiddenInput") }, "ParityHiddenExpander"));
        var interactionEffect = Id(new TextBlock { Text = "Ready" }, "ParityInteractionEffect");
        var menu = new Menu();
        var topMenu = Id(new MenuItem { Header = "Actions" }, "ParityMenu");
        var menuItem = Id(new MenuItem { Header = "Run action" }, "ParityMenuItem");
        menuItem.Click += (_, _) => interactionEffect.Text = "Menu clicked";
        topMenu.Items.Add(menuItem); menu.Items.Add(topMenu); panel.Children.Add(menu);
        var pointer = Id(new Button { Content = "Pointer target", Width = 140 }, "ParityPointer");
        pointer.MouseDoubleClick += (_, _) => interactionEffect.Text = "Double clicked";
        pointer.MouseEnter += (_, _) => interactionEffect.Text = "Hovered";
        var context = new ContextMenu();
        var contextItem = Id(new MenuItem { Header = "Context action" }, "ParityContextItem");
        contextItem.Click += (_, _) => interactionEffect.Text = "Context clicked";
        context.Items.Add(contextItem); pointer.ContextMenu = context;
        panel.Children.Add(pointer); panel.Children.Add(interactionEffect);
        var peerlessClick = new PeerlessClickTarget();
        peerlessClick.MouseDown += (_, _) => interactionEffect.Text = "Peerless clicked";
        panel.Children.Add(peerlessClick);
        var grid = Id(new DataGrid { AutoGenerateColumns = false, CanUserAddRows = false, Height = 95, ItemsSource = new[] { new { Name = "First", Value = "One" }, new { Name = "Second", Value = "Two" } } }, "ParityGrid");
        grid.Columns.Add(new DataGridTextColumn { Header = "Name", Binding = new Binding("Name") });
        grid.Columns.Add(new DataGridTextColumn { Header = "Value", Binding = new Binding("Value") });
        panel.Children.Add(grid);
        var columnOnlyGrid = Id(new DataGrid { AutoGenerateColumns = false, CanUserAddRows = false, Height = 95, HeadersVisibility = DataGridHeadersVisibility.Column, ItemsSource = new[] { "Column Alpha", "Column Beta" } }, "ParityColumnOnlyGrid");
        columnOnlyGrid.Columns.Add(new DataGridTextColumn { Header = "Name", Binding = new Binding(".") });
        panel.Children.Add(columnOnlyGrid);
        panel.Children.Add(new PeerlessMarker { Name = "PeerlessMarkerName" });
        var group = Id(new GroupBox { Header = "Parity group" }, "ParityGroup");
        group.Content = Id(new Button { Content = "Nested", Tag = "nested" }, "NestedButton");
        panel.Children.Add(group);
        var guarded = Id(new GuardedControl(), "GuardedControl");
        guarded.SetBinding(ContentControl.ContentProperty, new Binding("VisibleValue") { Source = guarded });
        fixture.Guarded = guarded;
        panel.Children.Add(guarded);
        var account = Id(new TextBox(), "AccountBinding");
        account.SetBinding(TextBox.TextProperty, new Binding("AccountNumber") { Source = fixture, Mode = BindingMode.OneWay });
        panel.Children.Add(account);
        panel.Children.Add(Id(dynamicTree, "DynamicTree"));
        panel.Children.Add(Id(new InventoryControl(), "InventoryControl"));
        panel.Children.Add(Id(new StatusControl(), "StatusControl"));
        panel.Children.Add(Id(new PasswordBox(), "PasswordBox"));
        var bound = Id(new TextBlock(), "BoundText"); bound.SetBinding(TextBlock.TextProperty, new Binding("Label") { Converter = new CountingConverter() }); panel.Children.Add(bound);
        var multi = Id(new TextBlock(), "MultiBinding"); var mb = new MultiBinding { Converter = new MultiConverter() }; mb.Bindings.Add(new Binding("Label")); mb.Bindings.Add(new Binding("Customer.Address.City")); multi.SetBinding(TextBlock.TextProperty, mb); panel.Children.Add(multi);
        var priority = Id(new TextBlock(), "PriorityBinding"); var pb = new PriorityBinding(); pb.Bindings.Add(new Binding("Missing")); pb.Bindings.Add(new Binding("Label")); priority.SetBinding(TextBlock.TextProperty, pb); panel.Children.Add(priority);
        var source = Id(new TextBox { Name = "BindingSource", Text = "source" }, "BindingSource"); panel.Children.Add(source);
        var element = Id(new TextBlock(), "ElementNameBinding"); element.SetBinding(TextBlock.TextProperty, new Binding("Text") { Source = source }); panel.Children.Add(element);
        var relative = Id(new TextBlock(), "RelativeSourceBinding"); relative.SetBinding(TextBlock.TextProperty, new Binding("FontSize") { RelativeSource = new RelativeSource(RelativeSourceMode.Self) }); panel.Children.Add(relative);
        var detailed = Id(new TextBlock(), "DetailedBinding"); detailed.SetBinding(TextBlock.TextProperty, new Binding("Label") { StringFormat = "[{0}]", FallbackValue = "fallback", TargetNullValue = "(null)", ConverterParameter = "cp", ConverterCulture = CultureInfo.InvariantCulture, BindingGroupName = "fixtureGroup", NotifyOnTargetUpdated = true, Mode = BindingMode.OneWay }); panel.Children.Add(detailed);
        var invalid = Id(new TextBox(), "ValidationError"); var validation = new Binding("Label") { ValidatesOnExceptions = true, UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged }; validation.ValidationRules.Add(new AlwaysInvalid()); invalid.SetBinding(TextBox.TextProperty, validation); panel.Children.Add(invalid); invalid.Text = "invalid"; invalid.GetBindingExpression(TextBox.TextProperty)?.UpdateSource();
        popup = new Popup { Child = Id(new Button { Content = "Popup content" }, "PopupContent"), PlacementTarget = fixture, Placement = PlacementMode.Bottom }; panel.Children.Add(popup);
        var duplicates = new StackPanel { Orientation = Orientation.Horizontal }; for (int i = 0; i < 2; i++) duplicates.Children.Add(Id(new Button { Content = "Duplicate", Width = 100, Height = 25 }, "Duplicate")); panel.Children.Add(duplicates);
        rows = Id(new ListBox { Height = 100, ItemsSource = Enumerable.Range(0, 10000).Select(i => "Row " + i).ToArray() }, "VirtualRows"); VirtualizingPanel.SetIsVirtualizing(rows, true); VirtualizingPanel.SetVirtualizationMode(rows, VirtualizationMode.Recycling); panel.Children.Add(rows);
        panel.Children.Add(Id(new PeerControl { Content = "Custom peer" }, "CustomPeer"));
        var text = Id(new TextBlock(), "ContentElement"); text.Inlines.Add(new Hyperlink(new Run("Hyperlink"))); panel.Children.Add(text);
        panel.Children.Add(Id(new ChildHost { Width = 100, Height = 25 }, "NativeHost"));
        panel.Children.Add(Id(new RichTextBox { Height = 80, Document = new FlowDocument(new Paragraph(new Run("Flow document fixture"))) }, "RichText"));
        panel.Children.Add(new NameOnlyButton { Name = "OnlyXName", Content = "Name-only target" });
        var suggestionLeft = Id(new GroupBox { Content = new Button { Content = "Scoped suggestion" } }, "SuggestionLeft");
        var suggestionRight = Id(new GroupBox { Content = new Button { Content = "Scoped suggestion" } }, "SuggestionRight");
        panel.Children.Add(suggestionLeft); panel.Children.Add(suggestionRight);
        panel.Children.Add(new Scheduling.Internal.SchedulePanel());
    }
    /// <summary>A button with a based-on Style (a setter that is a DynamicResource, property and data triggers), a template with a named part and local resources.</summary>
    private static Button StylingButton()
    {
        var button = Id(new Button { Content = "Styled button" }, "StylingButton");
        button.Resources.Add("Accent", new SolidColorBrush(Colors.Crimson));
        button.Resources.Add("StyleTitle", "Styled");
        button.Resources.Add(typeof(CheckBox), new Style(typeof(CheckBox)));
        var baseStyle = new Style(typeof(Button));
        baseStyle.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(6)));
        baseStyle.Setters.Add(new Setter(Control.ForegroundProperty, new DynamicResourceExtension("Accent")));
        var style = new Style(typeof(Button), baseStyle);
        style.Setters.Add(new Setter(Control.FontWeightProperty, FontWeights.Bold));
        var disabled = new Trigger { Property = UIElement.IsEnabledProperty, Value = false };
        disabled.Setters.Add(new Setter(UIElement.OpacityProperty, 0.5));
        style.Triggers.Add(disabled);
        var hover = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
        hover.Setters.Add(new Setter(UIElement.OpacityProperty, 0.8));
        style.Triggers.Add(hover);
        var data = new DataTrigger { Binding = new Binding("Label"), Value = "Ready" };
        data.Setters.Add(new Setter(ContentControl.ContentProperty, "Ready"));
        style.Triggers.Add(data);
        button.Style = style;
        var frame = new FrameworkElementFactory(typeof(Border), "PART_Frame");
        frame.SetValue(Border.BackgroundProperty, Brushes.WhiteSmoke);
        frame.AppendChild(new FrameworkElementFactory(typeof(ContentPresenter), "PART_Content"));
        button.Template = new ControlTemplate(typeof(Button)) { VisualTree = frame };
        return button;
    }

    private static T Id<T>(T control, string id) where T : DependencyObject { AutomationProperties.SetAutomationId(control, id); return control; }
    private static Window BuildControlsWindow()
    {
        var effect = Id(new TextBlock { Text = "Ready" }, "ControlsEffect");
        void Say(string text) => effect.Text = text;
        var panel = new StackPanel { Margin = new Thickness(8) };
        panel.Children.Add(effect);

        MenuItem Item(string header, string id, string? says = null)
        {
            var item = Id(new MenuItem { Header = header }, id);
            if (says != null) item.Click += (_, _) => Say(says);
            return item;
        }
        var menu = Id(new Menu(), "ControlsMenu");
        var file = Item("File", "MenuFile"); file.Items.Add(Item("Open", "MenuOpen", "Open clicked"));
        var recent = Item("Recent", "MenuRecent"); recent.Items.Add(Item("Report.txt", "MenuRecentReport", "Recent Report.txt")); file.Items.Add(recent);
        var edit = Item("Edit", "MenuEdit"); edit.Items.Add(Item("Copy", "MenuCopy", "Copy clicked"));
        menu.Items.Add(file); menu.Items.Add(edit); panel.Children.Add(menu);

        var contextTarget = Id(new Button { Content = "Context target", Width = 140, HorizontalAlignment = HorizontalAlignment.Left }, "ContextTarget");
        var context = new ContextMenu(); context.Items.Add(Item("Paste", "ContextPaste", "Paste clicked"));
        var more = Item("More", "ContextMore"); more.Items.Add(Item("Deep", "ContextDeep", "Deep clicked")); context.Items.Add(more);
        contextTarget.ContextMenu = context; panel.Children.Add(contextTarget);

        TreeViewItem Node(string header, params TreeViewItem[] children)
        {
            var node = new TreeViewItem { Header = header, IsExpanded = false };
            foreach (var child in children) node.Items.Add(child);
            return node;
        }
        var tree = Id(new TreeView { Height = 100 }, "ControlsTree");
        tree.Items.Add(Node("Root", Node("Child A", Node("Leaf 1"), Node("Leaf 2")), Node("Child B", Node("Leaf 3"))));
        tree.Items.Add(Node("Other"));
        tree.SelectedItemChanged += (_, e) => { if (e.NewValue is TreeViewItem selected) Say("Selected " + selected.Header); };
        panel.Children.Add(tree);

        var multi = Id(new ListBox { Height = 100, SelectionMode = SelectionMode.Extended, ItemsSource = new[] { "One", "Two", "Three", "Four", "Five", "Six" } }, "MultiList");
        multi.SelectionChanged += (_, _) => Say("Selected: " + string.Join(", ", multi.Items.Cast<object>().Where(item => multi.SelectedItems.Contains(item)).Select(item => item.ToString())));
        panel.Children.Add(multi);

        var rowsGrid = Id(new DataGrid { AutoGenerateColumns = false, CanUserAddRows = false, SelectionMode = DataGridSelectionMode.Extended, SelectionUnit = DataGridSelectionUnit.FullRow, Height = 120 }, "RowsGrid");
        rowsGrid.Columns.Add(new DataGridTextColumn { Header = "Name", Binding = new Binding("Name") });
        rowsGrid.Columns.Add(new DataGridTextColumn { Header = "Qty", Binding = new Binding("Qty") });
        rowsGrid.Columns.Add(new DataGridTextColumn { Header = "City", Binding = new Binding("City") });
        rowsGrid.ItemsSource = new[] { new GridRow("Apple", 3, "Paris"), new GridRow("Banana", 5, "Rome"), new GridRow("Cherry", 7, "Oslo") };
        panel.Children.Add(rowsGrid);

        var slider = Id(new Slider { Minimum = 0, Maximum = 100, Value = 20 }, "VolumeSlider");
        slider.ValueChanged += (_, e) => Say("Volume " + (int)e.NewValue);
        panel.Children.Add(slider);
        var date = Id(new DatePicker { SelectedDate = new DateTime(2026, 1, 15) }, "StartDate");
        date.SelectedDateChanged += (_, _) => { if (date.SelectedDate is DateTime picked) Say("Date " + picked.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)); };
        panel.Children.Add(date);
        panel.Children.Add(Id(new ProgressBar { Minimum = 0, Maximum = 100, Value = 40, Height = 16 }, "LoadProgress"));
        panel.Children.Add(Id(new Expander { Header = "Details", Content = Id(new TextBlock { Text = "Details content" }, "DetailsText") }, "DetailsExpander"));
        var bold = Id(new ToggleButton { Content = "Bold", Width = 80, HorizontalAlignment = HorizontalAlignment.Left }, "BoldToggle");
        bold.Checked += (_, _) => Say("Bold on"); bold.Unchecked += (_, _) => Say("Bold off");
        panel.Children.Add(bold);
        var link = Id(new Hyperlink(new Run("Help")), "HelpLink");
        link.Click += (_, _) => Say("Link clicked");
        var linkText = new TextBlock(); linkText.Inlines.Add(link); panel.Children.Add(linkText);

        var toolbar = Id(new ToolBar(), "MainToolBar");
        var toolNew = Id(new Button { Content = "New" }, "ToolNew"); toolNew.Click += (_, _) => Say("Tool new");
        toolbar.Items.Add(toolNew); toolbar.Items.Add(Id(new Button { Content = "Save" }, "ToolSave"));
        panel.Children.Add(toolbar);
        var status = Id(new StatusBar(), "MainStatusBar");
        status.Items.Add(new StatusBarItem { Content = Id(new TextBlock { Text = "Status ready" }, "StatusText") });
        panel.Children.Add(status);
        panel.Children.Add(Id(new ScrollBar { Orientation = Orientation.Horizontal, Minimum = 0, Maximum = 100, Value = 10, Height = 18 }, "HScroll"));

        // Labels, unlike Border, have an automation peer, so the AutomationIds are visible to UIA.
        var dragSource = Id(new Label { Content = "Drag me", Width = 120, Height = 40, Background = Brushes.LightBlue, HorizontalAlignment = HorizontalAlignment.Left }, "DragSource");
        dragSource.MouseMove += (_, e) => { if (e.LeftButton == MouseButtonState.Pressed) DragDrop.DoDragDrop(dragSource, "payload", DragDropEffects.Copy); };
        panel.Children.Add(dragSource);
        var dropTarget = Id(new Label { Content = "Drop here", Width = 200, Height = 80, AllowDrop = true, Background = Brushes.LightGreen, HorizontalAlignment = HorizontalAlignment.Left }, "DropTarget");
        dropTarget.Drop += (_, e) => Say("Dropped " + e.Data.GetData(DataFormats.Text));
        panel.Children.Add(dropTarget);

        var window = new Window { Title = "Controls", Width = 700, Height = 700, Content = new ScrollViewer { Content = panel } };
        AutomationProperties.SetAutomationId(window, "ControlsWindow");
        return window;
    }
    public void Scenario(string name, int value)
    {
        switch (name)
        {
            case "openLarge":
                if (large != null) break;
                var stack = new StackPanel();
                for (int i = 0; i < 1500; i++)
                {
                    var button = Id(new LargeButton { Key = "Large " + i, Height = 1 }, "Large" + i);
                    stack.Children.Add(button);
                }
                for (int i = 0; i < 3500; i++) stack.Children.Add(new PeerlessMarker());
                large = new Window { Title = "Large", Width = 600, Height = 700, Content = new ScrollViewer { Content = stack } };
                AutomationProperties.SetAutomationId(large, "LargeWindow");
                large.Closed += (_, _) => large = null; large.Show(); break;
            case "openControls":
                if (controls != null) break;
                controls = BuildControlsWindow(); controls.Closed += (_, _) => controls = null; controls.Show(); break;
            case "openPopup": popup.IsOpen = true; break;
            case "openDuplicateItems":
                var duplicateList = Id(new ListBox { ItemsSource = new[] { "Alpha", "Beta", "Beta", "Gamma" } }, "DuplicateItemsList");
                var duplicateWindow = new Window { Title = "Duplicate items", Width = 300, Height = 250, Content = duplicateList };
                AutomationProperties.SetAutomationId(duplicateWindow, "DuplicateItemsWindow");
                duplicateWindow.Show(); break;
            case "openSliding":
                // A drop-down that slides open the way a combo box does with Windows' animation on,
                // but slower: its list moves down inside a clipping border, so the top entry shows last.
                var choices = Id(new ListBox { Height = 90, Width = 160, ItemsSource = new[] { "Top choice", "Middle choice", "Bottom choice" } }, "SlideChoices");
                var slide = new TranslateTransform(0, -90); choices.RenderTransform = slide;
                var opener = Id(new Button { Content = "Open choices", Width = 160 }, "SlideOpener");
                var chosen = Id(new TextBlock { Text = "Nothing chosen" }, "SlideResult");
                var slidePopup = new Popup { Child = new Border { ClipToBounds = true, Background = Brushes.White, Child = choices }, PlacementTarget = opener, Placement = PlacementMode.Bottom, StaysOpen = true };
                choices.SelectionChanged += (_, _) => { if (choices.SelectedItem != null) chosen.Text = "Chose " + choices.SelectedItem; };
                opener.Click += (_, _) =>
                {
                    choices.SelectedItem = null;
                    slidePopup.IsOpen = true;
                    slide.BeginAnimation(TranslateTransform.YProperty, new DoubleAnimation(-90, 0, TimeSpan.FromMilliseconds(value == 0 ? 3000 : value)));
                };
                var slidePanel = new StackPanel(); slidePanel.Children.Add(opener); slidePanel.Children.Add(chosen); slidePanel.Children.Add(slidePopup);
                var slideWindow = new Window { Title = "Sliding choices", Width = 300, Height = 300, Content = slidePanel };
                AutomationProperties.SetAutomationId(slideWindow, "SlidingWindow");
                slideWindow.Show(); break;
            case "openVirtualItems":
                var items = Enumerable.Range(0, 5000).Select(index => new VirtualItem { Id = index, Name = "Item " + index, Enabled = index % 2 == 0 }).ToArray();
                var list = Id(new ListBox { Height = 250, ItemsSource = items, DisplayMemberPath = "Name" }, "VirtualItemsList");
                VirtualizingPanel.SetIsVirtualizing(list, true);
                VirtualizingPanel.SetVirtualizationMode(list, VirtualizationMode.Recycling);
                var virtualGrid = Id(new DataGrid { Height = 250, ItemsSource = items, AutoGenerateColumns = true, CanUserAddRows = false, EnableRowVirtualization = true }, "VirtualItemsGrid");
                var virtualPanel = new StackPanel(); virtualPanel.Children.Add(list); virtualPanel.Children.Add(virtualGrid);
                var virtualWindow = new Window { Title = "Virtual items", Width = 600, Height = 600, Content = virtualPanel };
                AutomationProperties.SetAutomationId(virtualWindow, "VirtualItemsWindow");
                virtualWindow.Show(); break;
            case "enableDelayed":
                parityDisabled.IsEnabled = false;
                var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(Math.Max(1, value)) };
                timer.Tick += (_, _) => { timer.Stop(); parityDisabled.IsEnabled = true; };
                timer.Start(); break;
            case "changeDataContext": DataContext = new ViewModel("fixture-" + ++generation); break;
            case "addDynamic": dynamicTree.Children.Add(Id(new Button { Content = "Dynamic " + value }, "Dynamic" + value)); break;
            case "clearDynamic": dynamicTree.Children.Clear(); break;
            case "sleepDispatcher": Counts.Hit("dispatcher.sleeping"); Thread.Sleep(1000); break;
            case "blockDispatcher": Counts.Hit("dispatcher.blocked"); FixtureState.Hang.Wait(); Counts.Hit("dispatcher.released"); break;
            case "scrollRows": rows.ScrollIntoView(rows.Items[Math.Max(0, Math.Min(value, rows.Items.Count - 1))]); break;
            case "openDeepTree":
                var deepRoot = new StackPanel();
                var deepParent = deepRoot;
                for (int level = 1; level <= 14; level++)
                {
                    var container = new StackPanel { Name = "Level" + level };
                    container.Children.Add(new TextBlock { Text = "Level " + level + " - a long descriptive label for the deeply nested fixture container" });
                    deepParent.Children.Add(container);
                    deepParent = container;
                }
                var deepWindow = new Window { Title = "Deep tree", Width = 700, Height = 700, Content = new ScrollViewer { Content = deepRoot } };
                AutomationProperties.SetAutomationId(deepWindow, "DeepTreeWindow");
                deepWindow.Show(); break;
            case "openSecondWindow":
                if (second != null) break;
                var thread = new Thread(() => { var window = new Window { Name = "SecondFixtureWindow", Title = "Fixture second dispatcher", Width = 300, Height = 200, Content = new Button { Content = "Second dispatcher" } }; AutomationProperties.SetAutomationId(window, "SecondWindow"); second = window; window.Closed += (_, _) => Dispatcher.CurrentDispatcher.BeginInvokeShutdown(DispatcherPriority.Background); window.Show(); Dispatcher.Run(); });
                thread.SetApartmentState(ApartmentState.STA); thread.IsBackground = true; thread.Start(); break;
            case "closeWindow": if (second != null) { var window = second; second = null; window.Dispatcher.BeginInvoke(new Action(window.Close)); } break;
            case "openHostedWinForms": if (hosted == null) { hosted = HostedWinForms.Open(); hosted.Closed += (_, _) => hosted = null; } break;
        }
    }
}
public sealed class GridRow
{
    public GridRow(string name, int qty, string city) { Name = name; Qty = qty; City = city; }
    public string Name { get; }
    public int Qty { get; }
    public string City { get; }
}
public sealed class InventoryControl : Control
{
    public int Quantity = 17;
    private readonly string warehouse = "north";
    public string Warehouse { get { Counts.Hit("Inventory.Warehouse"); return warehouse; } }
    public bool Available { get { Counts.Hit("Inventory.Available"); return true; } }
    public decimal UnitPrice { get { Counts.Hit("Inventory.UnitPrice"); return 12.5m; } }
}
public sealed class StatusControl : Control
{
    public string Code = "ready";
    public int Attempts { get { Counts.Hit("Status.Attempts"); return 3; } }
    public double Ratio { get { Counts.Hit("Status.Ratio"); return 0.75; } }
    public string Description { get { Counts.Hit("Status.Description"); return "fixture status"; } }
    public string LongUnicode { get { Counts.Hit("Status.LongUnicode"); return new string('x', 4095) + "??tail"; } }
}
public sealed class AlwaysInvalid : ValidationRule { public override ValidationResult Validate(object value, CultureInfo cultureInfo) => new(false, "fixture validation error"); }

public static class Program
{
    [STAThread] public static void Main(string[] args)
    {
        // Force the deliberately conflicting dependencies into the target before inspection.
        _ = Newtonsoft.Json.JsonConvert.SerializeObject(new { fixture = true });
        _ = JsonSerializer.Serialize(new { fixture = true });
#if NETFRAMEWORK
        _ = new System.Memory<byte>(new byte[1]).Length;
#endif
        for (int i = 0; i + 1 < args.Length; i++) if (args[i] == "--hash-report") HashReport(args[++i]);
        var app = new Application(); var window = new MainWindow();
        var server = new Thread(() => Serve(window)) { IsBackground = true }; server.Start();
        for (int i = 0; i + 1 < args.Length; i++) if (args[i] == "--scenario") { var scenario = args[++i]; window.Loaded += (_, _) => window.Scenario(scenario, 0); }
        app.Run(window);
    }
    private static void HashReport(string path)
    {
        var dir = AppDomain.CurrentDomain.BaseDirectory; var hashes = new SortedDictionary<string, string>();
        foreach (string file in Directory.GetFiles(dir).Where(f => new[] { ".exe", ".dll", ".config", ".json" }.Contains(Path.GetExtension(f), StringComparer.OrdinalIgnoreCase)))
        { using var sha = SHA256.Create(); using var stream = File.OpenRead(file); hashes[Path.GetFileName(file)] = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant(); }
        File.WriteAllText(path, JsonSerializer.Serialize(hashes));
    }
    private static NamedPipeServerStream CreatePipe()
    {
#if NETFRAMEWORK
        var security = new System.IO.Pipes.PipeSecurity(); var sid = System.Security.Principal.WindowsIdentity.GetCurrent().User!;
        security.SetAccessRuleProtection(true, false); security.AddAccessRule(new System.IO.Pipes.PipeAccessRule(sid, System.IO.Pipes.PipeAccessRights.FullControl, System.Security.AccessControl.AccessControlType.Allow));
        return new NamedPipeServerStream("WinTestKit.Fixture." + Process.GetCurrentProcess().Id, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.None, 4096, 4096, security);
#else
        return new NamedPipeServerStream("WinTestKit.Fixture." + Process.GetCurrentProcess().Id, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.CurrentUserOnly);
#endif
    }
    private static void Serve(MainWindow window)
    {
        while (true)
        {
            try
            {
                using var pipe = CreatePipe(); pipe.WaitForConnection(); using var reader = new StreamReader(pipe, Encoding.UTF8, false, 1024, true); using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 1024, true) { AutoFlush = true };
                string? line; while ((line = reader.ReadLine()) != null)
                {
                    try
                    {
                        using var json = JsonDocument.Parse(line); var root = json.RootElement; var cmd = root.GetProperty("cmd").GetString(); object response = new { ok = true };
                        if (cmd == "counters") response = Counts.Snapshot();
                        else if (cmd == "reset") Counts.Reset();
                        else if (cmd == "gcCollect") { GC.Collect(); GC.WaitForPendingFinalizers(); GC.Collect(); }
                        else if (cmd == "exit") window.Dispatcher.BeginInvoke(new Action(() => Application.Current.Shutdown()));
                        else if (cmd == "scenario")
                        {
                            string name = root.GetProperty("name").GetString() ?? ""; int value = root.TryGetProperty("value", out var v) ? v.GetInt32() : 0;
                            if (name == "releaseHang") FixtureState.Hang.Set(); else if (name == "resetHang") FixtureState.Hang.Reset(); else if (name == "setSlowDelay") FixtureState.Delay = Math.Max(0, Math.Min(value, 60000)); else if (name == "openControls") window.Dispatcher.Invoke(new Action(() => window.Scenario(name, value))); else window.Dispatcher.BeginInvoke(new Action(() => window.Scenario(name, value)));
                        }
                        else response = new { error = "unknown command" };
                        writer.WriteLine(JsonSerializer.Serialize(response));
                    }
                    catch (Exception ex) { writer.WriteLine(JsonSerializer.Serialize(new { error = ex.Message })); }
                }
            }
            catch (Exception) { Thread.Sleep(100); }
        }
    }
}

