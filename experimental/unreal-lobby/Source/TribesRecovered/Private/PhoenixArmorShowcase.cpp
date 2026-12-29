#include "PhoenixArmorShowcase.h"

#include "Dom/JsonObject.h"
#include "Animation/AnimSingleNodeInstance.h"
#include "Animation/Skeleton.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/Texture2D.h"
#include "GameFramework/Actor.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformFileManager.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Math/RotationMatrix.h"
#include "Misc/FileHelper.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "ProceduralMeshComponent.h"
#include "Rendering/SkeletalMeshRenderData.h"
#include "Serialization/JsonSerializer.h"
#include "SkeletalMeshMerge.h"
#include "UObject/Package.h"

namespace
{
constexpr int32 BaseHeaderBytes = 8;
constexpr int32 TexturedHeaderBytes = 12;
constexpr int32 MaxVertices = 360000;
constexpr int32 MaxTexture = 4096;
constexpr const TCHAR* ClassNames[PhoenixArmorClassCount] = { TEXT("Light"), TEXT("Medium"), TEXT("Heavy") };

struct FPreviewMesh
{
    TArray<FVector> Positions;
    TArray<FVector> Normals;
    TArray<FVector2D> UVs;
    TArray<FLinearColor> Colors;
    TArray<int32> Triangles;
    UTexture2D* Texture = nullptr;
    FBox Bounds = FBox(ForceInit);
};

struct FPhoenixArmoryGrip
{
    const TCHAR* WeaponFamily;
    FVector RightShoulder, RightElbow, RightWrist, RightPalm;
    FVector LeftShoulder, LeftElbow, LeftWrist, LeftPalm;
    FVector WeaponUp;
    FVector PropRight, PropLeft;
};

#include "PhoenixArmoryGripReferences.inl"

FString PreviewBasePath(const TCHAR* Directory, int32 ArmorClass)
{
    return FPaths::ProjectSavedDir() / Directory / ClassNames[ArmorClass];
}

FString SessionArmory()
{
    FString PageFile;
    if (!FParse::Value(FCommandLine::Get(), TEXT("PhoenixStarterPanels="), PageFile)) return FString();
    return FPaths::GetPath(PageFile) / TEXT("armory");
}

bool ReadArmoryRecord(const FString& Record, FString& Model, FString& Label, FString* Key = nullptr)
{
    FString Source;
    const int64 Size = IFileManager::Get().FileSize(*Record);
    TSharedPtr<FJsonObject> Values;
    FString Filename;
    if (Size <= 0 || Size > 2048 || !FFileHelper::LoadFileToString(Source, *Record) ||
        !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Source), Values) || !Values ||
        !Values->TryGetStringField(TEXT("name"), Label) || !Values->TryGetStringField(TEXT("model"), Filename) ||
        (!Filename.IsEmpty() && (Filename != FPaths::GetCleanFilename(Filename) || !Filename.EndsWith(TEXT(".t3m")))) ||
        (Key && !Values->TryGetStringField(TEXT("key"), *Key)))
    {
        return false;
    }
    Model = Filename.IsEmpty() ? FString() : FPaths::GetPath(Record) / Filename;
    return true;
}

template <typename T>
T ReadLittleEndian(const uint8* Bytes)
{
    T Value;
    FMemory::Memcpy(&Value, Bytes, sizeof(T));
    return Value;
}

bool IsTextureDimension(int32 Size)
{
    return Size >= 1 && Size <= MaxTexture && (Size & (Size - 1)) == 0;
}

FVector OrientPreview(double X, double Y, double Z, bool bWeapon)
{
    return bWeapon ? FVector(X, Z, Y) : FVector(Z, -X, Y);
}

