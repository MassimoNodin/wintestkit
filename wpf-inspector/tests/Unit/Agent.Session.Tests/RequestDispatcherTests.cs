using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using WinTestKit.Inspector.Agent.Contracts;
using WinTestKit.Inspector.Agent.Session;
using WinTestKit.Inspector.Protocol;
using Xunit;

namespace WinTestKit.Inspector.Agent.Session.Tests;

[Trait("Category", "Unit")]
public class RequestDispatcherTests
{
    private const string Session = "session";
    private static readonly IReadOnlyList<IReadOnlyList<PathSegment>> Paths = new[] { new[] { new PathSegment { Kind = SegmentKind.Type, Name = "Name" } } };
    private static Task<ResponseEnvelope> Dispatch(RequestDispatcher dispatcher, string method, JsonObjectNode parameters) => dispatcher.HandleAsync(new RequestEnvelope { Id = 42, Method = method, Params = parameters }, CancellationToken.None);

    private static JsonObjectNode InvokeParams(string capability, ObjectRef handle)
    {
        var parameters = new JsonObjectNode();
        parameters.Add("capability", new JsonStringNode(capability));
        parameters.Add("handle", handle.ToJson());
        parameters.Add("memberKey", new JsonStringNode("method-key"));
        parameters.Add("arguments", new JsonArrayNode());
        parameters.Add("timeoutMs", JsonNumberNode.From(500));
        return parameters;
    }

