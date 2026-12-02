using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using WinTestKit.Inspector.Agent.Inspection.Members;
using Xunit;

namespace WinTestKit.Inspector.Agent.Members.Tests
{
    public static class CustomAttached
    {
        public static readonly DependencyProperty FlagProperty = DependencyProperty.RegisterAttached("Flag", typeof(string), typeof(CustomAttached), new PropertyMetadata("default"));
        public static string GetFlag(DependencyObject target) => (string)target.GetValue(FlagProperty);
        public static void SetFlag(DependencyObject target, string value) => target.SetValue(FlagProperty, value);
    }

    [Trait("Category", "Unit")]
    public sealed class AttachedCatalogTests
    {
        private sealed class BrokenAssembly : Assembly
        {
            public override Type[] GetTypes() => throw new ReflectionTypeLoadException(new[] { typeof(CustomAttached), null! }, new Exception[] { new TypeLoadException() });
        }

        [Fact]
        public void StyledAndLocalAttachedPropertiesAreDiscoveredOnce()
        {
            Exception? failure = null;
            var thread = new Thread(() =>
            {
                try
                {
                    var target = new Button();
                    var style = new Style(typeof(Button));
                    style.Setters.Add(new Setter(Grid.RowProperty, 3));
                    style.Setters.Add(new Setter(AutomationProperties.NameProperty, "styled"));
                    style.Setters.Add(new Setter(CustomAttached.FlagProperty, "styled"));
                    target.Style = style;
                    // Complete the asynchronous catalog before checking the full listing.
                    DependencyCatalog.Discover(target, _ => { });
                    Assert.True(SpinWait.SpinUntil(() => !DependencyCatalog.ScanIsIncomplete, TimeSpan.FromSeconds(60)));
                    var inspector = new ObjectInspector();
                    var diagnostics = new List<WinTestKit.Inspector.Protocol.Diagnostic>();
                    var rows = inspector.GetMembers(target, diagnostics);
                    foreach (var property in new[] { Grid.RowProperty, AutomationProperties.NameProperty, CustomAttached.FlagProperty })
                        Assert.True(rows.Count(row => row.Category == "attachedProperty" && row.Name == property.Name && row.DeclaringType == property.OwnerType.FullName) == 1, property.OwnerType.FullName + "." + property.Name + " rows: " + string.Join(",", rows.Where(r => r.Name == property.Name).Select(r => r.Category + ":" + r.DeclaringType)));
                    Assert.True(Assert.Single(rows, row => row.Category == "attachedProperty" && row.Name == "Row" && row.DeclaringType == typeof(Grid).FullName).Writable);
                    Assert.DoesNotContain(rows, row => row.Category == "attachedProperty" && row.Name == "Column" && row.DeclaringType == typeof(Grid).FullName);
                    target.SetValue(Grid.RowProperty, 4);
                    Assert.Single(inspector.GetMembers(target, diagnostics), row => row.Category == "attachedProperty" && row.Name == "Row" && row.DeclaringType == typeof(Grid).FullName);
                }
                catch (Exception ex) { failure = ex; }
            });
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start(); thread.Join();
            if (failure != null) throw failure;
        }

        [Fact]
        public void ScanRunsOffDispatcherSkipsUnrelatedAssembliesAndClearsIncomplete()
        {
            Assert.False(DependencyCatalog.CanDeclareDependencyProperties(typeof(string).Assembly));
            Assert.True(DependencyCatalog.IsFramework(typeof(Button).Assembly));
            Assert.False(DependencyCatalog.CanDeclareDependencyProperties(typeof(Button).Assembly));
            int dispatcherThread = 0;
            DependencyCatalog.QueueScanForTest(typeof(CustomAttached).Assembly);
            var thread = new Thread(() =>
            {
                dispatcherThread = Thread.CurrentThread.ManagedThreadId;
                DependencyCatalog.Discover(new Button(), _ => { });
            });
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start(); thread.Join();
            Assert.True(SpinWait.SpinUntil(() => !DependencyCatalog.ScanIsIncomplete, TimeSpan.FromSeconds(60)));
            Assert.NotEqual(dispatcherThread, DependencyCatalog.ScanThreadId);
            Assert.False(DependencyCatalog.ScanIsIncomplete);
        }

