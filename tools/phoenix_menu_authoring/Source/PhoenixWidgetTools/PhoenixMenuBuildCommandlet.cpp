#include "PhoenixMenuBuildCommandlet.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "Blueprint/UserWidget.h"
#include "Blueprint/WidgetTree.h"
#include "Components/Border.h"
#include "Components/Button.h"
#include "Components/ButtonSlot.h"
#include "Components/CanvasPanel.h"
#include "Components/CanvasPanelSlot.h"
#include "Components/Image.h"
#include "Components/ComboBoxString.h"
#include "Components/EditableTextBox.h"
#include "Components/HorizontalBox.h"
#include "Components/HorizontalBoxSlot.h"
#include "Components/ProgressBar.h"
#include "Components/ScrollBox.h"
#include "Components/TextBlock.h"
#include "Components/VerticalBox.h"
#include "Components/VerticalBoxSlot.h"
#include "EdGraphSchema_K2.h"
#include "Fonts/SlateFontInfo.h"
#include "K2Node_CallFunction.h"
#include "K2Node_ComponentBoundEvent.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_VariableGet.h"
#include "K2Node_VariableSet.h"
#include "Kismet/KismetTextLibrary.h"
#include "Kismet/KismetStringLibrary.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "Misc/PackageName.h"
#include "Misc/Parse.h"
#include "Modules/ModuleManager.h"
#include "UObject/SavePackage.h"
#include "UObject/StructOnScope.h"
#include "WidgetBlueprint.h"
#include "WidgetBlueprintFactory.h"

#include "Materials/Material.h"
#include "Materials/MaterialExpressionCustom.h"
#include "Materials/MaterialExpressionScalarParameter.h"
#include "Materials/MaterialExpressionSceneTexture.h"

