#include "RecoveredFrontEndGameMode.h"
#include "RecoveredFrontEndWidget.h"
#include "RecoveredCTFCharacter.h"
#include "PhoenixArmorShowcase.h"
#include "ProceduralMeshComponent.h"
#include "Components/CapsuleComponent.h"
#include "Components/SceneComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/AudioComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SpotLightComponent.h"
#include "Camera/CameraActor.h"
#include "Camera/CameraComponent.h"
#include "Camera/PlayerCameraManager.h"
#include "Materials/MaterialInterface.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/SpotLight.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "HAL/PlatformMisc.h"
#include "Misc/CommandLine.h"
#include "Misc/ConfigCacheIni.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "Math/RotationMatrix.h"
#include "Kismet/GameplayStatics.h"
#include "Sound/SoundBase.h"
#include "ShaderCompiler.h"
#include "UObject/Package.h"
#include "UObject/UObjectGlobals.h"
#include "UnrealClient.h"

namespace
{
constexpr float LobbyReferenceAspect = 16.f / 9.f;

bool IsExplicitGameplayLaunch()
{
    if (FParse::Param(FCommandLine::Get(), TEXT("PhoenixFrontEnd"))) return false;
    TArray<FString> Tokens;
    FString(FCommandLine::Get()).ParseIntoArrayWS(Tokens);
    return Tokens.ContainsByPredicate([](const FString& Token)
    {
        return Token.Equals(TEXT("-game"), ESearchCase::IgnoreCase);
    }) || FParse::Param(FCommandLine::Get(), TEXT("RecoveredNoFrontEnd"));
}

bool FindLobbyGround(UWorld& World, const FVector& Position, FVector& Ground, const AActor* Ignored)
{
    FHitResult Floor;
    FCollisionQueryParams Query(SCENE_QUERY_STAT(PhoenixLobbyGround), true, Ignored);
    const FVector Vertical(0.0, 0.0, 2000.0);
    if (!World.LineTraceSingleByChannel(Floor, Position + Vertical, Position - Vertical, ECC_Visibility, Query))
    {
        return false;
    }
    Ground = Floor.ImpactPoint;
    return true;
}

ACameraActor* CreateRollercoasterCamera(UWorld& World, APlayerController& PC)
{
    FVector Eye(-23980.0, 55834.0, 4808.0);
    FVector Target(-21500.0, 60500.0, 3000.0);
    GConfig->GetVector(TEXT("PhoenixLobby"), TEXT("CameraLocation"), Eye, GEngineIni);
    GConfig->GetVector(TEXT("PhoenixLobby"), TEXT("CameraTarget"), Target, GEngineIni);
    FVector Ground;
    if (FindLobbyGround(World, Eye, Ground, PC.GetPawn()))
    {
        Eye.Z = Ground.Z + 105.0;
    }
    ACameraActor* Camera = World.SpawnActor<ACameraActor>(Eye, (Target - Eye).Rotation());
    if (Camera)
    {
        UCameraComponent* View = Camera->GetCameraComponent();
        View->SetFieldOfView(65.0f);
        View->SetAspectRatio(LobbyReferenceAspect);
        View->SetConstraintAspectRatio(false);
        View->bOverrideAspectRatioAxisConstraint = true;
        if (UMaterialInterface* Haze = LoadObject<UMaterialInterface>(nullptr,
            TEXT("/Game/Phoenix/Theme/MM_PhoenixSceneHaze.MM_PhoenixSceneHaze")))
        {
            View->PostProcessSettings.WeightedBlendables.Array.Emplace(1.0f, Haze);
            View->PostProcessBlendWeight = 1.0f;
            UE_LOG(LogTemp, Display, TEXT("PHOENIX_ASH_CAMERA_RENDER_READY"));
        }
        PC.SetViewTarget(Camera);
        if (PC.PlayerCameraManager)
        {
            PC.PlayerCameraManager->UpdateCamera(0.0f);
        }
        UE_LOG(LogTemp, Display, TEXT("PHOENIX_LIVE_LOBBY_MAP package=%s eye=%s target=%s"),
            *World.GetPackage()->GetName(), *Eye.ToCompactString(), *Target.ToCompactString());
    }
    return Camera;
}

void SelectLobbySun(UWorld& World)
{
    UDirectionalLightComponent* KeyLight = nullptr;
    int32 HighestPriority = 0;
    for (TActorIterator<ADirectionalLight> It(&World); It; ++It)
    {
        UDirectionalLightComponent* Light = Cast<UDirectionalLightComponent>(It->GetLightComponent());
        if (!Light || !Light->IsVisible()) continue;
        HighestPriority = FMath::Max(HighestPriority, Light->ForwardShadingPriority);
        if (!KeyLight || Light->Intensity > KeyLight->Intensity)
        {
            KeyLight = Light;
        }
    }
    if (KeyLight)
    {
        KeyLight->SetForwardShadingPriority(HighestPriority + 1);
        KeyLight->SetLightColor(FLinearColor(1.f, .93f, .8f));
    }
}

void SetRollercoasterAtmosphere(UWorld& World, const ACameraActor& Camera)
{
    const FVector Eye = Camera.GetActorLocation();
    const FRotator LevelHeading(0., Camera.GetActorRotation().Yaw, 0.);
    const FVector Forward = LevelHeading.Vector();
    const FVector Right = FRotationMatrix(LevelHeading).GetUnitAxis(EAxis::Y);
    const FVector FillPosition = Eye + Forward * 275. + Right * 405. + FVector::UpVector * 148.;
    const FVector FillTarget = Eye + Forward * 535. + Right * 120.;
    if (ASpotLight* Fill = World.SpawnActor<ASpotLight>(FillPosition, (FillTarget - FillPosition).Rotation()))
    {
        USpotLightComponent* Light = CastChecked<USpotLightComponent>(Fill->GetLightComponent());
        Light->SetMobility(EComponentMobility::Movable);
        Light->SetIntensityUnits(ELightUnits::Lumens);
        Light->SetIntensity(450.f);
        Light->SetLightColor(FLinearColor(.49f, .76f, 1.f));
        Light->SetAttenuationRadius(880.f);
        Light->SetInnerConeAngle(32.f);
        Light->SetOuterConeAngle(57.f);
        Light->SetSourceRadius(36.f);
        Light->SetCastShadows(false);
    }

    // Keep the lineup clear and let distant dunes soften into the oasis dust.
    for (TActorIterator<AExponentialHeightFog> Fog(&World); Fog; ++Fog)
    {
        if (Fog->GetComponent()->IsVisible()) return;
    }
    const FVector FogPosition(Eye.X, Eye.Y, Eye.Z - 170.);
    if (AExponentialHeightFog* Fog = World.SpawnActor<AExponentialHeightFog>(FogPosition, FRotator::ZeroRotator))
    {
        UExponentialHeightFogComponent* Dust = Fog->GetComponent();
        Dust->SetFogDensity(.022f);
        Dust->SetFogHeightFalloff(.28f);
        Dust->SetFogInscatteringColor(FLinearColor(.55f, .39f, .27f));
        Dust->SetFogMaxOpacity(.28f);
        Dust->SetStartDistance(1750.f);
    }
}

void ApplyLobbySurfaces(UWorld& World)
{
    UMaterialInterface* Sand = LoadObject<UMaterialInterface>(nullptr,
        TEXT("/Game/Phoenix/Scene/M_LobbySand.M_LobbySand"));
    UMaterialInterface* Water = LoadObject<UMaterialInterface>(nullptr,
        TEXT("/Game/Phoenix/Scene/M_LobbyWater.M_LobbyWater"));
    UMaterialInterface* BlowingSand = LoadObject<UMaterialInterface>(nullptr,
        TEXT("/Game/Phoenix/Scene/M_LobbyBlowingSand.M_LobbyBlowingSand"));
    int32 SandSurfaces = 0;
    int32 WaterSurfaces = 0;
    for (TActorIterator<AStaticMeshActor> It(&World); It; ++It)
    {
        UStaticMeshComponent* Mesh = It->GetStaticMeshComponent();
        if (!Mesh) continue;
        for (int32 Slot = 0; Slot < Mesh->GetNumMaterials(); ++Slot)
        {
            const FName Name = GetFNameSafe(Mesh->GetMaterial(Slot));
            if (Name == TEXT("M_DuneSand") && Sand)
            {
                Mesh->SetMaterial(Slot, Sand);
                if (BlowingSand) Mesh->SetOverlayMaterial(BlowingSand, true, Slot);
                ++SandSurfaces;
            }
            else if (Name == TEXT("M_OasisWater") && Water)
            {
                Mesh->SetMaterial(Slot, Water);
                ++WaterSurfaces;
            }
        }
    }
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_LOBBY_SURFACES sand=%d water=%d"), SandSurfaces, WaterSurfaces);
}
}

