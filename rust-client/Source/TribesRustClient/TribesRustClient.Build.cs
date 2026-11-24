using System.IO;
using UnrealBuildTool;

public class TribesRustClient : ModuleRules
{
    public TribesRustClient(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PrivateDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "InputCore", "ProceduralMeshComponent" });
        string Sdk = Path.GetFullPath(Path.Combine(ModuleDirectory, "..", "..", "RustSdk"));
        if (!File.Exists(Path.Combine(Sdk, "tribes_rust.h")) || !File.Exists(Path.Combine(Sdk, "tribes_rust.dll")))
        {
            throw new BuildException("Stage the matching backend Rust header and DLL into the project's RustSdk folder.");
        }
        PrivateIncludePaths.Add(Sdk);
        RuntimeDependencies.Add("$(ProjectDir)/RustSdk/tribes_rust.dll", StagedFileType.NonUFS);
    }
}
