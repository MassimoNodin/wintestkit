using System.Collections.Generic;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace Protocol.Tests;

public class PathArgumentTests
{
    [Fact]
    public void ArgumentsRoundTripAndRequireProperty()
    {
        var path = new PathSegment { Kind = "property", Name = "Item", Arguments = new List<PathArgument> { new PathArgument { Kind = "value", Text = "42" } } };
        var parsed = PathSegment.FromJson(path.ToJson());
        Assert.Equal("42", parsed.Arguments![0].Text);
        path.Arguments = new List<PathArgument>(new PathArgument[17]);
        for (int i = 0; i < 17; i++) ((List<PathArgument>)path.Arguments)[i] = new PathArgument { Kind = "value", Text = "" };
        Assert.Throws<ProtocolException>(() => path.ToJson());
        path.Arguments = new List<PathArgument>();
        path.Kind = "field";
        Assert.Throws<ProtocolException>(() => path.ToJson());
    }
}