// FIX(player-camera-roll) #45: after tonemapping, before the HUD. No change to the
// camera transform, field of view or gameplay projection. Exposed corners stay black.
// Depends on: the camera lens accepting a single optional unblended MID.
namespace
{
const TCHAR* RollCode = TEXT(
    "if (PhoenixDegrees == 0) return SceneInput.rgb;\n"
    "float2 size = GetSceneTextureViewSize(PPI_PostProcessInput0).xy;\n"
    "float2 p = (GetViewportUV(Parameters) - 0.5) * size;\n"
    "float s, c; sincos(radians(PhoenixDegrees), s, c);\n"
    "float2 uv = 0.5 + float2(c*p.x-s*p.y, s*p.x+c*p.y) / size;\n"
    "if (any(uv < 0) || any(uv > 1)) return float3(0,0,0);\n"
    "uv = clamp(uv, 0.5 / size, 1 - 0.5 / size);\n"
    "return SceneTextureLookup(ViewportUVToSceneTextureUV(uv, PPI_PostProcessInput0), "
    "PPI_PostProcessInput0, true).rgb;");

int32 BuildRoll(bool VerifyOnly)
{
    const FString Name = TEXT("/Game/Community/PhoenixMenu/M_PhoenixRoll");
    if (VerifyOnly)
    {
        auto* Material = LoadObject<UMaterial>(nullptr, *(Name + TEXT(".M_PhoenixRoll")));
        if (!Material || Material->MaterialDomain != MD_PostProcess ||
            Material->BlendableLocation != BL_AfterTonemapping || Material->bIsBlendable)
        {
            return 1;
        }
        auto* Node = Cast<UMaterialExpressionCustom>(Material->GetEditorOnlyData()->EmissiveColor.Expression);
        if (!Node || Node->Code != RollCode || Node->Inputs.Num() != 2 || Node->OutputType != CMOT_Float3 ||
            Node->Inputs[0].InputName != TEXT("SceneInput") || Node->Inputs[1].InputName != TEXT("PhoenixDegrees"))
        {
            return 1;
        }
        auto* Source = Cast<UMaterialExpressionSceneTexture>(Node->Inputs[0].Input.Expression);
        auto* Degrees = Cast<UMaterialExpressionScalarParameter>(Node->Inputs[1].Input.Expression);
        return Source && Source->SceneTextureId == PPI_PostProcessInput0 && Degrees &&
            Degrees->ParameterName == TEXT("PhoenixRollDegrees") && Degrees->DefaultValue == 0 ? 0 : 1;
    }
    if (FPackageName::DoesPackageExist(Name))
    {
        return 2;
    }
    auto* Package = CreatePackage(*Name);
    auto* Material = NewObject<UMaterial>(Package, TEXT("M_PhoenixRoll"), RF_Public | RF_Standalone);
    Material->MaterialDomain = MD_PostProcess;
    Material->BlendableLocation = BL_AfterTonemapping;
    Material->bIsBlendable = false;
    auto* Source = NewObject<UMaterialExpressionSceneTexture>(Material);
    Source->SceneTextureId = PPI_PostProcessInput0;
    auto* Degrees = NewObject<UMaterialExpressionScalarParameter>(Material);
    Degrees->ParameterName = TEXT("PhoenixRollDegrees");
    Degrees->DefaultValue = 0;
    Degrees->UpdateParameterGuid(true, false);
    auto* Node = NewObject<UMaterialExpressionCustom>(Material);
    Node->Code = RollCode;
    Node->OutputType = CMOT_Float3;
    Node->Inputs.SetNum(2);
    Node->Inputs[0].InputName = TEXT("SceneInput");
    Node->Inputs[0].Input.Connect(0, Source);
    Node->Inputs[1].InputName = TEXT("PhoenixDegrees");
    Node->Inputs[1].Input.Connect(0, Degrees);
    Material->GetExpressionCollection().AddExpression(Source);
    Material->GetExpressionCollection().AddExpression(Degrees);
    Material->GetExpressionCollection().AddExpression(Node);
    Material->GetEditorOnlyData()->EmissiveColor.Connect(0, Node);
    Material->PostEditChange();
    FAssetRegistryModule::AssetCreated(Material);
    const FString Filename = FPackageName::LongPackageNameToFilename(Name, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs Save;
    Save.TopLevelFlags = RF_Public | RF_Standalone;
    return UPackage::SavePackage(Package, Material, *Filename, Save) ? 0 : 1;
}
}

IMPLEMENT_MODULE(FDefaultModuleImpl, PhoenixWidgetTools)

namespace
{
const FLinearColor Gold(0.92f, 0.66f, 0.30f);
const FLinearColor Ink(0.025f, 0.038f, 0.058f, 0.97f);
const FLinearColor Ivory(0.98f, 0.90f, 0.78f);

struct FMenuPage
{
    const TCHAR* Component;
    const TCHAR* Label;
    const TCHAR* Request;
};

constexpr FMenuPage MenuPages[] = {
    {TEXT("PlayPage"), TEXT("PLAY"), TEXT("PAGE|play")},
    {TEXT("MapsPage"), TEXT("Maps"), TEXT("PAGE|maps")},
    {TEXT("AboutPage"), TEXT("About this launcher"), TEXT("PAGE|about")},
    {TEXT("StatsPage"), TEXT("Stats"), TEXT("PAGE|stats")},
    {TEXT("ArmorPage"), TEXT("Armor"), TEXT("PAGE|armor")},
    {TEXT("SettingsPage"), TEXT("Settings"), TEXT("PAGE|settings")},
    {TEXT("ExitPage"), TEXT("Exit"), TEXT("QUIT")},
};

class FMenuAuthor
{
public:
    explicit FMenuAuthor(UWidgetBlueprint& InBlueprint) : BP(InBlueprint), Tree(*BP.WidgetTree) {}

