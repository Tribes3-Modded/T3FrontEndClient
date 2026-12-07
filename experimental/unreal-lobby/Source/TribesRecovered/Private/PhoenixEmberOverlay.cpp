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
            Ember.Origin = FVector2f(Random.FRandRange(-.18f, 1.01f), Random.FRandRange(.32f, 1.14f));
            Ember.Drift = FVector2f(Random.FRandRange(.21f, .65f), -Random.FRandRange(.10f, .34f));
            Ember.Phase = Random.FRand();
            Ember.Lifetime = Random.FRandRange(5.2f, 13.5f);
            Ember.Size = Random.FRandRange(.65f, 1.65f);
            Ember.Heat = Random.FRandRange(.28f, .66f);
            if (Index % 5 == 0)
            {
                Ember.Size = Random.FRandRange(1.4f, 2.7f);
                Ember.Heat = Random.FRandRange(.64f, .9f);
            }
            if (Index % 13 == 0)
            {
                Ember.Origin.Y = Random.FRandRange(.61f, 1.12f);
                Ember.Drift.X = Random.FRandRange(.72f, .97f);
                Ember.Lifetime = Random.FRandRange(3.5f, 5.7f);
                Ember.Size = Random.FRandRange(2.5f, 3.7f);
                Ember.Heat = Random.FRandRange(.76f, .93f);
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
            const float Phase = Clock * 1.85f + Ember.Phase * 40.f;
            const float Flicker = .78f + .22f * FMath::Sin(Phase * 1.6f);
            const float Light = Fade * Ember.Heat * Flicker;
            const float Gust = .034f * FMath::Sin(Clock * .53f + Ember.Origin.Y * 2.5f);
            const FVector2f Sway(Gust + .012f * FMath::Sin(Phase), .009f * FMath::Cos(Phase * .7f));
            // Measure drift against height so an ultrawide panel doesn't stretch the gust.
            const FVector2f Position = Ember.Origin * Extent + (Ember.Drift * Age + Sway) * Extent.Y;
            if (Position.X < 0.f || Position.X > Extent.X || Position.Y < 0.f || Position.Y > Extent.Y) continue;

            const float Size = Ember.Size * (1.f - Age * .32f);
            const FVector2f Tail = Position - Ember.Drift.GetSafeNormal() * Size * 4.5f;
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
