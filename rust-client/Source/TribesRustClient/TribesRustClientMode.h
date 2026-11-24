#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/HUD.h"
#include "RustMatch.h"
#include "TribesRustClientMode.generated.h"

class UCameraComponent;
class UDirectionalLightComponent;
class UMaterialInterface;
class UProceduralMeshComponent;
class UStaticMesh;
class UStaticMeshComponent;

UCLASS()
class ATribesRustClientView : public AActor
{
    GENERATED_BODY()

public:
    ATribesRustClientView();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;

    const FRustMatch& MatchState() const { return Match; }
    const FString& StatusText() const { return Status; }
    bool HasScene() const { return bHasScene; }
    bool IsAuto() const { return bAuto; }

private:
    void BuildScene();
    void Present(float DeltaSeconds);
    void HandleEvents();
    void PresentImpacts(double Now);
    void AttachView(APlayerController& Controller);
    T3RustControls Controls(APlayerController& Controller);
    UStaticMeshComponent* Shape(UStaticMesh* Mesh, const FVector& Scale, const FLinearColor& Color);

    UPROPERTY() TObjectPtr<UCameraComponent> Camera;
    UPROPERTY() TObjectPtr<UDirectionalLightComponent> Sun;
    UPROPERTY() TObjectPtr<UProceduralMeshComponent> Terrain;
    UPROPERTY() TObjectPtr<UStaticMesh> Cube;
    UPROPERTY() TObjectPtr<UStaticMesh> Cylinder;
    UPROPERTY() TObjectPtr<UStaticMesh> Sphere;
    UPROPERTY() TObjectPtr<UMaterialInterface> ShapeMaterial;
    UPROPERTY() TArray<TObjectPtr<UStaticMeshComponent>> Flags;
    TMap<uint32, UStaticMeshComponent*> Pilots;
    TMap<uint32, UStaticMeshComponent*> Discs;
    struct FImpactFlash
    {
        UStaticMeshComponent* Mesh;
        double Started;
    };
    TArray<FImpactFlash> ImpactFlashes;
    FRustMatch Match;
    FString Status = TEXT("Connecting to the Rust host");
    FString Screenshot;
    double Accumulator = 0.0;
    double ExitAt = 0.0;
    float Yaw = 0.0f;
    float Pitch = -12.0f;
    uint8 Team = T3RUST_BLUE;
    bool bOpen = false;
    bool bHasScene = false;
    bool bAuto = false;
    bool bReportedPrediction = false;
    bool bExitOnCapture = false;
    bool bDiscJumpReplay = false;
    bool bReportedDiscLift = false;
    int32 DiscGroundZ = 0;
    bool bAttached = false;
};

UCLASS()
class ATribesRustClientHud : public AHUD
{
    GENERATED_BODY()
public:
    virtual void DrawHUD() override;
};

UCLASS()
class ATribesRustClientMode : public AGameModeBase
{
    GENERATED_BODY()
public:
    ATribesRustClientMode();
    virtual void StartPlay() override;
};
