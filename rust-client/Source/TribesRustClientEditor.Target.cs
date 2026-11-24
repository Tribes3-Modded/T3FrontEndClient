using UnrealBuildTool;

public class TribesRustClientEditorTarget : TargetRules
{
    public TribesRustClientEditorTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.V4;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_3;
        ExtraModuleNames.Add("TribesRustClient");
    }
}