ARecoveredFrontEndGameMode::ARecoveredFrontEndGameMode()
{
    PrimaryActorTick.bCanEverTick = true;
    ShowcaseCharacters.SetNum(PhoenixArmorClassCount);
    ShowcaseMeshes.SetNum(PhoenixArmorClassCount);
    ShowcaseWeapons.SetNum(PhoenixArmorClassCount);
    ShowcaseNames.Init(TEXT("Local armor"), PhoenixArmorClassCount);
    ShowcaseRevisions.Init(FDateTime::MinValue(), PhoenixArmorClassCount);
    WeaponShowcaseNames.SetNum(PhoenixArmorClassCount);
    WeaponShowcaseRevisions.Init(FDateTime::MinValue(), PhoenixArmorClassCount);
    RightGrips.Init(FVector::ZeroVector, PhoenixArmorClassCount);
    LeftGrips.Init(FVector::ZeroVector, PhoenixArmorClassCount);
    ArmoryPoses.Init(INDEX_NONE, PhoenixArmorClassCount);
}

void ARecoveredFrontEndGameMode::BeginPlay()
{
    Super::BeginPlay();
    const FString MapName = GetWorld()->GetMapName();
    if (MapName.EndsWith(TEXT("Arena_Rollercoaster_2026_P")))
    {
        SelectLobbySun(*GetWorld());
        ApplyLobbySurfaces(*GetWorld());
    }
    if (MapName.Contains(TEXT("DangerousCrossing_Reconstructed"), ESearchCase::IgnoreCase))
    {
        static const TCHAR* AmbiencePath = TEXT("/Game/Audio/SFX/Ambience/ENV_Ambience/MapAmbience_DangerousCrossing.MapAmbience_DangerousCrossing");
        if (USoundBase* Ambience = LoadObject<USoundBase>(nullptr, AmbiencePath))
        {
            DangerousCrossingAmbience = UGameplayStatics::SpawnSoundAtLocation(
                GetWorld(), Ambience, FVector(22130.0f, 3080.0f, 2610.0f), FRotator::ZeroRotator,
                1.0f, 1.0f, 0.0f, nullptr, nullptr, false);
            UE_LOG(LogTemp, Display, TEXT("RECOVERED_DC_AMBIENCE %s asset=%s position=22130,3080,2610 playing=%s"),
                DangerousCrossingAmbience ? TEXT("STARTED") : TEXT("COMPONENT_FAILED"), *GetNameSafe(Ambience),
                DangerousCrossingAmbience && DangerousCrossingAmbience->IsPlaying() ? TEXT("true") : TEXT("false"));
        }
        else
        {
            UE_LOG(LogTemp, Warning, TEXT("RECOVERED_DC_AMBIENCE ASSET_UNAVAILABLE path=%s"), AmbiencePath);
        }
    }
    bool bIsOriginalLobbyHome = false;
    for (TActorIterator<AActor> ActorIt(GetWorld()); ActorIt; ++ActorIt)
    {
        if (ActorIt->ActorHasTag(FName(TEXT("OriginalLobbyHome"))))
        {
            bIsOriginalLobbyHome = true;
            break;
        }
    }

    if (bIsOriginalLobbyHome)
    {
        bool bHasSkyAtmosphere = false;
        for (TActorIterator<ASkyAtmosphere> AtmosphereIt(GetWorld()); AtmosphereIt; ++AtmosphereIt)
        {
            bHasSkyAtmosphere = true;
            break;
        }
        if (!bHasSkyAtmosphere)
        {
            FActorSpawnParameters SpawnParameters;
            SpawnParameters.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
            GetWorld()->SpawnActor<ASkyAtmosphere>(ASkyAtmosphere::StaticClass(), FVector::ZeroVector, FRotator::ZeroRotator, SpawnParameters);
        }
        for (TActorIterator<ADirectionalLight> LightIt(GetWorld()); LightIt; ++LightIt)
        {
            if (UDirectionalLightComponent* Light = Cast<UDirectionalLightComponent>(LightIt->GetLightComponent()))
            {
                Light->bAtmosphereSunLight = true;
                Light->AtmosphereSunLightIndex = 0;
                Light->SetLightColor(FLinearColor(1.0f, 0.87f, 0.72f));
                Light->MarkRenderStateDirty();
            }
        }
    }
    UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_READY awaiting local player controller"));
}

