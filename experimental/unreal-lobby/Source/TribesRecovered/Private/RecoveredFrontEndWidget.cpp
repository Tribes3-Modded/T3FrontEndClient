#include "RecoveredFrontEndWidget.h"
#include "RecoveredGameInstance.h"
#include "RecoveredFrontEndGameMode.h"
#include "PhoenixArmorShowcase.h"
#include "PhoenixEmberOverlay.h"
#include "Blueprint/WidgetTree.h"
#include "Components/BackgroundBlur.h"
#include "Components/Border.h"
#include "Components/Button.h"
#include "Components/ButtonSlot.h"
#include "Components/CanvasPanel.h"
#include "Components/CanvasPanelSlot.h"
#include "Components/CheckBox.h"
#include "Components/ComboBoxString.h"
#include "Components/EditableTextBox.h"
#include "Components/HorizontalBox.h"
#include "Components/HorizontalBoxSlot.h"
#include "Components/Image.h"
#include "Components/ScrollBox.h"
#include "Components/SizeBox.h"
#include "Components/SizeBoxSlot.h"
#include "GameFramework/GameUserSettings.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformProcess.h"
#include "Misc/CommandLine.h"
#include "Misc/FileHelper.h"
#include "Misc/Parse.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Components/TextBlock.h"
#include "Components/VerticalBox.h"
#include "Components/VerticalBoxSlot.h"
#include "Components/WrapBox.h"
#include "Engine/World.h"
#include "Engine/Texture2D.h"
#include "Fonts/SlateFontInfo.h"
#include "Brushes/SlateNoResource.h"
#include "Brushes/SlateColorBrush.h"
#include "Brushes/SlateRoundedBoxBrush.h"
#include "Styling/CoreStyle.h"
#include "Widgets/SWindow.h"
#include "GameFramework/PlayerController.h"
#include "Kismet/GameplayStatics.h"
#include "Misc/Paths.h"
#include "ShaderCodeLibrary.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonSerializer.h"

namespace
{
const TCHAR* MatchMap = TEXT("/Game/Recovered/DangerousCrossing/Arena_DangerousCrossing_Reconstructed");
const TCHAR* MatchMode = TEXT("/Script/TribesRecovered.RecoveredCTFBotGameMode");
const TCHAR* ArmorNames[] = {TEXT("LIGHT ARMOR"), TEXT("MEDIUM ARMOR"), TEXT("HEAVY ARMOR")};
const TCHAR* ArmorClassLabels[] = {TEXT("Light"), TEXT("Medium"), TEXT("Heavy")};
constexpr int32 PlayPage = 7;
const TCHAR* StarterSections[] = {
    nullptr, TEXT("armor"), TEXT("about"), TEXT("stats"), TEXT("maps"), TEXT("public"), TEXT("settings"),
};

const FLinearColor MenuIvory(1.f, .91f, .81f);
const FLinearColor MenuHighlight(1.f, .68f, .45f);
const FLinearColor CommsGold(1.f, .68f, .29f);
const FLinearColor PlayPanelColor = FLinearColor::FromSRGBColor(FColor(31, 27, 30, 236));
const FLinearColor PlayFieldColor = FLinearColor::FromSRGBColor(FColor(53, 44, 46));
const FLinearColor PlayLineColor = FLinearColor::FromSRGBColor(FColor(129, 100, 90, 159));
const FLinearColor PlayMuted = FLinearColor::FromSRGBColor(FColor(214, 195, 186));
const FLinearColor PlayAccent = FLinearColor::FromSRGBColor(FColor(239, 170, 113));
const FLinearColor PlayInk = FLinearColor::FromSRGBColor(FColor(35, 23, 19));
const FLinearColor TableSurface = FLinearColor::FromSRGBColor(FColor(25, 22, 26, 248));
constexpr int32 IgnitionFrameCount = 36;
constexpr int32 IgnitionFramesPerRow = 4;
constexpr int32 IgnitionFrameRate = 30;
const FIntPoint IgnitionFrameSize(480, 144);

void AddTextShadow(UTextBlock& Label)
{
    Label.SetShadowColorAndOpacity(FLinearColor(.012f, .007f, .004f, .98f));
    Label.SetShadowOffset(FVector2D(0.f, 2.f));
}

FSlateBrush Sprite(UTexture2D& Atlas, const FIntRect& Rect)
{
    FSlateBrush Brush;
    Brush.DrawAs = ESlateBrushDrawType::Image;
    Brush.ImageType = ESlateBrushImageType::FullColor;
    Brush.SetResourceObject(&Atlas);
    Brush.SetImageSize(FVector2D(Rect.Width(), Rect.Height()));
    // Runtime size can report the placeholder dimensions during editor texture compilation.
    const FVector2f Dimensions(Atlas.GetImportedSize());
    Brush.SetUVRegion(FBox2f(FVector2f(Rect.Min) / Dimensions, FVector2f(Rect.Max) / Dimensions));
    return Brush;
}

void FillCanvas(UCanvasPanelSlot& Slot)
{
    Slot.SetAnchors(FAnchors(0.f, 0.f, 1.f, 1.f));
    Slot.SetOffsets(FMargin(0.f));
}

UTextBlock* AddText(UWidgetTree* Tree, UVerticalBox* Box, const FText& Text, int32 Size, const FLinearColor& Color)
{
    UTextBlock* Label = Tree->ConstructWidget<UTextBlock>(UTextBlock::StaticClass());
    Label->SetText(Text);
    FSlateFontInfo Font = Label->GetFont();
    Font.Size = Size;
    Label->SetFont(Font);
    Label->SetColorAndOpacity(Color);
    UVerticalBoxSlot* Slot = Box->AddChildToVerticalBox(Label);
    Slot->SetPadding(FMargin(0.0f, 5.0f));
    return Label;
}

void AddRule(UWidgetTree* Tree, UVerticalBox* Box, const FMargin& Padding)
{
    USizeBox* Rule = Tree->ConstructWidget<USizeBox>();
    Rule->SetHeightOverride(1.f);
    Rule->SetVisibility(ESlateVisibility::HitTestInvisible);
    UBorder* Fill = Tree->ConstructWidget<UBorder>();
    Fill->SetBrushColor(PlayLineColor.CopyWithNewOpacity(.40f));
    Rule->SetContent(Fill);
    Box->AddChildToVerticalBox(Rule)->SetPadding(Padding);
}

UButton* AddButton(UWidgetTree* Tree, UVerticalBox* Box, const FText& Text, bool bPrimary = false)
{
    UButton* Button = Tree->ConstructWidget<UButton>(UButton::StaticClass());
    const FLinearColor Fill = bPrimary ? FLinearColor(.21f, .065f, .026f) : FLinearColor(.063f, .038f, .028f);
    const FLinearColor Edge = bPrimary ? FLinearColor(.67f, .29f, .11f) : FLinearColor(.27f, .16f, .10f);
    FButtonStyle Style;
    Style
        .SetNormal(FSlateRoundedBoxBrush(Fill, 3.f, Edge, 1.f))
        .SetHovered(FSlateRoundedBoxBrush(FLinearColor(.28f, .105f, .047f), 3.f, MenuHighlight, 1.f))
        .SetPressed(FSlateRoundedBoxBrush(FLinearColor(.15f, .043f, .018f), 3.f, MenuHighlight, 1.f))
        .SetDisabled(FSlateRoundedBoxBrush(FLinearColor(.022f, .021f, .022f), 3.f))
        .SetNormalPadding(FMargin(14.f, 3.f))
        .SetPressedPadding(FMargin(15.f, 4.f, 13.f, 2.f));
    Button->SetStyle(Style);

    USizeBox* Height = Tree->ConstructWidget<USizeBox>(USizeBox::StaticClass());
    Height->SetMinDesiredHeight(38.f);
    UTextBlock* Label = Tree->ConstructWidget<UTextBlock>();
    Label->SetText(Text);
    Label->SetColorAndOpacity(MenuIvory);
    Label->SetFont(FCoreStyle::GetDefaultFontStyle(TEXT("Bold"), 17.f));
    Height->SetContent(Label);
    CastChecked<USizeBoxSlot>(Label->Slot)->SetVerticalAlignment(VAlign_Center);
    UButtonSlot* ContentSlot = CastChecked<UButtonSlot>(Button->AddChild(Height));
    ContentSlot->SetHorizontalAlignment(HAlign_Fill);
    ContentSlot->SetVerticalAlignment(VAlign_Center);
    ContentSlot->SetPadding(FMargin(0.f));
    Box->AddChildToVerticalBox(Button)->SetPadding(FMargin(0.f, 4.f, 0.f, 3.f));
    return Button;
}

UEditableTextBox* MakeHostAddress(UWidgetTree* Tree)
{
    UEditableTextBox* Address = Tree->ConstructWidget<UEditableTextBox>();
    Address->SetHintText(FText::FromString(TEXT("Local host address")));
    FEditableTextBoxStyle Input = Address->GetWidgetStyle();
    const FLinearColor Fill = TableSurface;
    const FSlateRoundedBoxBrush Idle(Fill, 6.f, PlayLineColor, 1.f);
    Input.SetFont(FCoreStyle::GetDefaultFontStyle(TEXT("Regular"), 17.f))
        .SetPadding(FMargin(14.f, 8.f))
        .SetBackgroundImageNormal(Idle)
        .SetBackgroundImageHovered(Idle)
        .SetBackgroundImageFocused(FSlateRoundedBoxBrush(Fill, 6.f, PlayAccent, 1.f))
        .SetFocusedForegroundColor(MenuIvory);
    Address->SetWidgetStyle(Input);
    Address->SetForegroundColor(MenuIvory);
    return Address;
}

UTextBlock* PlayLabel(UWidgetTree& Tree, const TCHAR* Text, float Size, bool bBold = false)
{
    UTextBlock* Label = Tree.ConstructWidget<UTextBlock>();
    Label->SetText(FText::FromString(Text));
    FSlateFontInfo Font = FCoreStyle::GetDefaultFontStyle(bBold ? TEXT("Bold") : TEXT("Regular"), Size);
    if (Size >= 25.f) Font.LetterSpacing = -24;
    Label->SetFont(Font);
    Label->SetColorAndOpacity(MenuIvory);
    return Label;
}

UBorder* PlaySurface(UWidgetTree& Tree, const FLinearColor& Color, const FMargin& Padding)
{
    UBorder* Surface = Tree.ConstructWidget<UBorder>();
    Surface->SetBrush(FSlateRoundedBoxBrush(Color, 11.f, PlayLineColor, 1.f));
    Surface->SetPadding(Padding);
    return Surface;
}

UButton* StarterAction(UWidgetTree& Tree, const TCHAR* Text, bool bPrimary = false, bool bEnabled = false)
{
    UButton* Button = Tree.ConstructWidget<UButton>();
    const FLinearColor ButtonColor = bPrimary ? PlayAccent : PlayFieldColor;
    const FLinearColor DisabledColor = bPrimary
        ? FLinearColor::FromSRGBColor(FColor(103, 69, 55)) : FLinearColor::FromSRGBColor(FColor(50, 43, 47));
    const FLinearColor Edge = bPrimary ? PlayAccent : PlayLineColor;
    FButtonStyle Style;
    Style.SetNormal(FSlateRoundedBoxBrush(ButtonColor, 6.f, Edge, 1.f))
        .SetHovered(FSlateRoundedBoxBrush(FMath::Lerp(ButtonColor, FLinearColor::White, .12f), 6.f, MenuHighlight, 1.f))
        .SetPressed(FSlateRoundedBoxBrush(ButtonColor * .88f, 6.f, MenuHighlight, 1.f))
        .SetDisabled(FSlateRoundedBoxBrush(DisabledColor, 6.f))
        .SetNormalPadding(FMargin(14.f, 8.f))
        .SetPressedPadding(FMargin(14.f, 9.f, 14.f, 7.f));
    Button->SetStyle(Style);
    UTextBlock* Label = PlayLabel(Tree, Text, 14.f, true);
    Label->SetColorAndOpacity(bEnabled && bPrimary ? PlayInk : MenuIvory);
    Button->AddChild(Label);
    Button->SetIsEnabled(bEnabled);
    return Button;
}

UComboBoxString* StarterCombo(UWidgetTree& Tree, const TCHAR* Text, bool bEnabled = false)
{
    UComboBoxString* Combo = Tree.ConstructWidget<UComboBoxString>();
    const FSlateRoundedBoxBrush Brush(TableSurface, 6.f, PlayLineColor, 1.f);
    FButtonStyle Button;
    Button.SetNormal(Brush).SetDisabled(Brush).SetNormalPadding(FMargin(10.f, 5.f))
        .SetHovered(FSlateRoundedBoxBrush(PlayFieldColor, 6.f, PlayAccent, 1.f));
    FComboBoxStyle Style = Combo->GetWidgetStyle();
    Style.ComboButtonStyle.SetButtonStyle(Button).SetContentPadding(FMargin(8.f, 6.f));
    Combo->SetWidgetStyle(Style);
    Combo->AddOption(Text);
    Combo->SetSelectedIndex(0);
    Combo->SetIsEnabled(bEnabled);
    return Combo;
}

UEditableTextBox* PlayUnavailableField(UWidgetTree& Tree, const TCHAR* Hint)
{
    UEditableTextBox* Field = Tree.ConstructWidget<UEditableTextBox>();
    FEditableTextBoxStyle Style = Field->GetWidgetStyle();
    const FSlateRoundedBoxBrush Brush(TableSurface, 6.f, PlayLineColor, 1.f);
    Style.SetBackgroundImageNormal(Brush)
        .SetBackgroundImageReadOnly(Brush)
        .SetPadding(FMargin(12.f, 8.f))
        .SetFont(FCoreStyle::GetDefaultFontStyle(TEXT("Regular"), 15.f))
        .SetReadOnlyForegroundColor(PlayMuted);
    Field->SetWidgetStyle(Style);
    Field->SetHintText(FText::FromString(Hint));
    Field->SetIsReadOnly(true);
    Field->SetIsEnabled(false);
    return Field;
}

struct FPlayColumn
{
    const TCHAR* Label;
    float Width;
};

UWidget* PlayEmptyTable(UWidgetTree& Tree, TConstArrayView<FPlayColumn> Columns,
    const TCHAR* EmptyText = nullptr, float MinimumBodyHeight = 48.f)
{
    UBorder* Frame = PlaySurface(Tree, TableSurface, FMargin(1.f));
    UVerticalBox* Table = Tree.ConstructWidget<UVerticalBox>();
    Frame->SetContent(Table);
    UBorder* HeaderSurface = Tree.ConstructWidget<UBorder>();
    HeaderSurface->SetBrush(FSlateRoundedBoxBrush(PlayFieldColor, FVector4(10.f, 10.f, 0.f, 0.f)));
    HeaderSurface->SetPadding(FMargin(8.f, 8.f));
    Table->AddChildToVerticalBox(HeaderSurface);
    UHorizontalBox* Header = Tree.ConstructWidget<UHorizontalBox>();
    HeaderSurface->SetContent(Header);
    for (const FPlayColumn& Column : Columns)
    {
        UTextBlock* Label = PlayLabel(Tree, Column.Label, 14.f, true);
        Label->SetJustification(ETextJustify::Center);
        Label->SetAutoWrapText(true);
        FSlateChildSize Size(ESlateSizeRule::Fill);
        Size.Value = Column.Width;
        UHorizontalBoxSlot* Cell = Header->AddChildToHorizontalBox(Label);
        Cell->SetSize(Size);
        Cell->SetPadding(FMargin(3.f, 0.f));
    }
    USizeBox* Body = Tree.ConstructWidget<USizeBox>();
    Body->SetMinDesiredHeight(MinimumBodyHeight);
    if (EmptyText)
    {
        UTextBlock* Status = PlayLabel(Tree, EmptyText, 15.f);
        Status->SetColorAndOpacity(PlayMuted);
        Status->SetAutoWrapText(true);
        Status->SetJustification(ETextJustify::Center);
        Body->SetContent(Status);
        USizeBoxSlot* Content = CastChecked<USizeBoxSlot>(Status->Slot);
        Content->SetPadding(FMargin(10.f, 8.f));
        Content->SetVerticalAlignment(VAlign_Center);
    }
    Table->AddChildToVerticalBox(Body);
    return Frame;
}

URecoveredGameInstance* GetSettings(UObject* Owner)
{
    return Owner && Owner->GetWorld() ? Cast<URecoveredGameInstance>(Owner->GetWorld()->GetGameInstance()) : nullptr;
}

EWindowMode::Type GetDisplayMode()
{
    if (GEngine && GEngine->GameViewport)
    {
        const TSharedPtr<SWindow> Window = GEngine->GameViewport->GetWindow();
        if (Window && Window->GetNativeWindow()) return Window->GetWindowMode();
    }
    const UGameUserSettings* Settings = GEngine ? GEngine->GetGameUserSettings() : nullptr;
    return Settings ? Settings->GetFullscreenMode() : EWindowMode::Windowed;
}

FText DisplayModeText(EWindowMode::Type Mode)
{
    return FText::FromString(Mode == EWindowMode::Windowed ? TEXT("Windowed") : TEXT("Fullscreen"));
}
}