    [Fact]
    public async Task SpyInvokeFailsClosedAndUsesWriteAdmission()
    {
        string capability = Convert.ToBase64String(new byte[32]);
        var service = new InvokeService();
        var disabled = new RequestDispatcher(Session, service, new PassThroughRequestScheduler());
        Assert.Equal(ErrorCodes.WriteDenied, (await Dispatch(disabled, SpyPipeMethods.Invoke, InvokeParams(capability, StateService.Handle))).Error!.Code);
        var dispatcher = new RequestDispatcher(Session, service, new PassThroughRequestScheduler(), invokeCapability: capability);
        var malformed = new JsonObjectNode(); malformed.Add("capability", new JsonStringNode("wrong")); malformed.Add("memberKey", new JsonStringNode(capability));
        var denied = await Dispatch(dispatcher, SpyPipeMethods.Invoke, malformed);
        Assert.Equal(ErrorCodes.WriteDenied, denied.Error!.Code);
        Assert.DoesNotContain(capability, System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(denied.ToJson())));
        Assert.Equal(ErrorCodes.WriteDenied, (await Dispatch(dispatcher, SpyPipeMethods.Invoke, new JsonObjectNode())).Error!.Code);
        var other = StateService.Handle; other.SessionId = "other";
        Assert.Equal(ErrorCodes.SessionStale, (await Dispatch(dispatcher, SpyPipeMethods.Invoke, InvokeParams(capability, other))).Error!.Code);
        Assert.Equal(0, service.Calls);
        var response = await Dispatch(dispatcher, SpyPipeMethods.Invoke, InvokeParams(capability, StateService.Handle));
        Assert.Null(response.Error); Assert.Equal(1, service.Calls);
        Assert.Equal("performed", WriteCallResult.FromJson(response.Result!).Audit.Outcome);
        for (int index = 0; index < 6; index++) await Dispatch(dispatcher, SpyPipeMethods.Invoke, malformed);
        Assert.Equal(ErrorCodes.WriteRateExceeded, (await Dispatch(dispatcher, SpyPipeMethods.Invoke, malformed)).Error!.Code);
        var rejected = new RequestDispatcher(Session, service, new RejectingScheduler { Reject = true }, invokeCapability: capability);
        var busy = await Dispatch(rejected, SpyPipeMethods.Invoke, InvokeParams(capability, StateService.Handle));
        Assert.Equal(ErrorCodes.Busy, busy.Error!.Code);
        Assert.Equal("admission", WriteAudit.FromJson(busy.Error.Details!.Get("audit")).Reason);
    }

    [Fact]
    public async Task SpyInvocationErrorRetainsSanitizedMessage()
    {
        string capability = Convert.ToBase64String(new byte[32]);
        var dispatcher = new RequestDispatcher(Session, new InvokeService { Fail = true }, new PassThroughRequestScheduler(), invokeCapability: capability);
        var response = await Dispatch(dispatcher, SpyPipeMethods.Invoke, InvokeParams(capability, StateService.Handle));
        Assert.Equal("System.InvalidOperationException: example", ((JsonStringNode)response.Error!.Details!.Get("invocationMessage")).Value);
    }
    private sealed class InvokeService : RecordingService, ISpyInvokeInspectionService
    {
        public int Calls { get; private set; }
        public bool Fail { get; set; }
        public Task<WriteCallResult> InvokeAsync(ObjectRef handle, string memberKey, IReadOnlyList<JsonNode> values, DateTime deadline, CancellationToken ct)
        {
            Calls++;
            if (Fail) { var details = new JsonObjectNode(); details.Add("audit", new WriteAudit { Operation = "call", TypeFullName = "Example", MemberKey = "identity", Outcome = "failed", TimestampUtc = DateTime.UtcNow.ToString("O"), Reason = "invocationFailed" }.ToJson()); details.Add("invocationMessage", new JsonStringNode("System.InvalidOperationException: example")); throw new ProtocolException(ErrorCodes.WriteDenied, "Invocation failed.", details); }
            return Task.FromResult(new WriteCallResult { Audit = new WriteAudit { Operation = "call", TypeFullName = "Example", MemberKey = "identity", Outcome = "performed", TimestampUtc = DateTime.UtcNow.ToString("O") }, Result = new ValueDto { Status = "ok", Kind = "null", Scalar = JsonNullNode.Instance } });
        }
    }

    [Fact]
    public async Task SpyMethodsRoutesMetadataAndChecksSession()
    {
        var service = new MethodService();
        var dispatcher = new RequestDispatcher(Session, service);
        var parameters = new MembersParams { SessionId = Session, ObjectId = "held", Generation = 2, PageSize = 1, PageToken = "cursor" };
        var envelope = RequestEnvelope.FromJson(new RequestEnvelope { Id = 42, Method = SpyPipeMethods.Methods, Params = parameters.ToJson() }.ToJson());
        var response = await dispatcher.HandleAsync(envelope, CancellationToken.None);
        var page = PageDto<MethodMetadataDto>.FromJson(response.Result!, MethodMetadataDto.FromJson);
        Assert.Equal("Run", Assert.Single(page.Items).Name);
        Assert.Equal("held:2:1:cursor", service.Arguments);
        parameters.SessionId = "other";
        Assert.Equal(ErrorCodes.SessionStale, (await Dispatch(dispatcher, SpyPipeMethods.Methods, parameters.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.UnsupportedTarget, (await Dispatch(new RequestDispatcher(Session, new RecordingService()), SpyPipeMethods.Methods, new MembersParams { SessionId = Session, ObjectId = "held", Generation = 2 }.ToJson())).Error!.Code);
    }

    private sealed class MethodService : RecordingService, ISpyMethodInspectionService
    {
        public string? Arguments { get; private set; }
        public Task<PageDto<MethodMetadataDto>> SpyMethodsAsync(string objectId, long generation, int? pageSize, string? pageToken, CancellationToken ct)
        {
            Arguments = $"{objectId}:{generation}:{pageSize}:{pageToken}";
            return Task.FromResult(new PageDto<MethodMetadataDto> { Complete = true, SnapshotId = "snapshot", Items = new[] { new MethodMetadataDto { Key = "key", Name = "Run", DeclaringType = "Test", ReturnType = "System.Void", Visibility = "public" } } });
        }
    }

    [Fact]
    public async Task StylingRoutesParametersAndChecksSession()
    {
        var service = new StylingService();
        var dispatcher = new RequestDispatcher(Session, service);
        var parameters = new StylingParams { SessionId = Session, ObjectId = "held", Generation = 2 };
        var response = await Dispatch(dispatcher, PipeMethods.Styling, parameters.ToJson());
        Assert.True(StylingResult.FromJson(response.Result!).Applicable);
        Assert.Equal("held:2", service.Arguments);
        parameters.SessionId = "other";
        Assert.Equal(ErrorCodes.SessionStale, (await Dispatch(dispatcher, PipeMethods.Styling, parameters.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.InvalidParams, (await Dispatch(dispatcher, PipeMethods.Styling, new MembersParams { SessionId = Session, ObjectId = "held", Generation = 2, PageSize = 5 }.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.UnsupportedTarget, (await Dispatch(new RequestDispatcher(Session, new RecordingService()), PipeMethods.Styling, new StylingParams { SessionId = Session, ObjectId = "held", Generation = 2 }.ToJson())).Error!.Code);
    }

    private sealed class StylingService : RecordingService, IStylingInspectionService
    {
        public string? Arguments { get; private set; }
        public Task<StylingResult> StylingAsync(string objectId, long generation, CancellationToken ct)
        {
            Arguments = $"{objectId}:{generation}";
            return Task.FromResult(new StylingResult { Applicable = true });
        }
    }

    [Fact]
    public async Task EventsRouteParametersPageAndCheckSession()
    {
        var service = new MemberEventsService();
        var dispatcher = new RequestDispatcher(Session, service);
        var parameters = new MembersParams { SessionId = Session, ObjectId = "held", Generation = 2, PageSize = 5, PageToken = "snap.next" };
        var response = await Dispatch(dispatcher, PipeMethods.MemberEvents, parameters.ToJson());
        Assert.Equal("Changed", PageDto<MemberEventDto>.FromJson(response.Result!, MemberEventDto.FromJson).Items.Single().Name);
        Assert.Equal("held:2:5:snap.next", service.Arguments);
        parameters.SessionId = "other";
        Assert.Equal(ErrorCodes.SessionStale, (await Dispatch(dispatcher, PipeMethods.MemberEvents, parameters.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.InvalidParams, (await Dispatch(dispatcher, PipeMethods.MemberEvents, new ResourceParams { SessionId = Session, ObjectId = "held", Generation = 2, Key = "k" }.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.UnsupportedTarget, (await Dispatch(new RequestDispatcher(Session, new RecordingService()), PipeMethods.MemberEvents, new MembersParams { SessionId = Session, ObjectId = "held", Generation = 2 }.ToJson())).Error!.Code);
    }

    private sealed class MemberEventsService : RecordingService, IMemberEventsInspectionService
    {
        public string? Arguments { get; private set; }
        public Task<PageDto<MemberEventDto>> EventsAsync(string objectId, long generation, int? pageSize, string? pageToken, CancellationToken ct)
        {
            Arguments = $"{objectId}:{generation}:{pageSize}:{pageToken}";
            return Task.FromResult(new PageDto<MemberEventDto> { Complete = true, SnapshotId = "snapshot", Items = new[] { new MemberEventDto { Kind = "clr", Name = "Changed", DeclaringType = "Demo.Model", HandlerType = "System.EventHandler" } } });
        }
    }

    [Fact]
    public async Task ResourceRoutesTheKeyReferenceAndChecksSession()
    {
        var service = new ResourceService();
        var dispatcher = new RequestDispatcher(Session, service);
        var parameters = new ResourceParams { SessionId = Session, ObjectId = "held", Generation = 2, Scope = "application", Key = "Accent", KeyKind = "string", Index = 4 };
        var response = await Dispatch(dispatcher, PipeMethods.Resource, parameters.ToJson());
        Assert.True(ResourceResult.FromJson(response.Result!).Found);
        Assert.Equal("held:2:application:Accent:string:4", service.Arguments);
        parameters.SessionId = "other";
        Assert.Equal(ErrorCodes.SessionStale, (await Dispatch(dispatcher, PipeMethods.Resource, parameters.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.InvalidParams, (await Dispatch(dispatcher, PipeMethods.Resource, new StylingParams { SessionId = Session, ObjectId = "held", Generation = 2 }.ToJson())).Error!.Code);
        Assert.Equal(ErrorCodes.UnsupportedTarget, (await Dispatch(new RequestDispatcher(Session, new RecordingService()), PipeMethods.Resource, new ResourceParams { SessionId = Session, ObjectId = "held", Generation = 2, Key = "k" }.ToJson())).Error!.Code);
    }

    private sealed class ResourceService : RecordingService, IResourceInspectionService
    {
        public string? Arguments { get; private set; }
        public Task<ResourceResult> ResourceAsync(string objectId, long generation, string scope, string key, string keyKind, int? index, CancellationToken ct)
        {
            Arguments = $"{objectId}:{generation}:{scope}:{key}:{keyKind}:{index}";
            return Task.FromResult(new ResourceResult { Found = true, ValueType = "System.String", Value = new ValueDto { Status = ValueStatus.Ok, Kind = ValueKind.String, DeclaredType = "System.Object", RuntimeType = "System.String", Scalar = new JsonStringNode("v") } });
        }
    }

    [Fact]
    public async Task EventSubscriptionsValidateAndRoute()
    {
        var dispatcher = new RequestDispatcher(Session, new RecordingService());
        foreach (var json in new[] { "{\"kinds\":[]}", "{\"kinds\":[\"overflow\"]}", "{\"kinds\":[\"treeChanged\",\"treeChanged\"]}", "{\"kinds\":[\"treeChanged\",\"windowOpened\",\"windowClosed\",\"other\"]}", "{}" })
        {
            var bytes = System.Text.Encoding.UTF8.GetBytes(json);
            var response = await Dispatch(dispatcher, PipeMethods.EventsSubscribe, (JsonObjectNode)StrictJson.Parse(bytes, 0, bytes.Length));
            Assert.Equal(ErrorCodes.InvalidParams, response.Error!.Code);
        }
        var subscribed = await Dispatch(dispatcher, PipeMethods.EventsSubscribe, new EventsSubscribeParams { Kinds = new[] { EventKind.TreeChanged } }.ToJson());
        var id = EventsSubscription.FromJson(subscribed.Result!).SubscriptionId;
        Assert.True(EventsUnsubscribeResult.FromJson((await Dispatch(dispatcher, PipeMethods.EventsUnsubscribe, new EventsSubscription { SubscriptionId = id }.ToJson())).Result!).Unsubscribed);
        Assert.False(EventsUnsubscribeResult.FromJson((await Dispatch(dispatcher, PipeMethods.EventsUnsubscribe, new EventsSubscription { SubscriptionId = id }.ToJson())).Result!).Unsubscribed);
        Assert.Equal(ErrorCodes.InvalidParams, (await Dispatch(dispatcher, PipeMethods.EventsUnsubscribe, new JsonObjectNode())).Error!.Code);
    }

    [Theory]
    [InlineData(PipeMethods.QueryFind)][InlineData(PipeMethods.QueryFindAll)][InlineData(PipeMethods.StateGet)]
    [InlineData(PipeMethods.ActFocus)][InlineData(PipeMethods.ActBringIntoView)][InlineData(PipeMethods.ActInvoke)]
    [InlineData(PipeMethods.ActToggle)][InlineData(PipeMethods.ActExpand)][InlineData(PipeMethods.ActCollapse)]
    [InlineData(PipeMethods.ActSelect)][InlineData(PipeMethods.ActScrollIntoView)][InlineData(PipeMethods.ActSetValue)]
    [InlineData(PipeMethods.ActSetRange)][InlineData(PipeMethods.ActScroll)][InlineData(PipeMethods.ActRealizeItem)]
    [InlineData(PipeMethods.WaitUntil)][InlineData(PipeMethods.HitTest)][InlineData(PipeMethods.WriteSetProperty)]
    [InlineData(PipeMethods.WriteCall)]
    public async Task Protocol2MethodsAreRecognizedButUnavailable(string method)
    {
        var request = new RequestEnvelope { Id = 42, Method = method, Params = new JsonObjectNode() };
        request = RequestEnvelope.FromJson(request.ToJson());
        var response = await new RequestDispatcher(Session, new RecordingService()).HandleAsync(request, CancellationToken.None);
        Assert.Equal(method == PipeMethods.WriteCall || method == PipeMethods.WriteSetProperty ? ErrorCodes.InvalidParams : ErrorCodes.UnsupportedTarget, response.Error!.Code);
    }

    [Theory]
    [InlineData("Text")][InlineData("NameText")][InlineData("Ordinal")][InlineData("OrdinalNo")]
    [InlineData("AutomationId")][InlineData("ItemTexts")][InlineData("SelectedIndices")]
    [InlineData("ItemText")][InlineData("ItemSelected")][InlineData("TabCaption")][InlineData("ItemInformation")][InlineData("ColumnHeader")][InlineData("CellText")]
    public async Task ObjectValuesPassRequestValidation(string name)
    {
        var service = new RecordingService();
        var dispatcher = new RequestDispatcher(Session, service);
        var paths = new[] { new[] { new PathSegment { Kind = "object", Name = name, Arguments = name == "CellText" ? new[] { new PathArgument { Kind = "value", Text = "0" }, new PathArgument { Kind = "value", Text = "1" } } : new[] { "ItemText", "ItemSelected", "TabCaption", "ItemInformation", "ColumnHeader" }.Contains(name) ? new[] { new PathArgument { Kind = "value", Text = "0" } } : null } } };
        var response = await Dispatch(dispatcher, PipeMethods.Read, new ReadParams { SessionId = Session, ObjectId = "object", Generation = 2, Paths = paths }.ToJson());
        Assert.Null(response.Error);
        Assert.Equal("read:object:2:" + name, service.Call);
    }

    [Fact]
    public async Task RoutesAllMethodsAndConvertsArguments()
    {
        var service = new RecordingService();
        var dispatcher = new RequestDispatcher(Session, service);
        var response = await Dispatch(dispatcher, PipeMethods.Resolve, new ResolveParams { RuntimeId = new[] { 3, 4 }, NativeWindowHandle = 99 }.ToJson());
        Assert.Equal(42, response.Id); Assert.Null(response.Error); Assert.Equal(MappingStatus.NotFound, MappingDto.FromJson(response.Result!).Status);
        Assert.Equal("resolve:3,4:99", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.ReadBatch, new ReadBatchParams { Candidates = new[] { new CandidateRequestDto { RuntimeId = new[] { 3, 4 }, NativeWindowHandle = 99 } }, Paths = Paths }.ToJson());
        Assert.Single(ReadBatchResult.FromJson(response.Result!).Candidates); Assert.Equal("batch:3,4:99:Name", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Roots, new RootsParams { SessionId = Session, PageSize = 7, PageToken = "token" }.ToJson());
        Assert.True(PageDto<ManagedNodeDto>.FromJson(response.Result!, ManagedNodeDto.FromJson).Complete); Assert.Equal("roots:7:token", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Children, new ChildrenParams { SessionId = Session, ObjectId = "object", Generation = 2, Tree = "visual", PageSize = 7, PageToken = "token" }.ToJson());
        Assert.True(PageDto<ManagedNodeDto>.FromJson(response.Result!, ManagedNodeDto.FromJson).Complete); Assert.Equal("children:object:2:visual:7:token", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Members, new MembersParams { SessionId = Session, ObjectId = "object", Generation = 2, PageSize = 7, PageToken = "token" }.ToJson());
        Assert.True(PageDto<WinTestKit.Inspector.Protocol.MemberInfo>.FromJson(response.Result!, WinTestKit.Inspector.Protocol.MemberInfo.FromJson).Complete); Assert.Equal("members:object:2:7:token", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Read, new ReadParams { SessionId = Session, ObjectId = "object", Generation = 2, Paths = Paths }.ToJson());
        Assert.Empty(ReadResult.FromJson(response.Result!).Values); Assert.Equal("read:object:2:Name", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Bindings, new BindingsParams { SessionId = Session, ObjectId = "object", Generation = 2, MemberKeys = new[] { "key" } }.ToJson());
        Assert.Empty(BindingsResult.FromJson(response.Result!).Bindings); Assert.Equal("bindings:object:2:key", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Release, new ReleaseParams { SessionId = Session, Objects = new[] { new ReleaseItem { ObjectId = "object", Count = 3 } } }.ToJson());
        Assert.Equal(1, ReleaseResult.FromJson(response.Result!).ReleasedCount); Assert.Equal(1, ReleaseResult.FromJson(response.Result!).OverReleasedCount); Assert.Equal("release:objectx3", service.Call);
        response = await Dispatch(dispatcher, PipeMethods.Close, new CloseParams().ToJson());
        Assert.True(CloseResult.FromJson(response.Result!).Closed);
    }

    [Theory]
    [InlineData(PipeMethods.Resolve)][InlineData(PipeMethods.ReadBatch)][InlineData(PipeMethods.Roots)][InlineData(PipeMethods.Children)]
    [InlineData(PipeMethods.Members)][InlineData(PipeMethods.Read)][InlineData(PipeMethods.Bindings)][InlineData(PipeMethods.Release)][InlineData(PipeMethods.Close)]
    public async Task RejectsMalformedParams(string method)
    {
        var parameters = new JsonObjectNode(); parameters.Add("unexpected", new JsonStringNode("secret"));
        var service = new RecordingService();
        var response = await Dispatch(new RequestDispatcher(Session, service), method, parameters);
        Assert.Equal(ErrorCodes.InvalidParams, response.Error!.Code); Assert.Null(service.Call);
    }

    [Fact]
    public async Task UnknownMethodAndSessionMismatchAreRejected()
    {
        var dispatcher = new RequestDispatcher(Session, new RecordingService());
        Assert.Equal(ErrorCodes.InvalidParams, (await Dispatch(dispatcher, "unknown", new JsonObjectNode())).Error!.Code);
        Assert.Equal(ErrorCodes.SessionStale, (await Dispatch(dispatcher, PipeMethods.Roots, new RootsParams { SessionId = "other" }.ToJson())).Error!.Code);
    }

    [Theory]
    [InlineData(true)][InlineData(false)]
    public async Task ExceptionsAreSanitized(bool protocol)
    {
        var service = new RecordingService { Error = protocol ? new ProtocolException(ErrorCodes.ObjectStale, "secret path value") : new Exception("secret path value") };
        var response = await Dispatch(new RequestDispatcher(Session, service), PipeMethods.Roots, new RootsParams { SessionId = Session }.ToJson());
        Assert.Equal(protocol ? ErrorCodes.ObjectStale : ErrorCodes.InternalError, response.Error!.Code);
        Assert.Equal("Request failed.", response.Error.Message); Assert.Null(response.Error.Details);
        Assert.DoesNotContain("secret", System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(response.ToJson())));
    }

    [Fact]
    public async Task CancelBypassesQueueAndReportsKnownAndUnknownIds()
    {
        using var scheduler = new RequestScheduler(2000);
        var release = new TaskCompletionSource<JsonNode>(TaskCreationOptions.RunContinuationsAsynchronously);
        var request = scheduler.ExecuteAsync(new RequestEnvelope { Id = 1 }, _ => release.Task, default);
        var dispatcher = new RequestDispatcher(Session, new RecordingService(), scheduler);
        var response = await dispatcher.HandleAsync(new RequestEnvelope { Id = 2, Method = PipeMethods.Cancel, Params = new CancelParams { RequestId = 1 }.ToJson() }, default);
        Assert.True(CancelResult.FromJson(response.Result!).Accepted);
        Assert.Equal(ErrorCodes.Cancelled, (await Assert.ThrowsAsync<ProtocolException>(async () => await request)).Code);
        response = await dispatcher.HandleAsync(new RequestEnvelope { Id = 3, Method = PipeMethods.Cancel, Params = new CancelParams { RequestId = 1 }.ToJson() }, default);
        Assert.False(CancelResult.FromJson(response.Result!).Accepted);
        release.SetResult(JsonNullNode.Instance);
    }

    private static JsonObjectNode QueryParams(string scope = "allRoots", int limit = 200, int depth = 256, int timeout = 1000, string predicates = "[]")
    {
        string json = $"{{\"locator\":{{\"scope\":{{\"kind\":\"{scope}\"}},\"tree\":\"logical\",\"predicates\":{predicates},\"depth\":{depth},\"depthMode\":\"tree\",\"limit\":{limit}}},\"timeoutMs\":{timeout}}}";
        var bytes = System.Text.Encoding.UTF8.GetBytes(json);
        return (JsonObjectNode)StrictJson.Parse(bytes, 0, bytes.Length);
    }

    [Theory]
    [InlineData("bad", 200, 256, 1000, "[]")]
    [InlineData("allRoots", 0, 256, 1000, "[]")]
    [InlineData("allRoots", 200, 257, 1000, "[]")]
    [InlineData("allRoots", 200, 256, 0, "[]")]
    [InlineData("allRoots", 200, 256, 2001, "[]")]
    [InlineData("allRoots", 200, 256, 1000, "[{\"kind\":\"unknown\"}]")]
    public async Task QueryRejectsMalformedParameters(string scope, int limit, int depth, int timeout, string predicates)
    {
        var response = await Dispatch(new RequestDispatcher(Session, new QueryService()), PipeMethods.QueryFind, QueryParams(scope, limit, depth, timeout, predicates));
        Assert.Equal(ErrorCodes.InvalidParams, response.Error!.Code);
    }

    [Fact]
    public async Task QueryResultsAndErrorDetailsAreSerialized()
    {
        var service = new QueryService();
        var dispatcher = new RequestDispatcher(Session, service);
        var response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
        Assert.Equal(2, QueryFindResult.FromJson(response.Result!).Warning!.Count);
        response = await Dispatch(dispatcher, PipeMethods.QueryFindAll, QueryParams());
        var all = QueryFindAllResult.FromJson(response.Result!);
        Assert.True(all.Complete); Assert.Equal(1, all.Count); Assert.Single(all.Matches);
        foreach (string code in new[] { ErrorCodes.NotFound, ErrorCodes.ObjectStale, ErrorCodes.ValueUnreadable })
        {
            var details = new JsonObjectNode(); details.Add("status", new JsonStringNode("redacted"));
            service.QueryError = new ProtocolException(code, "sensitive", details);
            response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
            var serialized = ResponseEnvelope.FromJson(StrictJson.Parse(StrictJson.Serialize(response.ToJson()), 0, StrictJson.Serialize(response.ToJson()).Length));
            Assert.Equal(code, serialized.Error!.Code);
            if (code == ErrorCodes.ValueUnreadable) Assert.Equal("redacted", ((JsonStringNode)serialized.Error.Details!.Get("status")).Value);
        }
        service.QueryError = ProtocolException.Deadline("Query deadline reached.");
        response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
        var deadline = ResponseEnvelope.FromJson(StrictJson.Parse(StrictJson.Serialize(response.ToJson()), 0, StrictJson.Serialize(response.ToJson()).Length));
        Assert.Equal(ErrorCodes.LimitExceeded, deadline.Error!.Code);
        Assert.True(((JsonBoolNode)deadline.Error.Details!.Get("deadline")).Value);
        var busyDetails = new JsonObjectNode();
        busyDetails.Add("dispatcherBusy", new JsonBoolNode(true));
        busyDetails.Add("secret", new JsonStringNode("not exposed"));
        busyDetails.Add("reason", new JsonStringNode("workTimeout"));
        busyDetails.Add("ranMs", JsonNumberNode.From(2000));
        busyDetails.Add("queuedMs", new JsonStringNode("invalid"));
        busyDetails.Add("escalated", new JsonBoolNode(false));
        service.QueryError = new ProtocolException(ErrorCodes.Timeout, "busy", busyDetails);
        response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
        Assert.True(((JsonBoolNode)response.Error!.Details!.Get("dispatcherBusy")).Value);
        Assert.Equal(4, response.Error.Details.Members.Count);
        Assert.Equal("workTimeout", ((JsonStringNode)response.Error.Details.Get("reason")).Value);
        Assert.False(response.Error.Details.TryGet("secret", out _));
        Assert.False(response.Error.Details.TryGet("queuedMs", out _));
        service.QueryError = new ProtocolException(ErrorCodes.Timeout, "other timeout");
        response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
        Assert.Null(response.Error!.Details);
        service.QueryError = new ProtocolException(ErrorCodes.DispatcherUnavailable, "unresponsive", busyDetails);
        response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
        Assert.True(((JsonBoolNode)response.Error!.Details!.Get("dispatcherBusy")).Value);
        Assert.Equal(4, response.Error.Details.Members.Count);
        Assert.Equal("workTimeout", ((JsonStringNode)response.Error.Details.Get("reason")).Value);
        Assert.False(response.Error.Details.TryGet("secret", out _));
        Assert.False(response.Error.Details.TryGet("queuedMs", out _));
        service.QueryError = new ProtocolException(ErrorCodes.LimitExceeded, "Object registry limit reached.");
        response = await Dispatch(dispatcher, PipeMethods.QueryFind, QueryParams());
        Assert.Null(response.Error!.Details);
    }

    [Fact]
    public async Task QueryCancellationUsesTheSharedScheduler()
    {
        using var scheduler = new RequestScheduler(2000);
        var service = new QueryService { Block = true };
        var dispatcher = new RequestDispatcher(Session, service, scheduler);
        var pending = dispatcher.HandleAsync(new RequestEnvelope { Id = 1, Method = PipeMethods.QueryFind, Params = QueryParams() }, CancellationToken.None);
        await service.Started.Task.WaitAsync(TimeSpan.FromSeconds(60));
        var cancel = await dispatcher.HandleAsync(new RequestEnvelope { Id = 2, Method = PipeMethods.Cancel, Params = new CancelParams { RequestId = 1 }.ToJson() }, CancellationToken.None);
        Assert.True(CancelResult.FromJson(cancel.Result!).Accepted);
        Assert.Equal(ErrorCodes.Cancelled, (await pending).Error!.Code);
    }

    [Fact]
    public async Task QueryUsesSharedBusyLimit()
    {
        using var scheduler = new RequestScheduler(2000);
        var service = new QueryService { Block = true };
        var dispatcher = new RequestDispatcher(Session, service, scheduler);
        var pending = new List<Task<ResponseEnvelope>>();
        int capacity = ProtocolLimits.MaxActivePerSession + ProtocolLimits.MaxQueuedOps;
        for (int index = 1; index <= capacity; index++)
            pending.Add(dispatcher.HandleAsync(new RequestEnvelope { Id = index, Method = PipeMethods.QueryFind, Params = QueryParams() }, CancellationToken.None));
        var busy = await dispatcher.HandleAsync(new RequestEnvelope { Id = capacity + 1, Method = PipeMethods.QueryFindAll, Params = QueryParams() }, CancellationToken.None);
        Assert.Equal(ErrorCodes.Busy, busy.Error!.Code);
        for (int index = 1; index <= capacity; index++) scheduler.Cancel(index);
        await Task.WhenAll(pending);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(2001)]
    public async Task StateRejectsInvalidTimeout(int timeout)
    {
        var parameters = new JsonObjectNode();
        parameters.Add("handle", StateService.Handle.ToJson());
        parameters.Add("timeoutMs", JsonNumberNode.From(timeout));
        var response = await Dispatch(new RequestDispatcher(Session, new StateService()), PipeMethods.StateGet, parameters);
        Assert.Equal(ErrorCodes.InvalidParams, response.Error!.Code);
    }

    [Fact]
    public async Task StateRoutesAndSerializes()
    {
        var service = new StateService();
        var response = await Dispatch(new RequestDispatcher(Session, service), PipeMethods.StateGet,
            new StateGetParams { Handle = StateService.Handle, TimeoutMs = 500 }.ToJson());
        Assert.Null(response.Error);
        Assert.Equal("object", StateGetResult.FromJson(response.Result!).State.Handle.ObjectId);
        Assert.Equal(500, service.Timeout);
    }

    private sealed class StateService : RecordingService, IStateInspectionService
    {
        public static ObjectRef Handle => new() { SessionId = Session, ObjectId = "object", Generation = 1, DispatcherId = "dispatcher", Type = new TypeInfoDto() };
        public int Timeout { get; private set; }
        public Task<StateGetResult> GetStateAsync(ObjectRef handle, DateTime deadline, int timeoutMs, CancellationToken ct)
        {
            Timeout = timeoutMs;
            return Task.FromResult(new StateGetResult { State = new ElementState { Handle = handle, Dpi = new PointDto { X = 96, Y = 96 } } });
        }
    }

    [Theory]
    [InlineData(0)]
    [InlineData(2001)]
    [InlineData(500)]
    public async Task WaitValidatesAndRoutes(int timeout)
    {
        var parameters = new JsonObjectNode();
        var condition = new JsonObjectNode();
        condition.Add("kind", new JsonStringNode("exists"));
        condition.Add("locator", QueryParams().Get("locator"));
        parameters.Add("condition", condition);
        parameters.Add("timeoutMs", JsonNumberNode.From(timeout));
        var response = await Dispatch(new RequestDispatcher(Session, new WaitService()), PipeMethods.WaitUntil, parameters);
        if (timeout == 500) Assert.False(WaitUntilResult.FromJson(response.Result!).Satisfied);
        else Assert.Equal(ErrorCodes.InvalidParams, response.Error!.Code);
    }

    [Fact]
    public async Task ActionRoutesAndPreservesHandle()
    {
        var service = new ActionService();
        var response = await Dispatch(new RequestDispatcher(Session, service), PipeMethods.ActToggle, new StateGetParams { Handle = StateService.Handle, TimeoutMs = 500 }.ToJson());
        Assert.Equal(PipeMethods.ActToggle, service.Method);
        Assert.Equal(StateService.Handle.ObjectId, ActResult.FromJson(response.Result!).Handle.ObjectId);
    }

    [Fact]
    public async Task HitTestRoutesParameters()
    {
        var service = new HitTestService();
        var response = await Dispatch(new RequestDispatcher(Session, service), PipeMethods.HitTest,
            new HitTestParams { NativeWindowHandle = 42, Point = new PointDto { X = 10, Y = 20 }, TimeoutMs = 500, IncludePath = true, Tree = "objects" }.ToJson());
        Assert.Null(response.Error);
        Assert.Equal(42, service.Window);
        Assert.Equal(10, service.Point!.X);
        Assert.Equal(20, service.Point.Y);
        Assert.Equal(500, service.Timeout);
        Assert.True(service.IncludePath);
        Assert.Equal("objects", service.Tree);
        Assert.Equal(StateService.Handle.ObjectId, HitTestResult.FromJson(response.Result!).Handle.ObjectId);
    }

    [Fact]
    public async Task WritesRouteAndPreserveOnlyAuditErrorDetails()
    {
        var service = new WriteService(); var dispatcher = new RequestDispatcher(Session, service);
        var set = new WriteSetPropertyParams { Handle = StateService.Handle, MemberKey = "Text", Value = new JsonStringNode("private"), TimeoutMs = 500 };
        var response = await Dispatch(dispatcher, PipeMethods.WriteSetProperty, set.ToJson());
        Assert.Equal("setProperty", service.Operation); Assert.Equal("performed", WriteSetPropertyResult.FromJson(response.Result!).Audit.Outcome);
        service.Fail = true;
        var call = new WriteCallParams { Handle = StateService.Handle, MemberKey = "Reset()", TimeoutMs = 500 };
        response = await Dispatch(dispatcher, PipeMethods.WriteCall, call.ToJson());
        Assert.Equal("call", service.Operation); Assert.Equal(ErrorCodes.WriteDenied, response.Error!.Code);
        Assert.Equal("denied", WriteAudit.FromJson(response.Error.Details!.Get("audit")).Outcome);
        Assert.False(response.Error.Details.TryGet("secret", out _));
    }
    [Fact]
    public async Task EarlyWriteFailuresAreAuditedAndCountedBeforeAdmission()
    {
        var service = new WriteService { ErrorCode = ErrorCodes.ObjectStale };
        var scheduler = new RejectingScheduler();
        var dispatcher = new RequestDispatcher(Session, service, scheduler, new[] { "CustomerMarker" });
        var handle = new ObjectRef { SessionId = Session, ObjectId = "stale", Generation = 1, DispatcherId = "dispatcher", Type = new TypeInfoDto { FullName = "Example.Target" } };
        var valid = new WriteCallParams { Handle = handle, MemberKey = "Reset()", TimeoutMs = 2000 }.ToJson();
        var stale = await Dispatch(dispatcher, PipeMethods.WriteCall, valid);
        Assert.Equal(ErrorCodes.ObjectStale, stale.Error!.Code);
        Assert.Equal("Example.Target", WriteAudit.FromJson(stale.Error.Details!.Get("audit")).TypeFullName);
        Assert.Equal("Reset()", WriteAudit.FromJson(stale.Error.Details!.Get("audit")).MemberKey);
        var malformed = new JsonObjectNode(); malformed.Add("value", new JsonStringNode("private-test-value"));
        var invalid = await Dispatch(dispatcher, PipeMethods.WriteCall, malformed);
        Assert.Equal(ErrorCodes.InvalidParams, invalid.Error!.Code);
        Assert.Equal("<unknown>", WriteAudit.FromJson(invalid.Error.Details!.Get("audit")).MemberKey);
        scheduler.Reject = true;
        for (int i = 0; i < 8; i++)
        {
            var rejectedParams = new WriteCallParams { Handle = handle, MemberKey = "CustomerMarker()", TimeoutMs = 2000 }.ToJson();
            var rejected = await Dispatch(dispatcher, PipeMethods.WriteCall, rejectedParams);
            Assert.Equal(ErrorCodes.Busy, rejected.Error!.Code);
            Assert.Equal("admission", WriteAudit.FromJson(rejected.Error.Details!.Get("audit")).Reason);
            Assert.Equal("CustomerMarker", WriteAudit.FromJson(rejected.Error.Details.Get("audit")).MemberKey);
            Assert.Single(rejected.Error.Details.Members);
        }
        var rate = await Dispatch(dispatcher, PipeMethods.WriteCall, valid);
        Assert.Equal(ErrorCodes.WriteRateExceeded, rate.Error!.Code);
        Assert.Equal("rateLimited", WriteAudit.FromJson(rate.Error.Details!.Get("audit")).Reason);
        foreach (var response in new[] { stale, invalid, rate })
        {
            Assert.Single(response.Error!.Details!.Members);
            Assert.DoesNotContain("private-test-value", System.Text.Encoding.UTF8.GetString(StrictJson.Serialize(response.ToJson())));
        }
    }

    [Fact]
    public async Task PureCallsCountTowardRateLimit()
    {
        var service = new WriteService(); var dispatcher = new RequestDispatcher(Session, service);
        var request = new WriteCallParams { Handle = StateService.Handle, MemberKey = "PureValue()", TimeoutMs = 2000 }.ToJson();
        for (int index = 0; index < 10; index++)
        {
            var response = await Dispatch(dispatcher, PipeMethods.WriteCall, request);
            Assert.Equal("pure", WriteCallResult.FromJson(response.Result!).Audit.Authorization);
        }
        var limited = await Dispatch(dispatcher, PipeMethods.WriteCall, request);
        Assert.Equal(ErrorCodes.WriteRateExceeded, limited.Error!.Code);
    }

    private sealed class RejectingScheduler : IRequestScheduler
    {
        public bool Reject { get; set; }
        public Task<JsonNode> ExecuteAsync(RequestEnvelope request, Func<CancellationToken, Task<JsonNode>> operation, CancellationToken ct) =>
            Reject ? Task.FromException<JsonNode>(new ProtocolException(ErrorCodes.Busy, "Queue full")) : operation(ct);
    }

    private sealed class WriteService : RecordingService, IWriteInspectionService
    {
        public string? Operation { get; private set; }
        public bool Fail { get; set; }
        public string? ErrorCode { get; set; }
        public Task<WriteCallResult> WriteAsync(string operation, ObjectRef handle, string memberKey, IReadOnlyList<JsonNode> values, DateTime deadline, int timeoutMs, CancellationToken ct)
        {
            if (ErrorCode != null) throw new ProtocolException(ErrorCode, "failed");
            Operation = operation;
            var audit = new WriteAudit { Operation = operation, TypeFullName = "Example", MemberKey = memberKey, Outcome = Fail ? "denied" : "performed", Authorization = memberKey == "PureValue()" ? "pure" : null, TimestampUtc = DateTime.UtcNow.ToString("O") };
            if (Fail) { var details = new JsonObjectNode(); details.Add("audit", audit.ToJson()); details.Add("secret", new JsonStringNode("private")); throw new ProtocolException(ErrorCodes.WriteDenied, "private", details); }
            return Task.FromResult(new WriteCallResult { Audit = audit, Result = new ValueDto { Status = "ok", Kind = "null", Scalar = JsonNullNode.Instance } });
        }
    }
    [Fact]
    public async Task ParentRoutesTheTreeOption()
    {
        var service = new ParentService();
        var dispatcher = new RequestDispatcher(Session, service);
        JsonObjectNode Params(string? tree)
        {
            var parameters = new JsonObjectNode();
            parameters.Add("sessionId", new JsonStringNode(Session));
            parameters.Add("objectId", new JsonStringNode("object"));
            parameters.Add("generation", JsonNumberNode.From(1));
            if (tree != null) parameters.Add("tree", new JsonStringNode(tree));
            return parameters;
        }
        Assert.Null((await Dispatch(dispatcher, PipeMethods.Parent, Params(null))).Error);
        Assert.Null(service.Tree);
        Assert.Null((await Dispatch(dispatcher, PipeMethods.Parent, Params("objects"))).Error);
        Assert.Equal("objects", service.Tree);
        Assert.Equal(ErrorCodes.InvalidParams, (await Dispatch(dispatcher, PipeMethods.Parent, Params("visual"))).Error!.Code);
        Assert.Equal(2, service.Calls);
    }

    private sealed class ParentService : RecordingService, IParentInspectionService
    {
        public string? Tree { get; private set; }
        public int Calls { get; private set; }
        public bool Fail { get; set; }
        public Task<ParentResult> ParentAsync(string objectId, long generation, string? tree, CancellationToken ct)
        {
            Calls++; Tree = tree;
            return Task.FromResult(new ParentResult { Handle = null });
        }
    }

    private sealed class HitTestService : RecordingService, IHitTestInspectionService
    {
        public long Window { get; private set; }
        public PointDto? Point { get; private set; }
        public int Timeout { get; private set; }
        public bool IncludePath { get; private set; }
        public string? Tree { get; private set; }
        public Task<HitTestResult> HitTestAsync(long nativeWindowHandle, PointDto point, DateTime deadline, int timeoutMs, CancellationToken ct, bool includePath = false, string? tree = null)
        {
            Window = nativeWindowHandle; Point = point; Timeout = timeoutMs; IncludePath = includePath; Tree = tree;
            return Task.FromResult(new HitTestResult { Handle = StateService.Handle });
        }
    }

    private sealed class ActionService : RecordingService, IActionInspectionService
    {
        public string? Method { get; private set; }
        public Task<ActResult> ActAsync(string method, ObjectRef handle, DateTime deadline, int timeoutMs, CancellationToken ct, object? parameters = null)
        {
            Method = method;
            return Task.FromResult(new ActResult { Outcome = ActionOutcome.Performed, Handle = handle });
        }
    }

    private sealed class WaitService : RecordingService, IWaitInspectionService
    {
        public Task<WaitUntilResult> WaitUntilAsync(WaitCondition condition, DateTime deadline, int timeoutMs, CancellationToken ct) =>
            Task.FromResult(new WaitUntilResult { Satisfied = false });
    }

    private sealed class QueryService : RecordingService, IQueryInspectionService
    {
        public ProtocolException? QueryError { get; set; }
        public bool Block { get; set; }
        public TaskCompletionSource<bool> Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private static ObjectRef Match => new() { SessionId = Session, ObjectId = "object", Generation = 1, DispatcherId = "dispatcher", Type = new TypeInfoDto() };
        public async Task<QueryFindResult> FindAsync(Locator locator, DateTime deadline, int timeoutMs, CancellationToken ct)
        {
            if (QueryError != null) throw QueryError;
            Started.TrySetResult(true);
            if (Block) await Task.Delay(Timeout.Infinite, ct);
            return new QueryFindResult { Match = Match, Warning = new MatchWarning { Count = 2 } };
        }
        public Task<QueryFindAllResult> FindAllAsync(Locator locator, DateTime deadline, int timeoutMs, string? continuation, CancellationToken ct) => Task.FromResult(new QueryFindAllResult { Matches = new[] { Match }, Count = 1, Complete = true });
    }

    private sealed class LedgerService : RecordingService, IHandOutLedger
    {
        public List<string> Events { get; } = new();
        public Exception? Failure { get; set; }
        public override Task<MappingDto> ResolveAsync(int[] runtimeId, long? nativeWindowHandle, CancellationToken ct)
        {
            lock (Events) Events.Add("resolve");
            if (Failure != null) throw Failure;
            var handle = new ObjectRef { SessionId = Session, ObjectId = "object", Generation = 4, DispatcherId = "dispatcher", Type = new TypeInfoDto() };
            return Task.FromResult(new MappingDto { Status = MappingStatus.Exact, RuntimeId = runtimeId, Object = handle, Process = new ProcessIdentity { Pid = 1, CreationTimeUtc = "2026-01-01T00:00:00Z" } });
        }
        public long BeginRequest() { lock (Events) Events.Add("begin"); return 7; }
        public void EndRequest(long token) { lock (Events) Events.Add("end:" + token); }
        public void CountHandOuts(IReadOnlyList<KeyValuePair<string, long>> handles) { lock (Events) Events.Add("count:" + string.Join(",", handles.Select(item => item.Key + "@" + item.Value))); }
    }

    [Fact]
    public async Task CountsEveryHandleInAResultBeforeTheResponseIsReturnedAndBracketsTheRequest()
    {
        var service = new LedgerService();
        var dispatcher = new RequestDispatcher(Session, service);
        var response = await Dispatch(dispatcher, PipeMethods.Resolve, new ResolveParams { RuntimeId = new[] { 3, 4 } }.ToJson());
        Assert.Null(response.Error);
        Assert.Equal(new[] { "begin", "resolve", "count:object@4", "end:7" }, service.Events);
    }

    [Fact]
    public async Task CountsNothingForAFailedRequestButStillEndsIt()
    {
        var service = new LedgerService { Failure = new ProtocolException(ErrorCodes.ObjectStale, "gone") };
        var dispatcher = new RequestDispatcher(Session, service);
        var response = await Dispatch(dispatcher, PipeMethods.Resolve, new ResolveParams { RuntimeId = new[] { 3, 4 } }.ToJson());
        Assert.Equal(ErrorCodes.ObjectStale, response.Error!.Code);
        Assert.Equal(new[] { "begin", "resolve", "end:7" }, service.Events);
    }

    [Fact]
    public void FindsHandlesOncePerOccurrenceAndIgnoresOtherObjects()
    {
        var handle = new ObjectRef { SessionId = Session, ObjectId = "object", Generation = 4, DispatcherId = "dispatcher", Type = new TypeInfoDto() }.ToJson();
        var other = new ObjectRef { SessionId = Session, ObjectId = "other", Generation = 9, DispatcherId = "dispatcher", Type = new TypeInfoDto() }.ToJson();
        var notHandle = new JsonObjectNode(); notHandle.Add("objectId", new JsonStringNode("not-a-handle")); notHandle.Add("generation", JsonNumberNode.From(1));
        var list = new JsonArrayNode(); list.Add(handle); list.Add(other); list.Add(handle); list.Add(notHandle);
        var root = new JsonObjectNode(); root.Add("matches", list); root.Add("nested", new ObjectRef { SessionId = Session, ObjectId = "object", Generation = 4, DispatcherId = "d", Type = new TypeInfoDto() }.ToJson());
        var found = HandOuts.Find(root);
        Assert.Equal(4, found.Count);
        Assert.Equal(3, found.Count(item => item.Key == "object" && item.Value == 4));
        Assert.Single(found, item => item.Key == "other" && item.Value == 9);
        Assert.Empty(HandOuts.Find(new JsonObjectNode()));
    }

    private class RecordingService : IInspectionService
    {
        public string? Call { get; private set; }
        public Exception? Error { get; set; }
        public void Dispose() { }
        private static MappingDto Mapping(int[] id) => new() { Status = MappingStatus.NotFound, RuntimeId = id, Process = new ProcessIdentity { Pid = 1, CreationTimeUtc = "2026-01-01T00:00:00Z" } };
        private static PageDto<T> Page<T>() => new() { Complete = true, SnapshotId = "snapshot" };
        public virtual Task<MappingDto> ResolveAsync(int[] runtimeId, long? nativeWindowHandle, CancellationToken ct) { Call = $"resolve:{string.Join(",", runtimeId)}:{nativeWindowHandle}"; return Task.FromResult(Mapping(runtimeId)); }
        public Task<ReadBatchResult> ReadBatchAsync(IReadOnlyList<CandidateRequest> candidates, IReadOnlyList<IReadOnlyList<PathSegment>> paths, CancellationToken ct) { var candidate = candidates.Single(); Call = $"batch:{string.Join(",", candidate.RuntimeId)}:{candidate.NativeWindowHandle}:{paths[0][0].Name}"; return Task.FromResult(new ReadBatchResult { Candidates = new[] { new CandidateResult { RuntimeId = candidate.RuntimeId, Mapping = Mapping(candidate.RuntimeId) } } }); }
        public Task<PageDto<ManagedNodeDto>> RootsAsync(int? pageSize, string? pageToken, CancellationToken ct) { if (Error != null) throw Error; Call = $"roots:{pageSize}:{pageToken}"; return Task.FromResult(Page<ManagedNodeDto>()); }
        public Task<PageDto<ManagedNodeDto>> ChildrenAsync(string objectId, long generation, string tree, int? pageSize, string? pageToken, CancellationToken ct) { Call = $"children:{objectId}:{generation}:{tree}:{pageSize}:{pageToken}"; return Task.FromResult(Page<ManagedNodeDto>()); }
        public Task<PageDto<WinTestKit.Inspector.Protocol.MemberInfo>> MembersAsync(string objectId, long generation, int? pageSize, string? pageToken, CancellationToken ct) { Call = $"members:{objectId}:{generation}:{pageSize}:{pageToken}"; return Task.FromResult(Page<WinTestKit.Inspector.Protocol.MemberInfo>()); }
        public Task<ReadResult> ReadAsync(string objectId, long generation, IReadOnlyList<IReadOnlyList<PathSegment>> paths, CancellationToken ct) { Call = $"read:{objectId}:{generation}:{paths[0][0].Name}"; return Task.FromResult(new ReadResult { ReadId = "read" }); }
        public Task<IReadOnlyList<BindingInfoDto>> BindingsAsync(string objectId, long generation, IReadOnlyList<string> memberKeys, CancellationToken ct) { Call = $"bindings:{objectId}:{generation}:{string.Join(",", memberKeys)}"; return Task.FromResult<IReadOnlyList<BindingInfoDto>>(Array.Empty<BindingInfoDto>()); }
        public Task<ReleaseResult> ReleaseAsync(IReadOnlyList<ReleaseItem> objects, CancellationToken ct) { Call = $"release:{string.Join(",", objects.Select(item => item.ObjectId + "x" + item.Count))}"; return Task.FromResult(new ReleaseResult { ReleasedCount = objects.Count, OverReleasedCount = 1 }); }
    }
}
