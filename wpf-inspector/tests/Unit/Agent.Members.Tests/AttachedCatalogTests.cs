using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using WinTestKit.Inspector.Agent.Inspection.Members;
using Xunit;

namespace WinTestKit.Inspector.Agent.Members.Tests
{
    public static class CustomAttached
    {
        public static readonly DependencyProperty FlagProperty = DependencyProperty.RegisterAttached("Flag", typeof(string), typeof(CustomAttached), new PropertyMetadata("default"));
        public static readonly DependencyProperty InheritedProperty = DependencyProperty.RegisterAttached("Inherited", typeof(string), typeof(CustomAttached), new FrameworkPropertyMetadata(null, FrameworkPropertyMetadataOptions.Inherits));
        public static string GetInherited(DependencyObject target) => (string)target.GetValue(InheritedProperty);
        public static void SetInherited(DependencyObject target, string value) => target.SetValue(InheritedProperty, value);
        public static string GetFlag(DependencyObject target) => (string)target.GetValue(FlagProperty);
        public static void SetFlag(DependencyObject target, string value) => target.SetValue(FlagProperty, value);
    }

    public sealed class RowElement : FrameworkElement { public int Row { get; set; } }

    [Trait("Category", "Unit")]
    public sealed class AttachedCatalogTests
    {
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
                    var inspector = new ObjectInspector();
                    var diagnostics = new List<WinTestKit.Inspector.Protocol.Diagnostic>();
                    var rows = inspector.GetMembers(target, diagnostics);
                    foreach (var property in new[] { Grid.RowProperty, AutomationProperties.NameProperty, CustomAttached.FlagProperty })
                        Assert.True(rows.Count(row => row.Category == "attachedProperty" && row.Name == property.Name && row.DeclaringType == property.OwnerType.FullName) == 1, property.OwnerType.FullName + "." + property.Name + " rows: " + string.Join(",", rows.Where(r => r.Name == property.Name).Select(r => r.Category + ":" + r.DeclaringType)));
                    Assert.True(Assert.Single(rows, row => row.Category == "attachedProperty" && row.Name == "Row" && row.DeclaringType == typeof(Grid).FullName).Writable);
                    Assert.DoesNotContain(rows, row => row.Category == "attachedProperty" && row.Name == "Column" && row.DeclaringType == typeof(Grid).FullName);
                    Assert.DoesNotContain(rows, row => row.Category == "attachedProperty" && row.DeclaringType == typeof(Stylus).FullName);
                    Assert.DoesNotContain(rows, row => row.Category == "attachedProperty" && row.Name == "ToolTip" && row.DeclaringType == typeof(ToolTipService).FullName);
                    var parent = new StackPanel();
                    var parentStyle = new Style(typeof(StackPanel));
                    parentStyle.Setters.Add(new Setter(TextElement.ForegroundProperty, Brushes.Red));
                    parent.Style = parentStyle;
                    var border = new Border();
                    parent.Children.Add(border);
                    CustomAttached.SetInherited(parent, "inherited");
                    var inherited = inspector.GetMembers(border, diagnostics);
                    Assert.Contains(inherited, row => row.Category == "attachedProperty" && row.Name == "Foreground" && row.DeclaringType == typeof(TextElement).FullName);
                    Assert.Equal(BaseValueSource.Inherited, DependencyPropertyHelper.GetValueSource(border, TextElement.ForegroundProperty).BaseValueSource);
                    Assert.Contains(inherited, row => row.Category == "attachedProperty" && row.Name == "Inherited" && row.DeclaringType == typeof(CustomAttached).FullName);
                    FocusManager.SetIsFocusScope(target, true);
                    FocusManager.SetFocusedElement(target, new Button());
                    Assert.Contains(inspector.GetMembers(target, diagnostics), row => row.Category == "attachedProperty" && row.Name == "FocusedElement" && row.DeclaringType == typeof(FocusManager).FullName);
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
        public void NormalAndUnrelatedAttachedPropertiesRemainDistinct()
        {
            Exception? failure = null;
            var thread = new Thread(() =>
            {
                try
                {
                    var target = new RowElement { ContextMenu = new ContextMenu(), Row = 7 };
                    Grid.SetRow(target, 3);
                    var rows = new ObjectInspector().GetMembers(target, new List<WinTestKit.Inspector.Protocol.Diagnostic>());
                    var context = Assert.Single(rows, row => row.Category == "dependencyProperty" && row.Name == "ContextMenu");
                    Assert.DoesNotContain(rows, row => row.Category == "attachedProperty" && row.Name == "ContextMenu");
                    Assert.Single(rows, row => row.Category == "clrProperty" && row.MemberKey == context.WrapperKey);
                    Assert.Single(rows, row => row.Category == "clrProperty" && row.Name == "Row");
                    Assert.Single(rows, row => row.Category == "attachedProperty" && row.Name == "Row" && row.DeclaringType == typeof(Grid).FullName);
                }
                catch (Exception ex) { failure = ex; }
            });
            thread.SetApartmentState(ApartmentState.STA);
            thread.Start(); thread.Join();
            if (failure != null) System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(failure).Throw();
        }

        [Fact]
        public void RegistryRefreshDoesNotInitializeUnknownTypes()
        {
            Assert.Null(InitializerProbe.Thread);
            var thread = new Thread(() => DependencyCatalog.Discover(new DependencyObject(), _ => { }));
            thread.Start(); thread.Join();
            Thread.Sleep(150);
            var refresh = new Thread(() => DependencyCatalog.Discover(new DependencyObject(), _ => { }));
            refresh.Start(); refresh.Join();
            Assert.Null(InitializerProbe.Thread);
        }

        private static class InitializerProbe { internal static Thread? Thread; }
        private static class UninitializedOwner
        {
            public static readonly DependencyProperty ValueProperty;
            static UninitializedOwner() { InitializerProbe.Thread = System.Threading.Thread.CurrentThread; ValueProperty = DependencyProperty.RegisterAttached("Value", typeof(int), typeof(UninitializedOwner)); }
        }
    }
}