void URecoveredFrontEndWidget::NativeOnInitialized()
{
    Super::NativeOnInitialized();
    BuildWidgetTree();
}

UButton* URecoveredFrontEndWidget::AddMenuButton(UVerticalBox* Box, const FText& Text, bool bPrimary)
{
    UButton* Button = WidgetTree->ConstructWidget<UButton>(UButton::StaticClass());
    const FSlateNoResource Blank;
    FButtonStyle Style;
    Style.SetNormal(Blank).SetHovered(Blank).SetPressed(Blank).SetDisabled(Blank)
        .SetNormalPadding(FMargin(0.f)).SetPressedPadding(FMargin(0.f));
    Button->SetStyle(Style);
    Button->SetRenderTransformPivot(FVector2D(.5f, .5f));

    USizeBox* Size = WidgetTree->ConstructWidget<USizeBox>(USizeBox::StaticClass());
    Size->SetHeightOverride(bPrimary ? 125.f : 52.f);
    UCanvasPanel* Face = WidgetTree->ConstructWidget<UCanvasPanel>(UCanvasPanel::StaticClass());
    Face->SetVisibility(ESlateVisibility::HitTestInvisible);
    Size->SetContent(Face);
    UButtonSlot* Content = CastChecked<UButtonSlot>(Button->AddChild(Size));
    Content->SetHorizontalAlignment(HAlign_Fill);
    Content->SetVerticalAlignment(VAlign_Fill);
    Content->SetPadding(FMargin(0.f));

    if (bPrimary)
    {
        if (UTexture2D* Plate = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Phoenix/Theme/PhoenixPlayPlate.PhoenixPlayPlate")))
        {
            PlayPlate = WidgetTree->ConstructWidget<UImage>();
            PlayPlate->SetBrushFromTexture(Plate);
            FillCanvas(*Face->AddChildToCanvas(PlayPlate));
        }
    }

    UTextBlock* Label = WidgetTree->ConstructWidget<UTextBlock>(UTextBlock::StaticClass());
    Label->SetText(Text);
    Label->SetColorAndOpacity(MenuIvory);
    AddTextShadow(*Label);
    Label->SetFont(FCoreStyle::GetDefaultFontStyle(bPrimary ? TEXT("BlackItalic") : TEXT("Bold"),
        bPrimary ? 59.f : 24.f));
    UCanvasPanelSlot* LabelSlot = Face->AddChildToCanvas(Label);
    LabelSlot->SetAnchors(FAnchors(bPrimary ? .136f : .045f, .5f, .985f, .5f));
    LabelSlot->SetOffsets(FMargin(0.f, bPrimary ? -4.f : 0.f, 0.f, bPrimary ? 84.f : 34.f));
    LabelSlot->SetAlignment(FVector2D(0.f, .5f));

    if (bPrimary && IgnitionAtlas)
    {
        PlayIgnition = WidgetTree->ConstructWidget<UImage>();
        PlayIgnition->SetRenderOpacity(0.f);
        FillCanvas(*Face->AddChildToCanvas(PlayIgnition));
    }
    const float RailY = bPrimary ? .86f : .89f;
    auto AddTrace = [&](float Left, float Right, float Height, const FLinearColor& Tint)
    {
        UImage* Image = WidgetTree->ConstructWidget<UImage>();
        Image->SetBrush(FSlateColorBrush(FLinearColor::White));
        Image->SetColorAndOpacity(Tint);
        UCanvasPanelSlot* Slot = Face->AddChildToCanvas(Image);
        Slot->SetAnchors(FAnchors(Left, RailY, Right, RailY));
        Slot->SetOffsets(FMargin(0.f, 0.f, 0.f, Height));
        return Image;
    };
    UImage* Rail = AddTrace(.045f, .94f, 1.4f, CommsGold.CopyWithNewOpacity(.17f));
    UImage* Pulse = AddTrace(.045f, .165f, 2.5f, CommsGold.CopyWithNewOpacity(0.f));
    Box->AddChildToVerticalBox(Button)->SetPadding(FMargin(0.f, 0.f, 0.f, bPrimary ? 9.f : 5.f));
    MenuButtons.Add({Button, Label, Rail, Pulse});
    return Button;
}

void URecoveredFrontEndWidget::NativeTick(const FGeometry& Geometry, float DeltaSeconds)
{
    Super::NativeTick(Geometry, DeltaSeconds);
    if (!StarterPanelPath.IsEmpty() && (PanelStatusDelay -= DeltaSeconds) <= 0.f)
    {
        PanelStatusDelay = .5f;
        FString Status;
        if (PanelStatus && FFileHelper::LoadFileToString(Status, *FPaths::Combine(FPaths::GetPath(StarterPanelPath),
            TEXT("panel-status.txt"))))
        {
            PanelStatus->SetText(FText::FromString(Status));
        }
        if (ActivePage == PlayPage) RefreshFieldComms();
    }
    for (FMenuButtonMotion& Motion : MenuButtons)
    {
        UButton* Button = Motion.Button.Get();
        UTextBlock* Label = Motion.Label.Get();
        if (!Button || !Label) continue;
        const bool bHovered = Button->IsHovered();
        const bool bFocused = Button->HasKeyboardFocus();
        const bool bPressed = Button->IsPressed();
        const bool bHighlighted = bHovered || bFocused;
        const bool bSelected = (ActivePage == PlayPage && Button == PlayActionButton) ||
            (ActivePage > 0 && PageNavigation.IsValidIndex(ActivePage) && Button == PageNavigation[ActivePage]);
        if ((bHighlighted && !Motion.bFocused) || (bPressed && !Motion.bPressed)) Motion.Elapsed = 0.f;
        Motion.bFocused = bHighlighted;
        Motion.bPressed = bPressed;
        Motion.Highlight = FMath::FInterpTo(Motion.Highlight, bHighlighted ? 1.f : 0.f, DeltaSeconds, 12.f);
        Label->SetColorAndOpacity(FMath::Lerp(MenuIvory, CommsGold, bSelected ? .58f : Motion.Highlight * .65f));
        if (UImage* Rail = Motion.Rail.Get())
        {
            Rail->SetColorAndOpacity(CommsGold.CopyWithNewOpacity(bSelected ? .63f : .16f + Motion.Highlight * .35f));
        }
        if (UImage* Pulse = Motion.Pulse.Get())
        {
            const float Sweep = FMath::Clamp(Motion.Elapsed / .36f, 0.f, 1.f);
            const float Width = Button->GetCachedGeometry().GetLocalSize().X;
            Pulse->SetRenderTranslation(FVector2D(Width * .77f * Sweep, 0.f));
            Pulse->SetColorAndOpacity(CommsGold.CopyWithNewOpacity((1.f - Sweep) * .95f));
        }
        Motion.Elapsed += DeltaSeconds;

        if (Button == PlayActionButton)
        {
            if ((bHovered && !bPlayHovered) || (bFocused && !bPlayFocused)) IgnitionTime = 0.f;
            bPlayHovered = bHovered;
            bPlayFocused = bFocused;
            if (PlayPlate)
            {
                const float Brightness = Button->IsPressed() ? .85f : FMath::Lerp(1.f, 1.28f, Motion.Highlight);
                PlayPlate->SetColorAndOpacity(FLinearColor(Brightness, Brightness, Brightness));
            }
        }
    }

    if (!PlayIgnition) return;
    const int32 Frame = FMath::FloorToInt(IgnitionTime * IgnitionFrameRate);
    if (Frame < IgnitionFrameCount)
    {
        if (IgnitionFrame != Frame)
        {
            const FIntPoint Cell(Frame % IgnitionFramesPerRow, Frame / IgnitionFramesPerRow);
            const FIntPoint Origin(Cell.X * IgnitionFrameSize.X, Cell.Y * IgnitionFrameSize.Y);
            PlayIgnition->SetBrush(Sprite(*IgnitionAtlas, FIntRect(Origin, Origin + IgnitionFrameSize)));
            PlayIgnition->SetRenderOpacity(1.f);
            IgnitionFrame = Frame;
        }
        IgnitionTime += DeltaSeconds;
    }
    else if (IgnitionFrame != INDEX_NONE)
    {
        PlayIgnition->SetRenderOpacity(0.f);
        IgnitionFrame = INDEX_NONE;
    }
}

void URecoveredFrontEndWidget::BuildWidgetTree()
{
    if (!WidgetTree || WidgetTree->RootWidget) return;
    SetIsFocusable(true);
    UCanvasPanel* Canvas = WidgetTree->ConstructWidget<UCanvasPanel>(UCanvasPanel::StaticClass());
    WidgetTree->RootWidget = Canvas;
    FParse::Value(FCommandLine::Get(), TEXT("PhoenixStarterHandoff="), StarterHandoffPath);
    FParse::Value(FCommandLine::Get(), TEXT("PhoenixStarterPanels="), StarterPanelPath);

    IgnitionAtlas = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Phoenix/Theme/PhoenixPlayIgnition.PhoenixPlayIgnition"));

    UPhoenixEmberOverlay* Embers = WidgetTree->ConstructWidget<UPhoenixEmberOverlay>();
    Embers->SetVisibility(ESlateVisibility::HitTestInvisible);
    Embers->ForceVolatile(true);
    FillCanvas(*Canvas->AddChildToCanvas(Embers));

    UBorder* Menu = WidgetTree->ConstructWidget<UBorder>(UBorder::StaticClass());
    Menu->SetBrush(FSlateNoResource());
    Menu->SetPadding(FMargin(0.f));
    MenuSlot = Canvas->AddChildToCanvas(Menu);
    MenuSlot->SetAnchors(FAnchors(.035f, .044f, .211f, .89f));
    MenuSlot->SetOffsets(FMargin(0.f));
    MenuSlot->SetZOrder(10);

    UScrollBox* Scroll = WidgetTree->ConstructWidget<UScrollBox>(UScrollBox::StaticClass());
    Scroll->SetAlwaysShowScrollbar(false);
    Menu->SetContent(Scroll);
    UVerticalBox* Main = WidgetTree->ConstructWidget<UVerticalBox>(UVerticalBox::StaticClass());
    Scroll->AddChild(Main);
    const FLinearColor Ivory(.98f, .90f, .78f, 1.f);
    const FLinearColor Ember(1.f, .69f, .46f, 1.f);
    UTexture2D* Emblem = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Phoenix/PhoenixRising.PhoenixRising"));
    if (Emblem)
    {
        UImage* Logo = WidgetTree->ConstructWidget<UImage>(UImage::StaticClass());
        Logo->SetBrushFromTexture(Emblem);
        Logo->SetVisibility(ESlateVisibility::HitTestInvisible);
        USizeBox* LogoSize = WidgetTree->ConstructWidget<USizeBox>(USizeBox::StaticClass());
        LogoSize->SetWidthOverride(140.f);
        LogoSize->SetHeightOverride(140.f);
        LogoSize->SetContent(Logo);
        UVerticalBoxSlot* LogoSlot = Main->AddChildToVerticalBox(LogoSize);
        LogoSlot->SetHorizontalAlignment(HAlign_Left);
        LogoSlot->SetPadding(FMargin(7.f, 0.f, 0.f, 13.f));
    }
    else
    {
        AddText(WidgetTree, Main, FText::FromString(TEXT("PHOENIX RISING")), 24, Ivory);
    }

    HomeLinks = WidgetTree->ConstructWidget<UVerticalBox>();
    Main->AddChildToVerticalBox(HomeLinks);
    PageNavigation.SetNum(7);
    PlayActionButton = AddMenuButton(HomeLinks, FText::FromString(TEXT("PLAY")), true);
    PlayActionButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowPlayClicked);
    PageNavigation[4] = AddMenuButton(HomeLinks, FText::FromString(TEXT("Maps")));
    PageNavigation[4]->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowMapsClicked);
    PageNavigation[2] = AddMenuButton(HomeLinks, FText::FromString(TEXT("About this launcher")));
    PageNavigation[2]->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowAboutClicked);
    PageNavigation[5] = AddMenuButton(HomeLinks, FText::FromString(TEXT("Public CTF")));
    PageNavigation[5]->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowPublicClicked);
    PageNavigation[3] = AddMenuButton(HomeLinks, FText::FromString(TEXT("Stats")));
    PageNavigation[3]->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowAchievementsClicked);
    PageNavigation[1] = AddMenuButton(HomeLinks, FText::FromString(TEXT("Armor")));
    PageNavigation[1]->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowLoadoutsClicked);
    PageNavigation[6] = AddMenuButton(HomeLinks, FText::FromString(TEXT("Settings")));
    PageNavigation[6]->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowSettingsClicked);
    ExitButton = AddMenuButton(HomeLinks, FText::FromString(TEXT("Exit")));
    ExitButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ExitLauncher);

    SectionDashboard = WidgetTree->ConstructWidget<UScrollBox>();
    SectionDashboard->SetAlwaysShowScrollbar(false);
    SectionSlot = Canvas->AddChildToCanvas(SectionDashboard);
    SectionSlot->SetOffsets(FMargin(0.f));
    SectionSlot->SetZOrder(10);
    PageContent = WidgetTree->ConstructWidget<UVerticalBox>();
    SectionDashboard->AddChild(PageContent);
    BuildPlayDashboard(*Canvas);
    BuildFieldComms(*Canvas);
    const bool bRollercoaster = GetWorld() && GetWorld()->GetMapName().EndsWith(TEXT("Arena_Rollercoaster_2026_P"));
    StatusText = WidgetTree->ConstructWidget<UTextBlock>();
    StatusText->SetText(FText::FromString(bRollercoaster ? TEXT("ROLLERCOASTER (2026)") : TEXT("Local Unreal preview")));
    StatusText->SetColorAndOpacity(Ivory);
    FSlateFontInfo StatusFont = StatusText->GetFont();
    StatusFont.Size = 15;
    StatusFont.TypefaceFontName = TEXT("Bold");
    StatusText->SetFont(StatusFont);
    AddTextShadow(*StatusText);
    StatusText->SetVisibility(ESlateVisibility::HitTestInvisible);
    UCanvasPanelSlot* StatusSlot = Canvas->AddChildToCanvas(StatusText);
    StatusSlot->SetAnchors(FAnchors(.055f, .956f));
    StatusSlot->SetAlignment(FVector2D(0.f, 1.f));
    StatusSlot->SetAutoSize(true);
    StatusSlot->SetPosition(FVector2D::ZeroVector);
    StatusSlot->SetZOrder(10);

    for (int32 Class = 0; Class < PhoenixArmorClassCount; ++Class)
    {
        const float X = static_cast<float>(PhoenixArmorScreenX[Class]);
        UVerticalBox* Labels = WidgetTree->ConstructWidget<UVerticalBox>();
        LineupLabels.Add(Labels);
        Labels->SetVisibility(ESlateVisibility::HitTestInvisible);
        UCanvasPanelSlot* CaptionSlot = Canvas->AddChildToCanvas(Labels);
        CaptionSlot->SetAnchors(FAnchors(X - .076f, .886f, X + .076f, .99f));
        CaptionSlot->SetOffsets(FMargin(0.f));
        CaptionSlot->SetZOrder(10);
        UTextBlock* Title = AddText(WidgetTree, Labels, FText::FromString(ArmorNames[Class]), 12, Ember);
        AddTextShadow(*Title);
        Title->SetJustification(ETextJustify::Center);
        CastChecked<UVerticalBoxSlot>(Title->Slot)->SetPadding(FMargin(0.f, 0.f, 0.f, 3.f));
        UTextBlock* Suit = AddText(WidgetTree, Labels, FText::GetEmpty(), 18, Ivory);
        Suit->SetFont(FCoreStyle::GetDefaultFontStyle(TEXT("Bold"), 18.f));
        AddTextShadow(*Suit);
        Suit->SetJustification(ETextJustify::Center);
        Suit->SetAutoWrapText(true);
        CastChecked<UVerticalBoxSlot>(Suit->Slot)->SetPadding(FMargin(0.f));
        ShowcaseLabels.Add(Suit);
        UTextBlock* Weapon = AddText(WidgetTree, Labels, FText::GetEmpty(), 14, Ivory);
        AddTextShadow(*Weapon);
        Weapon->SetJustification(ETextJustify::Center);
        Weapon->SetAutoWrapText(true);
        CastChecked<UVerticalBoxSlot>(Weapon->Slot)->SetPadding(FMargin(0.f, 4.f, 0.f, 0.f));
        WeaponLabels.Add(Weapon);
    }
    ShowPage(0);
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_OPEN_MENU_APPLIED buttons=%d blender_plate=%d blender_ignition=%d"),
        MenuButtons.Num(), PlayPlate != nullptr, PlayIgnition != nullptr);
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_NATIVE_MENU_READY"));
}

