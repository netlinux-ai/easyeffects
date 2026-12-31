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

These are from 31 December 2026, for version 8.3.3-3netlinux1, in a new Ubuntu 26.04 virtual machine (6 processors,
no sound card, no real-time priority) with a fresh clone of the code, following [BUILDING.md](BUILDING.md).

| Release mark | Needed | Measured |
|---|---|---|
| Tests that pass | 95 % | 99.6 % (522 of 524 that ran; 18 skipped) |
| Lines of C++ that ran | 80 % | 82.8 % |
| What a user can do | 80 % | 91.2 % (average of the 8 groups: 95.6 %) |

The [virtual machine tests](#virtual-machine-tests) of the published package (sha256
`5a9e70b1c617cce88ffeff7453ca9fb84c0884774dae455634f879688906798f`) passed 14 of 14. When PipeWire is restarted, for
example by an update, Easy Effects closes on purpose, as the original version does, and has to be started again.

### The failures in this run

Six runs failed, which are four tests. All four were **faults in the tests, not in Easy Effects**: the screenshots showed
the window right, and after the tests were fixed all four passed with both builds in the same virtual machine. Only those
four were run again, so the figures and tables below are the ones of the full run, failures included.

| Test | What was wrong |
|---|---|
| `sofa_dialog`, `main_buttons`, `display_after_the_sound` | A slow system could answer the first question about the controls of the window with nothing, and that answer was kept |
| `tray_icon` | It needed an installed copy of Easy Effects for its icons. The development machine had one and the new one did not |

### Known but not explained

- Once each, on the development machine, `ready_quickly` reported that the application "did not quit", and
  `display_after_the_sound` found the display not empty 3 seconds after the sound. Neither happened again in 30 tries.
- At very small block sizes (64 or 128 samples) a few milliseconds of sound were lost now and then, in both designs. The
  test systems have no real-time priority, where this is expected. It was not checked on a system that has it.

### The gap to 100 %

- **Lines of C++ (17.2 % did not run).** `gcov` counts what these tests reach. Error handling for failures that the tests
  do not cause is a likely part of it, but the lines have not been sorted by reason.
