#pragma once

#include "Components/Widget.h"
#include "PhoenixEmberOverlay.generated.h"

UCLASS()
class UPhoenixEmberOverlay final : public UWidget
{
    GENERATED_BODY()

protected:
    virtual TSharedRef<SWidget> RebuildWidget() override;
};