void ARecoveredFrontEndGameMode::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (IsExplicitGameplayLaunch() || !GetWorld()) return;

    if (!bMenuAdded)
    {
        for (FConstPlayerControllerIterator It = GetWorld()->GetPlayerControllerIterator(); It; ++It)
        {
            APlayerController* PC = It->Get();
            if (!PC || !PC->IsLocalController()) continue;
            ActiveMenu = CreateWidget<URecoveredFrontEndWidget>(PC, URecoveredFrontEndWidget::StaticClass());
            if (!ActiveMenu) continue;
            ActiveMenu->AddToViewport(100);
            bMenuAdded = true;
            const bool bIsRollercoaster = GetWorld()->GetMapName().EndsWith(TEXT("Arena_Rollercoaster_2026_P"));
            LobbyCamera = bIsRollercoaster ? CreateRollercoasterCamera(*GetWorld(), *PC) : nullptr;
            bool bIsOriginalLobbyHome = false;
            for (TActorIterator<AActor> ActorIt(GetWorld()); ActorIt; ++ActorIt)
            {
                if (!ActorIt->ActorHasTag(FName(TEXT("OriginalLobbyHome")))) continue;
                bIsOriginalLobbyHome = true;
                PC->SetViewTarget(*ActorIt);
                break;
            }
            FVector CameraLocation;
            FRotator CameraRotation;
            PC->GetPlayerViewPoint(CameraLocation, CameraRotation);
            if (LobbyCamera && !bIsOriginalLobbyHome)
            {
                CameraLocation = LobbyCamera->GetActorLocation();
                CameraRotation = LobbyCamera->GetActorRotation();
                SetRollercoasterAtmosphere(*GetWorld(), *LobbyCamera);
                UpdateLobbyFraming(*PC);
            }
            if (bIsOriginalLobbyHome)
            {
                const FVector ViewDirection = CameraRotation.Vector().GetSafeNormal();
                const FVector HorizonFillLocation = CameraLocation + ViewDirection * 500000.0f - FVector(0.0f, 0.0f, 15000.0f);
                const FRotator HorizonFillRotation = FRotationMatrix::MakeFromZY(-ViewDirection, FVector::UpVector).Rotator();
                FActorSpawnParameters HorizonFillSpawn;
                HorizonFillSpawn.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
                AStaticMeshActor* HorizonFill = GetWorld()->SpawnActor<AStaticMeshActor>(AStaticMeshActor::StaticClass(), HorizonFillLocation, HorizonFillRotation, HorizonFillSpawn);
                if (HorizonFill)
                {
                    HorizonFill->Tags.Add(FName(TEXT("RecoveredHomeHorizonFill")));
                    if (UStaticMeshComponent* HorizonMesh = HorizonFill->GetStaticMeshComponent())
                    {
                        HorizonMesh->SetMobility(EComponentMobility::Movable);
                        HorizonMesh->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube")));
                        UMaterialInterface* SnowMaterial = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Recovered/EnvironmentPartial/Lobby/SourceMaterials/Materials/M_Source_MI_Mountain_01_Sand.M_Source_MI_Mountain_01_Sand"));
                        if (!SnowMaterial)
                        {
                            SnowMaterial = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
                        }
                        if (SnowMaterial)
                        {
                            HorizonMesh->SetMaterial(0, SnowMaterial);
                        }
                        HorizonMesh->SetWorldScale3D(FVector(14000.0f, 850.0f, 0.05f));
                        HorizonMesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
                        HorizonMesh->SetCastShadow(false);
                        HorizonMesh->SetReceivesDecals(false);
                    }
                    const UStaticMeshComponent* HorizonMesh = HorizonFill->GetStaticMeshComponent();
                    UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_HORIZON_FILL_ADDED location=%s scale=14000,850,0.05 mesh=%s material=%s"),
                        *HorizonFillLocation.ToCompactString(), HorizonMesh && HorizonMesh->GetStaticMesh() ? *HorizonMesh->GetStaticMesh()->GetName() : TEXT("none"),
                        HorizonMesh ? *GetNameSafe(HorizonMesh->GetMaterial(0)) : TEXT("none"));
                }
            }
            SpawnArmorLineup(*PC, CameraLocation, CameraRotation);
            UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_MENU_ADDED local_controller=%s"), *PC->GetName());
            FString StartupAction;
            if (!bStartupActionDispatched && FParse::Value(FCommandLine::Get(), TEXT("RecoveredFrontendAction="), StartupAction))
            {
                bStartupActionDispatched = true;
                FString JoinAddress;
                FParse::Value(FCommandLine::Get(), TEXT("RecoveredFrontendJoinAddress="), JoinAddress);
                if (!ActiveMenu->DispatchStartupActionForTest(StartupAction, JoinAddress))
                {
                    UE_LOG(LogTemp, Error, TEXT("RECOVERED_FRONTEND_AUTOMATION_ROUTE_FAILED action=%s"), *StartupAction);
                    FPlatformMisc::RequestExitWithStatus(false, 2);
                }
            }
            break;
        }
    }

    const double Now = GetWorld()->GetTimeSeconds();
    if (bMenuAdded && Now >= NextArmorRefresh)
    {
        NextArmorRefresh = Now + 1.0;
        RefreshArmorLineup();
    }
    if (bMenuAdded)
    {
        if (APlayerController* Player = ActiveMenu->GetOwningPlayer())
        {
            UpdateLobbyFraming(*Player);
        }
        TickWeaponInspection(DeltaSeconds);
    }

    FString ScreenshotPath;
    if (bMenuAdded && FParse::Value(FCommandLine::Get(), TEXT("PhoenixSubmenuGallery="), ScreenshotPath))
    {
        static const TCHAR* Pages[] = {TEXT("maps-menu"), TEXT("about-menu"), TEXT("public-menu"),
            TEXT("stats-menu"), TEXT("armor-menu"), TEXT("weapons-menu"), TEXT("settings-menu")};
        if (Now >= NextGalleryStep && !FScreenshotRequest::IsScreenshotRequested() &&
            (!GShaderCompilingManager || !GShaderCompilingManager->IsCompiling()))
        {
            if (GalleryPage < UE_ARRAY_COUNT(Pages))
            {
                const FString Page(Pages[GalleryPage]);
                if (bGalleryPageReady)
                {
                    FScreenshotRequest::RequestScreenshot(ScreenshotPath / (Page + TEXT(".png")), true, false);
                    ++GalleryPage;
                }
                else if (!ActiveMenu->DispatchStartupActionForTest(Page, FString()))
                {
                    FPlatformMisc::RequestExitWithStatus(false, 2);
                }
                bGalleryPageReady = !bGalleryPageReady;
                NextGalleryStep = Now + .35;
            }
            else if (!bFrontendScreenshotRequested)
            {
                ActiveMenu->DispatchStartupActionForTest(TEXT("play-menu"), FString());
                bFrontendScreenshotRequested = true;
                UE_LOG(LogTemp, Display, TEXT("PHOENIX_SUBMENU_GALLERY_READY pages=%d"), GalleryPage);
                NextGalleryStep = Now + 1.0;
            }
            else if (!FParse::Param(FCommandLine::Get(), TEXT("PhoenixKeepOpen")))
            {
                FPlatformMisc::RequestExitWithStatus(false, 0);
            }
        }
        return;
    }
    if (bMenuAdded && FParse::Value(FCommandLine::Get(), TEXT("RecoveredFrontendScreenshot="), ScreenshotPath))
    {
        if (!bFrontendScreenshotRequested && Now >= 3.0 &&
            (!GShaderCompilingManager || !GShaderCompilingManager->IsCompiling()))
        {
            const bool bShowMenu = !FParse::Param(FCommandLine::Get(), TEXT("PhoenixSceneOnly"));
            FScreenshotRequest::RequestScreenshot(ScreenshotPath, bShowMenu, false);
            bFrontendScreenshotRequested = true;
            FrontendScreenshotExitAt = Now + 2.0;
            UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_SCREENSHOT_REQUESTED path=%s"), *ScreenshotPath);
        }
        else if (bFrontendScreenshotRequested && !bIdleScreenshotRequested &&
            Now >= FrontendScreenshotExitAt - 0.9 && FParse::Param(FCommandLine::Get(), TEXT("PhoenixIdleEvidence")))
        {
            const FString IdleFrame = FPaths::GetPath(ScreenshotPath) / TEXT("PhoenixLobbyIdle.png");
            FScreenshotRequest::RequestScreenshot(IdleFrame, true, false);
            bIdleScreenshotRequested = true;
        }
        else if (bFrontendScreenshotRequested && Now >= FrontendScreenshotExitAt &&
                 !FParse::Param(FCommandLine::Get(), TEXT("PhoenixKeepOpen")))
        {
            UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_SCREENSHOT_EXIT"));
            FPlatformMisc::RequestExitWithStatus(false, 0);
        }
    }
}

