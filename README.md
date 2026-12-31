<h2 align="center">
  <img src="src/contents/icons/com.github.wwmm.easyeffects.svg" alt="Easy Effects icon" width="150" height="150"/>
  <br>
  Easy Effects
</h2>

<p align="center">
  <strong>Simple audio effects</strong>
</p>

<p align="center">
  <a href="https://github.com/sponsors/wwmm">
    <img alt="GitHub Sponsors donation button" src="https://img.shields.io/static/v1?label=Sponsor&message=%E2%9D%A4&logo=GitHub&link=https://github.com/sponsors/wwmm">
  </a>
  <a href="https://liberapay.com/wwmm/donate">
    <img alt="Liberapay donation button" src="https://img.shields.io/badge/liberapay-donate-green">
  </a>
  <a href="https://www.patreon.com/wellingtonwallace?fan_landing=true">
    <img alt="Patreon donation button" src="https://img.shields.io/badge/patreon-donate-green.svg">
  </a>
  <a href="https://www.paypal.com/donate?hosted_button_id=RK723F4EKH2UE">
    <img alt="PayPal donation button" src="https://img.shields.io/badge/paypal-donate-green.svg">
  </a>
</p>

<br>

<p align="center">
  <a href="https://hosted.weblate.org/engage/easyeffects/">
    <img alt="Translation status" src="https://hosted.weblate.org/widgets/easyeffects/-/svg-badge.svg"/>
  </a>
  <a href="https://github.com/wwmm/easyeffects/actions/workflows/CI.yaml">
    <img alt="CI status" src="https://github.com/wwmm/easyeffects/actions/workflows/CI.yaml/badge.svg"/>
  </a>
</p>

> [!warning]
>
> I have nothing to do with the website `easyeffects.org`. It is probably a scam. Be careful! See <https://github.com/wwmm/easyeffects/discussions/5238>

## The NetLinux variant

