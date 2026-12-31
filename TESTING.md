# Testing Easy Effects (NetLinux variant)

The tests and their scripts are in [`util/tests/`](util/tests/). Paths on this page are from the top of the source
folder. To build first, see [BUILDING.md](BUILDING.md); for what this variant is, see the [README](README.md).

| Path | Content |
|---|---|
| `util/tests/full.sh` | Builds, tests, measures and reports, with one command |
| `util/tests/integration/` | The tests that run the application |
| `util/tests/vm/` | The virtual machine tests |
| `util/tests/*.cpp` | The unit tests |
| `util/tests/measure.py`, `interface_handlers.py`, `features.json` | How the coverage figures are made |
| `util/tests/document.py` | Writes the results at the end of this page |

The programs that the tests need are installed with `packaging/install-deps.sh`.

There are three kinds of test. Use the first one that can show the problem, because it
is the fastest and the easiest to repeat.

| Kind | What runs | What it is for | Time |
|---|---|---|---|
| Unit (`*.cpp`) | One function | Calculations, parsing | Milliseconds |
| Integration (`util/tests/integration/`) | Easy Effects, PipeWire and WirePlumber | Sound, effect order, presets, devices, input, interface | About 10 minutes, or seconds for one test |
| Virtual machine (`util/tests/vm/`) | A whole system with emulated sound cards | Real drivers, USB hotplug, sleep, boot | About 1 minute per test |

None of them touches the audio, the settings or the screen of the person who
runs them.

## Everything with one command

    util/tests/full.sh

It works on a server without a screen or a sound card, for example from `cron`
or over `ssh`, and needs no special permission. It builds Easy Effects twice,
runs all the tests with both, measures, and removes what the tests started. The
builds stay, to be faster the next time. The report is
`test-results/full/report.html`, and the result is 0 only when every limit is met. These are the least that a release needs:

| What | Limit | How it is measured |
|---|---|---|
| Tests that pass | 95 % of those that ran, with each of the two builds | `integration/run.py`, by category. The report lists every failure, also above the limit, because the aim is 100 %. Skipped tests and those that passed the second time are counted apart. Reasons that are known can be written in `known_failures.json`, in `util/tests/`, which does not exist while there is none |
| Code | 80 % of the lines | `gcov` |
| What a user can do | 80 % | `measure.py`, see below |

The code of the window is not in the 80 % of the lines, because `gcov` does not
know QML. That is why the last one exists. `interface_handlers.py` finds in the
source every control that answers to the user. For the build with coverage it
also makes each one write to the log when it is used. So the report knows what
the tests really operated, and nobody has to declare it. What is not a control,
as the effects, the commands and the devices, is in `features.json`, with the
tests that check it. There are four levels:

| Level | Meaning | Counts |
|---|---|---|
| Not tested | No test operates it | No |
| It runs | A test operates it without a crash | No |
| It changes something | Its setting changes, the window shows something else, or the sound changes | Yes |
| Its result is checked | A test compares the result with the right one | Yes |

What needs real hardware, as Bluetooth, is listed apart and does not count.

## Integration tests

    cmake -B build -G Ninja -DENABLE_INTEGRATION_TESTS=ON && cmake --build build
    ctest --test-dir build --output-on-failure

Or without ctest, which is more convenient during development:

    util/tests/integration/run.py                          # everything
    util/tests/integration/run.py "known.*" order          # some tests
    util/tests/integration/run.py --list
    util/tests/integration/run.py --binary /usr/bin/easyeffects

They are not enabled by default because they take minutes and need more
programs: `python3-numpy`, `pipewire`, `wireplumber` 0.5 or newer, and
`dbus-daemon`. The interface tests also need `Xvfb`, `xdotool`, `python3-gi` and
the Atspi introspection data. The tray and the global shortcuts need `python3-dbus`, and the full screen `openbox`. The emulated card of `headphones.*` needs a C compiler and the development files of PipeWire. With `bubblewrap` the tests do not share the lock
that LSP plugins use in all the programs of the user, which can stop them. Tests whose requirements or effect plugins are not
installed are reported as skipped.

### How they work

Each test has its own temporary home folders, D-Bus bus, PipeWire and
WirePlumber, with null sinks as sound cards. A WAV file is played to Easy
Effects, and what arrives to the sound card is recorded and measured.

    test signal -> pw-play -> Easy Effects -> "speakers" -> pw-record -> measurement

The null sinks do not change the samples. This allows two kinds of checks:

- **Against a known answer.** An equalizer band of +9 dB must give +9 dB, a
  limiter must keep the peak below its threshold, a convolution must match the
  calculated one. They do not need a reference version.
- **Against another run.** Two versions, or the two pipeline modes, must give the
  same samples. An effect that does not repeat itself, such as the ones with an
  oscillator, is compared with its own usual variation.

Every test also fails if Easy Effects crashes, does not quit, or writes QML
errors to its log.

Most tests run in two modes. `nodes` uses one PipeWire node per effect, and
`single` runs all the effects inside our virtual sink.

### What is covered