bool ReadPreviewMesh(const FString& Path, bool bWeapon, FPreviewMesh& Mesh)
{
    IPlatformFile& Files = FPlatformFileManager::Get().GetPlatformFile();
    TUniquePtr<IFileHandle> ModelFile(Files.OpenRead(*Path));
    if (!ModelFile || ModelFile->Size() < BaseHeaderBytes) return false;

    uint8 Header[TexturedHeaderBytes];
    if (!ModelFile->Read(Header, BaseHeaderBytes)) return false;
    const bool bTextured = FMemory::Memcmp(Header, "T3M2", 4) == 0;
    if (!bTextured && (!bWeapon || FMemory::Memcmp(Header, "T3M1", 4) != 0)) return false;
    if (bTextured && !ModelFile->Read(Header + BaseHeaderBytes, TexturedHeaderBytes - BaseHeaderBytes)) return false;

    const uint32 VertexCount = ReadLittleEndian<uint32>(Header + 4);
    const int32 Width = bTextured ? ReadLittleEndian<uint16>(Header + 8) : 1;
    const int32 Height = bTextured ? ReadLittleEndian<uint16>(Header + 10) : 1;
    if (VertexCount < 3 || VertexCount > MaxVertices || VertexCount % 3 ||
        !IsTextureDimension(Width) || !IsTextureDimension(Height)) return false;
    const int32 Stride = bTextured ? 12 : 10;
    const int32 MeshBytes = VertexCount * Stride * sizeof(float);
    const int32 PixelCount = Width * Height;
    const int32 PayloadBytes = MeshBytes + (bTextured ? PixelCount * 3 : 0);
    if (ModelFile->Size() != (bTextured ? TexturedHeaderBytes : BaseHeaderBytes) + PayloadBytes) return false;

    TArray<uint8> Payload;
    Payload.SetNumUninitialized(PayloadBytes);
    if (!ModelFile->Read(Payload.GetData(), Payload.Num())) return false;
    Mesh.Positions.Reserve(VertexCount);
    Mesh.Normals.Reserve(VertexCount);
    Mesh.UVs.Reserve(VertexCount);
    Mesh.Triangles.Reserve(VertexCount);
    if (bWeapon) Mesh.Colors.Reserve(VertexCount);
    const int32 ColorOffset = bTextured ? 2 : 0;
    for (uint32 Index = 0; Index < VertexCount; ++Index)
    {
        float Vertex[12];
        FMemory::Memcpy(Vertex, Payload.GetData() + Index * Stride * sizeof(float), Stride * sizeof(float));
        for (int32 Field = 0; Field < Stride; ++Field)
        {
            if (!FMath::IsFinite(Vertex[Field]) || FMath::Abs(Vertex[Field]) > 1.e6f) return false;
        }
        const FVector Position = OrientPreview(Vertex[Stride - 3], Vertex[Stride - 2], Vertex[Stride - 1], bWeapon);
        Mesh.Bounds += Position;
        Mesh.Positions.Add(Position);
        Mesh.Normals.Add(OrientPreview(Vertex[Stride - 6], Vertex[Stride - 5], Vertex[Stride - 4], bWeapon).GetSafeNormal());
        Mesh.UVs.Add(bTextured ? FVector2D(Vertex[0], Vertex[1]) : FVector2D::ZeroVector);
        if (bWeapon)
        {
            Mesh.Colors.Add(bTextured ? FLinearColor::White :
                FLinearColor(Vertex[ColorOffset], Vertex[ColorOffset + 1], Vertex[ColorOffset + 2]).GetClamped());
        }
    }
    for (int32 Index = 0; Index < Mesh.Positions.Num(); Index += 3)
    {
        const FVector Facing = FVector::CrossProduct(Mesh.Positions[Index + 1] - Mesh.Positions[Index],
            Mesh.Positions[Index + 2] - Mesh.Positions[Index]);
        const bool bReverse = FVector::DotProduct(Facing, Mesh.Normals[Index] + Mesh.Normals[Index + 1] + Mesh.Normals[Index + 2]) > 0.;
        Mesh.Triangles.Add(Index);
        Mesh.Triangles.Add(Index + (bReverse ? 2 : 1));
        Mesh.Triangles.Add(Index + (bReverse ? 1 : 2));
    }

    TArray<uint8> BGRA;
    BGRA.Init(255, PixelCount * 4);
    const uint8* RGB = Payload.GetData() + MeshBytes;
    for (int32 Index = 0; bTextured && Index < PixelCount; ++Index)
    {
        BGRA[Index * 4] = RGB[Index * 3 + 2];
        BGRA[Index * 4 + 1] = RGB[Index * 3 + 1];
        BGRA[Index * 4 + 2] = RGB[Index * 3];
    }
    Mesh.Texture = UTexture2D::CreateTransient(Width, Height, PF_B8G8R8A8, NAME_None, BGRA);
    if (!Mesh.Texture) return false;
    Mesh.Texture->SRGB = true;
    Mesh.Texture->UpdateResource();
    return true;
}

UProceduralMeshComponent* AddShowcaseMesh(AActor& Owner, FPreviewMesh& Mesh, const TCHAR* MaterialPath,
    const FName TextureParameter)
{
    UMaterialInterface* Material = LoadObject<UMaterialInterface>(nullptr, MaterialPath);
    if (!Material) return nullptr;

    UProceduralMeshComponent* Showcase = NewObject<UProceduralMeshComponent>(&Owner);
    Showcase->SetupAttachment(Owner.GetRootComponent());
    Showcase->SetRelativeLocation(FVector(0., 0., -88.));
    Showcase->SetRelativeRotation(FRotator(0., -14., 0.));
    Showcase->SetBoundsScale(1.2f);
    Showcase->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Owner.AddInstanceComponent(Showcase);
    Showcase->RegisterComponent();
    Showcase->CreateMeshSection_LinearColor(0, Mesh.Positions, Mesh.Triangles, Mesh.Normals, Mesh.UVs, Mesh.Colors, {}, false);
    UMaterialInstanceDynamic* Dynamic = Showcase->CreateDynamicMaterialInstance(0, Material);
    if (!Dynamic)
    {
        Showcase->DestroyComponent();
        return nullptr;
    }
    Dynamic->SetTextureParameterValue(TextureParameter, Mesh.Texture);
    return Showcase;
}

