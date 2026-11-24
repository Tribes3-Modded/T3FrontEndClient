#include "TribesRustClientMode.h"

#include "Camera/CameraComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/Canvas.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformTime.h"
#include "InputCoreTypes.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "ProceduralMeshComponent.h"
#include "UObject/ConstructorHelpers.h"
#include "UnrealClient.h"

namespace
{
const FLinearColor TeamColor[] = { FLinearColor(0.04f, 0.35f, 1.0f), FLinearColor(1.0f, 0.12f, 0.07f) };
const FLinearColor GroundColor(0.15f, 0.33f, 0.24f);
const FLinearColor RockColor(0.42f, 0.48f, 0.54f);
const FLinearColor TextColor(0.88f, 0.93f, 1.0f);
constexpr double ImpactSeconds = 0.23;

FVector ToUnreal(T3RustPoint Point)
{
    return FVector(Point.x, -Point.y, Point.z);
}

int8 Axis(double Value, double Deadzone)
{
    return Value > Deadzone ? 1 : Value < -Deadzone ? -1 : 0;
}

const T3RustPilot* FindPilot(const T3RustState& State, uint32 Id)
{
    for (uint32 Index = 0; Index < State.pilot_count; ++Index)
    {
        if (State.pilots[Index].id == Id) return &State.pilots[Index];
    }
    return nullptr;
}

void Paint(UMeshComponent& Mesh, UMaterialInterface* Material, const FLinearColor& Color)
{
    if (Material)
    {
        if (UMaterialInstanceDynamic* Instance = Mesh.CreateDynamicMaterialInstance(0, Material))
        {
            Instance->SetVectorParameterValue(TEXT("Color"), Color);
        }
    }
}

void RetireMissing(TMap<uint32, UStaticMeshComponent*>& Meshes, const TSet<uint32>& Live)
{
    for (auto It = Meshes.CreateIterator(); It; ++It)
    {
        if (!Live.Contains(It.Key()))
        {
            It.Value()->DestroyComponent();
            It.RemoveCurrent();
        }
    }
}
}

ATribesRustClientView::ATribesRustClientView()
{
    PrimaryActorTick.bCanEverTick = true;
    RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("ViewRoot"));
    Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("Camera"));
    Camera->SetupAttachment(RootComponent);
    Camera->SetFieldOfView(83.0f);
    Sun = CreateDefaultSubobject<UDirectionalLightComponent>(TEXT("Sun"));
    Sun->SetupAttachment(RootComponent);
    Sun->SetRelativeRotation(FRotator(-53, -22, 0));
    Sun->SetIntensity(4.5f);
    Terrain = CreateDefaultSubobject<UProceduralMeshComponent>(TEXT("Terrain"));
    Terrain->SetupAttachment(RootComponent);
    Terrain->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    static ConstructorHelpers::FObjectFinder<UStaticMesh> CubeAsset(TEXT("/Engine/BasicShapes/Cube.Cube"));
    static ConstructorHelpers::FObjectFinder<UStaticMesh> CylinderAsset(TEXT("/Engine/BasicShapes/Cylinder.Cylinder"));
    static ConstructorHelpers::FObjectFinder<UStaticMesh> SphereAsset(TEXT("/Engine/BasicShapes/Sphere.Sphere"));
    static ConstructorHelpers::FObjectFinder<UMaterialInterface> MaterialAsset(TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial"));
    Cube = CubeAsset.Object;
    Cylinder = CylinderAsset.Object;
    Sphere = SphereAsset.Object;
    ShapeMaterial = MaterialAsset.Object;
}

