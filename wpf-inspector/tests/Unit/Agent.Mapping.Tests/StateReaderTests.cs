using System;
using System.Threading.Tasks;
using System.Runtime.InteropServices;
using System.Windows.Interop;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using WinTestKit.Inspector.Agent.Mapping;
using WinTestKit.Inspector.Agent.State;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace WinTestKit.Inspector.Agent.Mapping.Tests
{
    [Trait("Category", "Unit")]
    [Collection("WPF dispatchers")]
    public sealed class StateReaderTests
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct NativeRect { public int Left, Top, Right, Bottom; }
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hwnd, out NativeRect rect);

        [Fact]
        public async Task WindowRootUsesOuterFrameAndHostedRootUsesVisualBounds()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var window = new Window { Width = 300, Height = 200, ShowInTaskbar = false };
                    var parameters = new HwndSourceParameters("hosted") { Width = 200, Height = 120, WindowStyle = unchecked((int)0x90000000) };
                    using (var source = new HwndSource(parameters))
                    {
                        var root = new UserControl();
                        source.RootVisual = root;
                        try
                        {
                            window.Show(); window.UpdateLayout(); root.UpdateLayout();
                            var adapter = new PeerRuntimeIdAdapter();
                            var handle = new WindowInteropHelper(window).Handle;
                            Assert.True(GetWindowRect(handle, out NativeRect frame));
                            var expected = ScreenCoordinates.Physical(handle, new Rect(frame.Left, frame.Top, frame.Right - frame.Left, frame.Bottom - frame.Top));
                            var bounds = StateReader.Read(window, new ObjectRef(), adapter).Bounds;
                            Assert.NotNull(bounds);
                            Assert.Equal(expected.X, bounds!.X); Assert.Equal(expected.Y, bounds.Y);
                            Assert.Equal(expected.Width, bounds.Width); Assert.Equal(expected.Height, bounds.Height);
                            var hosted = StateReader.Read(root, new ObjectRef(), adapter).Bounds;
                            var start = root.PointToScreen(new Point());
                            var end = root.PointToScreen(new Point(root.RenderSize.Width, root.RenderSize.Height));
                            var visual = ScreenCoordinates.Physical(source.Handle, new Rect(start, end));
                            Assert.NotNull(hosted);
                            Assert.Equal(visual.X, hosted!.X); Assert.Equal(visual.Y, hosted.Y);
                            Assert.Equal(visual.Width, hosted.Width); Assert.Equal(visual.Height, hosted.Height);
                        }
                        finally { window.Close(); }
                    }
                }).Task;
            }
        }

        [Fact]
        public async Task HwndHostReportsItsOwnChildHandle()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var host = new NestedHwndHost { Width = 150, Height = 50 };
                    var window = new Window { Content = host, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        Assert.NotEqual(IntPtr.Zero, host.Handle);
                        var state = StateReader.Read(host, new ObjectRef(), new PeerRuntimeIdAdapter());
                        Assert.Equal(new System.Windows.Interop.WindowInteropHelper(window).Handle.ToInt64(), state.WindowHandle);
                        Assert.Equal(host.Handle.ToInt64(), state.HostedWindowHandle);
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }

        [Fact]
        public async Task ShownButtonGeometryAndRuntimeIdFollowWpf()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var button = new Button { Content = "button", Width = 120, Height = 40 };
                    var window = new Window { Left = -300, Top = 20, Width = 300, Height = 200, Content = button, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        var adapter = new PeerRuntimeIdAdapter();
                        var state = StateReader.Read(button, new ObjectRef(), adapter);
                        Point point = button.PointToScreen(new Point());
                        Point end = button.PointToScreen(new Point(button.ActualWidth, button.ActualHeight));
                        Assert.NotNull(state.Bounds);
                        Assert.Equal(point.X, state.Bounds!.X, 4);
                        Assert.Equal(point.Y, state.Bounds.Y, 4);
                        Assert.Equal(end.X - point.X, state.Bounds.Width, 4);
                        Assert.Equal(end.Y - point.Y, state.Bounds.Height, 4);
                        Assert.True(state.Visible);
                        Assert.True(state.IsKeyboardFocusable);
                        button.Focus();
                        Assert.Equal(button.IsKeyboardFocused, StateReader.Read(button, new ObjectRef(), adapter).Focused);
                        Assert.NotNull(state.UiaRuntimeId);
                        Assert.Equal(adapter.GetRuntimeId(PeerRuntimeIdAdapter.ResolveSingleElement(button)!), state.UiaRuntimeId);
                        button.IsEnabled = false;
                        Assert.False(StateReader.Read(button, new ObjectRef(), adapter).IsKeyboardFocusable);
                        button.Visibility = System.Windows.Visibility.Hidden; window.UpdateLayout();
                        Assert.False(StateReader.Read(button, new ObjectRef(), adapter).Visible);
                        button.Visibility = System.Windows.Visibility.Collapsed; window.UpdateLayout();
                        var hidden = StateReader.Read(button, new ObjectRef(), adapter);
                        Assert.False(hidden.Visible); Assert.Null(hidden.Bounds);
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }

        [Fact]
        public async Task OpacityAndTemplatePartsAreReported()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var combo = new ComboBox { Width = 120, Height = 40 };
                    var panel = new StackPanel(); panel.Children.Add(combo);
                    var window = new Window { Width = 300, Height = 200, Content = panel, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        var adapter = new PeerRuntimeIdAdapter();
                        var state = StateReader.Read(combo, new ObjectRef(), adapter);
                        Assert.Contains(state.Parts, part => part.Role == "comboDropDown" && part.Bounds != null);
                        panel.Opacity = 0;
                        Assert.False(StateReader.Read(combo, new ObjectRef(), adapter).Visible);
                        Assert.Null(StateReader.Read(new DrawingVisual(), new ObjectRef(), adapter).UiaRuntimeId);
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }
        [Fact]
        public async Task DataGridRowExposesClickableHeader()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var grid = new DataGrid { ItemsSource = new[] { "one", "two" } };
                    var window = new Window { Width = 300, Height = 200, Content = grid, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        var row = Assert.IsType<DataGridRow>(grid.ItemContainerGenerator.ContainerFromIndex(0));
                        var state = StateReader.Read(row, new ObjectRef(), new PeerRuntimeIdAdapter());
                        var part = Assert.Single(state.Parts, item => item.Role == "gridRowHeader");
                        Assert.NotNull(part.Bounds);
                        Assert.Equal("gridRowHeader", PartGeometry.FromJson(part.ToJson()).Role);
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }

        [Fact]
        public async Task ScrollBarTemplateExposesTrackAndThumb()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var bar = new System.Windows.Controls.Primitives.ScrollBar { Orientation = Orientation.Vertical, Width = 30, Height = 150, Maximum = 100, ViewportSize = 20 };
                    var window = new Window { Width = 200, Height = 200, Content = bar, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        var state = StateReader.Read(bar, new ObjectRef(), new PeerRuntimeIdAdapter());
                        Assert.Contains(state.Parts, part => part.Role == "scrollTrack");
                        Assert.Contains(state.Parts, part => part.Role == "scrollThumb");
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }

        [Fact]
        public async Task ScrollViewportClipsAndHidesScrolledOutElements()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var button = new Button { Height = 80, Width = 100, Content = "item" };
                    var panel = new StackPanel(); panel.Children.Add(button); panel.Children.Add(new Border { Height = 500 });
                    var scroll = new ScrollViewer { Height = 50, Width = 150, Content = panel, VerticalScrollBarVisibility = ScrollBarVisibility.Visible };
                    var window = new Window { Width = 300, Height = 200, Content = scroll, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        var adapter = new PeerRuntimeIdAdapter();
                        var partial = StateReader.Read(button, new ObjectRef(), adapter);
                        Assert.True(partial.Visible); Assert.True(partial.Clipped);
                        Assert.NotNull(partial.ClickPoint);
                        Assert.True(partial.ClickPoint!.Y >= partial.Bounds!.Y && partial.ClickPoint.Y < partial.Bounds.Y + 50);
                        scroll.ScrollToVerticalOffset(200); window.UpdateLayout();
                        var outOfView = StateReader.Read(button, new ObjectRef(), adapter);
                        Assert.False(outOfView.Visible); Assert.True(outOfView.Offscreen); Assert.Null(outOfView.ClickPoint);
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }

        [Fact]
        public async Task ClickPointHonorsClipAndOcclusion()
        {
            using (var ui = new DispatcherThread())
            {
                await ui.Dispatcher.InvokeAsync(() =>
                {
                    var button = new Button { Width = 100, Height = 80, HorizontalAlignment = HorizontalAlignment.Left, VerticalAlignment = VerticalAlignment.Top };
                    var grid = new Grid(); grid.Children.Add(button);
                    var window = new Window { Width = 240, Height = 200, Content = grid, ShowInTaskbar = false };
                    try
                    {
                        window.Show(); window.UpdateLayout();
                        var adapter = new PeerRuntimeIdAdapter();
                        Assert.NotNull(StateReader.Read(button, new ObjectRef(), adapter).ClickPoint);
                        grid.Clip = new RectangleGeometry(new Rect(0, 0, 30, 80));
                        var rect = StateReader.Read(button, new ObjectRef(), adapter);
                        Assert.True(rect.Clipped); Assert.NotNull(rect.ClickPoint);
                        grid.Clip = new EllipseGeometry(new Point(15, 40), 15, 30);
                        Assert.NotNull(StateReader.Read(button, new ObjectRef(), adapter).ClickPoint);
                        grid.Clip = null;
                        var cover = new Border { Background = Brushes.Black, HorizontalAlignment = HorizontalAlignment.Stretch, VerticalAlignment = VerticalAlignment.Stretch };
                        grid.Children.Add(cover); window.UpdateLayout();
                        Assert.Null(StateReader.Read(button, new ObjectRef(), adapter).ClickPoint);
                        grid.Children.Remove(cover); button.Visibility = System.Windows.Visibility.Hidden; window.UpdateLayout();
                        Assert.Null(StateReader.Read(button, new ObjectRef(), adapter).ClickPoint);
                        button.Visibility = System.Windows.Visibility.Visible; button.Width = 0; window.UpdateLayout();
                        Assert.Null(StateReader.Read(button, new ObjectRef(), adapter).ClickPoint);
                    }
                    finally { window.Close(); }
                }).Task;
            }
        }

    }
}