TSharedPtr<FJsonObject> ReadCookedArmorIndex()
{
    const FString Path = FPaths::ProjectContentDir() / TEXT("Paks/Phoenix-Cooked-Armor.json");
    const int64 Size = IFileManager::Get().FileSize(*Path);
    FString Json;
    TSharedPtr<FJsonObject> Index;
    if (Size > 0 && Size <= 256 * 1024 && FFileHelper::LoadFileToString(Json, *Path))
        FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Json), Index);
    return Index;
}

USkeletalMesh* LoadArmorMesh(const FString& Path)
{
    return Path.StartsWith(TEXT("/Game/")) ? LoadObject<USkeletalMesh>(nullptr, *Path) : nullptr;
}

const FJsonObject* FindArmorRecord(const FJsonObject& Records, const FString& Key)
{
    const TSharedPtr<FJsonObject>* Object = nullptr;
    return Records.TryGetObjectField(Key, Object) && Object ? Object->Get() : nullptr;
}

USkeletalMesh* MergeSharedArmor(USkeletalMeshComponent& Component, const FString& CacheKey,
    const TArray<USkeletalMesh*>& Meshes, bool bSeparateMaterials)
{
    if (Meshes.Num() < 2 || Meshes.Num() > 8) return nullptr;
    static TMap<FString, TWeakObjectPtr<USkeletalMesh>> Cache;
    if (USkeletalMesh* Cached = Cache.FindRef(CacheKey).Get()) return Cached;

    TArray<FSkelMeshMergeSectionMapping> SectionMappings;
    if (bSeparateMaterials)
    {
        SectionMappings.SetNum(Meshes.Num());
        for (int32 Index = 0; Index < Meshes.Num(); ++Index)
        {
            const FSkeletalMeshRenderData* Data = Meshes[Index]->GetResourceForRendering();
            if (!Data || Data->LODRenderData.IsEmpty()) return nullptr;
            int32 SectionCount = 0;
            for (const FSkeletalMeshLODRenderData& LOD : Data->LODRenderData)
                SectionCount = FMath::Max(SectionCount, LOD.RenderSections.Num());
            SectionMappings[Index].SectionIDs.Init(Index, SectionCount);
        }
    }

    USkeletalMesh* Merged = NewObject<USkeletalMesh>(GetTransientPackage());
    FSkeletalMeshMerge Merger(Merged, Meshes, SectionMappings, 0);
    if (!Merger.DoMerge()) return nullptr;

    if (bSeparateMaterials)
    {
        if (Merged->GetMaterials().Num() != Meshes.Num()) return nullptr;
        // The original armory clips remap by bone name. The merged mesh retains
        // all accessory bones without modifying the stock animation skeleton.
        USkeleton* Skeleton = NewObject<USkeleton>(Merged);
        if (!Skeleton->MergeAllBonesToBoneTree(Merged, false)) return nullptr;
        Merged->SetSkeleton(Skeleton);
    }
    else
    {
        USkeletalMesh* Previous = Component.GetSkeletalMeshAsset();
        Merged->SetSkeleton(Previous ? Previous->GetSkeleton() : Meshes[0]->GetSkeleton());
    }
    Cache.Add(CacheKey, Merged);
    return Merged;
}

struct FSharedArmorPart
{
    USkeletalMesh* Mesh = nullptr;
    UTexture2D* Normal = nullptr;
    UTexture2D* Curve = nullptr;
};

bool ReadSharedArmorPart(const FJsonObject& Library, const FString& Key, FSharedArmorPart& Out)
{
    const FJsonObject* Part = FindArmorRecord(Library, Key);
    FString MeshPath, NormalPath, CurvePath;
    if (!Part || !Part->TryGetStringField(TEXT("mesh"), MeshPath) ||
        !Part->TryGetStringField(TEXT("normal"), NormalPath) ||
        !Part->TryGetStringField(TEXT("curvature"), CurvePath) ||
        !NormalPath.StartsWith(TEXT("/Game/")) || !CurvePath.StartsWith(TEXT("/Game/")))
        return false;

    Out.Mesh = LoadArmorMesh(MeshPath);
    Out.Normal = LoadObject<UTexture2D>(nullptr, *NormalPath);
    Out.Curve = LoadObject<UTexture2D>(nullptr, *CurvePath);
    return Out.Mesh && Out.Normal && Out.Curve;
}