void URecoveredFrontEndWidget::BuildPlayDashboard(UCanvasPanel& Canvas)
{
    UWidgetTree& Tree = *WidgetTree;
    const bool bStarterAvailable = !StarterHandoffPath.IsEmpty();
    PlayDashboard = Tree.ConstructWidget<UScrollBox>();
    PlayDashboard->SetAlwaysShowScrollbar(false);
    UCanvasPanelSlot* DashboardSlot = Canvas.AddChildToCanvas(PlayDashboard);
    DashboardSlot->SetAnchors(FAnchors(.185f, .043f, .974f, .88f));
    DashboardSlot->SetOffsets(FMargin(0.f));
    DashboardSlot->SetZOrder(10);

    UVerticalBox* Layout = Tree.ConstructWidget<UVerticalBox>();
    PlayDashboard->AddChild(Layout);
    auto AddHeading = [&](UVerticalBox* Box, const TCHAR* Text, float Size)
    {
        Box->AddChildToVerticalBox(PlayLabel(Tree, Text, Size, true))->SetPadding(FMargin(0.f, 0.f, 0.f, 7.f));
    };
    auto AddInline = [&](UHorizontalBox* Row, UWidget* Widget, bool bFill = false)
    {
        UHorizontalBoxSlot* Cell = Row->AddChildToHorizontalBox(Widget);
        Cell->SetVerticalAlignment(VAlign_Center);
        Cell->SetPadding(FMargin(0.f, 0.f, 7.f, 0.f));
        if (bFill) Cell->SetSize(FSlateChildSize(ESlateSizeRule::Fill));
    };

    UHorizontalBox* Header = Tree.ConstructWidget<UHorizontalBox>();
    Layout->AddChildToVerticalBox(Header)->SetPadding(FMargin(0.f, 0.f, 0.f, 9.f));
    UTextBlock* Title = PlayLabel(Tree, TEXT("Play"), 35.f, true);
    AddTextShadow(*Title);
    AddInline(Header, Title, true);
    RankedStarterButton = StarterAction(Tree, TEXT("Ranked PUG 7v7"), false, bStarterAvailable);
    RankedStarterButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenRankedStarter);
    AddInline(Header, RankedStarterButton);

    UBorder* ServerBar = PlaySurface(Tree, PlayPanelColor, FMargin(12.f, 9.f));
    Layout->AddChildToVerticalBox(ServerBar)->SetPadding(FMargin(0.f, 0.f, 0.f, 9.f));
    UVerticalBox* ServerControls = Tree.ConstructWidget<UVerticalBox>();
    ServerBar->SetContent(ServerControls);
    UHorizontalBox* ServerRow = Tree.ConstructWidget<UHorizontalBox>();
    ServerControls->AddChildToVerticalBox(ServerRow);
    AddInline(ServerRow, PlayLabel(Tree, TEXT("Server"), 15.f, true));
    AddInline(ServerRow, StarterCombo(Tree, bStarterAvailable ?
        TEXT("GameServer01 (test)") : TEXT("No community server connected")), true);
    GameServerButton = StarterAction(Tree, bStarterAvailable ? TEXT("Open Play in Starter") : TEXT("Connect"),
        bStarterAvailable, bStarterAvailable);
    GameServerButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenGameServerStarter);
    AddInline(ServerRow, GameServerButton);
    AddInline(ServerRow, StarterAction(Tree, TEXT("Refresh servers")));
    GameServerStatus = PlayLabel(Tree, bStarterAvailable ?
        TEXT("Opens the live lobby and match controls in Windows Dev Starter.") :
        TEXT("Connect through Starter to use community matches, lobby codes, and Ranked PUG."), 14.f);
    GameServerStatus->SetAutoWrapText(true);
    GameServerStatus->SetColorAndOpacity(PlayMuted);
    ServerControls->AddChildToVerticalBox(GameServerStatus)->SetPadding(FMargin(0.f, 5.f, 0.f, 3.f));

    UHorizontalBox* Columns = Tree.ConstructWidget<UHorizontalBox>();
    Layout->AddChildToVerticalBox(Columns);
    auto AddColumn = [&](float Weight, float RightPadding)
    {
        UBorder* Card = PlaySurface(Tree, PlayPanelColor, FMargin(13.f, 10.f));
        UHorizontalBoxSlot* Column = Columns->AddChildToHorizontalBox(Card);
        FSlateChildSize Size(ESlateSizeRule::Fill);
        Size.Value = Weight;
        Column->SetSize(Size);
        Column->SetPadding(FMargin(0.f, 0.f, RightPadding, 0.f));
        Column->SetVerticalAlignment(VAlign_Top);
        UVerticalBox* Content = Tree.ConstructWidget<UVerticalBox>();
        Card->SetContent(Content);
        return Content;
    };

    UVerticalBox* Matches = AddColumn(2.7f, 9.f);
    UHorizontalBox* MatchHeader = Tree.ConstructWidget<UHorizontalBox>();
    Matches->AddChildToVerticalBox(MatchHeader)->SetPadding(FMargin(0.f, 0.f, 0.f, 7.f));
    AddInline(MatchHeader, PlayLabel(Tree, TEXT("Live matches"), 24.f, true), true);
    AddInline(MatchHeader, StarterAction(Tree, TEXT("Refresh matches")));
    const FPlayColumn MatchColumns[] = {{TEXT("Match"), 1.f}, {TEXT("Map"), 1.35f}, {TEXT("Server"), 1.18f},
        {TEXT("Ping"), .67f}, {TEXT("Players"), .78f}, {TEXT("Spectators"), .95f}, {TEXT("Score / time"), 1.20f}};
    Matches->AddChildToVerticalBox(PlayEmptyTable(Tree, MatchColumns, bStarterAvailable ?
        TEXT("Open Play in Starter to see live matches.") :
        TEXT("Live matches are available in Dev Starter."), 68.f));
    UHorizontalBox* MatchActions = Tree.ConstructWidget<UHorizontalBox>();
    Matches->AddChildToVerticalBox(MatchActions)->SetPadding(FMargin(0.f, 6.f, 0.f, 0.f));
    AddInline(MatchActions, StarterCombo(Tree, TEXT("Auto Balance")));
    AddInline(MatchActions, StarterAction(Tree, TEXT("Join match"), true));
    AddInline(MatchActions, StarterAction(Tree, TEXT("Spectate")));
    AddInline(MatchActions, StarterAction(Tree, TEXT("Stop watching")));
    AddRule(&Tree, Matches, FMargin(0.f, 8.f, 0.f, 8.f));
    AddHeading(Matches, TEXT("Match roster"), 22.f);
    const FPlayColumn RosterColumns[] = {{TEXT("Children of The Phoenix"), 1.f}, {TEXT("Diamond Sword"), 1.f}};
    Matches->AddChildToVerticalBox(PlayEmptyTable(Tree, RosterColumns, TEXT("Select a match to see its assigned players.")));

    UVerticalBox* Setup = AddColumn(1.f, 0.f);
    AddHeading(Setup, TEXT("Player name"), 15.f);
    Setup->AddChildToVerticalBox(PlayUnavailableField(Tree, TEXT("Player name")));
    AddRule(&Tree, Setup, FMargin(0.f, 10.f, 0.f, 9.f));
    AddHeading(Setup, TEXT("Create lobby"), 21.f);
    AddHeading(Setup, TEXT("Starting map"), 14.f);
    Setup->AddChildToVerticalBox(StarterCombo(Tree, TEXT("Select a starting map")));
    UCheckBox* LockLobby = Tree.ConstructWidget<UCheckBox>();
    LockLobby->AddChild(PlayLabel(Tree, TEXT("Lock lobby after start"), 13.f));
    LockLobby->SetIsEnabled(false);
    Setup->AddChildToVerticalBox(LockLobby)->SetPadding(FMargin(0.f, 6.f, 0.f, 6.f));
    Setup->AddChildToVerticalBox(StarterAction(Tree, TEXT("Create lobby"), true));
    AddRule(&Tree, Setup, FMargin(0.f, 10.f, 0.f, 9.f));
    AddHeading(Setup, TEXT("Join by code"), 21.f);
    AddHeading(Setup, TEXT("Lobby code"), 14.f);
    UHorizontalBox* CodeRow = Tree.ConstructWidget<UHorizontalBox>();
    Setup->AddChildToVerticalBox(CodeRow)->SetPadding(FMargin(0.f, 0.f, 0.f, 6.f));
    AddInline(CodeRow, PlayUnavailableField(Tree, TEXT("Lobby code")), true);
    AddInline(CodeRow, StarterAction(Tree, TEXT("Paste")));
    Setup->AddChildToVerticalBox(StarterAction(Tree, TEXT("Join lobby")));
}

