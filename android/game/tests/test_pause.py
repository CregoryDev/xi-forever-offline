"""Host checks for the Android guest pause clock."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
GAME = HERE.parent
sys.path.insert(0, str(GAME))
import pause_native  # noqa: E402
from apply import replace  # noqa: E402

CLIENT = None


class Native(unittest.TestCase):
    def test_contended_guest_lock_parks_until_resume(self):
        if CLIENT is None:
            self.skipTest("pass --client to exercise the pinned guest runtime")
        javac = os.environ.get("JAVA_HOME") or str(Path(shutil.which("javac")).resolve().parents[1])
        jni = Path(javac) / "include"
        with tempfile.TemporaryDirectory() as work:
            temp = Path(work)
            out = self.pause_sources()
            runtime = temp / "runtime"
            shutil.copytree(CLIENT / "runtime", runtime, ignore=shutil.ignore_patterns("*.c", "*.cpp"))
            portable = runtime / "portable"
            for name in ("gthread.c", "plat.h", "xifo_clock.c", "xifo_clock.h"):
                (portable / name).write_bytes(out["runtime/portable/" + name])
            kobj = portable / "winapi/kobj.c"
            kobj.write_bytes(out["runtime/portable/winapi/kobj.c"])
            shutil.copyfile(CLIENT / "runtime/portable/plat_posix.c", portable / "plat_posix.c")
            binary = temp / "guest-lock"
            subprocess.run([os.environ.get("CC", "cc"), "-std=gnu11", "-pthread", "-D__ANDROID__", "-D_GNU_SOURCE",
                            "-ffunction-sections", "-fdata-sections", "-I", jni, "-I", jni / "linux",
                            "-I", runtime, "-I", portable,
                            HERE / "guest_lock_harness.c", portable / "gthread.c", portable / "xifo_clock.c",
                            portable / "plat_posix.c", kobj, "-Wl,--gc-sections",
                            "-Wl,--wrap=pthread_cond_wait,--wrap=plat_wait32_ms,--wrap=rt_monotonic_ns", "-o", binary],
                           check=True, timeout=40)
            subprocess.run([binary], check=True, timeout=12)

    def test_guest_clock(self):
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / "clock"
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                            "-I", GAME, HERE / "guest_clock_harness.c", "-o", binary],
                           check=True, timeout=20)
            subprocess.run([binary], check=True, timeout=5)

    def pause_sources(self):
        out = {name: (CLIENT / name).read_bytes() for name in pause_native.FILES}
        pause_native.stage(out, replace, GAME, "2026-12-03")
        return out

    def test_audio_opened_during_pause_stays_stopped(self):
        if CLIENT is None:
            self.skipTest("pass --client to exercise the pinned DirectSound wrapper")
        source = self.pause_sources()["runtime/portable/winapi/dsound.c"].decode()
        controls = source[source.index("static SDL_AudioStream *g_stream;"):source.index("static uint32_t g_ds;")]
        opener = source[source.index("static int audio_open_locked(void)"):source.index("/* --- objects ")]
        with tempfile.TemporaryDirectory() as work:
            harness = Path(work) / "audio.c"
            binary = Path(work) / "audio"
            harness.write_text("""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#define SDL_INIT_AUDIO 1
#define SDL_AUDIO_F32 1
#define SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK 1
#define SDL_HINT_AUDIO_DEVICE_SAMPLE_FRAMES "frames"
#define OUT_RATE 48000
typedef struct { int format, channels, rate; } SDL_AudioSpec;
typedef struct { bool running; } SDL_AudioStream;
static SDL_AudioStream stream;
static int opens, starts, stops;
static void *audio_callback;
#define SDL_InitSubSystem(flags) true
#define SDL_GetError() ""
#define SDL_SetHint(name, value) ((void)0)
#define rt_log(...) ((void)0)
static SDL_AudioStream *SDL_OpenAudioDeviceStream(int device, const SDL_AudioSpec *spec, void *callback, void *data)
{
    opens++;
    return &stream;
}
static void SDL_ResumeAudioStreamDevice(SDL_AudioStream *audio) { starts++; audio->running = true; }
static void SDL_PauseAudioStreamDevice(SDL_AudioStream *audio) { stops++; audio->running = false; }
""" + controls + opener + """
int main(void)
{
    xifo_dsound_set_paused(true);
    assert(audio_open() && audio_open() && opens == 1 && starts == 0 && !stream.running);
    xifo_dsound_set_paused(false);
    assert(starts == 1 && stream.running);
    xifo_dsound_set_paused(true);
    assert(stops == 1 && !stream.running);
    xifo_dsound_set_paused(false);
    assert(starts == 2 && stream.running);
}
""", encoding="ascii")
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-pthread", "-D__ANDROID__",
                            harness, "-o", binary], check=True, timeout=20)
            subprocess.run([binary], check=True, timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", type=Path)
    args, remaining = parser.parse_known_args()
    CLIENT = args.client
    unittest.main(argv=[sys.argv[0], *remaining])