UMaterialInstanceDynamic* MakeArmorPartMaterial(AActor& Owner, UMaterialInterface& Dye,
    const FSharedArmorPart& Part)
{
    UMaterialInstanceDynamic* Material = UMaterialInstanceDynamic::Create(&Dye, &Owner);
    for (int32 Index = 0; Index < 10; ++Index)
    {
        const FName Binding(*FString::Printf(TEXT("T%d"), Index));
        Material->SetTextureParameterValue(Binding, Index < 5 ? Part.Normal : Part.Curve);
    }
    return Material;
}

constexpr const TCHAR* ArmorPackTag = TEXT("PhoenixSharedArmorPack");
const FName PackBone(TEXT("backpack_BN"));

USkeletalMeshComponent* FindArmorAttachment(USkeletalMeshComponent& Body)
{
    for (USceneComponent* Child : Body.GetAttachChildren())
    {
        if (Child && Child->ComponentHasTag(ArmorPackTag)) return Cast<USkeletalMeshComponent>(Child);
    }
    return nullptr;
}

void ApplyArmorAttachment(AActor& Owner, USkeletalMeshComponent& Body, USkeletalMesh* Pack,
    UMaterialInterface* PackMaterial)
{
    USkeletalMeshComponent* Attachment = FindArmorAttachment(Body);
    if (!Pack)
    {
        if (Attachment) Attachment->DestroyComponent();
        return;
    }
    if (!Attachment)
    {
        Attachment = NewObject<USkeletalMeshComponent>(&Owner);
        Attachment->ComponentTags.Add(ArmorPackTag);
        Attachment->SetupAttachment(&Body, PackBone);
        Owner.AddInstanceComponent(Attachment);
        Attachment->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Attachment->RegisterComponent();
    }
    Attachment->SetSkeletalMesh(Pack);
    Attachment->EmptyOverrideMaterials();
    if (PackMaterial)
        for (int32 Slot = 0; Slot < Pack->GetMaterials().Num(); ++Slot) Attachment->SetMaterial(Slot, PackMaterial);
    Attachment->SetForcedLOD(1);
    Attachment->bForceMipStreaming = true;
}

}

FDateTime GetPhoenixArmorPreviewRevision(int32 ArmorClass)
{
    const FString Session = SessionArmory();
    if (!Session.IsEmpty())
        return IFileManager::Get().GetTimeStamp(*(Session / (FString(ClassNames[ArmorClass]) + TEXT(".json"))));
    return IFileManager::Get().GetTimeStamp(*(PreviewBasePath(TEXT("PhoenixArmor"), ArmorClass) + TEXT(".txt")));
}

