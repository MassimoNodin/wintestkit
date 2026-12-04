using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using WinTestKit.Inspector.Agent.Contracts;
using WinTestKit.Inspector.Agent.Events;
using WinTestKit.Inspector.Agent.Inspection.Members;
using WinTestKit.Inspector.Agent.Inspection;
using WinTestKit.Inspector.Protocol;

namespace WinTestKit.Inspector.Agent.Session
{
    public interface IRequestScheduler
    {
        Task<JsonNode> ExecuteAsync(RequestEnvelope request, Func<CancellationToken, Task<JsonNode>> operation, CancellationToken ct);
    }

    public sealed class PassThroughRequestScheduler : IRequestScheduler
    {
        public Task<JsonNode> ExecuteAsync(RequestEnvelope request, Func<CancellationToken, Task<JsonNode>> operation, CancellationToken ct) => operation(ct);
    }

    public sealed class RequestDispatcher : ISessionRequestHandler, IHandOutLedger
    {
        private readonly string sessionId;
        private readonly string? invokeCapability;
        private readonly IInspectionService service;
        private readonly IRequestScheduler scheduler;
        private readonly Queue<long> writeAttempts = new Queue<long>();
        private readonly RedactionPolicy redaction;
        internal SubscriptionStore Subscriptions { get; } = new SubscriptionStore();

        internal void Publish(string kind, ObjectRef? handle) => Subscriptions.Publish(kind, handle);

        public RequestDispatcher(string sessionId, IInspectionService service, IRequestScheduler? scheduler = null, IEnumerable<string>? redactNames = null, string? invokeCapability = null)
        {
            this.sessionId = sessionId;
            this.invokeCapability = invokeCapability;
            this.service = service;
            this.scheduler = scheduler ?? new RequestScheduler(ProtocolLimits.RequestTimeoutMs);
            redaction = new RedactionPolicy(redactNames ?? Array.Empty<string>());
            (service as IEventInspectionService)?.SetEventSubscriptions(Subscriptions);
        }

        long IHandOutLedger.BeginRequest() => (service as IHandOutLedger)?.BeginRequest() ?? 0;
        void IHandOutLedger.EndRequest(long token) => (service as IHandOutLedger)?.EndRequest(token);
        void IHandOutLedger.CountHandOuts(IReadOnlyList<KeyValuePair<string, long>> handles) => (service as IHandOutLedger)?.CountHandOuts(handles);

        public async Task<ResponseEnvelope> HandleAsync(RequestEnvelope request, CancellationToken ct)
        {
            var ledger = service as IHandOutLedger;
            long ticket = ledger?.BeginRequest() ?? 0;
            try { return await HandleCoreAsync(request, ledger, ct).ConfigureAwait(false); }
            finally { ledger?.EndRequest(ticket); }
        }

        private async Task<ResponseEnvelope> HandleCoreAsync(RequestEnvelope request, IHandOutLedger? ledger, CancellationToken ct)
        {
            var deadline = DateTime.UtcNow.AddMilliseconds((scheduler as RequestScheduler)?.TimeoutMs ?? ProtocolLimits.RequestTimeoutMs);
            string? objectId = null;
            if (request.Params is JsonObjectNode input && input.TryGet("objectId", out var id) && id is JsonStringNode objectIdNode) objectId = objectIdNode.Value;
            DispatcherExecutor.CurrentRequest.Value = new DispatcherExecutor.RequestContext { Method = request.Method, ObjectId = objectId };
            try
            {
                if (IsWrite(request.Method) && !AdmitWriteAttempt())
                    throw new ProtocolException(ErrorCodes.WriteRateExceeded, "Write rate exceeded.");
                JsonNode result;
                if (request.Method == PipeMethods.Cancel && scheduler is RequestScheduler concrete)
                    result = new CancelResult { Accepted = concrete.Cancel(CancelParams.FromJson(request.Params).RequestId) }.ToJson();
                else if (request.Method == PipeMethods.Close)
                    result = await RouteAsync(request, deadline, ct).ConfigureAwait(false);
                else
                    result = await scheduler.ExecuteAsync(request, token => RouteAsync(request, deadline, token), ct).ConfigureAwait(false);
                // Counted before the response can be written, so a release that races with it cannot end the lease.
                ledger?.CountHandOuts(HandOuts.Find(result));
                return new ResponseEnvelope { Id = request.Id, Result = result };
            }
            catch (ProtocolException error)
            {
                return new ResponseEnvelope { Id = request.Id, Error = new ErrorInfo { Code = error.Code, Message = "Request failed.", Details = IsWrite(request.Method) ? WriteErrorDetails(request, error) : SafeErrorDetails(error, request.Method) } };
            }
            catch (OperationCanceledException)
            {
                var error = new ProtocolException(ErrorCodes.Cancelled, "Request cancelled.");
                return new ResponseEnvelope { Id = request.Id, Error = new ErrorInfo { Code = error.Code, Message = "Request failed.", Details = IsWrite(request.Method) ? WriteErrorDetails(request, error) : null } };
            }
            catch (Exception)
            {
                return new ResponseEnvelope { Id = request.Id, Error = new ErrorInfo { Code = ErrorCodes.InternalError, Message = "Request failed.", Details = IsWrite(request.Method) ? WriteErrorDetails(request, new ProtocolException(ErrorCodes.InternalError, "Request failed.")) : null } };
            }
        }

