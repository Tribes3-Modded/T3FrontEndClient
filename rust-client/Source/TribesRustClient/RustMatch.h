#pragma once

#include "CoreMinimal.h"
#include "tribes_rust.h"

class FRustMatch
{
public:
    FRustMatch() = default;
    ~FRustMatch();

    bool Open(const FString& Endpoint, const FString& MapPath, uint8 Team, FString& Error);
    bool Update(const T3RustControls& Controls, FString& Error);
    bool NextEvent(T3RustEvent& Event);
    void MarkLoaded();
    bool Ready() const { return bVerified && bHasState; }
    const T3RustPilot* PredictedPilot() const { return bHasPrediction ? &Prediction : nullptr; }
    uint32 Player() const;
    uint32 TickHz = 60;
    T3RustMap Map{};
    T3RustState State{};
    T3RustGeometrySize Geometry{};
    TArray<T3RustPoint> Terrain;
    TArray<T3RustSolidBox> Solids;

private:
    FRustMatch(const FRustMatch&) = delete;
    FRustMatch& operator=(const FRustMatch&) = delete;
    void Close();

    void* Library = nullptr;
    T3RustClient* Client = nullptr;
    bool bVerified = false;
    bool bHasState = false;
    bool bHasPrediction = false;
    double JoinStarted = 0.0;
    T3RustPilot Prediction{};

    decltype(&t3rust_client_destroy) Destroy = nullptr;
    decltype(&t3rust_client_update) Advance = nullptr;
    decltype(&t3rust_client_mark_loaded) Loaded = nullptr;
    decltype(&t3rust_client_player) CurrentPlayer = nullptr;
    decltype(&t3rust_client_read_map) ReadMap = nullptr;
    decltype(&t3rust_client_read_state) ReadState = nullptr;
    decltype(&t3rust_client_read_predicted_pilot) ReadPrediction = nullptr;
    decltype(&t3rust_client_next_event) ReadEvent = nullptr;
};