void URecoveredFrontEndWidget::BuildFieldComms(UCanvasPanel& Canvas)
{
    UWidgetTree& Tree = *WidgetTree;
    UBorder* Header = PlaySurface(Tree, FLinearColor(.035f, .039f, .052f, .62f), FMargin(16.f, 5.f));
    UCanvasPanelSlot* HeaderSlot = Canvas.AddChildToCanvas(Header);
    HeaderSlot->SetAnchors(FAnchors(.235f, .025f, .900f, .130f));
    HeaderSlot->SetOffsets(FMargin(0.f));
    HeaderSlot->SetZOrder(10);
    Header->SetVisibility(ESlateVisibility::Collapsed);
    CommsHeader = Header;

    UVerticalBox* Lines = Tree.ConstructWidget<UVerticalBox>();
    Header->SetContent(Lines);
    auto MakeAction = [&](const TCHAR* Title)
    {
        UButton* Button = StarterAction(Tree, Title, false, true);
        FButtonStyle Style = Button->GetStyle();
        const FLinearColor Ink(.035f, .029f, .024f, .43f);
        Style.SetNormal(FSlateRoundedBoxBrush(Ink, 2.f, CommsGold.CopyWithNewOpacity(.56f), 1.f))
            .SetHovered(FSlateRoundedBoxBrush(Ink.CopyWithNewOpacity(.69f), 2.f, CommsGold, 1.5f))
            .SetPressed(FSlateRoundedBoxBrush(Ink.CopyWithNewOpacity(.84f), 2.f, CommsGold, 1.5f));
        Button->SetStyle(Style);
        return Button;
    };
    auto AddCell = [&](UHorizontalBox* Row, UWidget* Widget, float Weight)
    {
        UHorizontalBoxSlot* Cell = Row->AddChildToHorizontalBox(Widget);
        FSlateChildSize Size(ESlateSizeRule::Fill);
        Size.Value = Weight;
        Cell->SetSize(Size);
        Cell->SetVerticalAlignment(VAlign_Center);
        Cell->SetPadding(FMargin(0.f, 2.f, 14.f, 2.f));
    };
    UHorizontalBox* Primary = Tree.ConstructWidget<UHorizontalBox>();
    Lines->AddChildToVerticalBox(Primary);
    CommsServer = PlayLabel(Tree, TEXT("Connecting to community server…"), 21.f, true);
    CommsServer->SetAutoWrapText(true);
    AddTextShadow(*CommsServer);
    AddCell(Primary, CommsServer, 1.15f);
    UButton* OpenMatches = MakeAction(TEXT("Live matches"));
    OpenMatches->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenLiveMatches);
    AddCell(Primary, OpenMatches, 1.f);
    AddRule(&Tree, Lines, FMargin(0.f, 4.f));
    UHorizontalBox* Secondary = Tree.ConstructWidget<UHorizontalBox>();
    Lines->AddChildToVerticalBox(Secondary);
    CommsMatch = PlayLabel(Tree, TEXT("Checking matches…"), 19.f, true);
    CommsMatch->SetAutoWrapText(true);
    AddTextShadow(*CommsMatch);
    AddCell(Secondary, CommsMatch, 1.15f);
    CommsRoster = PlayLabel(Tree, TEXT("Match roster"), 17.f);
    CommsRoster->SetAutoWrapText(true);
    AddTextShadow(*CommsRoster);
    AddCell(Secondary, CommsRoster, 1.f);

    UVerticalBox* Actions = Tree.ConstructWidget<UVerticalBox>();
    UCanvasPanelSlot* ActionSlot = Canvas.AddChildToCanvas(Actions);
    ActionSlot->SetAnchors(FAnchors(.236f, .691f, .391f, .872f));
    ActionSlot->SetOffsets(FMargin(0.f));
    ActionSlot->SetZOrder(10);
    Actions->SetVisibility(ESlateVisibility::Collapsed);
    CommsActions = Actions;
    UButton* Create = MakeAction(TEXT("Create lobby"));
    Create->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenCreateLobby);
    UButton* Join = MakeAction(TEXT("Join by code"));
    Join->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenJoinCode);
    UButton* Ranked = MakeAction(TEXT("Ranked PUG 7v7"));
    Ranked->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenRankedStarter);
    for (UButton* Action : {Create, Join, Ranked})
    {
        Actions->AddChildToVerticalBox(Action)->SetPadding(FMargin(0.f, 0.f, 0.f, 7.f));
    }
}

