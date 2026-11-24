using UnrealBuildTool;

public class TribesRustClientTarget : TargetRules
{
    public TribesRustClientTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.V4;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_3;
        ExtraModuleNames.Add("TribesRustClient");
    }
}