FString ARecoveredFrontEndGameMode::GetShowcaseName(int32 ArmorClass) const
{
    return ShowcaseNames[ArmorClass];
}

void ARecoveredFrontEndGameMode::UpdateLobbyFraming(APlayerController& Player)
{
    if (!LobbyCamera || Player.GetViewTarget() != LobbyCamera) return;
    FIntPoint Size;
    Player.GetViewportSize(Size.X, Size.Y);
    if (Size == LobbyViewportSize || Size.X <= 0 || Size.Y <= 0) return;
    LobbyViewportSize = Size;
    const float Aspect = static_cast<float>(Size.X) / Size.Y;
    const bool bWide = Aspect >= LobbyReferenceAspect;
    // Expand the field of view on the longer axis to keep all three suits in frame.
    LobbyCamera->GetCameraComponent()->SetAspectRatioAxisConstraint(bWide
        ? EAspectRatioAxisConstraint::AspectRatio_MaintainYFOV
        : EAspectRatioAxisConstraint::AspectRatio_MaintainXFOV);
    if (Player.PlayerCameraManager) Player.PlayerCameraManager->UpdateCamera(0.f);
    ActiveMenu->SetShowcaseCaptionScale(bWide ? LobbyReferenceAspect / Aspect : 1.f);
}

