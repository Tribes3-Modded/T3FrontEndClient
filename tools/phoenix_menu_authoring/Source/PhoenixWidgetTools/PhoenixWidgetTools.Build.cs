using UnrealBuildTool;

public class PhoenixWidgetTools : ModuleRules
{
    public PhoenixWidgetTools(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.NoPCHs;
        bUseUnity = false;
        PrivateDependencyModuleNames.AddRange(new[]
        {
            "Core", "CoreUObject", "Engine", "Slate", "SlateCore", "UMG", "UMGEditor",
            "UnrealEd", "BlueprintGraph", "Kismet", "KismetCompiler", "AssetRegistry"
        });
    }
}
