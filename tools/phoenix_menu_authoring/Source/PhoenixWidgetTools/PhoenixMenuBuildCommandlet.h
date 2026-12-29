#pragma once

#include "Commandlets/Commandlet.h"
#include "PhoenixMenuBuildCommandlet.generated.h"

UCLASS()
class UPhoenixMenuBuildCommandlet : public UCommandlet
{
    GENERATED_BODY()

public:
    int32 Main(const FString& Params) override;
};
