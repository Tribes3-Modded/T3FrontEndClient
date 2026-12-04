#include "PhoenixEmberOverlay.h"

#include "Brushes/SlateRoundedBoxBrush.h"
#include "HAL/PlatformTime.h"
#include "Math/RandomStream.h"
#include "Rendering/DrawElements.h"
#include "Widgets/SLeafWidget.h"

namespace
{
class SPhoenixEmbers final : public SLeafWidget
{
public:
    SLATE_BEGIN_ARGS(SPhoenixEmbers) {}
    SLATE_END_ARGS()

    void Construct(const FArguments&)
    {
        StartedAt = FPlatformTime::Seconds();
        FRandomStream Random(12721906);
        for (int32 Index = 0; Index < UE_ARRAY_COUNT(Embers); ++Index)
        {
            FEmber& Ember = Embers[Index];
            Ember.Origin = FVector2f(Random.FRandRange(-.23f, 1.01f), Random.FRandRange(.24f, 1.22f));
            Ember.Drift = FVector2f(Random.FRandRange(.12f, .43f), -Random.FRandRange(.14f, .46f));
            Ember.Phase = Random.FRand();
            Ember.Lifetime = Random.FRandRange(3.2f, 11.5f);
            Ember.Size = Random.FRandRange(.65f, 2.8f);
            Ember.Heat = Random.FRandRange(.35f, .92f);
            if (Index % 11 == 0)
            {
                Ember.Origin.Y = Random.FRandRange(.61f, 1.12f);
                Ember.Drift.X = Random.FRandRange(.41f, .69f);
                Ember.Lifetime = Random.FRandRange(3.2f, 5.1f);
                Ember.Size = Random.FRandRange(3.f, 4.5f);
            }
        }
    }

    virtual FVector2D ComputeDesiredSize(float) const override { return FVector2D::ZeroVector; }

    virtual int32 OnPaint(const FPaintArgs&, const FGeometry& Geometry, const FSlateRect&,
        FSlateWindowElementList& Draw, int32 Layer, const FWidgetStyle&, bool) const override
    {
        const float Clock = static_cast<float>(FPlatformTime::Seconds() - StartedAt);
        const FVector2f Extent(Geometry.GetLocalSize());
        const FLinearColor Earth = FLinearColor::FromSRGBColor(FColor(25, 20, 15));
        const FPaintGeometry Paint = Geometry.ToPaintGeometry();
        FSlateDrawElement::MakeGradient(Draw, Layer++, Paint, {
            {FVector2f(0.f, 0.f), Earth.CopyWithNewOpacity(.75f)},
            {FVector2f(Extent.X * .18f, 0.f), Earth.CopyWithNewOpacity(.55f)},
            {FVector2f(Extent.X * .32f, 0.f), Earth.CopyWithNewOpacity(.22f)},
            {FVector2f(Extent.X * .49f, 0.f), Earth.CopyWithNewOpacity(0.f)},
        }, Orient_Vertical);
        FSlateDrawElement::MakeGradient(Draw, Layer++, Paint, {
            {FVector2f(0.f, Extent.Y * .81f), Earth.CopyWithNewOpacity(0.f)},
            {FVector2f(0.f, Extent.Y), Earth.CopyWithNewOpacity(.40f)},
        }, Orient_Horizontal);
        for (const FEmber& Ember : Embers)
        {
            const float Age = FMath::Frac(Clock / Ember.Lifetime + Ember.Phase);
            const float Fade = FMath::Min(Age * 7.f, (1.f - Age) * 6.f);
            const float Phase = Clock * 2.1f + Ember.Phase * 40.f;
            const float Flicker = .78f + .22f * FMath::Sin(Phase * 1.6f);
            const float Light = Fade * Ember.Heat * Flicker;
            const FVector2f Sway(.012f * FMath::Sin(Phase), .006f * FMath::Cos(Phase * .7f));
            const FVector2f Position = (Ember.Origin + Ember.Drift * Age + Sway) * Extent;
            if (Position.X < 0.f || Position.X > Extent.X || Position.Y < 0.f || Position.Y > Extent.Y) continue;

            const float Size = Ember.Size * (1.f - Age * .32f);
            const FVector2f Motion = Ember.Drift * Extent;
            const FVector2f Tail = Position - Motion.GetSafeNormal() * Size * 4.5f;
            FSlateDrawElement::MakeLines(Draw, Layer, Geometry.ToPaintGeometry(),
                TArray<FVector2f>{ Tail, Position },
                TArray<FLinearColor>{ FLinearColor(1.f, .16f, .015f, 0.f), FLinearColor(1.f, .32f, .035f, Light * .85f) },
                ESlateDrawEffect::None, FLinearColor::White, true, FMath::Max(.8f, Size * .85f));
            DrawGlow(Draw, Geometry, Layer, Position, Size * 4.6f, FLinearColor(1.f, .17f, .018f, Light * .11f));
            DrawGlow(Draw, Geometry, Layer, Position, Size * 2.4f, FLinearColor(1.f, .31f, .04f, Light * .23f));
            DrawGlow(Draw, Geometry, Layer, Position, Size, FLinearColor(1.f, .74f, .29f, Light));
        }
        return Layer;
    }

private:
    struct FEmber
    {
        FVector2f Origin;
        FVector2f Drift;
        float Phase;
        float Lifetime;
        float Size;
        float Heat;
    };

    void DrawGlow(FSlateWindowElementList& Draw, const FGeometry& Geometry, int32 Layer,
        FVector2f Position, float Diameter, const FLinearColor& Tint) const
    {
        const FVector2f Size(Diameter, Diameter);
        FSlateDrawElement::MakeBox(Draw, Layer,
            Geometry.ToPaintGeometry(Size, FSlateLayoutTransform(Position - Size * .5f)), &Glow,
            ESlateDrawEffect::None, Tint);
    }

    FEmber Embers[64];
    FSlateRoundedBoxBrush Glow{FLinearColor::White};
    double StartedAt = 0.0;
};
}

TSharedRef<SWidget> UPhoenixEmberOverlay::RebuildWidget()
{
    return SNew(SPhoenixEmbers);
}
