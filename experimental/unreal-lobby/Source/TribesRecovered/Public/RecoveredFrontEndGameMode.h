#pragma once
#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "RecoveredFrontEndGameMode.generated.h"

class URecoveredFrontEndWidget;
class UAudioComponent;
class ACameraActor;
class ARecoveredCTFCharacter;
class UProceduralMeshComponent;
class UPrimitiveComponent;

UCLASS()
class TRIBESRECOVERED_API ARecoveredFrontEndGameMode : public AGameModeBase
{
    GENERATED_BODY()
public:
    ARecoveredFrontEndGameMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    FString GetShowcaseName(int32 ArmorClass) const;
    FString GetWeaponShowcaseName(int32 ArmorClass) const;
private:
    void UpdateLobbyFraming(APlayerController& Player);
    void SpawnArmorLineup(APlayerController& Player, const FVector& CameraLocation, const FRotator& CameraRotation);
    void RefreshArmorLineup();
    void TickWeaponInspection(float DeltaSeconds);
    UPROPERTY() TObjectPtr<URecoveredFrontEndWidget> ActiveMenu;
    UPROPERTY() TObjectPtr<ACameraActor> LobbyCamera;
    UPROPERTY() TArray<TObjectPtr<ARecoveredCTFCharacter>> ShowcaseCharacters;
    UPROPERTY() TArray<TObjectPtr<UProceduralMeshComponent>> ShowcaseMeshes;
    UPROPERTY() TArray<TObjectPtr<UProceduralMeshComponent>> ShowcaseWeapons;
    UPROPERTY() TObjectPtr<AActor> InspectionActor;
    UPROPERTY() TObjectPtr<UPrimitiveComponent> InspectionMesh;
    UPROPERTY(Transient) TObjectPtr<UAudioComponent> DangerousCrossingAmbience;
    TArray<FString> ShowcaseNames;
    TArray<FDateTime> ShowcaseRevisions;
    TArray<FString> WeaponShowcaseNames;
    TArray<FDateTime> WeaponShowcaseRevisions;
    TArray<FVector> RightGrips;
    TArray<FVector> LeftGrips;
    TArray<int32> ArmoryPoses;
    FIntPoint LobbyViewportSize = FIntPoint::ZeroValue;
    double NextArmorRefresh = 0.;
    FDateTime InspectionRevision = FDateTime::MinValue();
    bool bInspectingWeapon = false;
    bool bMenuAdded = false;
    bool bStartupActionDispatched = false;
    bool bFrontendScreenshotRequested = false;
    bool bIdleScreenshotRequested = false;
    double FrontendScreenshotExitAt = -1.0;
    int32 GalleryPage = 0;
    bool bGalleryPageReady = false;
    double NextGalleryStep = 3.0;
};