    bool Build()
    {
        BuildLayout();
        FEdGraphPinType StringType;
        StringType.PinCategory = UEdGraphSchema_K2::PC_String;
        if (!FBlueprintEditorUtils::AddMemberVariable(&BP, TEXT("PendingRequest"), StringType))
        {
            return false;
        }
        FKismetEditorUtilities::CompileBlueprint(&BP);
        if (BP.Status == BS_Error || !BP.SkeletonGeneratedClass)
        {
            return false;
        }

        auto Status = Function(TEXT("SetStatus"));
        AddText(*Status.Key, *Status.Value, TEXT("Status"), TEXT("MenuStatus"));
        auto Lobbies = Function(TEXT("SetLobbies"));
        AddText(*Lobbies.Key, *Lobbies.Value, TEXT("Lobbies"), TEXT("LobbyRows"));

        auto Progress = Function(TEXT("SetProgress"));
        const auto SetPercent = Call(*Progress.Key, UProgressBar::StaticClass(), TEXT("SetPercent"));
        const auto Getter = Get(*Progress.Key, TEXT("SyncProgress"));
        Link(Getter->GetValuePin(), Pin(*SetPercent, UEdGraphSchema_K2::PN_Self));
        Link(Pin(*Progress.Value, UEdGraphSchema_K2::PN_Then), Pin(*SetPercent, UEdGraphSchema_K2::PN_Execute));
        Link(Input(*Progress.Value, TEXT("Progress"), UEdGraphSchema_K2::PC_Real, UEdGraphSchema_K2::PC_Float),
             Pin(*SetPercent, TEXT("InPercent")));
        AddText(*Progress.Key, *Progress.Value, TEXT("Detail"), TEXT("ProgressDetail"),
                Pin(*SetPercent, UEdGraphSchema_K2::PN_Then));

        ButtonRequest(TEXT("RefreshButton"), TEXT("REFRESH"));
        ButtonRequest(TEXT("QuitButton"), TEXT("QUIT"));
        for (const FMenuPage& Page : MenuPages)
        {
            ButtonRequest(FName(Page.Component), Page.Request);
        }
        ButtonRequest(TEXT("JoinButton"), TEXT("JOIN|"), TEXT("MatchId"), UEditableTextBox::StaticClass(), TEXT("GetText"));
        ButtonRequest(TEXT("ModeButton"), TEXT("MODE|"), TEXT("ModeChoice"), UComboBoxString::StaticClass(),
                      TEXT("GetSelectedOption"));
        FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(&BP);
        FKismetEditorUtilities::CompileBlueprint(&BP);
        return bLinked && BP.Status != BS_Error && BP.GeneratedClass;
    }

private:
    template <typename T>
    T* Widget(const FName Name, bool bExposed = false)
    {
        T* Widget = Tree.ConstructWidget<T>(T::StaticClass(), Name);
        Widget->bIsVariable = bExposed;
        return Widget;
    }

    UTextBlock* Text(const FName Name, const TCHAR* Value, int32 Size, bool bExposed = false)
    {
        UTextBlock* Block = Widget<UTextBlock>(Name, bExposed);
        FSlateFontInfo Font = Block->GetFont();
        Font.Size = Size;
        Block->SetFont(Font);
        Block->SetText(FText::FromString(Value));
        return Block;
    }

    void Row(UVerticalBox& Parent, UWidget* Value, float Top = 0.0f)
    {
        Parent.AddChildToVerticalBox(Value)->SetPadding(FMargin(0, Top, 0, 0));
    }

    void Button(UHorizontalBox& Bar, const FName Name, const TCHAR* Label)
    {
        UButton* Control = Widget<UButton>(Name, true);
        UTextBlock* Caption = Text(FName(Name.ToString() + TEXT("Text")), Label, 18);
        Caption->SetColorAndOpacity(FSlateColor(Gold));
        Control->AddChild(Caption);
        Bar.AddChildToHorizontalBox(Control)->SetPadding(FMargin(0, 0, 14, 0));
    }