void ATribesRustClientView::BeginPlay()
{
    Super::BeginPlay();
    FString Endpoint = TEXT("127.0.0.1:36741");
    FString Map;
    FString TeamName;
    FParse::Value(FCommandLine::Get(), TEXT("T3RustEndpoint="), Endpoint);
    FParse::Value(FCommandLine::Get(), TEXT("T3RustMap="), Map);
    FParse::Value(FCommandLine::Get(), TEXT("T3RustTeam="), TeamName);
    FParse::Value(FCommandLine::Get(), TEXT("T3RustScreenshot="), Screenshot);
    bAuto = FParse::Param(FCommandLine::Get(), TEXT("T3RustAutoplay"));
    bDiscJumpReplay = FParse::Param(FCommandLine::Get(), TEXT("T3RustDiscJumpReplay"));
    bAuto |= bDiscJumpReplay;
    bExitOnCapture = FParse::Param(FCommandLine::Get(), TEXT("T3RustExitOnCapture"));
    Team = TeamName.Equals(TEXT("red"), ESearchCase::IgnoreCase) ? T3RUST_RED : T3RUST_BLUE;
    Yaw = Team == T3RUST_BLUE ? 0.0f : 180.0f;
    const FVector Overview(0, 3200, 3500);
    Camera->SetWorldLocationAndRotation(Overview, (-Overview).Rotation());
    if (!Cube || !Cylinder || !Sphere)
    {
        Status = TEXT("Unreal's basic meshes could not be loaded.");
        UE_LOG(LogTemp, Error, TEXT("T3_RUST_ERROR %s"), *Status);
        return;
    }
    FString Error;
    bOpen = Match.Open(Endpoint, Map, Team, Error);
    if (!bOpen)
    {
        Status = Error;
        UE_LOG(LogTemp, Error, TEXT("T3_RUST_ERROR %s"), *Status);
        if (bDiscJumpReplay) FPlatformMisc::RequestExit(false);
    }
}

void ATribesRustClientView::AttachView(APlayerController& Controller)
{
    Controller.SetViewTarget(this);
    if (!bAttached)
    {
        bAttached = true;
        Controller.SetInputMode(FInputModeGameOnly());
        Controller.bShowMouseCursor = false;
    }
}

T3RustControls ATribesRustClientView::Controls(APlayerController& Controller)
{
    T3RustControls Input{};
    if (bDiscJumpReplay)
    {
        const T3RustPilot* Pilot = FindPilot(Match.State, Match.Player());
        if (bHasScene && Pilot && Pilot->health == 100)
        {
            Input.aim_z = -127;
            Input.buttons = T3RUST_INPUT_FIRE;
        }
        return Input;
    }
    if (bAuto)
    {
        const T3RustPilot* Pilot = FindPilot(Match.State, Match.Player());
        if (!Pilot || Team != T3RUST_BLUE || Match.State.pilot_count < 2 || Match.State.scores[0] != 0) return Input;
        const auto& Flag = Match.State.flags[T3RUST_RED];
        const auto Target = Flag.carrier == Pilot->id ? Match.State.flags[T3RUST_BLUE].home : Flag.position;
        Input.move_x = Axis(Target.x - Pilot->position.x, 30);
        Input.move_y = Axis(Target.y - Pilot->position.y, 30);
        return Input;
    }

    const FRotator Facing(0, Yaw, 0);
    const double Forward = static_cast<int>(Controller.IsInputKeyDown(EKeys::W)) - static_cast<int>(Controller.IsInputKeyDown(EKeys::S));
    const double Right = static_cast<int>(Controller.IsInputKeyDown(EKeys::D)) - static_cast<int>(Controller.IsInputKeyDown(EKeys::A));
    const FVector Direction = Facing.RotateVector(FVector(Forward, Right, 0));
    Input.move_x = Axis(Direction.X, 0.35);
    Input.move_y = Axis(-Direction.Y, 0.35);
    const FVector Aim = FRotator(Pitch, Yaw, 0).Vector();
    Input.aim_x = static_cast<int8>(FMath::RoundToInt(Aim.X * 127.0));
    Input.aim_y = static_cast<int8>(FMath::RoundToInt(-Aim.Y * 127.0));
    Input.aim_z = static_cast<int8>(FMath::RoundToInt(Aim.Z * 127.0));
    if (Controller.IsInputKeyDown(EKeys::LeftShift)) Input.buttons |= T3RUST_INPUT_SKI;
    if (Controller.IsInputKeyDown(EKeys::SpaceBar)) Input.buttons |= T3RUST_INPUT_JET;
    if (Controller.IsInputKeyDown(EKeys::LeftMouseButton)) Input.buttons |= T3RUST_INPUT_FIRE;
    return Input;
}

UStaticMeshComponent* ATribesRustClientView::Shape(UStaticMesh* Mesh, const FVector& Scale, const FLinearColor& Color)
{
    UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(this);
    AddInstanceComponent(Part);
    Part->SetStaticMesh(Mesh);
    Part->SetupAttachment(RootComponent);
    Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Part->SetRelativeScale3D(Scale);
    Part->RegisterComponent();
    Paint(*Part, ShapeMaterial, Color);
    return Part;
}