bool ApplyPhoenixCookedArmor(AActor& Owner, int32 ArmorClass, FString& OutName)
{
    const FString Session = SessionArmory();
    if (Session.IsEmpty()) return false;
    FString Model, Label, Key;
    if (!ReadArmoryRecord(Session / (FString(ClassNames[ArmorClass]) + TEXT(".json")), Model, Label, &Key))
        return false;
    struct FCookedSuit
    {
        int32 Class;
        const TCHAR* Key;
        const TCHAR* Mesh;
        const TCHAR* Material;
    };
    static const FCookedSuit Suits[] = {
        {0, TEXT("bloodeagle"),
         TEXT("/Game/Recovered/Characters/Cinematic_Character_Builds/PC_BloodEagleLight/Import_MESH_PC_BloodEagleLight_A/MESH_PC_BloodEagleLight_A/SkeletalMeshes/MESH_P_Light_A.MESH_P_Light_A"),
         TEXT("/Game/Recovered/CharacterSameResourceInstances_20261018T185039Z_1e9e18/MI_BloodEagleLight_Experimental.MI_BloodEagleLight_Experimental")},
        {1, TEXT("bloodeagle"),
         TEXT("/Game/Recovered/Characters/Cinematic_Character_Builds/PC_BloodEagleMed/Import_MESH_PC_BloodEagleMed/MESH_PC_BloodEagleMed/SkeletalMeshes/MESH_PC_BloodEagleMed.MESH_PC_BloodEagleMed"),
         TEXT("/Game/Recovered/CharacterSameResourceInstances_20261018T185039Z_1e9e18/MI_BloodEagleMed_Experimental.MI_BloodEagleMed_Experimental")},
        {1, TEXT("diamondsword-diamondsword"),
         TEXT("/Game/Recovered/Characters/Cinematic_Character_Builds/PC_DSMed/Import_MESH_PC_DSMed/MESH_PC_DSMed/SkeletalMeshes/MESH_PC_DSMed.MESH_PC_DSMed"),
         TEXT("/Game/Recovered/CharacterSameResourceInstances_DS_20261018T191046Z_ef73e8/MI_DSMed_Experimental.MI_DSMed_Experimental")},
        {2, TEXT("diamondsword-diamondsword"),
         TEXT("/Game/Recovered/Characters/Cinematic_Character_Builds/PC_DSHeavy/Import_MESH_PC_DSwordHeavy/MESH_PC_DSwordHeavy/SkeletalMeshes/MESH_PC_DSwordHeavy.MESH_PC_DSwordHeavy"),
         TEXT("/Game/Recovered/CharacterMaterialPrototype_20261018T191046Z_87f63f/M_DS_Experimental.M_DS_Experimental")},
    };
    static const TSharedPtr<FJsonObject> Index = ReadCookedArmorIndex();
    const FJsonObject* CatalogSuits = Index ? FindArmorRecord(*Index, TEXT("suits")) : nullptr;
    const FJsonObject* SuitIndex = CatalogSuits ? CatalogSuits : Index.Get();
    const FJsonObject* ClassIndex = SuitIndex ? FindArmorRecord(*SuitIndex, ClassNames[ArmorClass]) : nullptr;
    const FJsonObject* Record = ClassIndex ? FindArmorRecord(*ClassIndex, Key) : nullptr;
    FString MeshPath, MaterialPath;
    if (Record)
    {
        Record->TryGetStringField(TEXT("mesh"), MeshPath);
        Record->TryGetStringField(TEXT("material"), MaterialPath);
    }
    else if (ClassIndex)
    {
        ClassIndex->TryGetStringField(Key, MeshPath);
    }
    if (MeshPath.IsEmpty() && !Record)
    {
        for (const FCookedSuit& Suit : Suits)
        {
            if (ArmorClass != Suit.Class || Key != Suit.Key) continue;
            MeshPath = Suit.Mesh;
            MaterialPath = Suit.Material;
            break;
        }
    }

    USkeletalMeshComponent* Component = Owner.FindComponentByClass<USkeletalMeshComponent>();
    if (!Component) return false;

    USkeletalMesh* Mesh = nullptr;
    USkeletalMesh* Pack = nullptr;
    UMaterialInterface* PackMaterial = nullptr;
    TArray<UMaterialInterface*> Materials;
    if (Record && MeshPath.IsEmpty())
    {
        const TArray<TSharedPtr<FJsonValue>>* Parts = nullptr;
        if (!Record->TryGetArrayField(TEXT("parts"), Parts) || !Parts ||
            Parts->Num() < 2 || Parts->Num() > 8) return false;

        const FJsonObject* PartLibrary = CatalogSuits ? FindArmorRecord(*Index, TEXT("parts")) : nullptr;
        UMaterialInterface* Dye = nullptr;
        if (CatalogSuits)
        {
            const FJsonObject* Dyes = FindArmorRecord(*Index, TEXT("dyes"));
            FString DyeId, DyePath;
            if (!PartLibrary || !Dyes || !Record->TryGetStringField(TEXT("dye"), DyeId) ||
                !Dyes->TryGetStringField(DyeId, DyePath) || !DyePath.StartsWith(TEXT("/Game/"))) return false;
            Dye = LoadObject<UMaterialInterface>(nullptr, *DyePath);
            if (!Dye) return false;
        }

        TArray<USkeletalMesh*> Meshes;
        for (const TSharedPtr<FJsonValue>& Value : *Parts)
        {
            FString PartKey;
            if (!Value || !Value->TryGetString(PartKey)) return false;
            FSharedArmorPart Part;
            if (PartLibrary)
            {
                if (!ReadSharedArmorPart(*PartLibrary, PartKey, Part)) return false;
                Materials.Add(MakeArmorPartMaterial(Owner, *Dye, Part));
            }
            else
            {
                Part.Mesh = LoadArmorMesh(PartKey);
                if (!Part.Mesh) return false;
            }
            Meshes.Add(Part.Mesh);
        }

        FString PackKey;
        if (Record->TryGetStringField(TEXT("attachment"), PackKey))
        {
            FSharedArmorPart Part;
            if (PartLibrary)
            {
                if (!ReadSharedArmorPart(*PartLibrary, PackKey, Part)) return false;
                PackMaterial = MakeArmorPartMaterial(Owner, *Dye, Part);
            }
            else
            {
                Part.Mesh = LoadArmorMesh(PackKey);
                if (!Part.Mesh) return false;
            }
            Pack = Part.Mesh;
        }

        Mesh = MergeSharedArmor(*Component, FString(ClassNames[ArmorClass]) + TEXT("/") + Key, Meshes,
            PartLibrary != nullptr);
        if (!Mesh || (Pack && Mesh->GetRefSkeleton().FindBoneIndex(PackBone) == INDEX_NONE)) return false;
        UE_LOG(LogTemp, Display, TEXT("PHOENIX_SHARED_SUIT class=%s key=%s parts=%d pack=%d materials=%d"),
            ClassNames[ArmorClass], *Key, Parts->Num(), Pack != nullptr, Materials.Num());
    }
    else
    {
        Mesh = LoadArmorMesh(MeshPath);
        if (!MaterialPath.IsEmpty())
        {
            if (!MaterialPath.StartsWith(TEXT("/Game/"))) return false;
            UMaterialInterface* Material = LoadObject<UMaterialInterface>(nullptr, *MaterialPath);
            if (!Material) return false;
            Materials.Add(Material);
        }
    }
    if (!Mesh) return false;

    UAnimSingleNodeInstance* Idle = Component->GetSingleNodeInstance();
    UAnimationAsset* Pose = Idle ? Idle->GetCurrentAsset() : nullptr;
    Component->SetSkeletalMesh(Mesh);
    Component->EmptyOverrideMaterials();
    for (int32 Slot = 0; Slot < Materials.Num(); ++Slot) Component->SetMaterial(Slot, Materials[Slot]);
    Component->SetForcedLOD(1);
    Component->bForceMipStreaming = true;
    Component->SetVisibility(true, true);
    if (Pose) Component->PlayAnimation(Pose, true);
    ApplyArmorAttachment(Owner, *Component, Pack, PackMaterial);
    OutName = MoveTemp(Label);
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_COOKED_SUIT class=%s name=%s asset=%s"),
        ClassNames[ArmorClass], *OutName, *Mesh->GetPathName());
    return true;
}