    void BuildLayout()
    {
        auto* Canvas = Widget<UCanvasPanel>(TEXT("PhoenixHome"));
        Tree.RootWidget = Canvas;

        auto* Navigation = Widget<UVerticalBox>(TEXT("HomeNavigation"));
        auto* NavigationSlot = Canvas->AddChildToCanvas(Navigation);
        NavigationSlot->SetAnchors(FAnchors(.039f, .045f, .205f, .88f));
        NavigationSlot->SetOffsets(FMargin(0.f));
        auto* Logo = Text(TEXT("HomeLogo"), TEXT("PHOENIX RISING"), 26, true);
        Logo->SetColorAndOpacity(FSlateColor(Gold));
        Row(*Navigation, Logo);
        auto* LogoImage = Widget<UImage>(TEXT("HomeLogoImage"), true);
        LogoImage->SetVisibility(ESlateVisibility::Collapsed);
        Row(*Navigation, LogoImage);
        for (const FMenuPage& Page : MenuPages)
        {
            auto* Button = Widget<UButton>(FName(Page.Component), true);
            const bool bPlay = FCString::Strcmp(Page.Component, TEXT("PlayPage")) == 0;
            Button->SetBackgroundColor(bPlay ? FLinearColor(.10f, .071f, .046f, .95f)
                                             : FLinearColor(.10f, .071f, .046f, .55f));
            const FName CaptionName(FString(Page.Component) + TEXT("Label"));
            auto* Caption = Text(CaptionName, Page.Label, bPlay ? 36 : 19);
            Caption->SetColorAndOpacity(FSlateColor(Ivory));
            Caption->SetShadowColorAndOpacity(FLinearColor::Black);
            Caption->SetShadowOffset(FVector2D(1.f, 1.f));
            auto* Slot = CastChecked<UButtonSlot>(Button->AddChild(Caption));
            Slot->SetHorizontalAlignment(HAlign_Left);
            Slot->SetPadding(FMargin(10.f, 4.f));
            Row(*Navigation, Button, bPlay ? 18.f : 5.f);
        }

        auto* Lineup = Widget<UCanvasPanel>(TEXT("LineupLabels"), true);
        Lineup->SetVisibility(ESlateVisibility::HitTestInvisible);
        auto* LineupSlot = Canvas->AddChildToCanvas(Lineup);
        LineupSlot->SetAnchors(FAnchors(0.f, 0.f, 1.f, 1.f));
        LineupSlot->SetOffsets(FMargin(0.f));
        constexpr const TCHAR* Captions[] = { TEXT("LIGHT ARMOR"), TEXT("MEDIUM ARMOR"), TEXT("HEAVY ARMOR") };
        constexpr float Positions[] = {.521f, .646f, .769f};
        for (int32 Index = 0; Index < UE_ARRAY_COUNT(Captions); ++Index)
        {
            auto* ClassLabel = Text(FName(*FString::Printf(TEXT("ArmorClass%d"), Index)), Captions[Index], 14);
            ClassLabel->SetColorAndOpacity(FSlateColor(Ivory));
            ClassLabel->SetShadowColorAndOpacity(FLinearColor::Black);
            ClassLabel->SetShadowOffset(FVector2D(1.f, 1.f));
            auto* Label = Lineup->AddChildToCanvas(ClassLabel);
            Label->SetAnchors(FAnchors(Positions[Index], .91f));
            Label->SetAlignment(FVector2D(.5f, .5f));
            Label->SetAutoSize(true);
        }

        auto* Backdrop = Widget<UBorder>(TEXT("Backdrop"), true);
        Backdrop->SetBrushColor(Ink);
        Backdrop->SetPadding(FMargin(24.f));
        auto* BackdropSlot = Canvas->AddChildToCanvas(Backdrop);
        BackdropSlot->SetAnchors(FAnchors(.235f, .055f, .975f, .945f));
        BackdropSlot->SetOffsets(FMargin(0.f));
        Backdrop->SetVisibility(ESlateVisibility::Collapsed);
        auto* Column = Widget<UVerticalBox>(TEXT("MenuColumn"));
        Backdrop->AddChild(Column);
        auto* Title = Text(TEXT("Title"), TEXT("Phoenix Rising"), 44);
        Title->SetColorAndOpacity(FSlateColor(Gold));
        Row(*Column, Title);
        Row(*Column, Text(TEXT("MenuStatus"), TEXT("Waiting for Starter"), 18, true), 10);

        auto* Actions = Widget<UHorizontalBox>(TEXT("MenuActions"));
        Button(*Actions, TEXT("RefreshButton"), TEXT("Refresh"));
        auto* Mode = Widget<UComboBoxString>(TEXT("ModeChoice"), true);
        const auto* Defaults = FindFProperty<FArrayProperty>(UComboBoxString::StaticClass(), TEXT("DefaultOptions"));
        const auto* Selection = FindFProperty<FStrProperty>(UComboBoxString::StaticClass(), TEXT("SelectedOption"));
        check(Defaults && Selection);
        const auto* OptionValue = CastFieldChecked<FStrProperty>(Defaults->Inner);
        FScriptArrayHelper Choices(Defaults, Defaults->ContainerPtrToValuePtr<void>(Mode));
        for (const TCHAR* Option : {TEXT("ctf"), TEXT("tdm"), TEXT("ta_arena")})
        {
            OptionValue->SetPropertyValue(Choices.GetRawPtr(Choices.AddValue()), FString(Option));
        }
        Selection->SetPropertyValue_InContainer(Mode, FString(TEXT("ctf")));
        Actions->AddChildToHorizontalBox(Mode)->SetPadding(FMargin(0, 0, 8, 0));
        Button(*Actions, TEXT("ModeButton"), TEXT("Select mode"));
        Button(*Actions, TEXT("QuitButton"), TEXT("Quit"));
        Row(*Column, Actions, 18);

        Row(*Column, Text(TEXT("LobbyTitle"), TEXT("Live matches"), 28), 25);
        auto* Scroll = Widget<UScrollBox>(TEXT("LobbyList"));
        Scroll->AddChild(Text(TEXT("LobbyRows"), TEXT("No matches listed"), 20, true));
        auto* ListSlot = Column->AddChildToVerticalBox(Scroll);
        ListSlot->SetSize(FSlateChildSize(ESlateSizeRule::Fill));
        ListSlot->SetPadding(FMargin(0, 12, 0, 16));

        auto* Join = Widget<UHorizontalBox>(TEXT("JoinControls"));
        auto* Entry = Widget<UEditableTextBox>(TEXT("MatchId"), true);
        Entry->SetHintText(FText::FromString(TEXT("Match ID")));
        Join->AddChildToHorizontalBox(Entry)->SetPadding(FMargin(0, 0, 10, 0));
        Button(*Join, TEXT("JoinButton"), TEXT("Join match"));
        Row(*Column, Join);
        Row(*Column, Widget<UProgressBar>(TEXT("SyncProgress"), true), 18);
        Row(*Column, Text(TEXT("ProgressDetail"), TEXT(""), 16, true), 6);
    }