void URecoveredFrontEndWidget::RefreshFieldComms()
{
    const FString Path = FPaths::GetPath(StarterPanelPath) / TEXT("comms.json");
    FString Source;
    if (IFileManager::Get().FileSize(*Path) > 8192 || !FFileHelper::LoadFileToString(Source, *Path)) return;
    TSharedPtr<FJsonObject> Fields;
    if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Source), Fields) || !Fields) return;
    auto Update = [&](UTextBlock& Label, const TCHAR* Key)
    {
        FString Value;
        if (Fields->TryGetStringField(Key, Value))
        {
            Label.SetText(FText::FromString(Value.Left(96)));
        }
    };
    Update(*CommsServer, TEXT("server"));
    Update(*CommsMatch, TEXT("match"));
    Update(*CommsRoster, TEXT("roster"));
}

void URecoveredFrontEndWidget::NativeConstruct()
{
    Super::NativeConstruct();
    if (!StarterPanelPath.IsEmpty())
    {
        if (GEngine && GEngine->GetGameUserSettings())
        {
            UGameUserSettings* Settings = GEngine->GetGameUserSettings();
            Settings->SetFullscreenMode(EWindowMode::WindowedFullscreen);
            Settings->ApplyResolutionSettings(false);
        }
        PublishPanelPage();
    }
    if (APlayerController* PC = GetOwningPlayer())
    {
        PC->bShowMouseCursor = true;
        FInputModeUIOnly InputMode;
        InputMode.SetWidgetToFocus(PlayActionButton ? PlayActionButton->TakeWidget() : TakeWidget());
        PC->SetInputMode(InputMode);
    }
}

void URecoveredFrontEndWidget::ShowPage(int32 Page)
{
    const int32 PreviousPage = ActivePage;
    ActivePage = ActivePage == Page ? 0 : Page;
    const bool bHome = ActivePage == 0;
    const bool bPlay = ActivePage == PlayPage;
    const bool bDialog = ActivePage == 2 || ActivePage == 6;
    const bool bEmbedded = !StarterPanelPath.IsEmpty();
    FAnchors SectionBounds(bEmbedded ? .226f : .185f, .043f, .974f, .88f);
    if (bDialog)
    {
        SectionBounds = FAnchors(.285f, .06f, .735f, .89f);
    }
    else if (ActivePage == 1)
    {
        SectionBounds = bEmbedded ? FAnchors(.222f, .070f, .484f, .71f)
            : FAnchors(.185f, .043f, .41f, .88f);
    }
    else if (ActivePage == 4 || ActivePage == 5)
    {
        SectionBounds.Maximum.X = .85f;
    }
    SectionSlot->SetAnchors(SectionBounds);
    SectionDashboard->SetVisibility(!bHome && !bPlay ? ESlateVisibility::Visible : ESlateVisibility::Collapsed);
    PlayDashboard->SetVisibility(bPlay && !bEmbedded ? ESlateVisibility::Visible : ESlateVisibility::Collapsed);
    CommsHeader->SetVisibility(bPlay && bEmbedded ? ESlateVisibility::Visible : ESlateVisibility::Collapsed);
    CommsActions->SetVisibility(bPlay && bEmbedded ? ESlateVisibility::Visible : ESlateVisibility::Collapsed);
    SectionDashboard->ScrollToStart();
    RefreshPage();
    if (bEmbedded) PublishPanelPage();

    const int32 FocusPage = bHome ? PreviousPage : ActivePage;
    if (FocusPage == PlayPage && PlayActionButton) PlayActionButton->SetKeyboardFocus();
    else if (PageNavigation.IsValidIndex(FocusPage) && PageNavigation[FocusPage])
        PageNavigation[FocusPage]->SetKeyboardFocus();
}