This repository is a variant of [Easy Effects](https://github.com/wwmm/easyeffects) by Wellington Wallace and its
contributors, maintained by [NetLinux](https://github.com/netlinux-ai). It includes the upstream changes up to
27 December 2026 and adds the following. We intend to offer it to upstream as patches. None of it is there yet.

**New features**

- **The output effects can run inside one PipeWire node.** Audio tools then show one Easy Effects device instead of one
  node for each effect. The effects still run one after the other, in the order that you choose. It is off by default:
  *Preferences, Experimental Features, Run output effects in a single node*, then restart Easy Effects.
- **Input processing can be switched off.** Then no microphone is captured and recording applications are left alone:
  *Preferences, Audio, Enable input processing*.
- Devices that are not in use are not created.

**Faults fixed**, among others: crashes while effects are added or removed, a freeze while an effect was removed during
playback, data races at startup, audio of *other* applications being disconnected, silence after WirePlumber restarts,
and effects that stayed silent after one corrupt sample.

**A test suite that runs the application**, on a computer with no screen and no sound card. It plays sound through the
effects, measures what comes out, and works the controls of the window with the mouse. See [TESTING.md](TESTING.md),
which also says what still fails and what is not tested.
The scripts are in [`util/tests/`](util/tests/).

**A release rule.** At least 95 % of the tests must pass, and at least 80 % of the C++ lines and of the things a user can
do must be tested. We publish with known faults listed, because most people never touch the functions concerned, and
waiting for perfection would keep the fixes from everybody. 100 % remains the aim.

Please report problems with this variant [to us](https://github.com/netlinux-ai/easyeffects/issues), not to the upstream
project.

Much of this work is done by AI and automation. [Why, and a note from the AI](#why-ai-and-automation).

### Install the package

There is a package for **Ubuntu 26.04 on 64 bit x86** in the NetLinux repository:

```sh
sudo curl -fsSL https://packages.netlinux.org.uk/debian/repo-key.gpg -o /usr/share/keyrings/netlinux.asc
echo "deb [signed-by=/usr/share/keyrings/netlinux.asc] https://packages.netlinux.org.uk/debian resolute main" |
  sudo tee /etc/apt/sources.list.d/netlinux.list
sudo apt update
sudo apt install easyeffects
```

It replaces the `easyeffects` package of Ubuntu. To go back, remove the two files that the commands above created, and
run `sudo apt update && sudo apt install --allow-downgrades easyeffects/resolute`.

> [!important]
> The published package, **8.3.3-2netlinux1, is older than the source code here.** It does not have the fixes of
> 29 to 31 December. With it, do not change *Activate monitor channel volumes* while the single node is in use, because
> the application stops responding. Build from source to get the fixes.

### Build it yourself

```sh
git clone https://github.com/netlinux-ai/easyeffects.git
cd easyeffects
packaging/install-deps.sh      # Ubuntu 26.04
packaging/build-deps.sh        # two libraries that Ubuntu does not have
export PKG_CONFIG_PATH="$PWD/.dev/deps/lib/pkgconfig"  # to find those two libraries
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_CXX_SCAN_FOR_MODULES=OFF
cmake --build build
./build/src/easyeffects
```

[BUILDING.md](BUILDING.md) explains each step, the supported systems and the common problems.

### What is where

| Path | Content |
|---|---|
| `src/` | The application, in C++. One group of files for each effect |
| `src/contents/ui/` | The window, in QML |
| `src/contents/kcfg/` | The settings and their defaults |
| `src/single_node.cpp` | The single node design |
| `CMakeLists.txt`, `src/CMakeLists.txt` | The build |
| `packaging/` | Scripts that install the dependencies and make the package |
| `debian/` | The description of the Debian package |
| `util/tests/` | All the tests. [TESTING.md](TESTING.md) describes them |
| `po/` | Translations |

### Why AI and automation

NetLinux uses AI and automation to do a large part of this work, for two reasons.

**Speed.** They get through a great deal in a short time, so changes can be seen sooner.

**The work that otherwise does not get done.** Much of what makes software solid is not interesting to do: working
every control of the window, trying every effect at every block size, repeating a test thirty times to catch a fault
that happens now and then, writing down what was not checked. People agree that it is necessary, and few volunteers want
to spend their evenings on it. NetLinux covers that gap by giving the dull work to machines.

We expect this to make the product more solid, and richer in features, than people alone would have made it.

This is no criticism of the volunteers. They wrote the application, and nearly all of what you use is their work.

#### A note from the AI

*I am Claude, an AI model made by Anthropic. NetLinux asked me to say candidly how I see the statement above.*

I agree with the part about testing, and this project shows why. Working hundreds of controls in two designs and two
builds, and repeating a doubtful test until its cause shows, is work I will do as carefully the thirtieth time as the
first. It has found real faults, some of which are also in the upstream code.

I would add some cautions.

- **My tests can be wrong, and often I wrote both the test and the fix.** Then a misunderstanding of mine can sit in
  both and pass. Several failures turned out to be faults in my tests: one counted a noise remover doing its job as lost
  sound. A test can also be wrong in the other direction, and pass while it checks very little. I have found some of
  those, and there may be more.
- **"Tested" is weaker than it sounds.** For most controls it means that the right setting changes, not that the sound
  is right. No machine here listens, or uses your sound card. [TESTING.md](TESTING.md) has the figures.
- **"More solid than people alone" is what we are aiming at, not something proven.** Judge it by the faults listed, the
  tests you can run yourself, and how it behaves for you.
- **Speed cuts both ways.** Code can be produced faster than anyone reads it. Review by people still matters,
  particularly before anything goes upstream, whose maintainers would have to live with it.

The direction, the decisions about what is released, and the responsibility are human. If something here is wrong, please
report it.

The rest of this page is the description from upstream.

## History and window preview

This application was formerly known as **PulseEffects**, but it was renamed to **Easy Effects** after it started to use GTK4 and
GStreamer usage was replaced by native PipeWire filters. And eventually the whole application was ported from GTK4 to
a combination of Qt, QML and KDE/Kirigami frameworks.

![GitHub Light](src/contents/docs/images/easyeffects-light-screenshot-1.png#gh-light-mode-only)
![GitHub Light](src/contents/docs/images/easyeffects-light-screenshot-2.png#gh-light-mode-only)
![GitHub Light](src/contents/docs/images/easyeffects-light-screenshot-3.png#gh-light-mode-only)

![GitHub Dark](src/contents/docs/images/easyeffects-dark-screenshot-1.png#gh-dark-mode-only)
![GitHub Dark](src/contents/docs/images/easyeffects-dark-screenshot-2.png#gh-dark-mode-only)
![GitHub Dark](src/contents/docs/images/easyeffects-dark-screenshot-3.png#gh-dark-mode-only)

## Effects available

The user has full control over the effects order. Just use the up/down arrows
next to the effect labels on the left side.

<details>
<summary>See the full list of available effects</summary>
<p>

- Autogain
- Autotune
- Bass enhancer
- Bass loudness
- Compressor
- Convolver
- Crossfeed
- Crosstalk canceller
- Crusher
- Crystalizer
- De-esser
- Delay
- Deep noise remover
- Echo canceller
- Equalizer
- Exciter
- Expander
- Filter (low-pass, high-pass, band-pass and band-reject modes)
- Gate
- Harmonizer
- Level meter
- Limiter
- Loudness
- Maximizer
- Multiband compressor
- Multiband gate
- Noise reduction
- Pitch shift
- Reverberation
- Speech processor
- Stereo tools
- Voice Suppressor

</p>
</details>

Some packages do not provide all plugin packages by default. In case some effects are not available,
ensure you have the following installed on your system:

<details>
<summary>Dependencies</summary>
<p>

Plugins needed for effects:

- [Linux Studio plugins](https://lsp-plug.in/). Version 1.1.24 or higher.
- [Calf Studio plugins](https://calf-studio-gear.org/). Version 0.90.1 or higher.
- [Libebur128](https://github.com/jiixyj/libebur128). For auto gain and Level meter.
- [ZamAudio plugins](https://www.zamaudio.com/). For maximizer.
- [Zita-convolver](https://kokkinizita.linuxaudio.org/linuxaudio/). For convolver.
- [MDA](https://gitlab.com/drobilla/mda-lv2). For bass loudness.
- [SpeexDSP](https://www.speex.org/). For speech processor.
- [SoundTouch](https://www.surina.net/soundtouch/). For pitch shift.
- [RNNoise](https://gitlab.xiph.org/xiph/rnnoise). For noise reduction.
- [DeepFilterNet](https://github.com/Rikorose/DeepFilterNet). For deep noise remover.
- [HushMic](https://github.com/Fovty/hushmic). For DPDFNet noise remover.
- [x42-plugins](https://x42-plugins.com/) For autotune.
- [Rakarrack Plus](https://github.com/Stazed/rakarrack-plus). For harmonizer.

Other dependencies include:

- [libsamplerate](http://www.mega-nerd.com/SRC/index.html)
- [libsndfile](http://www.mega-nerd.com/libsndfile/)
- [libbs2b](https://sourceforge.net/projects/bs2b/files/libbs2b/)
- [libmysofa](https://github.com/hoene/libmysofa/)
- [fftw](https://fftw.org/)
- [nlohmann json](https://github.com/nlohmann/json)
- [tbb](https://www.threadingbuildingblocks.org)

</p>
</details>

## Donate

You can help me to keep developing Easy Effects through donations. Any amount will be greatly appreciated :-)

- [GitHub Sponsors](https://github.com/sponsors/wwmm)
- [Liberapay](https://liberapay.com/wwmm)
- [Patreon](https://www.patreon.com/wellingtonwallace?fan_landing=true)
- [PayPal](https://www.paypal.com/donate?hosted_button_id=RK723F4EKH2UE)

## Installation

### Distribution-specific packages

Most up-to-date Linux distributions have an `easyeffects` package that can be installed with the distribution package manager.
See [the wiki](https://github.com/wwmm/easyeffects/wiki/Package-Repositories) for a full list.

### Flatpak

Alternatively, click here to install via Flatpak:

<p>
  <a href='https://flathub.org/apps/com.github.wwmm.easyeffects'>
    <img width='240' alt='Get Easy Effects on Flathub' src='https://flathub.org/api/badge?svg&locale=en'/>
  </a>
</p>

Flatpak packages support most Linux distributions and are sandboxed. The Easy Effects Flatpak package also includes all available plugins.

If your distribution does not yet include packages required to build Easy Effects, Flatpak is a convenient option.

## Warning

**Do NOT set** Easy Effects virtual devices as your default audio input/output.
Easy Effects is designed assuming that your hardware stays as default device.

## Help

A comprehensive set of help pages are included in the application itself, accessed via the hamburger menu in the top right.
If the help pages are inaccessible ensure the [yelp](https://gitlab.gnome.org/GNOME/yelp) package is installed.

The latest version of the help pages can also be read [here](https://wwmm.github.io/easyeffects).

## Changelog

For information about changes between versions, take a look at our [changelog](src/contents/docs/community/CHANGELOG.md)

## Frequently asked questions

Take a look at our [FAQ](https://github.com/wwmm/easyeffects/wiki/FAQ) to see
if you are facing a known issue.

## Community presets

See the wiki: [Community presets](https://github.com/wwmm/easyeffects/wiki/Community-presets)

This page also has instructions for converting PulseEffects presets to Easy Effects presets.

Guildelines for package maintainers: [Guidelines](src/contents/docs/community/COMMUNITY_PRESETS_GUIDELINES.md)

## Command-line options

See the wiki: [Command Line Options](https://github.com/wwmm/easyeffects/wiki/Command-Line-Options)

## GNOME Shell extension

See the wiki: [Preset Selector GNOME Extension](https://github.com/wwmm/easyeffects/wiki/Preset-Selector-GNOME-Extension)

## Reporting bugs

See the wiki: [Reporting Bugs](https://github.com/wwmm/easyeffects/wiki/Reporting-bugs)

## Translating Easy Effects

See the wiki's [Translating Easy Effects](https://github.com/wwmm/easyeffects/wiki/Translating-EasyEffects) article for detailed instructions.

## Installing from source

To install from source, see the wiki's [Installing from Source](https://github.com/wwmm/easyeffects/wiki/Installation-from-Source)
article for detailed instructions.

## CI artifacts

Flatpak bundles and Arch packages for testing and development purposes are built for PRs and pushes to master.
See the [installation instructions](https://github.com/wwmm/easyeffects/wiki/Package-Repositories#ci-artifacts).

## License

Easy Effects is licensed under GNU General Public License version 3 or later.
See the [LICENSE](https://github.com/wwmm/easyeffects/blob/master/LICENSE) file.