        private static bool IsWrite(string method) => method == PipeMethods.WriteCall || method == PipeMethods.WriteSetProperty || method == SpyPipeMethods.Invoke;

        private static bool CapabilityEquals(string first, string second)
        {
            byte[] left = System.Text.Encoding.UTF8.GetBytes(first), right = System.Text.Encoding.UTF8.GetBytes(second);
            int difference = left.Length ^ right.Length;
            for (int index = 0; index < Math.Max(left.Length, right.Length); index++) difference |= (index < left.Length ? left[index] : 0) ^ (index < right.Length ? right[index] : 0);
            return difference == 0;
        }

        private bool AdmitWriteAttempt()
        {
            lock (writeAttempts)
            {
                long now = Stopwatch.GetTimestamp();
                while (writeAttempts.Count > 0 && now - writeAttempts.Peek() >= Stopwatch.Frequency) writeAttempts.Dequeue();
                bool admitted = writeAttempts.Count < 10;
                writeAttempts.Enqueue(now);
                if (writeAttempts.Count > 10) writeAttempts.Dequeue();
                return admitted;
            }
        }

        private JsonObjectNode WriteErrorDetails(RequestEnvelope request, ProtocolException error)
        {
            var existing = SafeErrorDetails(error, request.Method);
            if (existing != null && existing.TryGet("audit", out _) && (request.Method != SpyPipeMethods.Invoke || invokeCapability == null || !System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(existing)).Contains(invokeCapability))) return existing;
            string typeName = "<unknown>";
            string memberKey = "<unknown>";
            if (request.Method != SpyPipeMethods.Invoke && request.Params is JsonObjectNode parameters && parameters.TryGet("handle", out var handle))
            {
                try { var name = ObjectRef.FromJson(handle).Type.FullName; if (!string.IsNullOrEmpty(name)) typeName = name; }
                catch (ProtocolException) { }
            }
            if (request.Method != SpyPipeMethods.Invoke && request.Params is JsonObjectNode input && input.TryGet("memberKey", out var member) && member is JsonStringNode key && key.Value.Length > 0 && key.Value.Length <= ProtocolLimits.MaxKeyLength)
            {
                string name = key.Value;
                if (request.Method == PipeMethods.WriteCall) { int index = name.IndexOf('('); if (index >= 0) name = name.Substring(0, index); }
                else { var parts = name.Split('|'); if (parts.Length > 3) name = parts[3]; }
                memberKey = redaction.Match(name) ?? key.Value;
            }
            string reason = error.Code == ErrorCodes.WriteRateExceeded ? "rateLimited" : error.Code == ErrorCodes.Busy ? "admission" : error.Code;
            var audit = new WriteAudit { Operation = request.Method == PipeMethods.WriteCall || request.Method == SpyPipeMethods.Invoke ? "call" : "setProperty", TypeFullName = typeName, MemberKey = memberKey, Outcome = error.Code == ErrorCodes.WriteRateExceeded || error.Code == ErrorCodes.WriteDenied || error.Code == ErrorCodes.Busy ? "denied" : "failed", TimestampUtc = DateTime.UtcNow.ToString("O"), Reason = reason };
            var details = new JsonObjectNode(); details.Add("audit", audit.ToJson()); return details;
        }