Every test, what it checks and its latest result are listed in [Latest results](#latest-results) at the end of this page.

### When a test fails

The folder `test-results` (see `--artifacts`) has one folder per failed test
with the recordings, the log of Easy Effects and the ones of the other
programs, besides `results.json` and `junit.xml` for all of them. Use `--keep` to have the folders of the
tests that pass too.

`random_changes` prints its seed. Repeat it with `--seed`.

The `memory` test takes half a minute. For a long run use, for example,
`--minutes 120 memory`. It is skipped with the memory checker enabled.

### Finding memory errors

This is how the tests find most defects, because many wrong memory accesses do
not crash:

    cmake -B build-asan -G Ninja -DCMAKE_BUILD_TYPE=Debug -DENABLE_SANITIZER=ON
    cmake --build build-asan
    util/tests/integration/run.py --binary build-asan/src/easyeffects -j 2 --retries 3

That build is slow. If the machine cannot keep up, PipeWire loses audio blocks
and a comparison fails. `passthrough` is skipped because of that. That is what
`--retries` is for: the report always says
when a test needed more than one attempt and why the first one failed. Do not
use it with normal builds.

### Adding a test

Add a function to `util/tests/integration/scenarios.py`:

    @test()
    def mute(t, name):
        """The first line is shown by --list."""
        with t.session() as s:
            begin(s, {"p": [("equalizer#0", equalizer(a=(1000, 6)))]}, load="p")
            out = s.capture(audio.padded(audio.stereo(audio.tone(1000, 2))))
            s.stop()
        t.note(f"{audio.rms_db(audio.middle(out)):.1f} dB")
        check(...)

- Wait for a condition with `wait_for` instead of sleeping.
- Do not run anything heavy at the same time. PipeWire loses audio blocks in a
  busy machine and the comparisons fail.
- Break the code on purpose once, to see that the test fails.
- When fixing a bug, add the test that would have found it.

### Problems that people report

`actions.py` has what people do every day, such as managing presets or using the test signals.

`reports.py` has the tests of what users say goes wrong. The description of each one names the issues it stands for.
Most of these problems happen only sometimes, so the tests repeat the situation, and `--minutes` and `--seed` make them
last longer or take another path. A new test has to fail before the problem is fixed. Run it first with the binary of a
version that has the problem:

```
run.py --binary old/easyeffects --mode nodes "microphone_leak*"
```

What they use, besides the tools of the other tests:

* `session.browser()` is a player that uses PulseAudio and can be paused, as web browsers do. It plays 440 Hz in the left
  channel and 620 Hz in the right one. So swapped, mixed and missing channels are noticed.
* `session.busy()` measures how long the audio thread works without waiting for anything. Linux kills an application that
  does it for 200 ms when it has real-time priority. The tests do not have it, but the measurement is the same.
* `session.default("sink")` is the device that the session manager has chosen. It may not be the one that was asked for.

For the Deep Noise Remover set `LADSPA_PATH` to a folder with `libdeep_filter_ladspa.so`.

PipeWire does not send the changes of its metadata, like the default device, to anybody while another program is
connecting to it. Programs such as `pw-metadata` do that every time. A test that calls them while a device is changing can
make others lose the change. `device_changes_while_programs_start` does it on purpose.

## Virtual machine tests

They use QEMU with KVM, and do not need root. Besides `qemu-system-x86`, they
need `qemu-utils`, `cloud-image-utils` and an SSH client. The disk image takes
about 6 GB and has to be prepared once for each package to test:

    util/tests/vm/run.py --folder vm-tests prepare \
        --cloud-image ubuntu-26.04-server-cloudimg-amd64.img --deb easyeffects.deb
    util/tests/vm/run.py --folder vm-tests test
    util/tests/vm/run.py --folder vm-tests test "usb*" --mode single

To test with the newest PipeWire, WirePlumber and Qt use an Arch Linux image and
the source code. The integration tests can run there too:

    util/tests/vm/run.py --folder vm-arch prepare \
        --cloud-image Arch-Linux-x86_64-cloudimg.qcow2 --source .
    util/tests/vm/run.py --folder vm-arch test
    util/tests/vm/run.py --folder vm-arch integration -j 4

Every test starts a new machine from that image, with an emulated Intel HDA card
and an USB one. QEMU writes what each card plays to a file in the host, so the
tests know what a person would hear. The runner plugs the USB card and wakes up
the machine from outside, as it happens in reality.

| Test | What has to be true |
|---|---|
| `playback` | A preset is applied to the sound that a real driver plays |
| `usb_card_unplugged` | Unplugging the card in use moves the sound to the other one, and plugging it brings it back, three times |
| `suspend_while_playing`, `suspend_while_idle` | Sound works after sleeping, at the same level |
| `sound_server_restart` | Restarting the PipeWire services does not crash Easy Effects |
| `start_with_the_session` | It starts together with PipeWire at boot, and applies the last preset |
| `no_sound_card` | It can start without output devices and use the first one that appears |

## What the tests cannot tell

- Short dropouts on real hardware. A virtual machine does not have its timing.
- Defects of particular devices or drivers, and Bluetooth, which is not emulated.
- Whether it sounds good.

## Latest results

<!-- results: written by util/tests/document.py -->
<!-- end of results -->