void ATribesRustClientView::BuildScene()
{
    TArray<FVector> Vertices;
    TArray<FVector> Normals;
    TArray<FVector2D> UV;
    TArray<int32> Triangles;
    const int32 Columns = Match.Geometry.columns;
    const int32 Rows = Match.Geometry.rows;
    Normals.Init(FVector::ZeroVector, Match.Terrain.Num());
    for (const auto Point : Match.Terrain)
    {
        const FVector Vertex = ToUnreal(Point);
        Vertices.Add(Vertex);
        UV.Emplace(Vertex.X / 500.0, Vertex.Y / 500.0);
    }
    const auto Triangle = [&](int32 A, int32 B, int32 C)
    {
        Triangles.Append({A, B, C});
        const FVector Normal = FVector::CrossProduct(Vertices[C] - Vertices[A], Vertices[B] - Vertices[A]);
        Normals[A] += Normal;
        Normals[B] += Normal;
        Normals[C] += Normal;
    };
    for (int32 Row = 0; Row + 1 < Rows; ++Row)
    {
        for (int32 Column = 0; Column + 1 < Columns; ++Column)
        {
            const int32 A = Row * Columns + Column;
            const int32 C = A + Columns;
            Triangle(A, A + 1, C + 1);
            Triangle(A, C + 1, C);
        }
    }
    for (FVector& Normal : Normals) Normal = Normal.GetSafeNormal();
    Terrain->CreateMeshSection_LinearColor(0, Vertices, Triangles, Normals, UV, {}, {}, false);
    Paint(*Terrain, ShapeMaterial, GroundColor);

    for (const auto Box : Match.Solids)
    {
        const FVector A = ToUnreal(Box.min);
        const FVector B = ToUnreal(Box.max);
        Shape(Cube, (B - A).GetAbs() / 100.0, RockColor)->SetWorldLocation((A + B) / 2.0);
    }
    for (int32 Index = 0; Index < 2; ++Index)
    {
        const FVector Home = ToUnreal(Match.State.flags[Index].home);
        Shape(Cylinder, FVector(2.15, 2.15, 0.13), TeamColor[Index])->SetWorldLocation(Home + FVector(0, 0, 7));
        Shape(Cylinder, FVector(0.09, 0.09, 3.5), RockColor)->SetWorldLocation(Home + FVector(0, 0, 175));
        Flags.Add(Shape(Cube, FVector(0.9, 0.14, 0.52), TeamColor[Index]));
    }
    bHasScene = true;
    Match.MarkLoaded();
    Status = UTF8_TO_TCHAR(Match.Map.id);
    UE_LOG(LogTemp, Display, TEXT("T3_RUST_SCENE_READY map=%s vertices=%d triangles=%d solids=%d"),
        *Status, Vertices.Num(), Triangles.Num() / 3, Match.Solids.Num());
}