FString ARecoveredFrontEndGameMode::GetWeaponShowcaseName(int32 ArmorClass) const
{
    return WeaponShowcaseNames[ArmorClass];
}

void ARecoveredFrontEndGameMode::SpawnArmorLineup(APlayerController& Player,
    const FVector& CameraLocation, const FRotator& CameraRotation)
{
    const FVector CameraRight = FRotationMatrix(CameraRotation).GetUnitAxis(EAxis::Y);
    const FRotator FlatCamera(0.0, CameraRotation.Yaw, 0.0);
    const double Depth = 535.0;
    const double HalfFrameWidth = Depth * FMath::Tan(FMath::DegreesToRadians(65.0 * 0.5));
    FActorSpawnParameters Spawn;
    Spawn.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    for (int32 Class = 0; Class < PhoenixArmorClassCount; ++Class)
    {
        const double Offset = (PhoenixArmorScreenX[Class] * 2.0 - 1.0) * HalfFrameWidth;
        FVector Location = CameraLocation + FlatCamera.Vector() * Depth + CameraRight * Offset;
        Location.Z -= 20.0;
        FVector Ground;
        if (FindLobbyGround(*GetWorld(), Location, Ground, Player.GetPawn()))
        {
            Location.Z = Ground.Z + 88.0;
        }
        const double FacingYaw = (CameraLocation - Location).Rotation().Yaw;
        ARecoveredCTFCharacter* Character = GetWorld()->SpawnActor<ARecoveredCTFCharacter>(
            ARecoveredCTFCharacter::StaticClass(), Location, FRotator(0.0, FacingYaw, 0.0), Spawn);
        if (!Character) continue;
        ShowcaseCharacters[Class] = Character;
        Character->ConfigureMenuShowcase(Class);
        Character->GetMesh()->SetForcedLOD(1);
        Character->GetMesh()->bForceMipStreaming = true;
        FVector2D ScreenPosition;
        const bool bProjected = Player.ProjectWorldLocationToScreen(Location, ScreenPosition, true);
        UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_SHOWCASE_ADDED class=%d actor_location=%s projected=%s screen_position=%s"),
            Class, *Location.ToCompactString(), bProjected ? TEXT("true") : TEXT("false"), *ScreenPosition.ToString());
    }
    const double InspectDepth = 305.;
    const double InspectWidth = InspectDepth * FMath::Tan(FMath::DegreesToRadians(65.0 * 0.5));
    const FVector InspectLocation = CameraLocation + CameraRotation.Vector() * InspectDepth
        + CameraRight * (.39 * InspectWidth);
    InspectionActor = GetWorld()->SpawnActor<AActor>(AActor::StaticClass(), InspectLocation,
        FRotator::ZeroRotator, Spawn);
    if (InspectionActor)
    {
        USceneComponent* Pivot = NewObject<USceneComponent>(InspectionActor);
        InspectionActor->SetRootComponent(Pivot);
        Pivot->RegisterComponent();
        InspectionActor->SetActorLocation(InspectLocation);
    }
    RefreshArmorLineup();
    ActiveMenu->RefreshShowcaseStatus();
}

