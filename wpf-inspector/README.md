# WinTestKit WPF inspector

The optional managed-object inspector for WPF targets. `src/Protocol` is the wire codec,
`src/Agent` the in-process inspector, `src/Launcher` the attach transport, `protocol` the schema,
fixtures and [protocol reference](protocol/README.md), and `tests` the unit, integration and target
fixtures. `third_party` holds the pinned launcher source.

Build and test from the repository root with the SDK pinned in `global.json`:

```powershell
dotnet build wpf-inspector/WinTestKit.Inspector.sln -c Release
dotnet test wpf-inspector/WinTestKit.Inspector.sln -c Release --filter Category=Unit
```

`scripts/build_inspector.ps1` and `scripts/check_inspector.ps1` wrap these; see
[development](../docs/development.md).

Agent and Protocol have no third-party runtime dependencies in the target process. This avoids
assembly binding conflicts with packages the application already loaded, and needs no binding
redirects or downloads during attachment.