void ATribesRustClientView::Present(float DeltaSeconds)
{
    const T3RustPilot* Local = Match.PredictedPilot();
    TSet<uint32> ActivePilots;
    for (uint32 Index = 0; Index < Match.State.pilot_count; ++Index)
    {
        const auto& Authoritative = Match.State.pilots[Index];
        if (Authoritative.health == 0) continue;
        const bool bPredicted = Local && Local->id == Authoritative.id;
        const auto& Pilot = bPredicted ? *Local : Authoritative;
        ActivePilots.Add(Pilot.id);
        UStaticMeshComponent*& Mesh = Pilots.FindOrAdd(Pilot.id);
        const FVector Position = ToUnreal(Pilot.position) + FVector(0, 0, 90);
        if (bAuto && bPredicted && !bReportedPrediction)
        {
            const double Lead = FVector::Dist(ToUnreal(Pilot.position), ToUnreal(Authoritative.position));
            if (Lead > 0.0)
            {
                bReportedPrediction = true;
                UE_LOG(LogTemp, Display, TEXT("T3_RUST_PREDICTION ahead_cm=%.0f"), Lead);
            }
        }
        if (!Mesh)
        {
            Mesh = Shape(Cube, FVector(0.85, 0.53, 1.8), TeamColor[Pilot.team]);
            Mesh->SetWorldLocation(Position);
        }
        Mesh->SetWorldLocation(bPredicted ? Position : FMath::VInterpTo(Mesh->GetComponentLocation(), Position, DeltaSeconds, 22.0f));
        Mesh->SetWorldRotation(FVector(Pilot.look_x, -Pilot.look_y, 0).Rotation());
    }
    RetireMissing(Pilots, ActivePilots);

    TSet<uint32> ActiveDiscs;
    for (uint32 Index = 0; Index < Match.State.disc_count; ++Index)
    {
        const auto& Disc = Match.State.discs[Index];
        ActiveDiscs.Add(Disc.id);
        UStaticMeshComponent*& Mesh = Discs.FindOrAdd(Disc.id);
        if (!Mesh) Mesh = Shape(Sphere, FVector(0.35, 0.35, 0.1), TeamColor[Disc.team]);
        Mesh->SetWorldLocation(ToUnreal(Disc.position));
    }
    RetireMissing(Discs, ActiveDiscs);

    for (int32 Index = 0; Index < Flags.Num(); ++Index)
    {
        const auto& Flag = Match.State.flags[Index];
        const double Height = Flag.status == T3RUST_FLAG_HOME ? 318.0 : Flag.status == T3RUST_FLAG_CARRIED ? 208.0 : 40.0;
        const bool bLocalCarrier = Local && Flag.status == T3RUST_FLAG_CARRIED && Flag.carrier == Local->id;
        Flags[Index]->SetWorldLocation(ToUnreal(bLocalCarrier ? Local->position : Flag.position) + FVector(45, 0, Height));
    }
    if (!bAuto)
    {
        const T3RustPilot* Pilot = Local ? Local : FindPilot(Match.State, Match.Player());
        if (Pilot)
        {
            const FRotator View(Pitch, Yaw, 0);
            const FVector Target = ToUnreal(Pilot->position) + FVector(0, 0, 65);
            Camera->SetWorldLocationAndRotation(Target - View.Vector() * 480, View);
        }
    }
}

void ATribesRustClientView::PresentImpacts(double Now)
{
    for (int32 Index = ImpactFlashes.Num() - 1; Index >= 0; --Index)
    {
        const FImpactFlash& Flash = ImpactFlashes[Index];
        const double Age = (Now - Flash.Started) / ImpactSeconds;
        if (Age >= 1.0)
        {
            Flash.Mesh->DestroyComponent();
            ImpactFlashes.RemoveAtSwap(Index);
            continue;
        }
        const double Scale = FMath::Lerp(0.4, 1.55, Age);
        Flash.Mesh->SetWorldScale3D(FVector(Scale));
    }
}

void ATribesRustClientView::HandleEvents()
{
    T3RustEvent Event{};
    while (Match.NextEvent(Event))
    {
        if (Event.kind == T3RUST_DISC_IMPACT && FApp::CanEverRender() && ImpactFlashes.Num() < 32)
        {
            const auto Color = FLinearColor(1.0f, 0.68f, 0.22f);
            auto* Flash = Shape(Sphere, FVector(0.4), Color);
            Flash->SetCastShadow(false);
            Flash->SetWorldLocation(ToUnreal(Event.position));
            ImpactFlashes.Add({Flash, FPlatformTime::Seconds()});
        }
        if (bDiscJumpReplay && Event.kind == T3RUST_DISC_HIT && Event.target == Match.Player())
        {
            DiscGroundZ = Event.position.z;
            UE_LOG(LogTemp, Display, TEXT("T3_RUST_DISC_JUMP map=%s tick=%llu health=%u position=%d,%d,%d"),
                *Status, Event.tick, Event.value, Event.position.x, Event.position.y, Event.position.z);
            if (!Screenshot.IsEmpty() && FApp::CanEverRender())
                FScreenshotRequest::RequestScreenshot(Screenshot, false, false);
            ExitAt = FPlatformTime::Seconds() + 0.85;
        }
        if (Event.kind != T3RUST_FLAG_CAPTURED) continue;
        UE_LOG(LogTemp, Display, TEXT("T3_RUST_CAPTURE map=%s team=%u score=%u tick=%llu pilots=%u"),
            *Status, static_cast<uint32>(Event.team), Event.value, Event.tick, Match.State.pilot_count);
        if (!Screenshot.IsEmpty() && !FApp::CanEverRender()) continue;
        if (!Screenshot.IsEmpty()) FScreenshotRequest::RequestScreenshot(Screenshot, false, false);
        if (bExitOnCapture) ExitAt = FPlatformTime::Seconds() + 0.85;
    }
}