void URecoveredFrontEndWidget::SetInspectionMode(bool bInspecting)
{
    for (UVerticalBox* Labels : LineupLabels)
    {
        Labels->SetVisibility(bInspecting ? ESlateVisibility::Collapsed : ESlateVisibility::HitTestInvisible);
    }
}

void URecoveredFrontEndWidget::RefreshShowcaseStatus()
{
    const ARecoveredFrontEndGameMode* MenuMode = GetWorld() ? Cast<ARecoveredFrontEndGameMode>(GetWorld()->GetAuthGameMode()) : nullptr;
    if (!MenuMode) return;
    for (int32 Class = 0; Class < ShowcaseLabels.Num(); ++Class)
    {
        ShowcaseLabels[Class]->SetText(FText::FromString(MenuMode->GetShowcaseName(Class)));
        const FString WeaponName = MenuMode->GetWeaponShowcaseName(Class);
        WeaponLabels[Class]->SetText(FText::FromString(WeaponName));
        WeaponLabels[Class]->SetVisibility(WeaponName.IsEmpty() ? ESlateVisibility::Collapsed : ESlateVisibility::HitTestInvisible);
    }
    RefreshArmorSelection();
}

void URecoveredFrontEndWidget::RefreshPage()
{
    if (!PageContent || !WidgetTree) return;
    PageContent->ClearChildren();
    SectionStarterButton = nullptr;
    LocalPlayButton = HostActionButton = JoinActionButton = nullptr;
    JoinAddress = nullptr;
    PageValue = ArmorSelectionValue = nullptr;
    PanelStatus = nullptr;
    if (!StarterPanelPath.IsEmpty() && ActivePage != 0 && ActivePage != PlayPage)
    {
        PanelStatus = PlayLabel(*WidgetTree, TEXT("Opening community controls…"), 18.f, true);
        PanelStatus->SetAutoWrapText(true);
        AddTextShadow(*PanelStatus);
        PageContent->AddChildToVerticalBox(PanelStatus)->SetPadding(FMargin(16.f, 12.f));
        return;
    }
    if (ActivePage == 0 || ActivePage == PlayPage) return;

    UWidgetTree& Tree = *WidgetTree;
    UVerticalBox* Body = PageContent;
    if (ActivePage != 1)
    {
        const bool bDialog = ActivePage == 2 || ActivePage == 6;
        UBackgroundBlur* Blur = Tree.ConstructWidget<UBackgroundBlur>();
        Blur->SetBlurStrength(12.f);
        Blur->SetBlurRadius(10);
        Blur->SetCornerRadius(FVector4(11.f));
        PageContent->AddChildToVerticalBox(Blur);
        UBorder* Surface = PlaySurface(Tree, PlayPanelColor.CopyWithNewOpacity(.84f),
            bDialog ? FMargin(25.f, 20.f) : FMargin(19.f, 14.f));
        Blur->SetContent(Surface);
        Body = Tree.ConstructWidget<UVerticalBox>();
        Surface->SetContent(Body);
    }
    auto Header = [&](const TCHAR* Text, float Size = 31.f)
    {
        UTextBlock* Label = PlayLabel(Tree, Text, Size, true);
        AddTextShadow(*Label);
        UHorizontalBox* Heading = Tree.ConstructWidget<UHorizontalBox>();
        Body->AddChildToVerticalBox(Heading)->SetPadding(FMargin(0.f, 0.f, 0.f, Size >= 25.f ? 12.f : 7.f));
        UHorizontalBoxSlot* Title = Heading->AddChildToHorizontalBox(Label);
        Title->SetSize(FSlateChildSize(ESlateSizeRule::Fill));
        Title->SetVerticalAlignment(VAlign_Center);
        if (!StarterHandoffPath.IsEmpty())
        {
            SectionStarterButton = StarterAction(Tree, TEXT("Open in Starter"), true, true);
            SectionStarterButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenSectionStarter);
            UHorizontalBoxSlot* Action = Heading->AddChildToHorizontalBox(SectionStarterButton);
            Action->SetPadding(FMargin(9.f, 0.f, 0.f, 0.f));
            Action->SetVerticalAlignment(VAlign_Center);
        }
    };
    auto Text = [&](const TCHAR* Value, bool bBold = false)
    {
        UTextBlock* Label = PlayLabel(Tree, Value, bBold ? 17.f : 15.f, bBold);
        Label->SetColorAndOpacity(bBold ? MenuIvory : PlayMuted);
        if (ActivePage == 1) AddTextShadow(*Label);
        Label->SetAutoWrapText(true);
        Body->AddChildToVerticalBox(Label)->SetPadding(FMargin(0.f, bBold ? 4.f : 1.f, 0.f, bBold ? 3.f : 7.f));
        return Label;
    };
    auto Row = [&]()
    {
        UHorizontalBox* Line = Tree.ConstructWidget<UHorizontalBox>();
        Body->AddChildToVerticalBox(Line)->SetPadding(FMargin(0.f, 5.f, 0.f, 7.f));
        return Line;
    };
    auto Item = [](UHorizontalBox* Line, UWidget* Widget, bool bFill = false)
    {
        UHorizontalBoxSlot* Cell = Line->AddChildToHorizontalBox(Widget);
        Cell->SetPadding(FMargin(0.f, 0.f, 9.f, 0.f));
        Cell->SetVerticalAlignment(VAlign_Fill);
        if (bFill) Cell->SetSize(FSlateChildSize(ESlateSizeRule::Fill));
    };
    auto Rule = [&]() { AddRule(&Tree, Body, FMargin(0.f, 8.f, 0.f, 9.f)); };
    auto CloseDialog = [&]()
    {
        UButton* Close = StarterAction(Tree, TEXT("Close"), false, true);
        Close->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowHomeClicked);
        return Close;
    };
    auto Offline = [&]() { Text(TEXT("Community data and controls are available in Starter.")); };

    switch (ActivePage)
    {
    case 1:
    {
        UBorder* ControlsSurface = PlaySurface(Tree, PlayPanelColor.CopyWithNewOpacity(.86f),
            FMargin(17.f, 12.f, 17.f, 9.f));
        PageContent->AddChildToVerticalBox(ControlsSurface);
        Body = Tree.ConstructWidget<UVerticalBox>();
        ControlsSurface->SetContent(Body);
        Header(TEXT("Armor"));
        UHorizontalBox* Tabs = Row();
        UButton* Suits = StarterAction(Tree, TEXT("Suits"), !bArmorWeapons, true);
        Suits->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowArmorSuits);
        Item(Tabs, Suits);
        UButton* Weapons = StarterAction(Tree, TEXT("Weapons"), bArmorWeapons, true);
        Weapons->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowArmorWeapons);
        Item(Tabs, Weapons);
        Rule();
        Text(bArmorWeapons ? TEXT("View the weapon finishes saved in Starter.") : TEXT("Choose your local match class."));
        const URecoveredGameInstance* Settings = GetSettings(this);
        const int32 Armor = Settings ? Settings->GetArmorSelection() : 0;
        UHorizontalBox* Pickers = Row();
        UComboBoxString* Class = StarterCombo(Tree, ArmorClassLabels[0], true);
        Class->OnGenerateWidgetEvent.BindDynamic(this, &URecoveredFrontEndWidget::MakeArmorClassItem);
        Class->AddOption(ArmorClassLabels[1]);
        Class->AddOption(ArmorClassLabels[2]);
        Class->SetSelectedIndex(Armor);
        Class->OnSelectionChanged.AddDynamic(this, &URecoveredFrontEndWidget::ChooseArmorClass);
        Item(Pickers, Class);
        if (bArmorWeapons)
        {
            Item(Pickers, StarterCombo(Tree, TEXT("Starting weapon")), true);
            UHorizontalBox* SkinPickers = Row();
            Item(SkinPickers, StarterCombo(Tree, TEXT("View")), true);
            Item(SkinPickers, StarterCombo(Tree, TEXT("Variant / skin")), true);
        }
        else
        {
            Item(Pickers, StarterCombo(Tree, TEXT("Saved suit")), true);
        }

        ArmorSelectionValue = Text(TEXT(""), true);
        RefreshArmorSelection();
        Rule();
        UHorizontalBox* Controls = Row();
        if (bArmorWeapons)
        {
            Item(Controls, StarterCombo(Tree, TEXT("Equip slot")));
            Item(Controls, StarterAction(Tree, TEXT("Save skin"), true));
            UWrapBox* WeaponActions = Tree.ConstructWidget<UWrapBox>();
            WeaponActions->SetInnerSlotPadding(FVector2D(9.f, 6.f));
            Body->AddChildToVerticalBox(WeaponActions)->SetPadding(FMargin(0.f, 0.f, 0.f, 7.f));
            WeaponActions->AddChildToWrapBox(StarterAction(Tree, TEXT("Set starting weapon")));
            WeaponActions->AddChildToWrapBox(StarterAction(Tree, TEXT("Clear choices")));
            WeaponActions->AddChildToWrapBox(StarterAction(Tree, TEXT("Open weapon library…")));
        }
        else
        {
            Item(Controls, StarterAction(Tree, TEXT("Save armor choices"), true));
        }
        Text(TEXT("The live lineup shows your saved Starter choices. Use Starter to edit suits and weapon finishes."));
        break;
    }
    case 2:
    {
        Header(TEXT("About this launcher"), 28.f);
        Text(TEXT("Community server"), true);
        Text(TEXT("Connection managed by Starter"));
        Text(TEXT("Connection"), true);
        Text(TEXT("Starter connects to the community service for lobbies, matches, and proximity voice."));
        Text(TEXT("Game files"), true);
        Text(TEXT("Starter prepares a separate game session from your installed copy of TRIBES 3 and verifies community map downloads."));
        Text(TEXT("Account and files"), true);
        Text(TEXT("Sign in through Steam. Starter saves preferences and stages files in your chosen workspace."));
        Text(TEXT("Verify it yourself"), true);
        Text(TEXT("Review the client source to see how the launcher connects and prepares game files."));
        UHorizontalBox* Footer = Row();
        UButton* Source = StarterAction(Tree, TEXT("Client source"), false, true);
        Source->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenClientSource);
        Item(Footer, Source);
        USizeBox* Spacer = Tree.ConstructWidget<USizeBox>();
        Item(Footer, Spacer, true);
        Item(Footer, CloseDialog());
        break;
    }
    case 3:
    {
        Header(TEXT("Ranked stats"));
        UHorizontalBox* Search = Row();
        Item(Search, PlayUnavailableField(Tree, TEXT("Player name")));
        Item(Search, StarterAction(Tree, TEXT("Search players")));
        Item(Search, StarterAction(Tree, TEXT("My stats")));
        Item(Search, Tree.ConstructWidget<USizeBox>(), true);
        Item(Search, StarterAction(Tree, TEXT("Previous")));
        Item(Search, StarterAction(Tree, TEXT("Next")));
        const FPlayColumn Rankings[] = {{TEXT("Rank"), .65f}, {TEXT("Player"), 1.6f}, {TEXT("\u03bc"), .55f},
            {TEXT("W\u2013L\u2013D"), .95f}, {TEXT("Kills"), .65f}, {TEXT("Deaths"), .75f}, {TEXT("Assists"), .75f},
            {TEXT("Captures"), .95f}, {TEXT("Returns"), .85f}, {TEXT("Grabs"), .70f}, {TEXT("Flag time"), .90f}};
        Body->AddChildToVerticalBox(PlayEmptyTable(Tree, Rankings, TEXT("Ranked results unavailable"), 64.f));
        Offline();
        const FPlayColumn Career[] = {{TEXT("Statistic"), 2.f}, {TEXT("Career total"), 1.f}};
        Body->AddChildToVerticalBox(PlayEmptyTable(Tree, Career, TEXT("Career totals unavailable")));
        break;
    }
    case 4:
    {
        Header(TEXT("Maps"));
        const FPlayColumn Columns[] = {{TEXT("Map"), 2.2f}, {TEXT("Game"), .85f}, {TEXT("Size"), .75f},
            {TEXT("Version"), .9f}, {TEXT("Local status"), 1.5f}};
        Body->AddChildToVerticalBox(PlayEmptyTable(Tree, Columns, TEXT("Map catalog unavailable"), 64.f));
        UHorizontalBox* Actions = Row();
        Item(Actions, StarterAction(Tree, TEXT("Download selected"), true));
        Item(Actions, StarterAction(Tree, TEXT("Remove download")));
        Item(Actions, StarterAction(Tree, TEXT("Refresh")));
        Text(TEXT("Use Starter to browse the map catalog and manage downloads."));
        break;
    }
    case 5:
    {
        Header(TEXT("Public CTF"));
        Text(TEXT("Bots fill open slots"));
        Text(TEXT("Use Starter to connect to the public server."));
        UHorizontalBox* Teams = Row();
        const FPlayColumn TeamA[] = {{TEXT("Team A"), 1.f}};
        const FPlayColumn TeamB[] = {{TEXT("Team B"), 1.f}};
        Item(Teams, PlayEmptyTable(Tree, TeamA), true);
        Item(Teams, PlayEmptyTable(Tree, TeamB), true);
        UHorizontalBox* Actions = Row();
        Item(Actions, StarterAction(Tree, TEXT("Auto Balance"), true));
        Item(Actions, StarterAction(Tree, TEXT("Join A")));
        Item(Actions, StarterAction(Tree, TEXT("Join B")));
        Item(Actions, StarterAction(Tree, TEXT("Leave game")));
        Item(Actions, StarterAction(Tree, TEXT("Match results")));
        Rule();
        Text(TEXT("Local CTF"), true);
        if (!StarterHandoffPath.IsEmpty())
        {
            LocalPlayButton = StarterAction(Tree, TEXT("Open Local Play in Starter"), false, true);
            LocalPlayButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::OpenGameServerStarter);
            Item(Row(), LocalPlayButton);
            break;
        }
        UHorizontalBox* LocalActions = Row();
        LocalPlayButton = StarterAction(Tree, TEXT("Play local CTF"), true, true);
        LocalPlayButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::HandlePlayClicked);
        Item(LocalActions, LocalPlayButton);
        HostActionButton = StarterAction(Tree, TEXT("Host local CTF"), false, true);
        HostActionButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::HandleHostClicked);
        Item(LocalActions, HostActionButton);
        UHorizontalBox* Join = Row();
        JoinAddress = MakeHostAddress(&Tree);
        Item(Join, JoinAddress, true);
        JoinActionButton = StarterAction(Tree, TEXT("Join local host"), false, true);
        JoinActionButton->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::HandleJoinClicked);
        Item(Join, JoinActionButton);
        break;
    }
    case 6:
    {
        Header(TEXT("Settings"), 28.f);
        Text(TEXT("Release channel"), true);
        UHorizontalBox* Channel = Row();
        Item(Channel, StarterAction(Tree, TEXT("Stable")));
        Item(Channel, StarterAction(Tree, TEXT("Beta")));
        Text(TEXT("Switch release channels in Starter."));
        Rule();
        Text(TEXT("Warrior Name"), true);
        Text(TEXT("Leave blank to use your Steam name."));
        UHorizontalBox* Name = Row();
        Item(Name, PlayUnavailableField(Tree, TEXT("Warrior Name")), true);
        Item(Name, StarterAction(Tree, TEXT("Save name")));
        Rule();
        Text(TEXT("Game settings"), true);
        Text(TEXT("Import retail key bindings and other game settings through Starter."));
        UHorizontalBox* Game = Row();
        Item(Game, StarterAction(Tree, TEXT("Import settings from retail"), true));
        Item(Game, StarterAction(Tree, TEXT("Projectile inheritance")));
        UHorizontalBox* FlagMarker = Row();
        Item(FlagMarker, PlayLabel(Tree, TEXT("Flag marker size"), 17.f, true));
        Item(FlagMarker, StarterCombo(Tree, TEXT("Managed in Starter")));
        Rule();
        Text(TEXT("Proximity voice"), true);
        UHorizontalBox* Voice = Row();
        Item(Voice, StarterAction(Tree, TEXT("Enable proximity voice")));
        Item(Voice, StarterAction(Tree, TEXT("Change binding")));
        Text(TEXT("Display mode"), true);
        UHorizontalBox* Display = Row();
        PageValue = PlayLabel(Tree, *DisplayModeText(GetDisplayMode()).ToString(), 15.f);
        PageValue->SetColorAndOpacity(PlayMuted);
        Item(Display, PageValue);
        UButton* Fullscreen = StarterAction(Tree, TEXT("Toggle fullscreen"), true, true);
        Fullscreen->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ToggleFullscreenClicked);
        Item(Display, Fullscreen);
        Rule();
        UHorizontalBox* Footer = Row();
        UButton* About = StarterAction(Tree, TEXT("About this launcher"), false, true);
        About->OnClicked.AddDynamic(this, &URecoveredFrontEndWidget::ShowAboutClicked);
        Item(Footer, About);
        Item(Footer, CloseDialog());
        break;
    }
    default:
        break;
    }
}

