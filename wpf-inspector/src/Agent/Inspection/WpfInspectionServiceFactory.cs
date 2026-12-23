using System.Collections.Generic;
using WinTestKit.Inspector.Agent.Contracts;

namespace WinTestKit.Inspector.Agent.Inspection
{
    /// <summary>
    /// Creates the services of real sessions. They all use <see cref="DispatcherExecutor.Shared"/>, so
    /// concurrent sessions in one process take turns on each UI thread.
    /// </summary>
    public sealed class WpfInspectionServiceFactory : IInspectionServiceFactory, IWriteInspectionServiceFactory
    {
        public WpfInspectionServiceFactory() { }
        public IInspectionService Create(string sessionId, IReadOnlyList<string> redactNames) =>
            new WpfInspectionService(sessionId, new Members.ObjectInspector(redactNames), sharedExecutor: DispatcherExecutor.Shared);
        public IInspectionService Create(string sessionId, IReadOnlyList<string> redactNames, WinTestKit.Inspector.Protocol.WriteAllowlist allowlist) =>
            new WpfInspectionService(sessionId, new Members.ObjectInspector(redactNames), allowlist: allowlist, redactNames: redactNames, sharedExecutor: DispatcherExecutor.Shared);
    }
}
