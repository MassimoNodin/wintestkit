using System;
using System.Collections.Generic;
using System.Windows.Controls;

namespace WinTestKit.Fixture.Scheduling.Internal;

public interface IScheduleEngine
{
    int VisibleSlots { get; }
    int FrozenLanes { get; set; }
    int SlotCount { get; }
}

internal sealed class ScheduleEngine : IScheduleEngine
{
    public int VisibleSlots { get; } = 12;
    public int FrozenLanes { get; set; } = 3;
    public bool IsLocked { get; private set; }
    public double ZoomFactor => 1.25;
    public string Title => "Week 12";
    public IReadOnlyList<int> LaneHeights => lanes;
    public object? PendingDrag => null;
    public int ThrowingTotal => throw new InvalidOperationException("not ready");
    int IScheduleEngine.SlotCount => 48;
    private int HiddenScore => 7;
    public int this[int index] => index;
    public int WriteOnlyMarker { set { } }
    private readonly List<int> lanes = new() { 20, 24, 28 };
    #pragma warning disable CS0169
    private object? dragState;
    private int scrollX;
    #pragma warning restore CS0169
    private readonly LaneRenderer renderer = new();
    private const int MaximumLaneWidth = 400;
    private static readonly TimeSpan RefreshInterval = TimeSpan.FromSeconds(30);
}

internal sealed class LaneRenderer
{
    public string Mode => "Compact";
    public int Padding => 4;
}

public class HiddenBase { public int Value => 1; }
public sealed class HiddenDerived : HiddenBase { public new int Value => 2; }

public sealed class SchedulePanel : Border
{
    public HiddenDerived HiddenModel { get; } = new HiddenDerived();
    public IScheduleEngine EngineInterface { get; } = new ScheduleEngine();
    public SchedulePanel() { Name = "schedulePanel"; Child = new TextBlock { Text = "Schedule panel" }; }
}
