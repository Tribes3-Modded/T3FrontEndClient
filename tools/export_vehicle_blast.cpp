// Offline asset export only. The team's Longwater source stays outside this repository.
// From the repo root in an x64 VS 2022 developer prompt, set SILL to TheSill\Source\Longwater.
// Verify SillMix.h SHA-256 9327f435b21e4be8d0ab17665e6039a49b935729f558ea585cbbbb0c50881b7a.
// cl /std:c++17 /O2 /EHsc /I"%SILL%" /Fo"%TEMP%\blast.obj" /Fe"%TEMP%\blast.exe" tools\export_vehicle_blast.cpp
// "%TEMP%\blast.exe"
#include "SillMix.h"
#include <array>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <string>

static void little_endian(std::ostream& out, std::uint32_t value, int bytes = 4) {
    for (int i = 0; i < bytes; ++i) {
        out.put(static_cast<char>(value & 0xff));
        value >>= 8;
    }
}

static bool write_wave(const std::string& path, const SillAudio::FClip& clip) {
    std::ofstream out(path, std::ios::binary);
    const auto bytes = static_cast<std::uint32_t>(clip.PCM.size() * 2);
    out.write("RIFF", 4);
    little_endian(out, 36 + bytes);
    out.write("WAVEfmt ", 8);
    little_endian(out, 16);
    little_endian(out, 1, 2);  // PCM
    little_endian(out, 1, 2);  // Mono for positional playback
    little_endian(out, SillAudio::Rate);
    little_endian(out, SillAudio::Rate * 2);
    little_endian(out, 2, 2);
    little_endian(out, 16, 2);
    out.write("data", 4);
    little_endian(out, bytes);
    for (const float sample : clip.PCM) {
        little_endian(out, static_cast<std::uint16_t>(std::lround(sample * 32767.0)), 2);
    }
    out.close();
    return out.good();
}

// Shape the team's dry mono take offline, keeping a single attack and a
// single spatial voice. Two short, pitch-shifted copies thicken the crack
// and pressure front. Save headroom for other effects in the game mixer.
static void master(SillAudio::FClip& clip) {
    const auto dry = clip.PCM;
    const auto read = [&](double offset) {
        if (offset < 0 || offset >= dry.size() - 1) return 0.0;
        const auto i = static_cast<std::size_t>(offset);
        return dry[i] + (dry[i + 1] - dry[i]) * (offset - i);
    };
    double low = 0, body = 0, dc = 0, out = 0, roll = 0;
    for (std::size_t i = 0; i < dry.size(); ++i) {
        const double t = static_cast<double>(i) / SillAudio::Rate;
        const double pressure = read((t - .008) * .72 * SillAudio::Rate);
        const double snap = read((t - .003) * 1.31 * SillAudio::Rate);
        low += .058 * (pressure - low);
        body += .11 * (dry[i] - body);
        const double hit = 1.32 * snap * std::exp(-t / .046)
                         + (1.22 * pressure + .68 * low) * std::exp(-t / .27);
        // Scatter the early reflections, then let the original thunder roll out.
        const double slap = .51 * read(t * SillAudio::Rate - 983)
                          - .34 * read(t * SillAudio::Rate - 1777)
                          + .26 * read(t * SillAudio::Rate - 3001);
        // Fill the gap between impact and air wash with the low end of
        // the original thunder. Leave the late air quiet under weapon cues.
        const double thunder = read((t + .22) * .81 * SillAudio::Rate);
        roll += .11 * (thunder - roll);
        // Smear the crack into a short tearing sound without a second trigger.
        const double tear = .68 * read((t - .014) * .49 * SillAudio::Rate)
                          - .48 * read((t - .063) * .37 * SillAudio::Rate);
        const double mix = dry[i] * (.32 + 1.73 * std::exp(-t / .17))
                         + .53 * body + hit + (slap + tear) * std::exp(-t / .51)
                         + (1.38 * roll + .68 * thunder) * (1. - std::exp(-t / .036)) * std::exp(-t / .62);
        dc += .007 * (mix - dc);
        const double fade = std::min(1., (dry.size() - 1 - i) / 2400.);
        // Smooth the saturated edge to control peaks between samples.
        out += .63 * (std::tanh(mix - dc) - out);
        clip.PCM[i] = static_cast<float>(.70 * out * fade);
    }
}

int main() {
    constexpr auto charge = SillAudio::EBlast::Carrier;
    static_assert(SillAudio::Rate == 24000 && static_cast<unsigned>(charge) == 3);
    std::array<SillAudio::FClip, 3> clips;
    for (unsigned i = 0; i < clips.size(); ++i) {
        // Use FMixer's exact seeds for the dry warhead bank, before any scene effects.
        clips[i].BakeWarhead(charge, 7319u + static_cast<unsigned>(charge) * 1777u + i * 313u);
        if (clips[i].PCM.size() != 66000) {
            std::cerr << "Unexpected carrier clip length\n";
            return 1;
        }
        master(clips[i]);
        for (const float sample : clips[i].PCM) {
            if (!std::isfinite(sample) || std::abs(sample) > 0.7943f) {
                std::cerr << "Invalid sample or less than 2 dB headroom\n";
                return 1;
            }
        }
    }
    for (unsigned i = 0; i < clips.size(); ++i) {
        const auto path = "runtime-fixes/vehicle_blast_" + std::to_string(i + 1) + ".wav";
        if (!write_wave(path, clips[i])) {
            std::cerr << "Failed to write " << path << '\n';
            return 1;
        }
    }
}
