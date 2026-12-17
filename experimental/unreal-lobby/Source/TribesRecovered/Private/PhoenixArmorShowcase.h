#pragma once

#include "CoreMinimal.h"

class AActor;
class UProceduralMeshComponent;
class UPrimitiveComponent;

inline constexpr int32 PhoenixArmorClassCount = 3;
inline constexpr double PhoenixArmorScreenX[PhoenixArmorClassCount] = { .53, .695, .86 };

// Starter has already authenticated, downloaded and validated the suit asset.
// This loader accepts only the bounded T3M2 preview format from the local handoff.
FDateTime GetPhoenixArmorPreviewRevision(int32 ArmorClass);
UProceduralMeshComponent* CreatePhoenixArmorShowcase(AActor& Owner, int32 ArmorClass, FString& OutName);
bool ApplyPhoenixCookedArmor(AActor& Owner, int32 ArmorClass, FString& OutName);
FDateTime GetPhoenixInspectionRevision();
bool IsPhoenixWeaponInspectionActive();
UPrimitiveComponent* CreatePhoenixInspection(AActor& Owner);
FDateTime GetPhoenixWeaponPreviewRevision(int32 ArmorClass);
UProceduralMeshComponent* CreatePhoenixWeaponShowcase(AActor& Owner, int32 ArmorClass, FString& OutName,
    FVector& RightGrip, FVector& LeftGrip, int32& ArmoryPose);
void SetPhoenixArmorGrip(UProceduralMeshComponent& Armor, bool bHasWeapon,
    const FVector& RightGrip, const FVector& LeftGrip, int32 ArmoryPose);
