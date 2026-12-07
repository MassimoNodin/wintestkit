using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Windows.Threading;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace WinTestKit.Inspector.Agent.Members.Tests
{
    public class InterfaceBackingTests
    {
        private interface IFirst { int Shared { get; } }
        private interface ISecond { int Shared { get; } }
        private sealed class Ambiguous : IFirst, ISecond { int IFirst.Shared => 1; int ISecond.Shared => 2; }
        private interface ISchedule { int SlotCount { get; } int this[int index] { get; } }
        private interface IGeneric<T> { T Item { get; } }
#if NET10_0_OR_GREATER
        private interface IStatic { static int StaticOnly => 2; }
        private sealed class StaticImpl : IStatic { }
#endif
        private sealed class Engine : ISchedule, IGeneric<string> {
            int ISchedule.SlotCount => 48; int ISchedule.this[int index] => index;
            string IGeneric<string>.Item => "generic";
            public int Visible { get; } = 12;
            public string Secret { get; } = "hidden";
            [System.Runtime.CompilerServices.CompilerGenerated] public int Generated = 1;
        }
        private sealed class Clash : ISchedule { public int SlotCount => 1; int ISchedule.SlotCount => 48; int ISchedule.this[int index] => index; }
        private sealed class Root { public object EngineInterface { get; } = new Engine(); }
        [Fact] public void UnrelatedInterfacePropertiesRemainAmbiguous()
        {
            ValueTestSupport.Sta(() => {
                var inspector = new ObjectInspector();
                var error = Assert.Throws<ProtocolException>(() => inspector.ReadPath(new Ambiguous(), new[] { new PathSegment { Kind = "property", Name = "Shared" } }, new ValueTestSupport.Registry(), Dispatcher.CurrentDispatcher, CancellationToken.None));
                Assert.Equal(ErrorCodes.MemberAmbiguous, error.Code);
            });
        }
        [Fact] public void ExplicitInterfacesAndBackingFieldsAreDiscoverableAndReadable()
        {
            ValueTestSupport.Sta(() => {
                var inspector = new ObjectInspector(); var target = new Engine(); var registry = new ValueTestSupport.Registry();
                var rows = inspector.GetMembers(target, new List<Diagnostic>());
                var slot = Assert.Single(rows, r => r.Name == "SlotCount");
                Assert.True(slot.Readable); Assert.Equal("public", slot.Visibility); Assert.Equal(typeof(ISchedule).FullName, slot.DeclaringType);
                Assert.Equal("48", ((JsonNumberNode)inspector.ReadPath(target, new[] { slot.PathSegment! }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None).Scalar!).RawText);
                var path = new[] { new PathSegment { Kind = "property", Name = "EngineInterface" }, new PathSegment { Kind = "property", Name = "SlotCount" } };
                Assert.Equal("48", ((JsonNumberNode)inspector.ReadPath(new Root(), path, registry, Dispatcher.CurrentDispatcher, CancellationToken.None).Scalar!).RawText);
                var generic = Assert.Single(rows, r => r.Name == "Item" && r.DeclaringType == typeof(IGeneric<string>).FullName);
                Assert.True(generic.Readable);
                Assert.Equal("generic", ((JsonStringNode)inspector.ReadPath(target, new[] { generic.PathSegment! }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None).Scalar!).Value);
#if NET10_0_OR_GREATER
                Assert.DoesNotContain(inspector.GetMembers(new StaticImpl(), new List<Diagnostic>()), r => r.Name == "StaticOnly");
#endif
                Assert.DoesNotContain(rows, r => r.Name == "Item" && r.DeclaringType == typeof(ISchedule).FullName);
                Assert.Single(inspector.GetMembers(new Clash(), new List<Diagnostic>()), r => r.Name == "SlotCount");
                var field = Assert.Single(rows, r => r.Name == "<Visible>k__BackingField");
                Assert.Equal("12", ((JsonNumberNode)inspector.ReadSpyField(target, new[] { field.PathSegment! }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None).Scalar!).RawText);
                var secret = Assert.Single(rows, r => r.Name == "<Secret>k__BackingField");
                Assert.Equal("redacted", inspector.ReadSpyField(target, new[] { secret.PathSegment! }, registry, Dispatcher.CurrentDispatcher, CancellationToken.None).Status);
                Assert.DoesNotContain(rows, r => r.Name == "Generated");
                Assert.True(RedactionPolicy.IsPasswordIdentity(typeof(System.Windows.Controls.PasswordBox), "<Password>k__BackingField"));
                Assert.True(inspector.IsPathRedacted(new[] { secret.PathSegment! }));
                Assert.Null(new RedactionPolicy(new[] { "backingfield" }).Match("<Visible>k__BackingField"));
            });
        }
    }
}
