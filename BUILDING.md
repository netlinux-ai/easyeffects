# Building Easy Effects (NetLinux variant)

This page is about building from source. To install the ready package see the [README](README.md).

## Supported systems

| System | State |
|---|---|
| Ubuntu 26.04 LTS, x86-64 | The target. The package, the scripts and the test results are for it |
| Arch Linux | Built and tested in a virtual machine on 26 December 2026, with older code |
| Debian 12, Ubuntu 24.04 and older | Not supported: their Qt and KDE libraries are too old, or were never tried |
| Other processors, other distributions, Flatpak | Never tried with this variant |

The build needs CMake 3.28, a C++20 compiler, Qt 6, KDE Frameworks 6 and PipeWire 1.0.6 or newer. It was verified with
GCC 15.2, CMake 4.2, Qt 6.10, Kirigami 6.24 and PipeWire 1.6.2.

Allow about 10 GB of disk for one build with debug information, and 1.5 GB of memory for each file compiled at the
same time.

## Steps

### 1. Get the source

```sh
git clone https://github.com/netlinux-ai/easyeffects.git
cd easyeffects
```

### 2. Install the dependencies

```sh
packaging/install-deps.sh          # everything: to build, to run and to test
packaging/install-deps.sh build    # or only what the build needs
```

The script is a plain list of packages, so read it to see what it installs. On another distribution use it as the list
of what to look for.

### 3. Build the two libraries that Ubuntu does not have

```sh
packaging/build-deps.sh
```

It downloads RNNoise (noise reduction) and WebRTC audio processing 2.1 (echo canceller), checks their SHA-256 sums,
and installs them in `.dev/deps` inside the source folder. It does not touch the system. WebRTC is patched
(`packaging/webrtc-abseil.patch`) to compile with the Abseil of Ubuntu 26.04.

### 4. Configure and compile

```sh
export PKG_CONFIG_PATH="$PWD/.dev/deps/lib/pkgconfig"
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_CXX_SCAN_FOR_MODULES=OFF
cmake --build build --parallel 4
```

Use `--parallel` to limit the memory that is used.

| Option | Effect |
|---|---|
| `-DCMAKE_BUILD_TYPE=Debug` | Faster to compile, and slow to run. Do not judge dropouts with it |
| `-DENABLE_DEVEL=ON` | Uses a different application ID, for Flatpak development |
| `-DENABLE_SANITIZER=ON` | Finds memory errors. Very slow |
| `-DENABLE_RNNOISE=OFF` | Builds without noise reduction |
| `-DENABLE_INTEGRATION_TESTS=ON` | Adds the integration tests to `ctest`. See [TESTING.md](TESTING.md) |
| `-DCMAKE_CXX_COMPILER_LAUNCHER=ccache` | Much faster when you build again |

### 5. Run

```sh
./build/src/easyeffects
```

Quit any other Easy Effects first (`easyeffects -q`): two copies can not run together. A build that was not installed
uses the same settings and presets as the installed one. To try it without touching them:

```sh
XDG_CONFIG_HOME=/tmp/ee-try/config XDG_DATA_HOME=/tmp/ee-try/data XDG_CACHE_HOME=/tmp/ee-try/cache ./build/src/easyeffects
```

### 6. Optional: more effects

Most effects come from plugins that `install-deps.sh` installs. Two are not in Ubuntu:

- **Deep noise remover:** put `libdeep_filter_ladspa.so` from a
  [DeepFilterNet release](https://github.com/Rikorose/DeepFilterNet/releases) in a folder, and set `LADSPA_PATH` to it.
- **Harmonizer:** needs [Rakarrack Plus](https://github.com/Stazed/rakarrack-plus).

## Make a Debian package

```sh
sudo apt install dpkg-dev debhelper ccache
packaging/build-deb.sh
```

It packages the **committed** files (not your uncommitted changes) and writes the `.deb` to `.dev/release/`. The two
libraries of step 3 are inside the package, in a private folder.

## Troubleshooting the build

| What you see | Cause and remedy |
|---|---|
| `Package 'webrtc-audio-processing-2' not found` or `rnnoise` missing | Step 3 was skipped, or `PKG_CONFIG_PATH` was not set when CMake first ran. Set it, delete `build/CMakeCache.txt` and configure again |
| `Could not find a package configuration file provided by "ECM"` or `"KF6..."` | A development package is missing: run `packaging/install-deps.sh build` |
| The compiler is killed, or the computer swaps heavily | Not enough memory: use a smaller `--parallel`, and for the package `DEB_BUILD_OPTIONS=parallel=3 packaging/build-deb.sh` |
| Errors about C++ modules or `clang-scan-deps` | Add `-DCMAKE_CXX_SCAN_FOR_MODULES=OFF` |
| WebRTC fails with `absl::Nullable` | The patch was not applied: run `packaging/build-deps.sh` again, it starts from a clean copy |
| `build-deps.sh` reports a checksum mismatch | A download is damaged or has changed. Do not skip the check |

## Troubleshooting while running

Start it from a terminal with `--debug` to see what it does: `./build/src/easyeffects --debug`.

| What you see | Cause and remedy |
|---|---|
| Nothing happens when it is started | Another copy is running, maybe hidden. `easyeffects -q`, then start again |
| The window is empty or some part is missing | A QML module is missing: run `packaging/install-deps.sh run` |
| An effect is greyed out or missing | Its plugin is not installed, see step 6 |
| No sound | Do **not** make the Easy Effects devices the default devices. Keep your hardware as default, and check that the effects are enabled |
| Crackling or dropouts | Raise the PipeWire quantum, remove heavy effects, and use a `RelWithDebInfo` build |
| The single node preference does nothing | It is read when the application starts. Quit and start again |
| Settings behave strangely after trying a development build | Both use the same files. Use the separate folders of step 5 |

When you report a problem, include the output of `--debug`, the versions of PipeWire and WirePlumber, and the preset.

## Testing what you built

[TESTING.md](TESTING.md) explains the tests. To build, test and measure everything with one command:

```sh
util/tests/full.sh
```
