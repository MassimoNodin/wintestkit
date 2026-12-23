using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;
using WinTestKit.Inspector.Agent.Contracts;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Session
{
    public sealed class SessionHost : IDisposable
    {
        private readonly BootstrapSettings settings;
        private readonly IInspectionServiceFactory factory;
        private readonly IClientIdentityVerifier verifier;
        private readonly CancellationTokenSource cancellation = new CancellationTokenSource();
        private readonly object gate = new object();
        private Timer? timer;
        private PipeServer? pipe;
        private IInspectionService? service;
        private RequestScheduler? scheduler;
        private RequestDispatcher? dispatcher;
        internal void Publish(string kind, ObjectRef? handle) => dispatcher?.Publish(kind, handle);
        private int disposed;
        public string State { get; private set; } = SessionState.Detached;

        public SessionHost(BootstrapSettings settings, IInspectionServiceFactory factory, IClientIdentityVerifier? verifier = null)
        {
            this.settings = BootstrapSettings.FromJson(settings.ToJson()); this.factory = factory; this.verifier = verifier ?? new ClientIdentityVerifier();
        }

        /// <summary>
        /// The per-process semaphore whose slots live sessions hold. While it exists the loaded agent
        /// accepts more sessions, up to <see cref="ProtocolLimits.MaxSessionsPerProcess"/>. Controllers
        /// read the count from it and stop earlier, at the limit their user has set.
        /// </summary>
        public static string SessionSlotsName(int pid) => @"Local\WinTestKit.Inspector.Sessions." + pid;

        /// <summary>
        /// The name single-session agents held. It stays open while any session runs, so an older
        /// WinTestKit version still reports the application as being inspected instead of loading its
        /// own agent next to this one. It is never acquired: only its existence is the signal.
        /// </summary>
        public static string LegacyAgentName(int pid) => @"Local\WinTestKit.Inspector.Agent." + pid;

        public void Run()
        {
            int pid = settings.Process.Pid;
            int limit = ProtocolLimits.MaxSessionsPerProcess;
            using (var slots = new Semaphore(limit, limit, SessionSlotsName(pid)))
            using (new Mutex(false, LegacyAgentName(pid)))
            {
                if (!slots.WaitOne(0)) { Trace.TraceWarning("Inspector session limit reached."); State = SessionState.Faulted; return; }
                try
                {
                    State = SessionState.Attaching;
                    lock (gate)
                    {
                        if (disposed != 0) return;
                        var redactNames = new List<string>(settings.RedactNames).AsReadOnly();
                        service = factory is IWriteInspectionServiceFactory writes ? writes.Create(settings.SessionId, redactNames, settings.WriteAllowlist) : factory.Create(settings.SessionId, redactNames);
                        scheduler = new RequestScheduler(settings.RequestTimeoutMs);
                        dispatcher = new RequestDispatcher(settings.SessionId, service, scheduler, redactNames, settings.SpyInvokeCapability);
                        pipe = new PipeServer(settings, dispatcher, verifier, factory.GetType().FullName == "WinTestKit.Inspector.Agent.Inspection.WpfInspectionServiceFactory", ResetIdle, (service as IExactMappingCapability)?.ExactMappingAvailable == true);
                        timer = new Timer(_ => { cancellation.Cancel(); pipe?.Dispose(); }, null, Math.Min(ProtocolLimits.IdleSessionMs, settings.IdleTimeoutMs), Timeout.Infinite);
                    }
                    State = SessionState.Ready;
                    pipe.RunAsync(cancellation.Token).GetAwaiter().GetResult();
                }
                catch (Exception error) when (error is OperationCanceledException || error is ObjectDisposedException || error is System.IO.IOException)
                {
                    if (!cancellation.IsCancellationRequested) State = SessionState.Faulted;
                }
                catch (Exception)
                {
                    State = SessionState.Faulted;
                    throw;
                }
                finally
                {
                    if (State != SessionState.Faulted) State = SessionState.Detaching;
                    Dispose();
                    slots.Release();
                    if (State != SessionState.Faulted) State = SessionState.Detached;
                }
            }
        }
        private void ResetIdle() => timer?.Change(Math.Min(ProtocolLimits.IdleSessionMs, settings.IdleTimeoutMs), Timeout.Infinite);
        public void Dispose()
        {
            lock (gate)
            {
                if (Interlocked.Exchange(ref disposed, 1) != 0) return;
                cancellation.Cancel();
                scheduler?.Dispose();
                timer?.Dispose();
                pipe?.Dispose();
                service?.Dispose();
            }
        }
    }
}
