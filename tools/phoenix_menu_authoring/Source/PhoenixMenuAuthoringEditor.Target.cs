using UnrealBuildTool;

public class PhoenixMenuAuthoringEditorTarget : TargetRules
{
    public PhoenixMenuAuthoringEditorTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.V4;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_3;
        ExtraModuleNames.Add("PhoenixWidgetTools");
    }
}