UProceduralMeshComponent* CreatePhoenixArmorShowcase(AActor& Owner, int32 ArmorClass, FString& OutName)
{
    const FString Base = PreviewBasePath(TEXT("PhoenixArmor"), ArmorClass);
    const FString Session = SessionArmory();
    FString ModelPath = Base + TEXT(".t3m");
    if (!Session.IsEmpty() &&
        !ReadArmoryRecord(Session / (FString(ClassNames[ArmorClass]) + TEXT(".json")), ModelPath, OutName))
    {
        return nullptr;
    }
    FPreviewMesh Mesh;
    if (!ReadPreviewMesh(ModelPath, false, Mesh)) return nullptr;
    const double HeightInModel = Mesh.Bounds.GetSize().Z;
    if (HeightInModel <= UE_SMALL_NUMBER || Mesh.Bounds.GetSize().GetMax() / HeightInModel > 5.) return nullptr;
    const FVector Center(Mesh.Bounds.GetCenter().X, Mesh.Bounds.GetCenter().Y, Mesh.Bounds.Min.Z);
    for (FVector& Position : Mesh.Positions)
    {
        Position = (Position - Center) * (190. / HeightInModel);
    }

    UProceduralMeshComponent* Showcase = AddShowcaseMesh(Owner, Mesh,
        TEXT("/Game/Phoenix/MM_ArmorPreview.MM_ArmorPreview"), TEXT("ArmorTexture"));
    if (!Showcase) return nullptr;
    CastChecked<UMaterialInstanceDynamic>(Showcase->GetMaterial(0))->SetScalarParameterValue(TEXT("ArmorClass"), ArmorClass);
    const FString LabelPath = Base + TEXT(".txt");
    const int64 LabelBytes = IFileManager::Get().FileSize(*LabelPath);
    if (OutName.IsEmpty() && LabelBytes > 0 && LabelBytes <= 320)
    {
        FFileHelper::LoadFileToString(OutName, *LabelPath);
        OutName.TrimStartAndEndInline();
    }
    if (OutName.IsEmpty()) OutName = ClassNames[ArmorClass];
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_PLAYER_SUIT class=%s name=%s vertices=%d texture=%dx%d"),
        ClassNames[ArmorClass], *OutName, Mesh.Positions.Num(), Mesh.Texture->GetSizeX(), Mesh.Texture->GetSizeY());
    return Showcase;
}

bool IsPhoenixWeaponInspectionActive()
{
    const FString Session = SessionArmory();
    FString Tab;
    return !Session.IsEmpty() && FFileHelper::LoadFileToString(Tab, *(Session / TEXT("view.txt"))) &&
        Tab == TEXT("weapons");
}