void URecoveredFrontEndWidget::ShowArmorSuits()
{
    bArmorWeapons = false;
    RefreshPage();
}

void URecoveredFrontEndWidget::ShowArmorWeapons()
{
    bArmorWeapons = true;
    RefreshPage();
}

void URecoveredFrontEndWidget::ChooseArmorClass(FString Value, ESelectInfo::Type Selection)
{
    if (Selection == ESelectInfo::Direct) return;
    if (URecoveredGameInstance* Settings = GetSettings(this))
    {
        for (int32 Class = 0; Class < UE_ARRAY_COUNT(ArmorClassLabels); ++Class)
        {
            if (Value == ArmorClassLabels[Class])
            {
                Settings->SetArmorSelection(Class);
                break;
            }
        }
    }
    RefreshArmorSelection();
}

UWidget* URecoveredFrontEndWidget::MakeArmorClassItem(FString Value)
{
    return PlayLabel(*WidgetTree, *Value, 15.f);
}

void URecoveredFrontEndWidget::RefreshArmorSelection()
{
    if (!ArmorSelectionValue || !GetWorld()) return;
    const URecoveredGameInstance* Settings = GetSettings(this);
    const int32 Class = Settings ? Settings->GetArmorSelection() : 0;
    const ARecoveredFrontEndGameMode* Mode = GetWorld()->GetAuthGameMode<ARecoveredFrontEndGameMode>();
    const FString Selected = Mode ? (bArmorWeapons ? Mode->GetWeaponShowcaseName(Class) : Mode->GetShowcaseName(Class)) : FString();
    ArmorSelectionValue->SetText(FText::FromString(Selected.IsEmpty() ? ArmorNames[Class] :
        FString::Printf(TEXT("%s  \u00b7  %s"), ArmorClassLabels[Class], *Selected)));
}

void URecoveredFrontEndWidget::OpenClientSource()
{
    FPlatformProcess::LaunchURL(TEXT("https://github.com/Tribes3-Modded/T3FrontEndClient"), nullptr, nullptr);
}

void URecoveredFrontEndWidget::ShowHomeClicked() { ShowPage(0); }
void URecoveredFrontEndWidget::ShowLoadoutsClicked() { ShowPage(1); }
void URecoveredFrontEndWidget::ShowCustomizeClicked() { ShowPage(2); }
void URecoveredFrontEndWidget::ShowAchievementsClicked() { ShowPage(3); }
void URecoveredFrontEndWidget::ShowMapsClicked() { ShowPage(4); }
void URecoveredFrontEndWidget::ShowAboutClicked() { ShowPage(2); }
void URecoveredFrontEndWidget::ShowPublicClicked() { ShowPage(5); }
void URecoveredFrontEndWidget::ShowSettingsClicked() { ShowPage(6); }
void URecoveredFrontEndWidget::ShowPlayClicked() { ShowPage(PlayPage); }

