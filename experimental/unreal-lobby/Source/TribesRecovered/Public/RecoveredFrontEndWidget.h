#pragma once
#include "CoreMinimal.h"
#include "Blueprint/UserWidget.h"
#include "Types/SlateEnums.h"
#include "RecoveredFrontEndWidget.generated.h"

class UButton;
class UBorder;
class UCanvasPanelSlot;
class UCanvasPanel;
class UEditableTextBox;
class UImage;
class UTextBlock;
class UTexture2D;
class UVerticalBox;
class UScrollBox;

UCLASS()
class TRIBESRECOVERED_API URecoveredFrontEndWidget : public UUserWidget
{
    GENERATED_BODY()
public:
    bool DispatchStartupActionForTest(const FString& Action, const FString& Address);
    bool IsArmoryPage() const { return ActivePage == 1; }
    void SetInspectionMode(bool bInspecting);
    void RefreshShowcaseStatus();
protected:
    virtual void NativeOnInitialized() override;
    virtual void NativeConstruct() override;
    virtual void NativeTick(const FGeometry& Geometry, float DeltaSeconds) override;
private:
    struct FMenuButtonMotion
    {
        TWeakObjectPtr<UButton> Button;
        TWeakObjectPtr<UTextBlock> Label;
        TWeakObjectPtr<UImage> Rail;
        TWeakObjectPtr<UImage> Pulse;
        float Highlight = 0.0f;
        float Elapsed = 1.f;
        bool bFocused = false;
        bool bPressed = false;
    };

    UButton* AddMenuButton(UVerticalBox* Box, const FText& Text, bool bPrimary = false);
    void BuildWidgetTree();
    void BuildPlayDashboard(UCanvasPanel& Canvas);
    void BuildFieldComms(UCanvasPanel& Canvas);
    void RefreshFieldComms();
    void ShowPage(int32 Page);
    void RefreshPage();
    void RequestStarterPage(const TCHAR* Page);
    void PublishPanelPage(const TCHAR* Override = nullptr);
    FString StarterHandoffPath;
    FString StarterPanelPath;
    float PanelStatusDelay = 0.f;
    int32 ActivePage = 0;
    TArray<FMenuButtonMotion> MenuButtons;
    bool bPlayHovered = false;
    bool bPlayFocused = false;
    float IgnitionTime = 1.2f;
    int32 IgnitionFrame = INDEX_NONE;
    UPROPERTY() TObjectPtr<UTexture2D> IgnitionAtlas;
    UPROPERTY() TObjectPtr<UImage> PlayPlate;
    UPROPERTY() TObjectPtr<UImage> PlayIgnition;
    UPROPERTY() TObjectPtr<UCanvasPanelSlot> MenuSlot;
    UPROPERTY() TObjectPtr<UVerticalBox> HomeLinks;
    UPROPERTY() TObjectPtr<UScrollBox> SectionDashboard;
    UPROPERTY() TObjectPtr<UCanvasPanelSlot> SectionSlot;
    UPROPERTY() TObjectPtr<UTextBlock> PageValue;
    UPROPERTY() TObjectPtr<UTextBlock> ArmorSelectionValue;
    UPROPERTY() TArray<TObjectPtr<UButton>> PageNavigation;
    UPROPERTY() TArray<TObjectPtr<UTextBlock>> ShowcaseLabels;
    UPROPERTY() TArray<TObjectPtr<UTextBlock>> WeaponLabels;
    UPROPERTY() TArray<TObjectPtr<UVerticalBox>> LineupLabels;
    UPROPERTY() TObjectPtr<UVerticalBox> PageContent;
    UPROPERTY() TObjectPtr<UEditableTextBox> JoinAddress;
    UPROPERTY() TObjectPtr<UScrollBox> PlayDashboard;
    UPROPERTY() TObjectPtr<UWidget> CommsHeader;
    UPROPERTY() TObjectPtr<UWidget> CommsActions;
    UPROPERTY() TObjectPtr<UTextBlock> CommsServer;
    UPROPERTY() TObjectPtr<UTextBlock> CommsMatch;
    UPROPERTY() TObjectPtr<UTextBlock> CommsRoster;
    UPROPERTY() TObjectPtr<UButton> LocalPlayButton;
    UPROPERTY() TObjectPtr<UTextBlock> StatusText;
    UPROPERTY() TObjectPtr<UTextBlock> PanelStatus;
    UPROPERTY() TObjectPtr<UButton> PlayActionButton;
    UPROPERTY() TObjectPtr<UButton> ExitButton;
    UPROPERTY() TObjectPtr<UButton> HostActionButton;
    UPROPERTY() TObjectPtr<UButton> GameServerButton;
    UPROPERTY() TObjectPtr<UButton> RankedStarterButton;
    UPROPERTY() TObjectPtr<UButton> SectionStarterButton;
    UPROPERTY() TObjectPtr<UTextBlock> GameServerStatus;
    UPROPERTY() TObjectPtr<UButton> JoinActionButton;
    UFUNCTION() void ShowHomeClicked();
    UFUNCTION() void OpenClientSource();
    UFUNCTION() void ShowArmorSuits();
    UFUNCTION() void ShowArmorWeapons();
    UFUNCTION() void ChooseArmorClass(FString Value, ESelectInfo::Type Selection);
    UFUNCTION() UWidget* MakeArmorClassItem(FString Value);
    UFUNCTION() void ShowLoadoutsClicked();
    UFUNCTION() void ShowCustomizeClicked();
    UFUNCTION() void ShowAchievementsClicked();
    UFUNCTION() void ShowMapsClicked();
    UFUNCTION() void ShowAboutClicked();
    UFUNCTION() void ShowPublicClicked();
    UFUNCTION() void ShowSettingsClicked();
    UFUNCTION() void ToggleFullscreenClicked();
    UFUNCTION() void CycleArmorClicked();
    UFUNCTION() void CyclePrimaryClicked();
    UFUNCTION() void CycleSkinClicked();
    UFUNCTION() void CycleBuildClicked();
    UFUNCTION() void HandlePlayClicked();
    UFUNCTION() void ShowPlayClicked();
    UFUNCTION() void HandleHostClicked();
    UFUNCTION() void HandleJoinClicked();
    UFUNCTION() void OpenGameServerStarter();
    UFUNCTION() void OpenRankedStarter();
    UFUNCTION() void OpenLiveMatches();
    UFUNCTION() void OpenCreateLobby();
    UFUNCTION() void OpenJoinCode();
    UFUNCTION() void OpenSectionStarter();
    UFUNCTION() void ExitLauncher();
    void OpenMatch(bool bListen);
    void RefreshArmorSelection();
    bool bArmorWeapons = false;
};