void ARecoveredFrontEndGameMode::RefreshArmorLineup()
{
    bool bChanged = false;
    for (int32 Class = 0; Class < PhoenixArmorClassCount; ++Class)
    {
        ARecoveredCTFCharacter* Character = ShowcaseCharacters[Class];
        if (!Character) continue;
        bool bPoseChanged = false;
        const FDateTime Revision = GetPhoenixArmorPreviewRevision(Class);
        if (Revision != ShowcaseRevisions[Class])
        {
            ShowcaseRevisions[Class] = Revision;
            FString Name;
            if (ApplyPhoenixCookedArmor(*Character, Class, Name))
            {
                if (ShowcaseMeshes[Class]) ShowcaseMeshes[Class]->DestroyComponent();
                ShowcaseMeshes[Class] = nullptr;
                ShowcaseNames[Class] = MoveTemp(Name);
                bChanged = true;
            }
            else if (UProceduralMeshComponent* NewMesh = CreatePhoenixArmorShowcase(*Character, Class, Name))
            {
                if (ShowcaseMeshes[Class]) ShowcaseMeshes[Class]->DestroyComponent();
                ShowcaseMeshes[Class] = NewMesh;
                ShowcaseNames[Class] = MoveTemp(Name);
                Character->GetMesh()->SetVisibility(false, true);
                bPoseChanged = true;
            }
        }
        const FDateTime WeaponRevision = GetPhoenixWeaponPreviewRevision(Class);
        if (WeaponRevision != WeaponShowcaseRevisions[Class])
        {
            WeaponShowcaseRevisions[Class] = WeaponRevision;
            FString Name;
            FVector Right, Left;
            int32 NewPose = INDEX_NONE;
            if (UProceduralMeshComponent* NewWeapon = CreatePhoenixWeaponShowcase(*Character, Class, Name, Right, Left, NewPose))
            {
                if (ShowcaseWeapons[Class]) ShowcaseWeapons[Class]->DestroyComponent();
                ShowcaseWeapons[Class] = NewWeapon;
                WeaponShowcaseNames[Class] = MoveTemp(Name);
                RightGrips[Class] = Right;
                LeftGrips[Class] = Left;
                ArmoryPoses[Class] = NewPose;
                bPoseChanged = true;
            }
        }
        if (bPoseChanged && ShowcaseMeshes[Class])
        {
            SetPhoenixArmorGrip(*ShowcaseMeshes[Class], ShowcaseWeapons[Class] != nullptr,
                RightGrips[Class], LeftGrips[Class], ArmoryPoses[Class]);
        }
        bChanged |= bPoseChanged;
    }
    if (bChanged) ActiveMenu->RefreshShowcaseStatus();
}

void ARecoveredFrontEndGameMode::TickWeaponInspection(float DeltaSeconds)
{
    if (!InspectionActor || !ActiveMenu) return;
    const bool bWeaponTab = ActiveMenu->IsArmoryPage() && IsPhoenixWeaponInspectionActive();
    if (bWeaponTab)
    {
        const FDateTime Revision = GetPhoenixInspectionRevision();
        if (Revision != InspectionRevision)
        {
            if (InspectionMesh) InspectionMesh->DestroyComponent();
            InspectionMesh = CreatePhoenixInspection(*InspectionActor);
            InspectionRevision = Revision;
        }
        if (InspectionMesh)
        {
            InspectionActor->AddActorLocalRotation(FRotator(0.f, DeltaSeconds * 19.f, 0.f));
        }
    }
    const bool bShow = bWeaponTab && IsValid(InspectionMesh);
    if (bShow != bInspectingWeapon)
    {
        bInspectingWeapon = bShow;
        ActiveMenu->SetInspectionMode(bShow);
        for (ARecoveredCTFCharacter* Character : ShowcaseCharacters)
        {
            if (Character) Character->SetActorHiddenInGame(bShow);
        }
    }
    if (InspectionMesh) InspectionMesh->SetVisibility(bShow);
}