void ATribesRustClientView::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    APlayerController* Controller = GetWorld()->GetFirstPlayerController();
    if (!Controller) return;
    if (Controller->GetViewTarget() != this || !bAttached) AttachView(*Controller);
    const double Now = FPlatformTime::Seconds();
    if (ExitAt > 0.0 && Now >= ExitAt) FPlatformMisc::RequestExit(false);
    PresentImpacts(Now);
    if (!bOpen) return;
    if (!bAuto)
    {
        float X = 0;
        float Y = 0;
        Controller->GetInputMouseDelta(X, Y);
        Yaw = FRotator::NormalizeAxis(Yaw + X * 0.23f);
        Pitch = FMath::Clamp(Pitch + Y * 0.23f, -70.0f, 45.0f);
    }
    const double Interval = 1.0 / Match.TickHz;
    Accumulator = FMath::Min(Accumulator + DeltaSeconds, Interval * 4.0);
    while (Accumulator >= Interval)
    {
        Accumulator -= Interval;
        FString Error;
        if (!Match.Update(Controls(*Controller), Error))
        {
            Status = Error;
            bOpen = false;
            UE_LOG(LogTemp, Error, TEXT("T3_RUST_ERROR %s"), *Status);
            if (bDiscJumpReplay) FPlatformMisc::RequestExit(false);
            return;
        }
    }
    if (!Match.Ready()) return;
    if (!bHasScene) BuildScene();
    Present(DeltaSeconds);
    HandleEvents();
    if (bDiscJumpReplay && ExitAt > 0 && !bReportedDiscLift)
    {
        const T3RustPilot* Pilot = FindPilot(Match.State, Match.Player());
        if (Pilot && Pilot->position.z > DiscGroundZ + 40)
        {
            bReportedDiscLift = true;
            UE_LOG(LogTemp, Display, TEXT("T3_RUST_DISC_LIFT height_cm=%d"), Pilot->position.z - DiscGroundZ);
        }
    }
}

void ATribesRustClientHud::DrawHUD()
{
    Super::DrawHUD();
    const APlayerController* Controller = GetOwningPlayerController();
    if (!Controller || !Canvas) return;
    const auto* View = Cast<ATribesRustClientView>(Controller->GetViewTarget());
    if (!View) return;
    DrawRect(FLinearColor(0.015f, 0.026f, 0.038f, 0.93f), 24, 24, 292, View->HasScene() ? 103 : 62);
    DrawText(View->StatusText(), TextColor, 39, 34, nullptr, 1.2f);
    if (!View->HasScene()) return;
    const auto& Match = View->MatchState();
    DrawText(FString::Printf(TEXT("BLUE  %u"), Match.State.scores[0]), TeamColor[0], 39, 65, nullptr, 1.45f);
    DrawText(FString::Printf(TEXT("RED  %u"), Match.State.scores[1]), TeamColor[1], 176, 65, nullptr, 1.45f);
    const T3RustPilot* Pilot = Match.PredictedPilot();
    if (!Pilot) Pilot = FindPilot(Match.State, Match.Player());
    if (Pilot)
    {
        DrawText(FString::Printf(TEXT("Health %u    Jet %u"), static_cast<uint32>(Pilot->health),
            static_cast<uint32>(Pilot->energy)), TextColor, 39, 99, nullptr, 1.0f);
    }
    if (!View->IsAuto())
    {
        const float X = Canvas->ClipX * 0.5f;
        const float Y = Canvas->ClipY * 0.5f;
        DrawLine(X - 5, Y, X + 5, Y, TextColor, 1.0f);
        DrawLine(X, Y - 5, X, Y + 5, TextColor, 1.0f);
    }
}

ATribesRustClientMode::ATribesRustClientMode()
{
    DefaultPawnClass = nullptr;
    HUDClass = ATribesRustClientHud::StaticClass();
}

void ATribesRustClientMode::StartPlay()
{
    Super::StartPlay();
    GetWorld()->SpawnActor<ATribesRustClientView>();
}
