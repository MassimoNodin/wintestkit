using System;
using System.Collections.Generic;
using System.Linq;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace WinTestKit.Inspector.Agent.Members.Tests
{
    public sealed class IndexerTests
    {
        private sealed class Item { public string Value => "expanded"; }
        private sealed class Model
        {
            public int this[int index] => index < 0 ? throw new ArgumentOutOfRangeException("index", "negative") : index * 2;
            public int this[int first, int second] => first + second;
            public Item this[string key] => new Item();
            public int this[Version v] => 0;
        }
        private class BaseModel { public string this[int index] => "base"; }
        private sealed class DerivedModel : BaseModel { public new string this[int index] => "derived"; }
        [Fact]
        public void ListsAndReadsIndexers()
        {
            ValueTestSupport.Sta(() => {
                var reader = new ValueTestSupport.Reader(new Model());
                var rows = reader.Inspector.GetMembers(new Model(), new List<Diagnostic>()).Where(x => x.Name == "Item").ToArray();
                var integer = Assert.Single(rows, x => x.Parameters!.Count == 1 && x.Parameters[0].Type == "System.Int32");
                var text = Assert.Single(rows, x => x.Parameters![0].Type == "System.String");
                var version = Assert.Single(rows, x => x.Parameters![0].Type == "System.Version");
                Assert.Equal("index", integer.Parameters![0].Name);
                Assert.True(integer.Readable); Assert.Null(integer.Reason); Assert.Null(integer.UnsupportedReason);
                Assert.Equal("A parameter type is not supported.", version.UnsupportedReason);
                PathSegment Segment(MemberInfo row, string value) => new PathSegment { Kind = "property", Name = "Item", MemberKey = row.MemberKey, Arguments = new[] { new PathArgument { Kind = "value", Text = value } } };
                Assert.Equal(8, ((JsonNumberNode)reader.Read(Segment(integer, "4")).Scalar!).TryGetInt64(out long n) ? n : -1);
                Assert.Equal("expanded", ((JsonStringNode)reader.Read(Segment(text, "key"), ValueTestSupport.Property("Value")).Scalar!).Value);
                var failure = reader.Read(Segment(integer, "-1"));
                Assert.Equal("error", failure.Status); Assert.StartsWith("ArgumentOutOfRangeException: negative", failure.Message);
                var conversion = reader.Read(Segment(integer, "no")); Assert.Equal("error", conversion.Status); Assert.Equal("Invalid scalar.", conversion.Message);
                var noArgs = reader.Read(new PathSegment { Kind = "property", Name = "Item", MemberKey = integer.MemberKey });
                Assert.Equal("error", noArgs.Status); Assert.Equal("This property needs arguments.", noArgs.Message);
                var noKey = new PathSegment { Kind = "property", Name = "Item" };
                var missingArguments = reader.Read(noKey);
                Assert.Equal("error", missingArguments.Status); Assert.Equal("This property needs arguments.", missingArguments.Message);
                noKey.Arguments = new[] { new PathArgument { Kind = "value", Text = "2" }, new PathArgument { Kind = "value", Text = "3" } };
                Assert.True(((JsonNumberNode)reader.Read(noKey).Scalar!).TryGetInt64(out long sum)); Assert.Equal(5, sum);
            });
        }
        [Fact]
        public void HiddenIndexerResolvesToMostDerived()
        {
            ValueTestSupport.Sta(() => {
                var reader = new ValueTestSupport.Reader(new DerivedModel());
                var segment = new PathSegment { Kind = "property", Name = "Item" };
                var missingArguments = reader.Read(segment);
                Assert.Equal("error", missingArguments.Status); Assert.Equal("This property needs arguments.", missingArguments.Message);
                segment.Arguments = new[] { new PathArgument { Kind = "value", Text = "1" } };
                Assert.Equal("derived", ((JsonStringNode)reader.Read(segment).Scalar!).Value);
            });
        }
    }
}