    template <typename NodeType, typename Setup>
    NodeType* Node(UEdGraph& Graph, Setup Init)
    {
        FGraphNodeCreator<NodeType> Create(Graph);
        NodeType* Result = Create.CreateNode();
        Init(*Result);
        Create.Finalize();
        return Result;
    }

    TPair<UEdGraph*, UK2Node_FunctionEntry*> Function(const FName Name)
    {
        UEdGraph* Graph = FBlueprintEditorUtils::CreateNewGraph(
            &BP, Name, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
        FBlueprintEditorUtils::AddFunctionGraph(&BP, Graph, true, static_cast<UFunction*>(nullptr));
        TArray<UK2Node_FunctionEntry*> Nodes;
        Graph->GetNodesOfClass(Nodes);
        check(Nodes.Num() == 1);
        return {Graph, Nodes[0]};
    }

    UEdGraphPin* Input(UK2Node_FunctionEntry& Entry, const FName Name, const FName Category,
                       const FName Subcategory = NAME_None)
    {
        FEdGraphPinType Type;
        Type.PinCategory = Category;
        Type.PinSubCategory = Subcategory;
        return Entry.CreateUserDefinedPin(Name, Type, EGPD_Output);
    }

    UEdGraphPin* Pin(UEdGraphNode& Value, const FName Name) const
    {
        return Value.FindPin(Name);
    }

    void Link(UEdGraphPin* Source, UEdGraphPin* Target)
    {
        if (!Source || !Target || !Source->GetSchema()->TryCreateConnection(Source, Target))
        {
            UE_LOG(LogTemp, Error, TEXT("Phoenix menu could not link %s to %s"),
                   Source ? *Source->PinName.ToString() : TEXT("<missing>"),
                   Target ? *Target->PinName.ToString() : TEXT("<missing>"));
            bLinked = false;
        }
    }

    UK2Node_CallFunction* Call(UEdGraph& Graph, UClass* Type, const FName Name)
    {
        UFunction* NativeFunction = Type->FindFunctionByName(Name);
        checkf(NativeFunction, TEXT("Missing engine function %s"), *Name.ToString());
        return Node<UK2Node_CallFunction>(Graph, [NativeFunction](UK2Node_CallFunction& New)
        {
            New.SetFromFunction(NativeFunction);
        });
    }

    UK2Node_VariableGet* Get(UEdGraph& Graph, const FName Name)
    {
        return Node<UK2Node_VariableGet>(Graph, [Name](UK2Node_VariableGet& New)
        {
            New.VariableReference.SetSelfMember(Name);
        });
    }

    void AddText(UEdGraph& Graph, UK2Node_FunctionEntry& Entry, const FName InputName,
                 const FName WidgetName, UEdGraphPin* Then = nullptr)
    {
        auto* Convert = Call(Graph, UKismetTextLibrary::StaticClass(), TEXT("Conv_StringToText"));
        auto* Set = Call(Graph, UTextBlock::StaticClass(), TEXT("SetText"));
        auto* Target = Get(Graph, WidgetName);
        Link(Input(Entry, InputName, UEdGraphSchema_K2::PC_String), Pin(*Convert, TEXT("InString")));
        Link(Pin(*Convert, UEdGraphSchema_K2::PN_ReturnValue), Pin(*Set, TEXT("InText")));
        Link(Target->GetValuePin(), Pin(*Set, UEdGraphSchema_K2::PN_Self));
        Link(Then ? Then : Pin(Entry, UEdGraphSchema_K2::PN_Then), Pin(*Set, UEdGraphSchema_K2::PN_Execute));
    }

    void ButtonRequest(const FName ButtonName, const TCHAR* Prefix, const FName ValueWidget = NAME_None,
                       UClass* ValueType = nullptr, const FName ValueFunction = NAME_None)
    {
        UEdGraph& Graph = *FBlueprintEditorUtils::FindEventGraph(&BP);
        const auto* Component = FindFProperty<FObjectProperty>(BP.SkeletonGeneratedClass, ButtonName);
        const auto* Delegate = FindFProperty<FMulticastDelegateProperty>(UButton::StaticClass(), TEXT("OnClicked"));
        check(Component && Delegate);
        auto* Click = Node<UK2Node_ComponentBoundEvent>(Graph, [Component, Delegate](UK2Node_ComponentBoundEvent& Event)
        {
            Event.InitializeComponentBoundEventParams(Component, Delegate);
        });
        auto* Set = Node<UK2Node_VariableSet>(Graph, [](UK2Node_VariableSet& New)
        {
            New.VariableReference.SetSelfMember(TEXT("PendingRequest"));
        });
        Link(Pin(*Click, UEdGraphSchema_K2::PN_Then), Pin(*Set, UEdGraphSchema_K2::PN_Execute));
        UEdGraphPin* Request = Set->FindPin(TEXT("PendingRequest"), EGPD_Input);
        if (!Request)
        {
            UE_LOG(LogTemp, Error, TEXT("Phoenix menu could not find the request input pin."));
            bLinked = false;
            return;
        }
        if (ValueWidget.IsNone())
        {
            GetDefault<UEdGraphSchema_K2>()->TrySetDefaultValue(*Request, Prefix);
            return;
        }
        auto* NativeValue = Call(Graph, ValueType, ValueFunction);
        Link(Get(Graph, ValueWidget)->GetValuePin(), Pin(*NativeValue, UEdGraphSchema_K2::PN_Self));
        UEdGraphPin* Value = Pin(*NativeValue, UEdGraphSchema_K2::PN_ReturnValue);
        if (ValueType == UEditableTextBox::StaticClass())
        {
            auto* Convert = Call(Graph, UKismetTextLibrary::StaticClass(), TEXT("Conv_TextToString"));
            Link(Value, Pin(*Convert, TEXT("InText")));
            Value = Pin(*Convert, UEdGraphSchema_K2::PN_ReturnValue);
        }
        auto* Concat = Call(Graph, UKismetStringLibrary::StaticClass(), TEXT("Concat_StrStr"));
        GetDefault<UEdGraphSchema_K2>()->TrySetDefaultValue(*Pin(*Concat, TEXT("A")), Prefix);
        Link(Value, Pin(*Concat, TEXT("B")));
        Link(Pin(*Concat, UEdGraphSchema_K2::PN_ReturnValue), Request);
    }

    UWidgetBlueprint& BP;
    UWidgetTree& Tree;
    bool bLinked = true;
};

bool VerifyMenu(UClass& MenuClass)
{
    if (MenuClass.GetSuperClass() != UUserWidget::StaticClass())
    {
        UE_LOG(LogTemp, Error, TEXT("Unexpected UserWidget parent."));
        return false;
    }

    auto* Menu = NewObject<UUserWidget>(GetTransientPackage(), &MenuClass);
    if (!Menu || !Menu->Initialize())
    {
        UE_LOG(LogTemp, Error, TEXT("Unable to initialize UserWidget."));
        return false;
    }

    const auto CheckText = [Menu](const FName Name, const TCHAR* Expected)
    {
        const auto* Label = Cast<UTextBlock>(Menu->GetWidgetFromName(Name));
        return Label && Label->GetText().ToString() == Expected;
    };
    const auto UpdateText = [Menu](const FName FunctionName, const FName ParameterName, const TCHAR* Value)
    {
        UFunction* Function = Menu->FindFunction(FunctionName);
        const auto* Argument = Function ? FindFProperty<FStrProperty>(Function, ParameterName) : nullptr;
        if (!Argument || !Argument->HasAnyPropertyFlags(CPF_Parm))
        {
            UE_LOG(LogTemp, Error, TEXT("Missing string parameter %s on %s."), *ParameterName.ToString(), *FunctionName.ToString());
            return false;
        }

        FStructOnScope Parameters(Function);
        Argument->SetPropertyValue_InContainer(Parameters.GetStructMemory(), FString(Value));
        Menu->ProcessEvent(Function, Parameters.GetStructMemory());
        return true;
    };

    const TCHAR* Rows = TEXT("A1|Community match|Drydock|2\nB2|Duel|Katabatic|4");
    if (!UpdateText(TEXT("SetStatus"), TEXT("Status"), TEXT("Connected"))
        || !CheckText(TEXT("MenuStatus"), TEXT("Connected"))
        || !UpdateText(TEXT("SetLobbies"), TEXT("Lobbies"), Rows)
        || !CheckText(TEXT("LobbyRows"), Rows))
    {
        UE_LOG(LogTemp, Error, TEXT("Status or lobby rows did not update. Status [%s], rows [%s]."), *CastChecked<UTextBlock>(Menu->GetWidgetFromName(TEXT("MenuStatus")))->GetText().ToString(), *CastChecked<UTextBlock>(Menu->GetWidgetFromName(TEXT("LobbyRows")))->GetText().ToString());
        return false;
    }

    UFunction* SetProgress = Menu->FindFunction(TEXT("SetProgress"));
    const auto* Amount = SetProgress ? FindFProperty<FFloatProperty>(SetProgress, TEXT("Progress")) : nullptr;
    const auto* Detail = SetProgress ? FindFProperty<FStrProperty>(SetProgress, TEXT("Detail")) : nullptr;
    const auto* Bar = Cast<UProgressBar>(Menu->GetWidgetFromName(TEXT("SyncProgress")));
    if (!Amount || !Detail || !Bar)
    {
        UE_LOG(LogTemp, Error, TEXT("Missing progress function, parameters, or progress bar."));
        return false;
    }

    FStructOnScope Parameters(SetProgress);
    Amount->SetPropertyValue_InContainer(Parameters.GetStructMemory(), 0.4f);
    Detail->SetPropertyValue_InContainer(Parameters.GetStructMemory(), FString(TEXT("Downloading")));
    Menu->ProcessEvent(SetProgress, Parameters.GetStructMemory());
    if (!FMath::IsNearlyEqual(Bar->GetPercent(), 0.4f) || !CheckText(TEXT("ProgressDetail"), TEXT("Downloading")))
    {
        UE_LOG(LogTemp, Error, TEXT("Progress or detail did not update."));
        return false;
    }

    const auto* Request = FindFProperty<FStrProperty>(&MenuClass, TEXT("PendingRequest"));
    auto* Entry = Cast<UEditableTextBox>(Menu->GetWidgetFromName(TEXT("MatchId")));
    auto* Mode = Cast<UComboBoxString>(Menu->GetWidgetFromName(TEXT("ModeChoice")));
    if (!Request || !Entry || !Mode || !Request->GetPropertyValue_InContainer(Menu).IsEmpty())
    {
        UE_LOG(LogTemp, Error, TEXT("Missing controls or PendingRequest is nonempty."));
        return false;
    }

    if (Mode->GetOptionCount() != 3 || Mode->GetOptionAtIndex(0) != TEXT("ctf") || Mode->GetOptionAtIndex(2) != TEXT("ta_arena"))
    {
        UE_LOG(LogTemp, Error, TEXT("The saved widget did not restore its three mode options."));
        return false;
    }
    Entry->SetText(FText::FromString(TEXT("B2")));
    Mode->SetSelectedOption(TEXT("tdm"));
    const TPair<FName, FString> Actions[] = {
        {TEXT("RefreshButton"), TEXT("REFRESH")},
        {TEXT("JoinButton"), TEXT("JOIN|B2")},
        {TEXT("ModeButton"), TEXT("MODE|tdm")},
        {TEXT("QuitButton"), TEXT("QUIT")}
    };
    for (const auto& Action : Actions)
    {
        auto* Button = Cast<UButton>(Menu->GetWidgetFromName(Action.Key));
        if (!Button)
        {
            UE_LOG(LogTemp, Error, TEXT("Missing request button."));
            return false;
        }
        Button->OnClicked.Broadcast();
        if (Request->GetPropertyValue_InContainer(Menu) != Action.Value)
        {
            UE_LOG(LogTemp, Error, TEXT("Button %s sent [%s], expected [%s]."), *Action.Key.ToString(), *Request->GetPropertyValue_InContainer(Menu), *Action.Value);
            return false;
        }
        Request->SetPropertyValue_InContainer(Menu, FString());
    }
    for (const FMenuPage& Page : MenuPages)
    {
        auto* Button = Cast<UButton>(Menu->GetWidgetFromName(FName(Page.Component)));
        if (!Button) return false;
        Button->OnClicked.Broadcast();
        if (Request->GetPropertyValue_InContainer(Menu) != Page.Request)
        {
            UE_LOG(LogTemp, Error, TEXT("Navigation did not request %s."), Page.Request);
            return false;
        }
        Request->SetPropertyValue_InContainer(Menu, FString());
    }
    return true;
}

}

int32 UPhoenixMenuBuildCommandlet::Main(const FString& Params)
{
    if (FParse::Param(*Params, TEXT("PlayerRoll")))
    {
        return BuildRoll(FParse::Param(*Params, TEXT("VerifyOnly")));
    }
    const FString LongName = TEXT("/Game/Community/PhoenixMenu/WBP_PhoenixMenu");
    if (FParse::Param(*Params, TEXT("VerifyOnly")))
    {
        const FString ClassPath = LongName + TEXT(".WBP_PhoenixMenu_C");
        UClass* MenuClass = LoadClass<UUserWidget>(nullptr, *ClassPath);
        if (!MenuClass || !VerifyMenu(*MenuClass))
        {
            UE_LOG(LogTemp, Error, TEXT("Phoenix menu widget contract check failed."));
            return 1;
        }
        UE_LOG(LogTemp, Display, TEXT("PHOENIX_MENU_VERIFIED|%s"), *ClassPath);
        return 0;
    }
    if (FPackageName::DoesPackageExist(LongName))
    {
        UE_LOG(LogTemp, Error, TEXT("Use a fresh authoring checkout to preserve the existing widget."));
        return 2;
    }
    UPackage* Package = CreatePackage(*LongName);
    UWidgetBlueprintFactory* Factory = NewObject<UWidgetBlueprintFactory>();
    Factory->ParentClass = UUserWidget::StaticClass();
    auto* Widget = Cast<UWidgetBlueprint>(Factory->FactoryCreateNew(
        UWidgetBlueprint::StaticClass(), Package, FName(TEXT("WBP_PhoenixMenu")), RF_Public | RF_Standalone,
        nullptr, GWarn));
    if (!Widget || !Widget->WidgetTree || !FMenuAuthor(*Widget).Build())
    {
        UE_LOG(LogTemp, Error, TEXT("Phoenix menu Blueprint generation failed."));
        return 1;
    }
    FAssetRegistryModule::AssetCreated(Widget);
    const FString Filename = FPackageName::LongPackageNameToFilename(LongName, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs Save;
    Save.TopLevelFlags = RF_Public | RF_Standalone;
    if (!UPackage::SavePackage(Package, Widget, *Filename, Save))
    {
        return 1;
    }
    UE_LOG(LogTemp, Display, TEXT("PHOENIX_MENU_WIDGET|%s"), *Widget->GeneratedClass->GetPathName());
    return 0;
}
