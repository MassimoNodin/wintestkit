using System;
using System.Windows;
using System.Windows.Controls;
using WinTestKit.Inspector.Protocol;
using Xunit;
using static WinTestKit.Inspector.Agent.Members.Tests.ValueTestSupport;

namespace BarePathOne
{
    public sealed class DuplicateOwner : DependencyObject
    {
        public static readonly DependencyProperty FlagProperty = DependencyProperty.RegisterAttached("Flag", typeof(int), typeof(DuplicateOwner), new PropertyMetadata(0));
    }
}
namespace BarePathTwo
{
    public sealed class DuplicateOwner : DependencyObject
    {
        public static readonly DependencyProperty FlagProperty = DependencyProperty.RegisterAttached("Flag", typeof(int), typeof(DuplicateOwner), new PropertyMetadata(0));
    }
}
namespace WinTestKit.Inspector.Agent.Members.Tests
{
    [Trait("Category", "Unit")]
    public class BarePathTests
    {
        [Fact]
        public void DuplicateShortOwnerReportsFullNames()
        {
            Sta(() =>
            {
                var target = new Button();
                target.SetValue(BarePathOne.DuplicateOwner.FlagProperty, 1);
                target.SetValue(BarePathTwo.DuplicateOwner.FlagProperty, 2);
                var reader = new Reader(target);
                var segment = new PathSegment { Kind = "dependency", Name = "Flag", OwnerType = "DuplicateOwner" };
                var error = Assert.Throws<ProtocolException>(() => reader.Read(segment));
                Assert.Equal(ErrorCodes.MemberAmbiguous, error.Code);
                Assert.Contains("BarePathOne.DuplicateOwner", error.Message);
                Assert.Contains("BarePathTwo.DuplicateOwner", error.Message);
            });
        }
    }
}
