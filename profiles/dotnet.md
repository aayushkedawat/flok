# Profile: .NET / C#

**Detected via:** `*.csproj` or `*.sln`

## Conventions

- Match the existing project layout (solution → projects → namespaces mirroring folder structure).
- Follow existing async conventions (`Async` suffix, `Task`/`Task<T>` returns, `ConfigureAwait` usage) as already used in the codebase.
- Use the existing DI setup (`Program.cs`/`Startup.cs`) rather than introducing a new container or pattern.

## Commands

- Restore: `dotnet restore`
- Build: `dotnet build`
- Format: `dotnet format` if the project has this tool configured.
- Tests: `dotnet test`

## Testing

- Test project(s) typically named `<Project>.Tests`, using xUnit/NUnit/MSTest — check the existing test project's `PackageReference`s to match the framework in use.
- Mirror the namespace/folder structure of the code under test.
