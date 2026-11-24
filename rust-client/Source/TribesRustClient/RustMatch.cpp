#include "RustMatch.h"

#include "HAL/PlatformProcess.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformTime.h"
#include "Misc/Paths.h"

namespace
{
template <typename T>
T Bind(void* Library, const TCHAR* Name)
{
    return reinterpret_cast<T>(FPlatformProcess::GetDllExport(Library, Name));
}
}

FRustMatch::~FRustMatch()
{
    Close();
}

void FRustMatch::Close()
{
    if (Client)
    {
        Destroy(Client);
        Client = nullptr;
    }
    if (Library)
    {
        FPlatformProcess::FreeDllHandle(Library);
        Library = nullptr;
    }
}

bool FRustMatch::Open(const FString& Endpoint, const FString& MapPath, uint8 Team, FString& Error)
{
    const FString Dll = FPaths::ConvertRelativePathToFull(FPaths::ProjectDir() / TEXT("RustSdk/tribes_rust.dll"));
    Library = FPlatformProcess::GetDllHandle(*Dll);
    if (!Library)
    {
        Error = TEXT("Could not load tribes_rust.dll.");
        return false;
    }
    const auto Version = Bind<decltype(&t3rust_abi_version)>(Library, TEXT("t3rust_abi_version"));
    const auto Frequency = Bind<decltype(&t3rust_tick_hz)>(Library, TEXT("t3rust_tick_hz"));
    const auto CreateWorld = Bind<decltype(&t3rust_world_create)>(Library, TEXT("t3rust_world_create"));
    const auto DestroyWorld = Bind<decltype(&t3rust_world_destroy)>(Library, TEXT("t3rust_world_destroy"));
    const auto MapOfWorld = Bind<decltype(&t3rust_world_read_map)>(Library, TEXT("t3rust_world_read_map"));
    const auto GeometrySize = Bind<decltype(&t3rust_world_geometry_size)>(Library, TEXT("t3rust_world_geometry_size"));
    const auto ReadTerrain = Bind<decltype(&t3rust_world_read_terrain)>(Library, TEXT("t3rust_world_read_terrain"));
    const auto ReadSolids = Bind<decltype(&t3rust_world_read_solids)>(Library, TEXT("t3rust_world_read_solids"));
    const auto CreateClient = Bind<decltype(&t3rust_client_create)>(Library, TEXT("t3rust_client_create"));
    const auto SetAdmission = Bind<decltype(&t3rust_client_set_admission)>(Library, TEXT("t3rust_client_set_admission"));
    const auto EnablePrediction = Bind<decltype(&t3rust_client_enable_prediction)>(Library, TEXT("t3rust_client_enable_prediction"));
    Destroy = Bind<decltype(Destroy)>(Library, TEXT("t3rust_client_destroy"));
    Advance = Bind<decltype(Advance)>(Library, TEXT("t3rust_client_update"));
    Loaded = Bind<decltype(Loaded)>(Library, TEXT("t3rust_client_mark_loaded"));
    CurrentPlayer = Bind<decltype(CurrentPlayer)>(Library, TEXT("t3rust_client_player"));
    ReadMap = Bind<decltype(ReadMap)>(Library, TEXT("t3rust_client_read_map"));
    ReadState = Bind<decltype(ReadState)>(Library, TEXT("t3rust_client_read_state"));
    ReadPrediction = Bind<decltype(ReadPrediction)>(Library, TEXT("t3rust_client_read_predicted_pilot"));
    ReadEvent = Bind<decltype(ReadEvent)>(Library, TEXT("t3rust_client_next_event"));
    if (!Version || Version() != T3RUST_ABI_VERSION || !Frequency || !CreateWorld || !DestroyWorld ||
        !MapOfWorld || !GeometrySize || !ReadTerrain || !ReadSolids || !CreateClient || !Destroy ||
        !Advance || !CurrentPlayer || !ReadMap || !ReadState || !ReadEvent || !EnablePrediction || !ReadPrediction || !SetAdmission || !Loaded)
    {
        Error = TEXT("Rust library exports do not match this client build.");
        return false;
    }
    TickHz = Frequency();
    if (TickHz == 0)
    {
        Error = TEXT("Rust library returned an invalid tick frequency.");
        return false;
    }

    const FTCHARToUTF8 Path(*MapPath);
    T3RustWorld* World = nullptr;
    if (CreateWorld(Path.Get(), Path.Length(), &World) != T3RUST_OK)
    {
        Error = TEXT("The local map package failed Rust validation.");
        return false;
    }
    bool bRead = MapOfWorld(World, &Map) == T3RUST_OK && GeometrySize(World, &Geometry) == T3RUST_OK &&
        Geometry.columns >= 2 && Geometry.columns <= 257 && Geometry.rows >= 2 && Geometry.rows <= 257 && Geometry.solid_count <= 128;
    if (bRead)
    {
        Terrain.SetNumUninitialized(Geometry.columns * Geometry.rows);
        Solids.SetNumUninitialized(Geometry.solid_count);
        bRead = ReadTerrain(World, Terrain.GetData(), Terrain.Num()) == T3RUST_OK &&
            ReadSolids(World, Solids.GetData(), Solids.Num()) == T3RUST_OK;
    }
    if (!bRead)
    {
        DestroyWorld(World);
        Error = TEXT("Could not read validated terrain geometry.");
        return false;
    }
    const FTCHARToUTF8 Address(*Endpoint);
    const T3RustStatus Connected = CreateClient(Address.Get(), Address.Length(), Team, &Client);
    const bool bPredictionReady = Connected == T3RUST_OK && EnablePrediction(Client, World) == T3RUST_OK;
    DestroyWorld(World);
    if (!bPredictionReady)
    {
        Error = TEXT("Could not initialize the Rust match connection and prediction.");
        return false;
    }
    const FString Admission = FPlatformMisc::GetEnvironmentVariable(TEXT("T3RUST_ADMISSION"));
    if (!Admission.IsEmpty())
    {
        const FTCHARToUTF8 Key(*Admission);
        if (SetAdmission(Client, Key.Get(), Key.Length()) != T3RUST_OK)
        {
            Error = TEXT("Invalid Rust match admission.");
            return false;
        }
    }
    JoinStarted = 0.0;
    return true;
}