void URecoveredFrontEndWidget::ToggleFullscreenClicked()
{
    UGameUserSettings* Settings = GEngine ? GEngine->GetGameUserSettings() : nullptr;
    if (!Settings) return;
    const EWindowMode::Type Mode = GetDisplayMode() == EWindowMode::Windowed ?
        EWindowMode::WindowedFullscreen : EWindowMode::Windowed;
    Settings->SetFullscreenMode(Mode);
    Settings->ApplySettings(false);
    if (ActivePage == 6 && PageValue) PageValue->SetText(DisplayModeText(Mode));
}
bool URecoveredFrontEndWidget::DispatchStartupActionForTest(const FString& Action, const FString& Address)
{
    UButton* ActionButton = nullptr;
    if (Action.Equals(TEXT("play"), ESearchCase::IgnoreCase))
    {
        ShowPage(5);
        ActionButton = LocalPlayButton;
    }
    else if (Action.Equals(TEXT("play-menu"), ESearchCase::IgnoreCase))
    {
        ActionButton = PlayActionButton;
    }
    else if (Action == TEXT("gameserver-starter"))
    {
        ShowPlayClicked();
        if (GameServerButton && GameServerButton->GetIsEnabled()) ActionButton = GameServerButton;
    }
    else if (Action == TEXT("exit-launcher"))
    {
        ActionButton = ExitButton;
    }
    else if (Action == TEXT("ranked-starter"))
    {
        ShowPlayClicked();
        ActionButton = RankedStarterButton;
    }
    else if (Action == TEXT("weapons-starter"))
    {
        ShowPage(1);
        ShowArmorWeapons();
        ActionButton = SectionStarterButton;
    }
    else if (Action.EndsWith(TEXT("-starter")))
    {
        for (int32 Page = 1; Page < UE_ARRAY_COUNT(StarterSections); ++Page)
        {
            if (Action == FString(StarterSections[Page]) + TEXT("-starter"))
            {
                ShowPage(Page);
                ActionButton = SectionStarterButton;
                break;
            }
        }
    }
    else if (Action == TEXT("weapons-menu"))
    {
        if (ActivePage != 1) ShowPage(1);
        ShowArmorWeapons();
        UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_AUTOMATION_ROUTE action=weapons-menu"));
        return true;
    }
    else if (Action.Equals(TEXT("host"), ESearchCase::IgnoreCase) || Action.Equals(TEXT("join"), ESearchCase::IgnoreCase))
    {
        ShowPage(5);
        if (Action.Equals(TEXT("host"), ESearchCase::IgnoreCase))
        {
            ActionButton = HostActionButton;
        }
        else
        {
            ActionButton = JoinActionButton;
            if (JoinAddress && !Address.IsEmpty()) JoinAddress->SetText(FText::FromString(Address));
        }
    }
    else
    {
        static const TMap<FString, int32> MenuPages = {
            {TEXT("armor-menu"), 1}, {TEXT("about-menu"), 2}, {TEXT("stats-menu"), 3},
            {TEXT("maps-menu"), 4}, {TEXT("public-menu"), 5}, {TEXT("settings-menu"), 6},
        };
        if (const int32* Page = MenuPages.Find(Action))
        {
            if (*Page == 1) bArmorWeapons = false;
            ActionButton = PageNavigation[*Page];
        }
    }

    if (!ActionButton || !ActionButton->GetIsEnabled() || !ActionButton->OnClicked.IsBound()) return false;
    UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_AUTOMATION_ROUTE action=%s delegate_broadcast=true"), *Action.ToLower());
    ActionButton->OnClicked.Broadcast();
    return true;
}
void URecoveredFrontEndWidget::CycleArmorClicked()
{
    if (URecoveredGameInstance* Settings = GetSettings(this))
    {
        const int32 Armor = (Settings->GetArmorSelection() + 1) % UE_ARRAY_COUNT(ArmorNames);
        Settings->SetArmorSelection(Armor);
        if (ActivePage == 1 && PageValue) PageValue->SetText(FText::FromString(ArmorNames[Armor]));
    }
}
void URecoveredFrontEndWidget::CyclePrimaryClicked()
{
    if (URecoveredGameInstance* Settings = GetSettings(this)) Settings->SetPrimarySelection((Settings->GetPrimarySelection() + 1) % 3);
    RefreshPage();
}
void URecoveredFrontEndWidget::CycleSkinClicked()
{
    if (URecoveredGameInstance* Settings = GetSettings(this)) Settings->SetSkinSelection((Settings->GetSkinSelection() + 1) % 3);
    RefreshPage();
}
void URecoveredFrontEndWidget::CycleBuildClicked()
{
    if (URecoveredGameInstance* Settings = GetSettings(this)) Settings->SetActiveBuildIndex((Settings->GetActiveBuildIndex() + 1) % 3);
    RefreshPage();
}

void URecoveredFrontEndWidget::OpenGameServerStarter()
{
    RequestStarterPage(TEXT("play"));
}

void URecoveredFrontEndWidget::PublishPanelPage(const TCHAR* Override)
{
    if (StarterPanelPath.IsEmpty()) return;
    const TCHAR* Page = Override ? Override : ActivePage == 0 ? TEXT("home") : ActivePage == PlayPage
        ? TEXT("play") : StarterSections[ActivePage];
    const FString Request = FString(Page) + TEXT("\n");
    const FString Pending = StarterPanelPath + TEXT(".pending");
    if (FFileHelper::SaveStringToFile(Request, *Pending, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
    {
        IFileManager::Get().Move(*StarterPanelPath, *Pending);
    }
}

void URecoveredFrontEndWidget::OpenRankedStarter()
{
    if (StarterPanelPath.IsEmpty()) RequestStarterPage(TEXT("ranked"));
    else PublishPanelPage(TEXT("ranked"));
}

void URecoveredFrontEndWidget::OpenLiveMatches() { PublishPanelPage(TEXT("matches")); }
void URecoveredFrontEndWidget::OpenCreateLobby() { PublishPanelPage(TEXT("create")); }
void URecoveredFrontEndWidget::OpenJoinCode() { PublishPanelPage(TEXT("code")); }

void URecoveredFrontEndWidget::OpenSectionStarter()
{
    if (ActivePage > 0 && ActivePage < UE_ARRAY_COUNT(StarterSections))
    {
        RequestStarterPage(ActivePage == 1 && bArmorWeapons ? TEXT("weapons") : StarterSections[ActivePage]);
    }
}

void URecoveredFrontEndWidget::RequestStarterPage(const TCHAR* Page)
{
    const FString Request = FCString::Strcmp(Page, TEXT("play")) == 0
        ? FString(TEXT("gameserver01\n")) : FString::Printf(TEXT("gameserver01\n%s\n"), Page);
    if (StarterHandoffPath.IsEmpty() ||
        !FFileHelper::SaveStringToFile(Request, *StarterHandoffPath, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM))
    {
        const FText Message = FText::FromString(TEXT("Could not open Dev Starter. Relaunch and try again."));
        if (ActivePage == PlayPage && GameServerStatus) GameServerStatus->SetText(Message);
        else if (StatusText) StatusText->SetText(Message);
        return;
    }
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_GAMESERVER01_HANDOFF requested page=%s"), Page);
    FPlatformMisc::RequestExit(false);
}

void URecoveredFrontEndWidget::ExitLauncher()
{
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_LAUNCHER_EXIT requested"));
    FPlatformMisc::RequestExit(false);
}

void URecoveredFrontEndWidget::HandlePlayClicked() { OpenMatch(false); }
void URecoveredFrontEndWidget::HandleHostClicked() { OpenMatch(true); }

void URecoveredFrontEndWidget::OpenMatch(bool bListen)
{
    static bool bDangerousCrossingShaderLibraryOpened = false;
    if (!bDangerousCrossingShaderLibraryOpened)
    {
        bDangerousCrossingShaderLibraryOpened = FShaderCodeLibrary::OpenLibrary(TEXT("ImportScratchFull"), FPaths::ProjectContentDir());
        if (bDangerousCrossingShaderLibraryOpened)
        {
            UE_LOG(LogTemp, Display, TEXT("DANGEROUS_CROSSING_SHADER_LIBRARY opened=ImportScratchFull"));
        }
        else
        {
            UE_LOG(LogTemp, Warning, TEXT("DANGEROUS_CROSSING_SHADER_LIBRARY failed=ImportScratchFull directory=%s"), *FPaths::ProjectContentDir());
        }
    }
    FString Options = FString::Printf(TEXT("?game=%s%s"), MatchMode, bListen ? TEXT("?listen") : TEXT(""));
    UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_MATCH_REQUEST mode=%s listen=%s map=%s"), *FString(bListen ? TEXT("host") : TEXT("play")), bListen ? TEXT("true") : TEXT("false"), MatchMap);
    if (StatusText) StatusText->SetText(FText::FromString(bListen ? TEXT("Starting host match…") : TEXT("Starting local match…")));
    UGameplayStatics::OpenLevel(this, FName(MatchMap), true, Options);
}

void URecoveredFrontEndWidget::HandleJoinClicked()
{
    const FString Address = JoinAddress ? JoinAddress->GetText().ToString().TrimStartAndEnd() : FString();
    if (Address.IsEmpty())
    {
        if (StatusText) StatusText->SetText(FText::FromString(TEXT("Enter a host address and port first.")));
        return;
    }
    APlayerController* PC = GetOwningPlayer();
    if (!PC)
    {
        if (StatusText) StatusText->SetText(FText::FromString(TEXT("No local player controller is available.")));
        return;
    }
    if (StatusText) StatusText->SetText(FText::FromString(FString::Printf(TEXT("Joining %s…"), *Address)));
    UE_LOG(LogTemp, Display, TEXT("RECOVERED_FRONTEND_JOIN_REQUEST address=%s"), *Address);
    PC->ClientTravel(Address, TRAVEL_Absolute);
}
