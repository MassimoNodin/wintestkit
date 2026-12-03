using System.IO;
using System.Runtime.CompilerServices;
using Xunit;

namespace WinTestKit.Inspector.Agent.Members.Tests
{
    [Trait("Category", "Unit")]
    public sealed class WinFormsBoundaryTests
    {
        [Fact]
        public void ObjectInspectorDoesNotNameWinFormsTypes()
        {
            string source = Path.GetFullPath(Path.Combine(Path.GetDirectoryName(SourcePath())!, "../../../src/Agent/Inspection/Members/ObjectInspector.cs"));
            Assert.DoesNotContain("System.Windows.Forms", File.ReadAllText(source));
        }

        private static string SourcePath([CallerFilePath] string path = "") => path;
    }
}