        private static JsonObjectNode? SafeErrorDetails(ProtocolException error, string method)
        {
            if (IsWrite(method) && error.Details != null && error.Details.TryGet("audit", out var audit))
            {
                try { var safe = new JsonObjectNode(); safe.Add("audit", WriteAudit.FromJson(audit).ToJson()); if (method == SpyPipeMethods.Invoke && error.Details.TryGet("invocationMessage", out var message) && message is JsonStringNode text) safe.Add("invocationMessage", text); return safe; }
                catch (ProtocolException) { return null; }
            }
            if (error.Code == ErrorCodes.ValueUnreadable) return error.Details;
            if ((error.Code == ErrorCodes.Timeout || error.Code == ErrorCodes.DispatcherUnavailable || error.Code == ErrorCodes.Busy) && error.Details != null)
            {
                var details = new JsonObjectNode();
                if (error.Details.TryGet("reason", out var reason) && reason is JsonStringNode text &&
                    (text.Value == "queueWait" || text.Value == "workTimeout" || text.Value == "earlierWorkRunning")) details.Add("reason", reason);
                foreach (string name in new[] { "queuedMs", "ranMs", "runningForMs" })
                    if (error.Details.TryGet(name, out var value) && value is JsonNumberNode number && number.TryGetInt64(out long duration) && duration >= 0) details.Add(name, value);
                foreach (string name in new[] { "runningMethod", "runningObjectId" })
                    if (error.Details.TryGet(name, out var value) && value is JsonStringNode) details.Add(name, value);
                foreach (string name in new[] { "escalated", "dispatcherBusy" })
                    if (error.Details.TryGet(name, out var value) && value is JsonBoolNode) details.Add(name, value);
                return details;
            }
            if (error.Code == ErrorCodes.LimitExceeded && error.Details != null &&
                error.Details.TryGet("deadline", out var marker) && marker is JsonBoolNode boolean && boolean.Value)
            {
                var details = new JsonObjectNode();
                details.Add("deadline", new JsonBoolNode(true));
                return details;
            }
            return null;
        }

        private void CheckSession(string value)
        {
            if (!string.Equals(value, sessionId, StringComparison.Ordinal)) throw new ProtocolException(ErrorCodes.SessionStale, "Invalid session.");
        }