void FRustMatch::MarkLoaded()
{
    Loaded(Client);
}

bool FRustMatch::Update(const T3RustControls& Controls, FString& Error)
{
    // Unreal can spend time finishing its first frame after Open. The host
    // only gets a chance to answer after the first network update.
    if (JoinStarted == 0.0) JoinStarted = FPlatformTime::Seconds();
    if (Advance(Client, &Controls) != T3RUST_OK)
    {
        Error = TEXT("Rust match connection failed.");
        return false;
    }
    if (!bVerified)
    {
        T3RustMap Remote{};
        const T3RustStatus Status = ReadMap(Client, &Remote);
        if (Status == T3RUST_NOT_READY)
        {
            if (FPlatformTime::Seconds() - JoinStarted < 15.0) return true;
            Error = TEXT("The Rust host did not confirm admission in time.");
            return false;
        }
        if (Status != T3RUST_OK || FMemory::Memcmp(&Remote, &Map, sizeof(Map)) != 0)
        {
            Error = TEXT("The server's map fingerprint differs from the local package.");
            return false;
        }
        bVerified = true;
    }
    const T3RustStatus Status = ReadState(Client, &State);
    if (Status == T3RUST_OK) bHasState = true;
    else if (Status != T3RUST_NOT_READY)
    {
        Error = TEXT("Could not read the Rust match state.");
        return false;
    }
    bHasPrediction = ReadPrediction(Client, &Prediction) == T3RUST_OK;
    return true;
}

bool FRustMatch::NextEvent(T3RustEvent& Event)
{
    return Ready() && ReadEvent(Client, &Event) == T3RUST_OK;
}

uint32 FRustMatch::Player() const
{
    return Ready() ? CurrentPlayer(Client) : 0;
}