FDateTime GetPhoenixInspectionRevision()
{
    const FString Session = SessionArmory();
    return Session.IsEmpty() ? FDateTime::MinValue()
        : IFileManager::Get().GetTimeStamp(*(Session / TEXT("inspect.json")));
}

UPrimitiveComponent* CreatePhoenixInspection(AActor& Owner)
{
    FString Model, Name, Key;
    if (!ReadArmoryRecord(SessionArmory() / TEXT("inspect.json"), Model, Name, &Key)) return nullptr;
    const TCHAR* CookedPath = Key == TEXT("cooked:Light Spinfusor") ?
        TEXT("/Game/Recovered/LightSpinfusor/SK_LightSpinfusor.SK_LightSpinfusor") :
        Key == TEXT("cooked:Heavy Spinfusor") ?
        TEXT("/Game/Recovered/WeaponGeometry_e9272cd0/HeavySpinFusor/1p/Import_SK_HeavySpinFusor_1p/SK_HeavySpinFusor_1p/SkeletalMeshes/SK_HeavySpinFusor_1p.SK_HeavySpinFusor_1p") :
        nullptr;
    if (CookedPath)
    {
        if (USkeletalMesh* Weapon = LoadObject<USkeletalMesh>(nullptr, CookedPath))
        {
            auto* Preview = NewObject<USkeletalMeshComponent>(&Owner);
            const FBoxSphereBounds Bounds = Weapon->GetBounds();
            const double Scale = 77. / FMath::Max(Bounds.BoxExtent.GetMax(), 1.e-8);
            const FRotator Rotation(0., -25., 0.);
            Preview->SetupAttachment(Owner.GetRootComponent());
            Preview->SetSkeletalMesh(Weapon);
            Preview->SetRelativeScale3D(FVector(Scale));
            Preview->SetRelativeRotation(Rotation);
            Preview->SetRelativeLocation(Rotation.RotateVector(-Bounds.Origin * Scale));
            Preview->SetForcedLOD(1);
            Preview->bForceMipStreaming = true;
            Preview->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            Owner.AddInstanceComponent(Preview);
            Preview->RegisterComponent();
            UE_LOG(LogTemp, Display, TEXT("PHOENIX_COOKED_WEAPON name=%s asset=%s"), *Name, CookedPath);
            return Preview;
        }
    }
    FPreviewMesh Mesh;
    if (Model.IsEmpty() || !ReadPreviewMesh(Model, true, Mesh) || Mesh.Bounds.GetSize().GetMax() <= UE_SMALL_NUMBER)
    {
        return nullptr;
    }
    const FVector Center = Mesh.Bounds.GetCenter();
    const double Scale = 154. / Mesh.Bounds.GetSize().GetMax();
    for (FVector& Position : Mesh.Positions) Position = (Position - Center) * Scale;
    UProceduralMeshComponent* Preview = AddShowcaseMesh(Owner, Mesh,
        TEXT("/Game/Phoenix/MM_WeaponPreview.MM_WeaponPreview"), TEXT("WeaponTexture"));
    if (Preview)
    {
        Preview->SetRelativeLocation(FVector::ZeroVector);
        Preview->SetRelativeRotation(FRotator(0., -25., 0.));
        UE_LOG(LogTemp, Display, TEXT("PHOENIX_WEAPON_INSPECT name=%s vertices=%d texture=%dx%d"),
            *Name, Mesh.Positions.Num(), Mesh.Texture->GetSizeX(), Mesh.Texture->GetSizeY());
    }
    return Preview;
}

FDateTime GetPhoenixWeaponPreviewRevision(int32 ArmorClass)
{
    return IFileManager::Get().GetTimeStamp(*(PreviewBasePath(TEXT("PhoenixWeapons"), ArmorClass) + TEXT(".json")));
}

