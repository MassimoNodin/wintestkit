using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Interop;
using System.Windows.Media;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Agent.Mapping;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.State
{
    internal static class StateReader
    {
        // Limit both traversal and output to bound work on the dispatcher.
        private const int MaxParts = 64;
        private const int MaxVisited = 4096;

        internal static ElementState Read(object target, ObjectRef handle, IPeerRuntimeIdAdapter adapter)
        {
            if (WinFormsNative.IsWinFormsObject(target)) return WinFormsNative.ReadState(target, handle);
            var dependency = target as DependencyObject;
            UIElement? element = target as UIElement;
            ContentElement? content = target as ContentElement;
            Visual? visual = element as Visual;
            if (visual == null && content != null)
            {
                DependencyObject? parent = ContentOperations.GetParent(content);
                while (parent != null && !(parent is Visual)) parent = LogicalTreeHelper.GetParent(parent);
                visual = parent as Visual;
            }
            var source = visual == null ? null : PresentationSource.FromVisual(visual) as HwndSource;
            Matrix scale = source?.CompositionTarget?.TransformToDevice ?? Matrix.Identity;
            Rect? bounds = visual == null ? null : Bounds(visual);
            // A Window root reports its HWND outer frame; other visuals retain their own bounds.
            Rect? reportedBounds = bounds;
            if (bounds.HasValue && visual is Window && source?.RootVisual == visual && GetWindowRect(source.Handle, out NativeRect frame))
                reportedBounds = new Rect(frame.Left, frame.Top, frame.Right - frame.Left, frame.Bottom - frame.Top);
            bool isVisible = element?.IsVisible ?? (visual as UIElement)?.IsVisible ?? false;
            bool enabled = element?.IsEnabled ?? content?.IsEnabled ?? false;
            bool focused = element?.IsKeyboardFocused ?? content?.IsKeyboardFocused ?? false;
            bool focusable = element?.Focusable ?? content?.Focusable ?? false;
            Rect intersection = bounds ?? Rect.Empty;
            bool transparent = false;
            bool explicitClip = false;
            for (DependencyObject? node = visual; node != null; node = VisualTreeHelper.GetParent(node))
            {
                if (node is UIElement ui)
                {
                    if (ui.Opacity <= 0) transparent = true;
                    if (ui.Clip != null) { explicitClip = true; Intersect(ref intersection, ScreenRect((Visual)ui, ui.Clip.Bounds)); }
                    if (ui.ClipToBounds || ui is ScrollContentPresenter)
                        Intersect(ref intersection, ScreenRect((Visual)ui, new Rect(new Point(), ui.RenderSize)));
                }
            }
            bool clipped = explicitClip || (bounds.HasValue && intersection != bounds.Value);
            bool visible = isVisible && !transparent && bounds.HasValue && !intersection.IsEmpty;
            var peer = dependency == null ? null : PeerRuntimeIdAdapter.ResolveSingleElement(dependency);
            int[]? id = peer == null || !adapter.IsAvailable ? null : adapter.GetRuntimeId(peer);
            return new ElementState
            {
                Handle = handle,
                WindowHandle = source == null || source.Handle == IntPtr.Zero ? (long?)null : source.Handle.ToInt64(),
                HostedWindowHandle = target is HwndHost host && host.Handle != IntPtr.Zero ? host.Handle.ToInt64() : (long?)null,
                Bounds = reportedBounds.HasValue ? Dto(ScreenCoordinates.Physical(source?.Handle ?? IntPtr.Zero, reportedBounds.Value)) : null,
                VisibleBounds = visible ? Dto(ScreenCoordinates.Physical(source?.Handle ?? IntPtr.Zero, reportedBounds != bounds && !clipped ? reportedBounds!.Value : intersection)) : null,
                ClickPoint = visible && visual != null ? ClickPoint(visual, source, intersection) : null,
                Dpi = new PointDto { X = 96 * scale.M11, Y = 96 * scale.M22 },
                Visible = visible,
                Clipped = clipped,
                Offscreen = !visible || !OnMonitor(intersection),
                Enabled = enabled,
                Focused = focused,
                IsKeyboardFocusable = focusable && enabled && isVisible,
                Parts = Parts(element as Control),
                UiaRuntimeId = id != null && id.Length > 0 ? id : null
            };
        }

        private static PointDto? ClickPoint(Visual visual, HwndSource? source, Rect visible)
        {
            if (source?.RootVisual == null || visible.IsEmpty || visible.Width <= 0 || visible.Height <= 0) return null;
            double[] offsets = { 0.5, 0.25, 0.75 };
            foreach (double y in offsets)
            foreach (double x in offsets)
            {
                var screen = new Point(Math.Round(visible.Left + visible.Width * x), Math.Round(visible.Top + visible.Height * y));
                if (!visible.Contains(screen)) continue;
                bool valid = true;
                for (DependencyObject? node = visual; node != null; node = VisualTreeHelper.GetParent(node))
                {
                    if (node is UIElement ui && (!ui.IsVisible || ui.Opacity <= 0 || (ui.Clip != null && !ui.Clip.FillContains(((Visual)ui).PointFromScreen(screen)))))
                    { valid = false; break; }
                }
                if (!valid) continue;
                var hit = VisualTreeHelper.HitTest(source.RootVisual, source.RootVisual.PointFromScreen(screen));
                for (DependencyObject? node = hit?.VisualHit; node != null; node = VisualTreeHelper.GetParent(node))
                    if (node == visual) { var physical = ScreenCoordinates.Convert(source.Handle, screen, true); return new PointDto { X = physical.X, Y = physical.Y }; }
            }
            return null;
        }

        private static Rect? Bounds(Visual visual)
        {
            if (!(visual is UIElement ui) || !ui.IsVisible || ui.RenderSize.Width <= 0 || ui.RenderSize.Height <= 0 || PresentationSource.FromVisual(visual) == null) return null;
            Rect result = ScreenRect(visual, new Rect(new Point(), ui.RenderSize));
            return result.IsEmpty || result.Width <= 0 || result.Height <= 0 ? (Rect?)null : result;
        }
        private static Rect ScreenRect(Visual visual, Rect rect)
        {
            if (rect.IsEmpty) return Rect.Empty;
            try
            {
                Point a = visual.PointToScreen(rect.TopLeft), b = visual.PointToScreen(rect.TopRight);
                Point c = visual.PointToScreen(rect.BottomLeft), d = visual.PointToScreen(rect.BottomRight);
                double left = Math.Min(Math.Min(a.X, b.X), Math.Min(c.X, d.X));
                double top = Math.Min(Math.Min(a.Y, b.Y), Math.Min(c.Y, d.Y));
                double right = Math.Max(Math.Max(a.X, b.X), Math.Max(c.X, d.X));
                double bottom = Math.Max(Math.Max(a.Y, b.Y), Math.Max(c.Y, d.Y));
                return new Rect(left, top, right - left, bottom - top);
            }
            catch (InvalidOperationException) { return Rect.Empty; }
        }
        private static void Intersect(ref Rect current, Rect clip) { current.Intersect(clip); }
        private static RectDto Dto(Rect r) => new RectDto { X = r.X, Y = r.Y, Width = r.Width, Height = r.Height };

        // A part has no clip field in the wire format. Hide its rectangle unless it is
        // fully visible through every ancestor clip and opacity.
        private static Rect? SafePartBounds(Visual visual)
        {
            Rect? bounds = Bounds(visual);
            if (!bounds.HasValue) return null;
            Rect intersection = bounds.Value;
            for (DependencyObject? node = visual; node != null; node = VisualTreeHelper.GetParent(node))
            {
                if (node is UIElement ui)
                {
                    if (!ui.IsVisible || ui.Opacity <= 0) return null;
                    if (ui.Clip != null) return null;
                    if (ui.ClipToBounds || ui is ScrollContentPresenter)
                        Intersect(ref intersection, ScreenRect((Visual)ui, new Rect(new Point(), ui.RenderSize)));
                }
            }
            if (intersection != bounds.Value) return null;
            var source = PresentationSource.FromVisual(visual) as HwndSource;
            return ScreenCoordinates.Physical(source?.Handle ?? IntPtr.Zero, bounds.Value);
        }

        private static IReadOnlyList<PartGeometry> Parts(Control? control)
        {
            var parts = new List<PartGeometry>();
            if (control == null) return parts;
            var stack = new Stack<DependencyObject>(); stack.Push(control);
            int visited = 0;
            while (stack.Count > 0 && parts.Count < MaxParts && visited++ < MaxVisited)
            {
                DependencyObject node = stack.Pop();
                if (node is FrameworkElement fe && fe.TemplatedParent == control && !string.IsNullOrEmpty(fe.Name))
                {
                    Rect? bounds = SafePartBounds(fe);
                    parts.Add(new PartGeometry { Name = fe.Name, Role = Role(control, fe), Bounds = bounds.HasValue ? Dto(bounds.Value) : null });
                }
                if (control is DataGridRow && node is DataGridRowHeader rowHeader && parts.Count < MaxParts)
                {
                    Rect? rowHeaderBounds = SafePartBounds(rowHeader);
                    parts.Add(new PartGeometry { Name = "RowHeader", Role = "gridRowHeader", Bounds = rowHeaderBounds.HasValue ? Dto(rowHeaderBounds.Value) : null });
                }
                if (control is DataGrid && node is DataGridColumnHeader header && parts.Count < MaxParts &&
                    !(header.TemplatedParent == control && !string.IsNullOrEmpty(header.Name)))
                {
                    Rect? headerBounds = SafePartBounds(header);
                    parts.Add(new PartGeometry { Name = string.IsNullOrEmpty(header.Name) ? "ColumnHeader" : header.Name, Role = "gridColumnHeader", Bounds = headerBounds.HasValue ? Dto(headerBounds.Value) : null });
                }
                // WPF's default Track.Thumb is an unnamed template object.
                if (control is ScrollBar && node is Track track && track.TemplatedParent == control && track.Thumb != null && (track.Thumb.TemplatedParent != control || string.IsNullOrEmpty(track.Thumb.Name)) && parts.Count < MaxParts)
                {
                    Rect? thumbBounds = SafePartBounds(track.Thumb);
                    parts.Add(new PartGeometry { Name = string.IsNullOrEmpty(track.Thumb.Name) ? "Thumb" : track.Thumb.Name, Role = "scrollThumb", Bounds = thumbBounds.HasValue ? Dto(thumbBounds.Value) : null });
                }
                int count = VisualTreeHelper.GetChildrenCount(node);
                for (int i = count - 1; i >= 0; i--) stack.Push(VisualTreeHelper.GetChild(node, i));
            }
            return parts;
        }
        private static string Role(Control control, FrameworkElement part)
        {
            string name = part.Name;
            if (control is ComboBox && (name == "PART_DropDown" || part is ToggleButton)) return "comboDropDown";
            if (control is TreeViewItem && name.IndexOf("Expander", StringComparison.OrdinalIgnoreCase) >= 0) return "treeItemExpander";
            if (control is Expander && part is ToggleButton) return "expanderToggle";
            if (part is DataGridColumnHeader) return "gridColumnHeader";
            if (control is ScrollBar)
            {
                if (part is Thumb) return "scrollThumb";
                if (part is Track) return "scrollTrack";
                if (name.IndexOf("LineUp", StringComparison.OrdinalIgnoreCase) >= 0 || name.IndexOf("LineLeft", StringComparison.OrdinalIgnoreCase) >= 0) return "scrollDecrement";
                if (name.IndexOf("LineDown", StringComparison.OrdinalIgnoreCase) >= 0 || name.IndexOf("LineRight", StringComparison.OrdinalIgnoreCase) >= 0) return "scrollIncrement";
            }
            return "templatePart";
        }
        [StructLayout(LayoutKind.Sequential)] private struct NativeRect { public int Left, Top, Right, Bottom; }
        [StructLayout(LayoutKind.Sequential)] private struct MonitorInfo { public int Size; public NativeRect Monitor, Work; public int Flags; }
        private delegate bool MonitorCallback(IntPtr monitor, IntPtr dc, ref NativeRect bounds, IntPtr data);
        [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr hwnd, out NativeRect rect);
        [DllImport("user32.dll")] private static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr clip, MonitorCallback callback, IntPtr data);
        [DllImport("user32.dll", CharSet = CharSet.Auto)] private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);
        private static bool OnMonitor(Rect rect)
        {
            if (rect.IsEmpty) return false;
            bool found = false;
            EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (IntPtr monitor, IntPtr dc, ref NativeRect bounds, IntPtr data) =>
            {
                var info = new MonitorInfo { Size = Marshal.SizeOf(typeof(MonitorInfo)) };
                if (GetMonitorInfo(monitor, ref info) && rect.Right > info.Work.Left && rect.Left < info.Work.Right && rect.Bottom > info.Work.Top && rect.Top < info.Work.Bottom)
                { found = true; return false; }
                return true;
            }, IntPtr.Zero);
            return found;
        }
    }
}