        [Fact]
        public async Task PrescanAndBoundedWaitWorkWhileBackgroundScanIsBlocked()
        {
            while (DependencyCatalog.ScanIsIncomplete)
                await DependencyCatalog.EnsureScanStarted();
            using (var entered = new ManualResetEventSlim())
            using (var release = new ManualResetEventSlim())
            {
                try
                {
                    DependencyCatalog.BeforeScanForTest = () => { entered.Set(); release.Wait(); };
                    DependencyCatalog.QueueScanForTest(typeof(CustomAttached).Assembly);
                    var wait = DependencyCatalog.WaitForScanAsync(CancellationToken.None);
                    Assert.True(entered.Wait(TimeSpan.FromSeconds(60)));
                    Assert.False(wait.IsCompleted);
                    Exception? failure = null;
                    int dispatcherThread = 0;
                    var thread = new Thread(() =>
                    {
                        try
                        {
                            dispatcherThread = Thread.CurrentThread.ManagedThreadId;
                            var target = new Button();
                            var style = new Style(typeof(Button));
                            style.Setters.Add(new Setter(Grid.RowProperty, 2));
                            style.Setters.Add(new Setter(AutomationProperties.NameProperty, "name"));
                            target.Style = style;
                            var errors = new List<Exception>();
                            var entries = DependencyCatalog.Discover(target, errors.Add);
                            Assert.Contains(entries, e => e.Property == Grid.RowProperty && e.IsAttached);
                            Assert.Contains(entries, e => e.Property == AutomationProperties.NameProperty && e.IsAttached);
                            Assert.Contains(errors, e => e is TimeoutException);
                        }
                        catch (Exception ex) { failure = ex; }
                    });
                    thread.SetApartmentState(ApartmentState.STA);
                    thread.Start(); thread.Join();
                    if (failure != null) throw failure;
                    Assert.NotEqual(dispatcherThread, DependencyCatalog.ScanThreadId);
                    Assert.Same(wait, await Task.WhenAny(wait, Task.Delay(TimeSpan.FromSeconds(10))));
                    Assert.True(DependencyCatalog.ScanIsIncomplete);
                    release.Set();
                    await DependencyCatalog.EnsureScanStarted();
                    Assert.False(DependencyCatalog.ScanIsIncomplete);
                    entered.Reset(); release.Reset();
                    DependencyCatalog.QueueScanForTest(typeof(CustomAttached).Assembly);
                    var shortWait = DependencyCatalog.WaitForScanAsync(CancellationToken.None);
                    Assert.True(entered.Wait(TimeSpan.FromSeconds(60)));
                    Assert.False(shortWait.IsCompleted);
                    release.Set();
                    await shortWait;
                    Assert.False(DependencyCatalog.ScanIsIncomplete);
                }
                finally
                {
                    release.Set();
                    await DependencyCatalog.EnsureScanStarted();
                    DependencyCatalog.BeforeScanForTest = null;
                }
            }
        }

        [Fact]
        public async Task BackgroundScanFailureIsReportedOnlyOnce()
        {
            while (DependencyCatalog.ScanIsIncomplete)
                await DependencyCatalog.EnsureScanStarted();
            var recorded = new InvalidOperationException("scan failure");
            try
            {
                DependencyCatalog.BeforeScanForTest = () => DependencyCatalog.RecordScanFailure(recorded);
                DependencyCatalog.QueueScanForTest(typeof(CustomAttached).Assembly);
                await DependencyCatalog.EnsureScanStarted();
                DependencyCatalog.BeforeScanForTest = null;
                while (DependencyCatalog.ScanIsIncomplete)
                    await DependencyCatalog.EnsureScanStarted();

                Exception? failure = null;
                var thread = new Thread(() =>
                {
                    try
                    {
                        var target = new Button();
                        var first = new List<Exception>();
                        var second = new List<Exception>();
                        DependencyCatalog.Discover(target, first.Add);
                        DependencyCatalog.Discover(target, second.Add);
                        Assert.Contains(recorded, first);
                        Assert.DoesNotContain(recorded, second);
                    }
                    catch (Exception ex) { failure = ex; }
                });
                thread.SetApartmentState(ApartmentState.STA);
                thread.Start(); thread.Join();
                if (failure != null) throw failure;
            }
            finally { DependencyCatalog.BeforeScanForTest = null; }
        }

        [Fact]
        public void TypeLoadFailureAndScanLimitAreReported()
        {
            var failures = new List<Exception>();
            DependencyCatalog.ScanAssembly(new BrokenAssembly(), failures.Add, 10, 2000);
            Assert.Contains(failures, error => error is ReflectionTypeLoadException);
            failures.Clear();
            DependencyCatalog.ScanAssembly(typeof(CustomAttached).Assembly, failures.Add, 0, 2000);
            Assert.Contains(failures, error => error is TimeoutException);
        }
    }
}