UProceduralMeshComponent* CreatePhoenixWeaponShowcase(AActor& Owner, int32 ArmorClass, FString& OutName,
    FVector& RightGrip, FVector& LeftGrip, int32& ArmoryPose)
{
    const FString Path = PreviewBasePath(TEXT("PhoenixWeapons"), ArmorClass) + TEXT(".json");
    FString Json;
    const int64 RecordBytes = IFileManager::Get().FileSize(*Path);
    if (RecordBytes <= 0 || RecordBytes > 2048 || !FFileHelper::LoadFileToString(Json, *Path)) return nullptr;
    TSharedPtr<FJsonObject> Metadata;
    FString File, Family, Finish;
    if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Json), Metadata) || !Metadata ||
        !Metadata->TryGetStringField(TEXT("model"), File) || File != FPaths::GetCleanFilename(File) ||
        !File.EndsWith(TEXT(".t3m")) || !Metadata->TryGetStringField(TEXT("family"), Family) ||
        !Metadata->TryGetStringField(TEXT("finish"), Finish)) return nullptr;

    FPreviewMesh Mesh;
    if (!ReadPreviewMesh(FPaths::GetPath(Path) / File, true, Mesh) ||
        Mesh.Bounds.GetSize().X <= UE_SMALL_NUMBER) return nullptr;

    // Keep the general pose for families without a calibrated Armory reference.
    ArmoryPose = INDEX_NONE;
    FVector Trigger(-.43, 0., -.25);
    FVector Support(.28, 0., -.15);
    double Scale = 76. / Mesh.Bounds.GetSize().X;
    FQuat Rotation = FRotator(-11., -59., 4.).Quaternion();
    RightGrip = FVector(30., 19., 111.);
    LeftGrip = RightGrip + Rotation.RotateVector((Support - Trigger) * Scale) - FVector(0., 0., 2.);
    for (int32 Index = 0; Index < UE_ARRAY_COUNT(ArmoryGrips); ++Index)
    {
        const FPhoenixArmoryGrip& Reference = ArmoryGrips[Index];
        if (Family != Reference.WeaponFamily) continue;
        ArmoryPose = Index;
        Trigger = Reference.PropRight;
        Support = Reference.PropLeft;
        RightGrip = Reference.RightPalm;
        LeftGrip = Reference.LeftPalm;
        const FVector PropAxis = Support - Trigger;
        const FVector ArmoryAxis = LeftGrip - RightGrip;
        Rotation = FRotationMatrix::MakeFromXZ(ArmoryAxis, Reference.WeaponUp).ToQuat() *
            FRotationMatrix::MakeFromXZ(PropAxis, FVector::UpVector).ToQuat().Inverse();
        Scale = ArmoryAxis.Size() / PropAxis.Size();
        const double Residual = FVector::Dist(RightGrip + Rotation.RotateVector(PropAxis * Scale), LeftGrip);
        UE_LOG(LogTemp, Display, TEXT("PHOENIX_ARMORY_GRIP weapon=%s source_frame=0 support_residual_cm=%.5f"),
            *Family, Residual);
        break;
    }
    for (int32 Index = 0; Index < Mesh.Positions.Num(); ++Index)
    {
        Mesh.Positions[Index] = RightGrip + Rotation.RotateVector((Mesh.Positions[Index] - Trigger) * Scale);
        Mesh.Normals[Index] = Rotation.RotateVector(Mesh.Normals[Index]);
    }

    UProceduralMeshComponent* Showcase = AddShowcaseMesh(Owner, Mesh,
        TEXT("/Game/Phoenix/MM_WeaponPreview.MM_WeaponPreview"), TEXT("WeaponTexture"));
    if (Showcase)
    {
        OutName = Finish.IsEmpty() ? Family : Finish;
        UE_LOG(LogTemp, Display, TEXT("PHOENIX_HELD_WEAPON class=%s weapon=%s finish=%s model=%s"),
            ClassNames[ArmorClass], *Family, Finish.IsEmpty() ? TEXT("Stock") : *Finish, *File);
    }
    return Showcase;
}

void SetPhoenixArmorGrip(UProceduralMeshComponent& Armor, bool bHasWeapon,
    const FVector& RightGrip, const FVector& LeftGrip, int32 ArmoryPose)
{
    auto* Material = CastChecked<UMaterialInstanceDynamic>(Armor.GetMaterial(0));
    Material->SetScalarParameterValue(TEXT("HoldWeapon"), bHasWeapon ? 1.f : 0.f);
    auto SetPoint = [&](FName Parameter, const FVector& Point)
    {
        Material->SetVectorParameterValue(Parameter, FLinearColor(Point.X, Point.Y, Point.Z));
    };
    SetPoint(TEXT("GripRight"), RightGrip);
    SetPoint(TEXT("GripLeft"), LeftGrip);
    const bool bUseArmoryPose = bHasWeapon && ArmoryPose >= 0 && ArmoryPose < UE_ARRAY_COUNT(ArmoryGrips);
    Material->SetScalarParameterValue(TEXT("ArmoryPose"), bUseArmoryPose ? 1.f : 0.f);
    if (bUseArmoryPose)
    {
        const FPhoenixArmoryGrip& Reference = ArmoryGrips[ArmoryPose];
        SetPoint(TEXT("RightShoulder"), Reference.RightShoulder);
        SetPoint(TEXT("RightElbow"), Reference.RightElbow);
        SetPoint(TEXT("RightWrist"), Reference.RightWrist);
        SetPoint(TEXT("LeftShoulder"), Reference.LeftShoulder);
        SetPoint(TEXT("LeftElbow"), Reference.LeftElbow);
        SetPoint(TEXT("LeftWrist"), Reference.LeftWrist);
    }
}