        private async Task<JsonNode> RouteAsync(RequestEnvelope request, DateTime deadline, CancellationToken ct)
        {
            switch (request.Method)
            {
                case PipeMethods.Resolve:
                    var resolve = ResolveParams.FromJson(request.Params);
                    return (await service.ResolveAsync(resolve.RuntimeId.ToArray(), resolve.NativeWindowHandle, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.ReadBatch:
                    var batch = ReadBatchParams.FromJson(request.Params);
                    return (await service.ReadBatchAsync(batch.Candidates.Select(candidate => new CandidateRequest(candidate.RuntimeId.ToArray(), candidate.NativeWindowHandle)).ToArray(), batch.Paths, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Roots:
                    var roots = RootsParams.FromJson(request.Params); CheckSession(roots.SessionId);
                    return (await service.RootsAsync(roots.PageSize, roots.PageToken, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Parent:
                    if (!(service is IParentInspectionService parentService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var parent = ParentParams.FromJson(request.Params); CheckSession(parent.SessionId);
                    return (await parentService.ParentAsync(parent.ObjectId, parent.Generation, parent.Tree, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Children:
                    var children = ChildrenParams.FromJson(request.Params); CheckSession(children.SessionId);
                    return (await service.ChildrenAsync(children.ObjectId, children.Generation, children.Tree, children.PageSize, children.PageToken, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Members:
                    var members = MembersParams.FromJson(request.Params); CheckSession(members.SessionId);
                    return (await service.MembersAsync(members.ObjectId, members.Generation, members.PageSize, members.PageToken, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Items:
                    var itemParams = MembersParams.FromJson(request.Params); CheckSession(itemParams.SessionId);
                    if (!(service is IItemsInspectionService itemService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Item inspection unavailable");
                    return (await itemService.ItemsAsync(itemParams.ObjectId, itemParams.Generation, itemParams.PageSize, itemParams.PageToken, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Styling:
                    var stylingParams = StylingParams.FromJson(request.Params); CheckSession(stylingParams.SessionId);
                    if (!(service is IStylingInspectionService stylingService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Style inspection unavailable");
                    return (await stylingService.StylingAsync(stylingParams.ObjectId, stylingParams.Generation, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Resource:
                    var resourceParams = ResourceParams.FromJson(request.Params); CheckSession(resourceParams.SessionId);
                    if (!(service is IResourceInspectionService resourceService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Resource inspection unavailable");
                    return (await resourceService.ResourceAsync(resourceParams.ObjectId, resourceParams.Generation, resourceParams.Scope, resourceParams.Key, resourceParams.KeyKind, resourceParams.Index, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.MemberEvents:
                    var eventParams = MembersParams.FromJson(request.Params); CheckSession(eventParams.SessionId);
                    if (!(service is IMemberEventsInspectionService eventService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Event inspection unavailable");
                    return (await eventService.EventsAsync(eventParams.ObjectId, eventParams.Generation, eventParams.PageSize, eventParams.PageToken, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Read:
                    var read = ReadParams.FromJson(request.Params); CheckSession(read.SessionId);
                    return (await service.ReadAsync(read.ObjectId, read.Generation, read.Paths, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.SpyFieldRead:
                    var spyRead = ReadParams.FromJson(request.Params); CheckSession(spyRead.SessionId);
                    if (!(service is ISpyFieldInspectionService spyService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Spy field reads unavailable");
                    return (await spyService.ReadSpyFieldAsync(spyRead.ObjectId, spyRead.Generation, spyRead.Paths, ct).ConfigureAwait(false)).ToJson();
                case SpyPipeMethods.Methods:
                    var spyMethods = MembersParams.FromJson(request.Params); CheckSession(spyMethods.SessionId);
                    if (!(service is ISpyMethodInspectionService methodService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Spy method catalog unavailable");
                    return (await methodService.SpyMethodsAsync(spyMethods.ObjectId, spyMethods.Generation, spyMethods.PageSize, spyMethods.PageToken, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Bindings:
                    var bindings = BindingsParams.FromJson(request.Params); CheckSession(bindings.SessionId);
                    return new BindingsResult { Bindings = await service.BindingsAsync(bindings.ObjectId, bindings.Generation, bindings.MemberKeys, ct).ConfigureAwait(false) }.ToJson();
                case PipeMethods.Release:
                    var release = ReleaseParams.FromJson(request.Params); CheckSession(release.SessionId);
                    return (await service.ReleaseAsync(release.Objects, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.Close:
                    CloseParams.FromJson(request.Params);
                    return new CloseResult { Closed = true }.ToJson();
                case PipeMethods.QueryFind:
                    if (!(service is IQueryInspectionService queryService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var find = QueryFindParams.FromJson(request.Params);
                    return (await queryService.FindAsync(find.Locator, deadline, find.TimeoutMs, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.QueryFindAll:
                    if (!(service is IQueryInspectionService queryAllService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var findAll = QueryFindAllParams.FromJson(request.Params);
                    return (await queryAllService.FindAllAsync(findAll.Locator, deadline, findAll.TimeoutMs, findAll.Continuation, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.StateGet:
                    if (!(service is IStateInspectionService stateService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var state = StateGetParams.FromJson(request.Params);
                    return (await stateService.GetStateAsync(state.Handle, deadline, state.TimeoutMs, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.WaitUntil:
                    if (!(service is IWaitInspectionService waitService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var wait = WaitUntilParams.FromJson(request.Params);
                    return (await waitService.WaitUntilAsync(wait.Condition, deadline, wait.TimeoutMs, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.ActFocus:
                case PipeMethods.ActBringIntoView:
                case PipeMethods.ActInvoke:
                case PipeMethods.ActToggle:
                case PipeMethods.ActExpand:
                case PipeMethods.ActCollapse:
                case PipeMethods.ActSelect:
                case PipeMethods.ActScrollIntoView:
                    if (!(service is IActionInspectionService actionService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var action = StateGetParams.FromJson(request.Params);
                    return (await actionService.ActAsync(request.Method, action.Handle, deadline, action.TimeoutMs, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.ActSetValue:
                    if (!(service is IActionInspectionService valueService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var setValue = ActSetValueParams.FromJson(request.Params);
                    return (await valueService.ActAsync(request.Method, setValue.Handle, deadline, setValue.TimeoutMs, ct, setValue).ConfigureAwait(false)).ToJson();
                case PipeMethods.ActSetRange:
                    if (!(service is IActionInspectionService rangeService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var setRange = ActSetRangeParams.FromJson(request.Params);
                    return (await rangeService.ActAsync(request.Method, setRange.Handle, deadline, setRange.TimeoutMs, ct, setRange).ConfigureAwait(false)).ToJson();
                case PipeMethods.ActScroll:
                    if (!(service is IActionInspectionService scrollService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var scroll = ActScrollParams.FromJson(request.Params);
                    return (await scrollService.ActAsync(request.Method, scroll.Handle, deadline, scroll.TimeoutMs, ct, scroll).ConfigureAwait(false)).ToJson();
                case PipeMethods.ActRealizeItem:
                    if (!(service is IRealizeInspectionService realizeService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var realize = ActRealizeItemParams.FromJson(request.Params);
                    return (await realizeService.RealizeItemAsync(realize.Search, deadline, realize.TimeoutMs, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.FocusCurrent:
                    var focus = FocusParams.FromJson(request.Params); CheckSession(focus.SessionId);
                    if (!(service is IFocusInspectionService focusService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    return (JsonNode?)(await focusService.FocusedAsync(focus.Scope, deadline, ct).ConfigureAwait(false))?.ToJson() ?? JsonNullNode.Instance;
                case PipeMethods.HitTest:
                    if (!(service is IHitTestInspectionService hitTestService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var hitTest = HitTestParams.FromJson(request.Params);
                    return (await hitTestService.HitTestAsync(hitTest.NativeWindowHandle, hitTest.Point, deadline, hitTest.TimeoutMs, ct, hitTest.IncludePath, hitTest.Tree).ConfigureAwait(false)).ToJson();
                case SpyPipeMethods.Invoke:
                    if (invokeCapability == null || !(request.Params is JsonObjectNode invokeInput) || !invokeInput.TryGet("capability", out var proofNode) || !(proofNode is JsonStringNode proof) || !CapabilityEquals(proof.Value, invokeCapability))
                        throw new ProtocolException(ErrorCodes.WriteDenied, "Invocation denied.");
                    var invocation = SpyInvokeParams.FromJson(request.Params);
                    if (invocation.Handle.SessionId != sessionId) throw new ProtocolException(ErrorCodes.SessionStale, "Session mismatch.");
                    if (!(service is ISpyInvokeInspectionService invokeService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    var invokeDeadline = DateTime.UtcNow.AddMilliseconds(invocation.TimeoutMs);
                    var invocationResult = (await invokeService.InvokeAsync(invocation.Handle, invocation.MemberKey, invocation.Arguments, invokeDeadline < deadline ? invokeDeadline : deadline, ct).ConfigureAwait(false)).ToJson();
                    if (System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(invocationResult)).Contains(invokeCapability)) throw new ProtocolException(ErrorCodes.WriteDenied, "Invocation result suppressed.");
                    return invocationResult;
                case PipeMethods.WriteSetProperty:
                    var set = WriteSetPropertyParams.FromJson(request.Params, false);
                    if (!(service is IWriteInspectionService setService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    return new WriteSetPropertyResult { Audit = (await setService.WriteAsync("setProperty", set.Handle, set.MemberKey, new[] { set.Value }, deadline, set.TimeoutMs, ct).ConfigureAwait(false)).Audit }.ToJson();
                case PipeMethods.WriteCall:
                    var call = WriteCallParams.FromJson(request.Params, false);
                    if (!(service is IWriteInspectionService callService)) throw new ProtocolException(ErrorCodes.UnsupportedTarget, "Feature not available.");
                    return (await callService.WriteAsync("call", call.Handle, call.MemberKey, call.Arguments, deadline, call.TimeoutMs, ct).ConfigureAwait(false)).ToJson();
                case PipeMethods.EventsSubscribe:
                    return new EventsSubscription { SubscriptionId = Subscriptions.Subscribe(EventsSubscribeParams.FromJson(request.Params).Kinds) }.ToJson();
                case PipeMethods.EventsUnsubscribe:
                    return new EventsUnsubscribeResult { Unsubscribed = Subscriptions.Unsubscribe(EventsSubscription.FromJson(request.Params).SubscriptionId) }.ToJson();
                default:
                    throw new ProtocolException(ErrorCodes.InvalidParams, "Unknown method.");
            }
        }
    }
}
