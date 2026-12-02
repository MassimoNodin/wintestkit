using System.Collections.Generic;
using System.Linq;
using System.Windows;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace WinTestKit.Inspector.Agent.Members.Tests
{
    public class WritableTests
    {
        private interface IContract { int Explicit { get; set; } }
        private sealed class Sample : DependencyObject, IContract
        {
            public int Public { get; set; }
            public int Private { get; private set; }
            public int GetOnly => 1;
            public int this[int i] { get => i; set { } }
            public static int Static { get; set; }
            public int Field = 1;
            int IContract.Explicit { get; set; }
            public static readonly DependencyProperty EditableProperty = DependencyProperty.Register("Editable", typeof(int), typeof(Sample));
            private static readonly DependencyPropertyKey LockedKey = DependencyProperty.RegisterReadOnly("Locked", typeof(int), typeof(Sample), new PropertyMetadata(0));
            public static readonly DependencyProperty LockedProperty = LockedKey.DependencyProperty;
            public int Editable { get => (int)GetValue(EditableProperty); set => SetValue(EditableProperty, value); }
            public int Locked => (int)GetValue(LockedProperty);
        }
        [Fact] public void ReportsPropertySettersAndDependencyReadOnlyState()
        {
            ValueTestSupport.Sta(() => {
                var target = new Sample(); target.SetValue(Sample.EditableProperty, 1);
                var rows = new ObjectInspector().GetMembers(target, new List<Diagnostic>());
                bool writable(string name, string category) => Assert.Single(rows, r => r.Name == name && r.Category == category).Writable;
                Assert.True(writable("Public", "clrProperty"));
                Assert.False(writable("Private", "clrProperty"));
                Assert.False(writable("GetOnly", "clrProperty"));
                Assert.False(writable("Item", "clrProperty"));
                Assert.True(writable("Static", "staticProperty"));
                Assert.True(writable("Explicit", "clrProperty"));
                Assert.False(writable("Field", "clrField"));
                Assert.False(rows.First(r => r.Category == "typeMetadata").Writable);
                Assert.True(writable("Editable", "dependencyProperty"));
                Assert.False(writable("Locked", "dependencyProperty"));
            });
        }
    }
}