- **Branches and functions** are at 44.8 % and 48.6 %. No limit is set for them.
- **What a user can do (8.8 % not counted).** 62 items have no test and 14 are operated without anything being seen to
  change. They are all listed [below](#everything-that-a-user-can-do-and-that-no-test-checks). The largest groups are the
  Deep Noise Remover, the Harmonizer, the convolver page, the tray menu and the input monitoring.
- **The Harmonizer and the Deep Noise Remover** need plugins that the new system did not have, so their tests were skipped
  and they are untested in this run. The Harmonizer also has no test of its own.
- **Hardware.** Bluetooth, the timing of a real sound card, and particular devices and drivers are not tested at all.
- **Quality of the sound.** The tests check that effects do what their settings say, not that it sounds good.
- **How much "tested" means.** For most controls of the window it means that using them changed the setting, not that the
  effect on the sound was checked.

<!-- results: written by util/tests/document.py -->

### Figures

```
Tests

  Category                  Pass  Fail  Known failure  Skipped  Passed the 2nd time    Rate
  Sound                      143     1              0       14                    6   99.3%
  Changes while playing       64     0              0        2                    0  100.0%
  Devices and applications    79     0              0        0                    0  100.0%
  Microphone                  26     0              0        0                    0  100.0%
  Presets and files           70     0              0        0                    3  100.0%
  Window                      92     1              0        2                    1   98.9%
  Commands                    13     0              0        0                    0  100.0%
  Start, end and recovery     20     0              0        0                    0  100.0%
  Long and heavy use          10     0              0        0                    0  100.0%
  The tests themselves         5     0              0        0                    0  100.0%
  All                        522     2              0       18                   10   99.6%

Tests that fail

  Test                                 Version  Known reason
  sofa_dialog.single                    normal              
  tray_icon.single                      normal              
  display_after_the_sound.single  for coverage              
  main_buttons.single             for coverage              
  sofa_dialog.single              for coverage              
  tray_icon.single                for coverage              

Passed only the 2nd time

  Test                                        Version
  designs_match.crusher.single                 normal
  designs_match.voice_suppressor.single        normal
  hearing_test.nodes                           normal
  preset_added_later.nodes                     normal
  preset_added_later.single                    normal
  read_only_folder.delete_impulse.nodes        normal
  speech_processor_overload.nodes              normal
  speech_processor_overload.single             normal
  second_player.nodes                          normal
  second_player.single                         normal
  designs_match.crossfeed.single         for coverage
  second_player.nodes                    for coverage
  second_player.single                   for coverage

Code in C++

               Ran    All  Coverage
  Lines      13755  16615     82.8%
  Functions   3203   6594     48.6%
  Branches   27357  61025     44.8%

What a user can do

                            All  Not tested  It runs  It changes something  Its result is checked  Needs hardware  Tested
  Controls of the window    764          58       14                   556                    136               0   90.6%
  Effects                    34           2        0                    20                     12               0   94.1%
  Order of the effects        6           0        0                     0                      6               0  100.0%
  Commands                   20           0        0                     0                     20               0  100.0%
  Presets                    15           0        0                     0                     15               0  100.0%
  Devices and applications   12           0        0                     0                     12               2  100.0%
  Microphone                  7           0        0                     0                      7               0  100.0%
  Start and end              10           2        0                     0                      8               0   80.0%
  All                       868          62       14                   576                    216               2   91.2%

  The average of the 8 groups, each with the same weight, is 95.6%
```

### Every test

A *run* is one test in one of its cases and designs. `nodes` uses one PipeWire node for each effect, `single`
runs them all in one node.

#### Sound

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `autogain_references` | Every way to measure the loudness brings a quiet and a loud sound to the same target. | 2 | 2 pass | 2 pass |
| `autogain_reset` | The button forgets the loudness of what played before, and the sound goes on. | 2 | 2 pass | 2 pass |
| `bad_samples` | Broken samples sent by an application do not ruin the sound that comes after them. | 8 | 8 pass | 8 pass |
| `channels_together` | The two channels do not separate when the block size, the rate and the effects change. Issue 4735. | 2 | 2 pass | 2 pass |
| `continuous` | Effects that work with blocks of their own size do not interrupt the sound when it starts. | 8 | 8 pass | 8 pass |
| `designs_match` | The single node gives the same samples as one node per effect. | 31 | 29 pass, 2 skipped | 29 pass, 2 skipped |
| `echo_canceller` | What the speakers play is removed from the signal. | 4 | 4 pass | 4 pass |
| `impulse` | The convolver reads every kind of file, and refuses the broken ones. | 12 | 12 pass | 12 pass |
| `known` | An effect does what its controls say, measured on the output. | 16 | 16 pass | 16 pass |
| `late_channel` | The channels are together after our output is linked again. The two links are not ready at the same moment, and PipeWire keeps the blocks that nobody has taken yet. With every one of them the channel was a block late for as long as it played. With small blocks more of them fit in that moment. Issue 4735. | 2 | 2 pass | 2 pass |
| `level_meter` | The Level Meter shows the loudness of the sound, and does not change it. | 1 | 1 pass | 1 pass |
| `noise_models` | With a damaged model the Noise Reduction works like with the standard one. Issue 4748. | 2 | 2 pass | 2 pass |
| `old_sound_after_pause` | What was playing before a short pause is not heard when another sound starts. Issue 5514. | 16 | 16 pass | 16 pass |
| `order` | Effects run in series and in the order chosen by the user. | 2 | 2 pass | 2 pass |
| `passthrough` | Without effects every sample arrives unchanged. | 2 | 2 pass | 2 pass |
| `record_our_sink` | What an application gets when it records our sink. In the single node it has the effects. With one node per effect it does not, because the sink is the first piece. Issue 5506. | 2 | 2 pass | 2 pass |
| `repeated_effect` | The same effect can be used more than once. | 2 | 2 pass | 2 pass |
| `same_sound_after_pause` | The effects sound the same after a short pause, and after one that is long enough to release them. Issue 5159. | 2 | 2 pass | 2 pass |
| `second_player` | Nothing is heard but the new sound when another player starts or ends. Issues 4842, 4838. | 2 | 2 pass | 2 pass |
| `sidechain` | An effect with an external sidechain is controlled by the sound of another device. | 14 | 14 pass | 14 pass |
| `small_blocks` | The effects that need more time work with blocks of any size without losing sound. Issues 5399, 5284, 5154, 4718, 3124. The timing of a real sound card can not be tested here. | 12 | 12 skipped | 12 skipped |
| `sofa_dialog` | The direction that the user writes for a SOFA impulse is where the sound comes from after Apply. | 1 | **1 FAIL** | **1 FAIL** |
| `sofa_impulse` | An impulse with positions around the head sounds from the chosen side. | 2 | 2 pass | 2 pass |
| `source_rate` | The pitch is right whatever the sampling rate of the player is. | 6 | 6 pass | 6 pass |
| `speech_processor_overload` | A sound above the full scale is limited by the Speech Processor. It must not wrap around. | 2 | 2 pass | 2 pass |
| `test_signals` | The test signals sound as chosen in the window: the channel, the waveform and the frequency. | 1 | 1 pass | 1 pass |
| `video_clock` | The position that a web browser uses to show the pictures of a video advances as steadily through our sink as without us. Issues 4470, 5374. | 2 | 2 pass | 2 pass |

#### Changes while playing

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `bypass_while_playing` | Global bypass removes the effects, and they come back. | 2 | 2 pass | 2 pass |
| `clock_changes_while_playing` | The block size and the sampling rate can change during playback. | 2 | 2 pass | 2 pass |
| `every_control` | Every control of every effect is moved to its limits during playback. Issues 5522, 4978, 4979. | 16 | 16 pass | 16 pass |
| `fft_planner` | Effects and plugins that use the same FFT library can be created and removed at the same time. | 2 | 2 pass | 2 pass |
| `inactivity_countdown` | The effects are unlinked a while after the last sound ends. A countdown of an earlier pause used to do it at once. | 2 | 2 pass | 2 pass |
| `noise_remover` | The Deep Noise Remover can be removed right after it was added. It has a thread of its own that is still working then. Issue 4979. | 2 | 2 skipped | 2 skipped |
| `pause_and_resume` | Both channels are heard every time that an application plays again after a pause. Issues 5036, 5175, 5348, 4938, 5291, 5052, 4998, 5326. | 10 | 10 pass | 10 pass |
| `quick_changes` | Effects are added and removed quickly, one right after the other, while there is sound. Issues 4978, 4979, 5118, 4974. | 6 | 6 pass | 6 pass |
| `random_changes` | Many random pipeline changes while playing. No crash, and the right sound at the end. Repeat a failure with the same --seed. | 2 | 2 pass | 2 pass |
| `remove_in_use` | An effect can be removed while it is processing audio. Its worker thread has to be stopped before its memory is released. | 6 | 6 pass | 6 pass |
| `reorder_while_playing` | Changing the pipeline does not stop the sound. | 2 | 2 pass | 2 pass |
| `sidechain_life` | Sidechains are linked only while they are in use, each one to its own device. | 2 | 2 pass | 2 pass |
| `sidechain_players` | Players are linked to the inputs meant for them and never to a sidechain. | 8 | 8 pass | 8 pass |
| `sidechain_while_playing` | Turning a sidechain on and off does not interrupt the sound. | 2 | 2 pass | 2 pass |
| `too_slow_noise_remover` | When the computer is too slow for DeepFilterNet it panics, and that ended Easy Effects. A plugin that is always late, and does the same, takes its place. | 2 | 2 pass | 2 pass |

#### Devices and applications

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `blocklist` | Applications in the list of excluded ones, and ignored devices, are left alone. | 2 | 2 pass | 2 pass |
| `both_channels_linked` | Both channels are linked to a device that has just appeared. Its ports do not arrive at the same time. Issues 5291, 5052, 4998. | 2 | 2 pass | 2 pass |
| `choose_devices` | The devices that the user chooses in the window are the ones that are used. | 1 | 1 pass | 1 pass |
| `chosen_destination` | Applications that ask for a device of their own, or that another program sends somewhere, are left alone. Issues 5465, 5185. | 6 | 6 pass | 6 pass |
| `default_device_changes` | When following the default device the sound moves to the new one. | 2 | 2 pass | 2 pass |
| `device_changes_while_programs_start` | The change of the default device is noticed when other programs are connecting at the same moment. PipeWire does not send the updates of the metadata to anybody else while a new program is asking for them. Issues 4885, 4973, 4932. | 2 | 2 pass | 2 pass |
| `device_churn` | Devices that appear and disappear very quickly do not crash us. Issues 5471, 5293, 5301. | 4 | 4 pass | 4 pass |
| `device_disappears` | The output device in use is removed and comes back, as an USB one does. | 2 | 2 pass | 2 pass |
| `device_rate` | The card can work with the rate of the music when the user allows it. Issues 5356, 4920, 5178. | 4 | 4 pass | 4 pass |
| `enabled_streams_stay` | A recorder or player that the user has enabled stays like that when the window shows something else, or is closed. Issues 4924, 5253, 5257. | 2 | 2 pass | 2 pass |
| `exclude_in_the_window` | The user excludes an application and includes it again. Also when it is in the list by the name of its program, or when the titles count and only its name is in the list. | 8 | 8 pass | 8 pass |
| `excluded_after_use` | An application that was used with effects is excluded while it is closed. WirePlumber remembers where every application was connected to, and it must not come back to us. | 8 | 8 pass | 8 pass |
| `excluded_applications` | A preset brings its list of excluded applications. They play without effects, the others with them. | 2 | 2 pass | 2 pass |
| `headphones` | Speakers and headphones on the same card have their own presets, that are loaded when the plug is used. | 12 | 12 pass | 12 pass |
| `idle` | Devices can sleep when nothing plays, and old audio is not repeated. | 2 | 2 pass | 2 pass |
| `microphone_arrives` | A microphone that appears after we started, or that comes back, is processed at once. Issues 5328, 4932, 1083. | 6 | 6 pass | 6 pass |
| `one_device_at_a_time` | When our sink is the default one, the sound goes only to the device in use, also after a pause. Issue 5352. | 2 | 2 pass | 2 pass |
| `other_streams_survive` | Unlinking the effects when nothing is playing does not touch the streams of other applications. | 2 | 2 pass | 2 pass |
| `output_arrives` | Players are heard in a device that appears after we started. Issues 4932, 1083, 2480. | 6 | 6 pass | 6 pass |
| `two_cards` | The sound follows the choice of the user between two outputs and two microphones, also after a restart. Issues 4885, 4973. | 2 | 2 pass | 2 pass |
| `volume_of_our_sink` | The volume of Easy Effects Sink, as the desktop changes it, is heard only when the user wants that. The switch in the preferences changes it at once. With a single node it stopped the application forever. | 2 | 2 pass | 2 pass |

#### Microphone

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `audio_sharing` | Sharing the desktop audio creates the virtual source only while it is on. | 2 | 2 pass | 2 pass |
| `echo_canceller_output_changes` | The echo canceller of the microphone follows the output device, and nothing goes silent. Issues 5103, 5095. | 2 | 2 pass | 2 pass |
| `input_disabled` | With the input pipeline disabled nothing of ours reads a microphone. | 2 | 2 pass | 2 pass |
| `input_enabled` | A recording application gets the processed microphone. | 2 | 2 pass | 2 pass |
| `input_sound` | Applications record the microphone changed by the input effects. | 2 | 2 pass | 2 pass |
| `input_switch` | The preference releases the microphone at once, and gets it back. | 2 | 2 pass | 2 pass |
| `microphone_leak` | What the computer plays is never heard by the applications that record the microphone. Issues 5225, 5216, 5309, 5147, 4869, 4720, 3733. | 10 | 10 pass | 10 pass |
| `microphone_monitoring` | The user hears the processed microphone only while it is enabled. | 2 | 2 pass | 2 pass |
| `real_microphone` | When the session manager gives the monitor of the speakers as the default source, a real microphone is used if there is one, also when it arrives later. Issues 5147, 3733. | 2 | 2 pass | 2 pass |

#### Presets and files

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `autoload` | Each device gets the preset chosen for it, and the others the fallback one. | 2 | 2 pass | 2 pass |
| `broken_presets` | A damaged preset file is refused without losing the sound. | 2 | 2 pass | 2 pass |
| `community_preset` | A preset of a community package with an impulse can be copied to the local ones. Issue 5299. | 2 | 2 pass | 2 pass |
| `deleted_folder` | The folders of the presets can be deleted or replaced while the application runs, and new files are found. | 12 | 12 pass | 12 pass |
| `equalizer_buttons` | The equalizer imports and exports Equalizer APO files, and its other buttons do what they say. | 2 | 2 pass | 2 pass |
| `equalizer_one_channel` | With separate channels, the files of Equalizer APO are read into the visible channel, and written from it. | 8 | 8 pass | 8 pass |
| `export_presets` | In the window all the presets are copied to another folder. | 1 | 1 pass | 1 pass |
| `import_noise_model` | In the window a noise model is imported. Choosing the one that is already there does no harm. | 2 | 2 pass | 2 pass |
| `import_preset` | In the window a preset from another place is imported. A file that is not a preset is refused. | 2 | 2 pass | 2 pass |
| `manage_autoload` | In the window a preset is assigned to a device, it is loaded when the device is used, and removed again. | 2 | 2 pass | 2 pass |
| `manage_impulses` | In the window an impulse is imported, chosen, combined with another one, and renamed. | 2 | 2 pass | 2 pass |
| `manage_presets` | In the window a preset is created, saved, renamed, loaded and deleted. | 2 | 2 pass | 2 pass |
| `old_version` | The presets, impulses and automatic choices of version 7 are brought over, and work. Issue 4330. | 2 | 2 pass | 2 pass |
| `preset_added_later` | A preset copied to the folder while we are running can be loaded at once, and one that was changed is read again. Issue 5256. | 2 | 2 pass | 2 pass |
| `presets_window` | The pages of the presets, loading one from its menu, cancelling a new name, the preset for other devices, closing. | 1 | 1 pass | 1 pass |
| `read_only_folder` | Files that cannot be changed, for example because root made them, do not end the application. | 8 | 8 pass | 8 pass |
| `remembered` | The last preset and the state of the effects are the same after a restart. Issues 4963, 4691. | 6 | 6 pass | 6 pass |
| `rename_impulse` | An impulse gets exactly the name that was written, never replaces another one, and can be deleted. | 2 | 2 pass | 2 pass |
| `right_preset` | The preset of the device in use is loaded, and only when the device changes. Issues 5598, 5318, 5275, 4729. | 10 | 10 pass | 10 pass |

#### Window

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `calf_windows` | Windows of the Calf plugins are opened and closed many times. While one is hidden our timers can run, and they once waited forever for the function that was hiding it. | 1 | 1 pass | 1 pass |
| `choose_noise_model` | The user can choose a model of their own in Noise Reduction, also the first time, and go back to the standard. | 1 | 1 pass | 1 pass |
| `close_dialogs` | The windows of the Convolver and of the hearing test close with each of their buttons, and nothing changes. | 1 | 1 pass | 1 pass |
| `display_after_the_sound` | When the sound ends the spectrum and the levels go down. They used to show the last moment forever. | 2 | 2 pass | **1 FAIL**, 1 pass |
| `effect_pages` | The controls of every effect are shown without errors while it is playing. | 4 | 4 pass | 4 pass |
| `every_native_window` | The button of each effect opens the window of its plugin. | 3 | 3 pass | 3 pass |
| `every_saved_page` | The window opens on the page that was open the last time, with something to show in it. Issues 5456, 5459. | 2 | 2 pass | 2 pass |
| `excluded_apps_dialog` | In the dialog an application is excluded by its name, and included again. | 1 | 1 pass | 1 pass |
| `global_shortcuts` | The shortcuts of the desktop work, also without a window. | 1 | 1 pass | 1 pass |
| `hearing_test` | The hearing test plays the right tones in the right ear, and makes an equalizer from the answers. | 2 | 2 pass | 2 pass |
| `list_of_effects` | The user adds effects from the menu, finds one by its name, turns it off and on, renames it and removes it. | 2 | 2 pass | 2 pass |
| `lists_change_while_shown` | The window shows lists while programs, players or devices come and go very quickly. Issues 5293, 5301. | 6 | 6 pass | 6 pass |
| `main_buttons` | The buttons of the main window: pages, all the effects on and off, sharing, monitoring and the list of effects. | 1 | 1 pass | **1 FAIL** |
| `main_menu` | The main menu resets the settings after asking, shows the guide, the shortcuts and who made it, and quits. | 1 | 1 pass | 1 pass |
| `native_windows` | The window that a plugin brings opens, closes, and does not hurt when its effect is removed. Issue 5531. | 4 | 4 pass | 4 pass |
| `operate_effect` | The mouse operates every control of the page of an effect. Each one has to change its setting. | 33 | 31 pass, 2 skipped | 31 pass, 2 skipped |
| `operate_preferences` | The mouse operates every preference. Each one has to change its setting. | 7 | 7 pass | 7 pass |
| `operate_streams` | The volume and the mute button of an application in the window change what is heard. | 2 | 2 pass | 2 pass |
| `pages` | Every main page opens without errors. | 2 | 2 pass | 2 pass |
| `pipewire_page` | The PipeWire page shows the modules, the clients and the clock of the server, and plays the test signals. | 1 | 1 pass | 1 pass |
| `search_lists` | The search field of a list leaves only what has the text in its name. | 3 | 3 pass | 3 pass |
| `shortcuts` | The keys of the window do what the list of shortcuts says. | 1 | 1 pass | 1 pass |
| `themes` | The window opens whatever theme the user has chosen for other applications. Issue 5464. | 8 | 8 pass | 8 pass |
| `tray_icon` | The icon of the tray shows and hides the window, and its menu loads presets, turns the effects off and quits. | 1 | **1 FAIL** | **1 FAIL** |
| `tray_menu` | The menu of the tray loads presets of the microphone, clears its lists after asking, and shows the shortcuts. | 1 | 1 pass | 1 pass |
| `window_and_commands` | Commands neither close the window that is open nor open the one that is closed. | 2 | 2 pass | 2 pass |
| `window_load` | The window does not need much of the processor, and nothing at all when it is hidden. Issue 4652. | 2 | 2 pass | 2 pass |

#### Commands

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `command_line` | What the command line prints and returns. | 2 | 2 pass | 2 pass |
| `local_server` | Other applications can read and change everything the socket offers. | 2 | 2 pass | 2 pass |
| `local_server_nonsense` | Broken messages do not hurt. | 2 | 2 pass | 2 pass |
| `second_instance` | A second launch talks to the first one instead of starting again. | 2 | 2 pass | 2 pass |
| `start_options` | The options that change how it starts: a reset of the settings, more messages and the service mode. | 1 | 1 pass | 1 pass |
| `without_display` | The commands work in a terminal without a graphical session, for example over ssh. Issue 5277. | 4 | 4 pass | 4 pass |

#### Start, end and recovery

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `pipewire_restart` | The sound server is restarted. Easy Effects may end, but must not crash or hang, and must work when it is started again. | 2 | 2 pass | 2 pass |
| `ready_quickly` | The sink can be used soon after the start, also without a session manager. | 2 | 2 pass | 2 pass |
| `restart_after_kill` | It starts again after it was killed, and has its settings. Issues 4958, 4974, 4941. | 2 | 2 pass | 2 pass |
| `session_manager_answers` | The session manager configures our sink while we are asking it for the metadata. PipeWire stops reading what a program sends while it waits for another one, so they could wait for each other forever. It happened once in 35. | 6 | 6 pass | 6 pass |
| `session_manager_restart` | When WirePlumber is restarted, or shows up late, players still go through Easy Effects. | 2 | 2 pass | 2 pass |
| `settings_survive_restart` | The pipeline and the last preset are there after a restart. | 2 | 2 pass | 2 pass |
| `start_and_quit` | Starts, creates only the devices it should, answers commands and quits. | 2 | 2 pass | 2 pass |
| `start_at_login` | The preference writes the file that starts us with the session, and removes it. | 2 | 2 pass | 2 pass |

#### Long and heavy use

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `audio_thread_pauses` | The audio thread never works for so long without a pause that Linux would kill the application. Issues 5322, 5117, 5539, 5548, 3535, 3450, 4972. | 6 | 6 pass | 6 pass |
| `memory` | Memory does not grow while effects are created and removed. Use --minutes for a long run. | 2 | 2 pass | 2 pass |
| `start_repeatedly` | Starts and quits many times. Finds races between threads at startup. | 2 | 2 pass | 2 pass |

#### The tests themselves

| Test | What it checks | Runs | Normal build | Coverage build |
|---|---|---|---|---|
| `self_check` | The checks can fail. Each defect made on purpose has to be found. | 5 | 5 pass | 5 pass |

### Failed and skipped runs, with the reason

| Run | Build | Result | Reason |
|---|---|---|---|
| `designs_match.deepfilternet` single | normal | skip | the plugin is not installed |
| `designs_match.harmonizer` single | normal | skip | the plugin is not installed |
| `noise_remover` nodes | normal | skip | the plugin is not installed |
| `noise_remover` single | normal | skip | the plugin is not installed |
| `operate_effect.deepfilternet` single | normal | skip | the plugin is not installed |
| `operate_effect.harmonizer` single | normal | skip | the plugin is not installed |
| `small_blocks.convolver` nodes | normal | skip | this computer is too slow to know. Blocks of 64: 5 ms, without us 138; 128: 3 ms, without us 277; 256: 5 ms, without us 139 |
| `small_blocks.convolver` single | normal | skip | this computer is too slow to know. Blocks of 64: 94 ms, without us 180; 128: 13 ms, without us 254; 256: 5 ms, without us 212; 1024: 21 ms, without us 192 |
| `small_blocks.crystalizer` nodes | normal | skip | this computer is too slow to know. Blocks of 64: 21 ms, without us 26; 128: 13 ms, without us 8 |
| `small_blocks.crystalizer` single | normal | skip | this computer is too slow to know. Blocks of 64: 10 ms, without us 20; 128: 69 and 24 ms, with the effect bypassed 8 |
| `small_blocks.deepfilternet` nodes | normal | skip | the plugin is not installed |
| `small_blocks.deepfilternet` single | normal | skip | the plugin is not installed |
| `small_blocks.multiband_compressor` nodes | normal | skip | this computer is too slow to know. Blocks of 64: 58 ms, without us 8; 128: 22 ms, without us 19 |
| `small_blocks.multiband_compressor` single | normal | skip | this computer is too slow to know. Blocks of 64: 3 ms, without us 3 |
| `small_blocks.rnnoise` nodes | normal | skip | this computer is too slow to know. Blocks of 64: 213 ms, without us 73; 128: 86 ms, without us 62 |
| `small_blocks.rnnoise` single | normal | skip | this computer is too slow to know. Blocks of 64: 176 ms, without us 66; 128: 54 ms, without us 99 |
| `small_blocks.speex` nodes | normal | skip | this computer is too slow to know. Blocks of 64: 18 ms, without us 34 |
| `small_blocks.speex` single | normal | skip | this computer is too slow to know. Blocks of 64: 38 ms, without us 17 |
| `sofa_dialog` single | normal | fail | there are 8 numbers and not azimuth, elevation and radius |
| `tray_icon` single | normal | fail | timeout after 5 s waiting for the other icon |
| `designs_match.deepfilternet` single | coverage | skip | the plugin is not installed |
| `designs_match.harmonizer` single | coverage | skip | the plugin is not installed |
| `display_after_the_sound` single | coverage | fail | while it plays: ([], 1311) |
| `main_buttons` single | coverage | fail | there is no 'Share audio' in [] |
| `noise_remover` nodes | coverage | skip | the plugin is not installed |
| `noise_remover` single | coverage | skip | the plugin is not installed |
| `operate_effect.deepfilternet` single | coverage | skip | the plugin is not installed |
| `operate_effect.harmonizer` single | coverage | skip | the plugin is not installed |
| `small_blocks.convolver` nodes | coverage | skip | this computer is too slow to know. Blocks of 64: 30 ms, without us 253; 128: 19 ms, without us 267; 480: 30 ms, without us 213 |
| `small_blocks.convolver` single | coverage | skip | this computer is too slow to know. Blocks of 64: 21 ms, without us 288; 128: 8 ms, without us 51 |
| `small_blocks.crystalizer` nodes | coverage | skip | this computer is too slow to know. Blocks of 64: 216 ms, without us 185; 128: 494 ms, without us 415; 256: 11 ms, without us 21; 441: 18 ms, without us 9 |
| `small_blocks.crystalizer` single | coverage | skip | this computer is too slow to know. Blocks of 64: 105 ms, without us 123; 128: 208 ms, without us 153; 256: 11 ms, without us 16; 441: 9 and 9 ms, with the effect bypassed 9 |
| `small_blocks.deepfilternet` nodes | coverage | skip | the plugin is not installed |
| `small_blocks.deepfilternet` single | coverage | skip | the plugin is not installed |
| `small_blocks.multiband_compressor` nodes | coverage | skip | this computer is too slow to know. Blocks of 64: 28 ms, without us 46; 128: 3 ms, without us 13; 256: 27 ms, without us 11 |
| `small_blocks.multiband_compressor` single | coverage | skip | this computer is too slow to know. Blocks of 64: 191 ms, without us 192; 128: 13 ms, without us 3 |
| `small_blocks.rnnoise` nodes | coverage | skip | this computer is too slow to know. Blocks of 64: 449 ms, without us 253; 128: 3 ms, without us 11 |
| `small_blocks.rnnoise` single | coverage | skip | this computer is too slow to know. Blocks of 64: 344 ms, without us 187; 128: 3 ms, without us 16 |
| `small_blocks.speex` nodes | coverage | skip | this computer is too slow to know. Blocks of 64: 168 ms, without us 491; 128: 40 ms, without us 40 |
| `small_blocks.speex` single | coverage | skip | this computer is too slow to know. Blocks of 64: 222 ms, without us 74; 128: 8 and 11 ms, with the effect bypassed 5 |
| `sofa_dialog` single | coverage | fail | there are 8 numbers and not azimuth, elevation and radius |
| `tray_icon` single | coverage | fail | timeout after 5 s waiting for the other icon |

### Everything that a user can do and that no test checks

```
BlocklistDialog | Show excluded apps (BlocklistDialog.qml:222) | not tested
Convolver | Spectrum (Convolver.qml:242) | not tested
Convolver | Log scale (Convolver.qml:275) | not tested
Convolver | Right (Convolver.qml:320) | not tested
Convolver | Stereo width (Convolver.qml:469) | not tested
Convolver | Dry (Convolver.qml:487) | not tested
Convolver | Wet (Convolver.qml:505) | not tested
Convolver | Autogain (Convolver.qml:543) | not tested
Convolver | Kirigami.Action (Convolver.qml:551) | not tested
Convolver | Reset (Convolver.qml:559) | not tested
ConvolverSofaDialog | Azimuth (ConvolverSofaDialog.qml:53) | not tested
ConvolverSofaDialog | Elevation (ConvolverSofaDialog.qml:69) | not tested
ConvolverSofaDialog | Radius (ConvolverSofaDialog.qml:84) | not tested
ConvolverSofaDialog | Apply (ConvolverSofaDialog.qml:180) | not tested
DeepFilterNet | Model (DeepFilterNet.qml:93) | not tested
DeepFilterNet | Process as mono (DeepFilterNet.qml:108) | not tested
DeepFilterNet | Minimum processing threshold (DeepFilterNet.qml:189) | not tested
DeepFilterNet | Maximum ERB processing threshold (DeepFilterNet.qml:205) | not tested
DeepFilterNet | Maximum DF processing threshold (DeepFilterNet.qml:221) | not tested
DeepFilterNet | Minimum processing buffer (DeepFilterNet.qml:237) | not tested
DeepFilterNet | Post filter Beta (DeepFilterNet.qml:253) | not tested
DeepFilterNet | Reset history (DeepFilterNet.qml:291) | not tested
DeepFilterNet | Reset settings (DeepFilterNet.qml:299) | not tested
DelegatePluginsList | listItemDelegate (DelegatePluginsList.qml:61) | not tested
Equalizer | Left channel (Equalizer.qml:268) | it runs
EqualizerBandMenu | Width (EqualizerBandMenu.qml:176) | not tested
Harmonizer | Note (Harmonizer.qml:83) | not tested
Harmonizer | Chord (Harmonizer.qml:195) | not tested
Harmonizer | Follow chord (Harmonizer.qml:201) | not tested
Harmonizer | Left voice interval (Harmonizer.qml:211) | not tested
Harmonizer | Left voice level (Harmonizer.qml:222) | not tested
Harmonizer | Right voice interval (Harmonizer.qml:232) | not tested
Harmonizer | Right voice level (Harmonizer.qml:243) | not tested
Harmonizer | Dry/wet (Harmonizer.qml:253) | not tested
Harmonizer | Reset (Harmonizer.qml:289) | not tested
LevelMeter | Reset settings (LevelMeter.qml:283) | it runs
Main | Ctrl+Q (Main.qml:265) | not tested
Main | appWindow (Main.qml:293) | it runs
Main | Effects (Main.qml:360) | not tested
Main | Output (Main.qml:393) | it runs
Main | Input (Main.qml:409) | it runs
Main | Players (Main.qml:425) | it runs
Main | Recorders (Main.qml:441) | it runs
MenuAddPlugins | Close (MenuAddPlugins.qml:214) | it runs
MidSideEqualizer | Mid channel (MidSideEqualizer.qml:262) | it runs
MidSideEqualizer | Show native window (MidSideEqualizer.qml:342) | it runs
MultibandCompressor | Source (MultibandCompressor.qml:472) | not tested
MultibandGate | Source (MultibandGate.qml:447) | not tested
PageStreamsEffects | Close (PageStreamsEffects.qml:487) | not tested
PageStreamsEffects | separatorMouseArea (PageStreamsEffects.qml:586) | not tested
PageStreamsEffects | Input monitoring (PageStreamsEffects.qml:766) | not tested
PageStreamsEffects | Set input monitoring volume (PageStreamsEffects.qml:785) | not tested
PageStreamsEffects | Input monitoring volume (PageStreamsEffects.qml:833) | not tested
PageStreamsEffects | Share audio (PageStreamsEffects.qml:855) | not tested
Pitch | Reset history (Pitch.qml:287) | it runs
PreferencesSheet | Show the tray icon (PreferencesSheet.qml:123) | not tested
PreferencesSheet | Excluded input sources (PreferencesSheet.qml:239) | it runs
PreferencesSheet | excludedInputSourcesList (PreferencesSheet.qml:263) | not tested
PreferencesSheet | Copy the input audio buffer (PreferencesSheet.qml:362) | not tested
PreferencesSheet | Color scheme (PreferencesSheet.qml:947) | not tested
PreferencesSheet | Color theme (PreferencesSheet.qml:961) | not tested
PreferencesSheet | Line width (PreferencesSheet.qml:1028) | not tested
PreferencesSheet | Show grid lines (PreferencesSheet.qml:1038) | not tested
PresetsCommunityPage | Refresh (PresetsCommunityPage.qml:82) | it runs
PresetsCommunityPage | Load this preset (PresetsCommunityPage.qml:133) | not tested
Reverb | Large occupied hall (Reverb.qml:298) | it runs
TrayIcon | tray (TrayIcon.qml:42) | not tested
TrayIcon | instantiatorOutputPresets (TrayIcon.qml:122) | not tested
TrayIcon | Active (TrayIcon.qml:211) | not tested
TrayIcon | Manual (TrayIcon.qml:230) | not tested
TrayIcon | Quit (TrayIcon.qml:240) | not tested
Effects | deepfilternet | not run, or not passed: noise_remover*
Effects | harmonizer | there is no test
Devices and applications | Bluetooth | needs a Bluetooth adapter and a headset
Devices and applications | the timing of a real sound card | needs a real sound card and real-time priority
Start and end | the computer sleeps | only in a virtual machine: suspend_while_playing, suspend_while_idle
Start and end | tray icon | not run, or not passed: tray_icon
```

<!-- end of results -->
