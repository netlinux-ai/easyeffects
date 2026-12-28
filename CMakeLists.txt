cmake_minimum_required(VERSION 3.28)

project(easyeffects VERSION 8.3.3  LANGUAGES CXX C)

set(APPLICATION_DOMAIN "easyeffects")
set(COMPONENT_NAME "easyeffects")
set(ORGANIZATION_NAME "WWMM")
set(ORGANIZATION_DOMAIN "com.github.wwmm")

set(CMAKE_C_STANDARD 17)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

set(QT_MAJOR_VERSION 6)

set(QT_QML_GENERATE_QMLLS_INI ON)

option(ENABLE_DEVEL "Whether to use development build mode, with .Devel appended to the application ID. For Flatpak builds, user data for development builds is stored separately from stable builds." OFF)
option(ENABLE_RNNOISE "Whether to use RRNNoise for noise cancellation" ON)
option(ENABLE_LIBPORTAL "Use libportal. At this moment libportal is only used in Flatpak builds (requires libportal and libportal-qt6)" OFF)
option(ENABLE_LIBCPP_WORKAROUNDS "Enabled Workarounds for systems that use libc++ instead of stdc++" OFF)
option(ENABLE_SANITIZER "Enable the compiler's sanitizer" OFF)
option(ENABLE_INTEGRATION_TESTS "Run the application in private audio sessions when testing. See util/tests/README.md" OFF)

if(ENABLE_DEVEL)
    message(STATUS "Using development build mode with .Devel appended to the application ID.")
    set(APPLICATION_ID "com.github.wwmm.easyeffects.Devel")
    set(APPLICATION_NAME "Easy Effects (Devel)")
else()
    message(STATUS "Using stable build mode with the standard application ID")
    set(APPLICATION_ID "com.github.wwmm.easyeffects")
    set(APPLICATION_NAME "Easy Effects")
endif()

find_package(ECM REQUIRED NO_MODULE)

set(CMAKE_MODULE_PATH ${ECM_MODULE_PATH})

include(KDEInstallDirs)
include(KDECMakeSettings)
include(KDECompilerSettings NO_POLICY_SCOPE)
include(ECMFindQmlModule)
include(ECMQmlModule)

find_package(Qt${QT_MAJOR_VERSION} REQUIRED NO_MODULE COMPONENTS
    Core
    DBus
    Graphs
    Gui
    Network
    Qml
    Quick
    QuickControls2
    Widgets
)

find_package(KF6 REQUIRED COMPONENTS
    ColorScheme
    Config
    ConfigWidgets
    CoreAddons
    I18n
    IconThemes
    Kirigami
    KirigamiAddons
    QQC2DesktopStyle
)

ecm_find_qmlmodule(org.kde.kirigami REQUIRED)

qt_policy(SET QTP0001 NEW)

ki18n_install(po)

find_package(Threads REQUIRED)
find_package(PkgConfig REQUIRED)
find_package(TBB REQUIRED)
find_package(GSL REQUIRED)
# find_package(SoundTouch REQUIRED) # As of SoundTouch 2.4.0 its cmake files are bugged

pkg_check_modules(LIBPIPEWIRE libpipewire-0.3>=1.0.6 IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBLILV lilv-0>=0.24 IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBEBUR128 libebur128>=1.2.6 IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBFFTW3 fftw3 IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBFFTW3f fftw3f IMPORTED_TARGET REQUIRED)

# They are part of FFTW, but they do not have pkg-config files

find_library(LIBFFTW3_THREADS fftw3_threads)
find_library(LIBFFTW3F_THREADS fftw3f_threads)

if(NOT LIBFFTW3_THREADS OR NOT LIBFFTW3F_THREADS)
  message(WARNING "FFTW was built without threads. Easy Effects may crash when effects are added or removed")
endif()
pkg_check_modules(LIBSPEEXDSP speexdsp IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBNLOHMANNJSON nlohmann_json IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBMYSOFA libmysofa IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBGSL gsl IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBBS2B libbs2b IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBSNDFILE sndfile IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBRNNOISE rnnoise IMPORTED_TARGET)
pkg_check_modules(LIBSOUNDTOUCH soundtouch IMPORTED_TARGET REQUIRED)
pkg_check_modules(LIBPORTAL libportal IMPORTED_TARGET)
pkg_check_modules(LIBPORTALQT libportal-qt6 IMPORTED_TARGET)
pkg_check_modules(LIBWEBRTC webrtc-audio-processing-2 IMPORTED_TARGET REQUIRED)

file(GLOB KCFG_FILES ${PROJECT_SOURCE_DIR}/src/contents/kcfg/*.kcfg)
file(GLOB KCFGC_FILES ${PROJECT_SOURCE_DIR}/src/contents/kcfg/*.kcfgc)

find_library(LIBZITACONVOLVER NAMES zita-convolver)
find_path(LIBZITACONVOLVER_INCLUDE_DIRS NAMES zita-convolver.h)

add_subdirectory(src)

feature_summary(WHAT ALL INCLUDE_QUIET_PACKAGES FATAL_ON_MISSING_REQUIRED_PACKAGES)

include(CTest)

if(BUILD_TESTING)
    add_executable(hearing_profile_test util/tests/hearing_profile.cpp)
    target_include_directories(hearing_profile_test PRIVATE src)
    add_test(NAME hearing-profile COMMAND hearing_profile_test)

    add_executable(plugin_labels_test util/tests/plugin_labels.cpp)
    target_include_directories(plugin_labels_test PRIVATE src)
    target_link_libraries(plugin_labels_test PRIVATE PkgConfig::LIBNLOHMANNJSON)
    add_test(NAME plugin-labels COMMAND plugin_labels_test)

    add_executable(equalizer_import_test util/tests/equalizer_import.cpp src/equalizer_apo.cpp src/kconfig_base_ee.cpp
                                         src/util.cpp)
    kconfig_add_kcfg_files(equalizer_import_test GENERATE_MOC
                           src/contents/kcfg/easyeffects_db_equalizer.kcfgc
                           src/contents/kcfg/easyeffects_db_equalizer_channel.kcfgc
                           src/contents/kcfg/easyeffects_db_midside_equalizer.kcfgc)
    kde_target_enable_exceptions(equalizer_import_test PRIVATE)
    target_include_directories(equalizer_import_test PRIVATE src ${CMAKE_BINARY_DIR}/src)
    target_compile_definitions(equalizer_import_test PRIVATE QT_NO_KEYWORDS=1)
    target_link_libraries(equalizer_import_test PRIVATE KF6::ConfigCore KF6::ConfigGui Qt::Core Qt::Gui Qt::Qml GSL::gsl
                                                        PkgConfig::LIBPIPEWIRE PkgConfig::LIBMYSOFA
                                                        PkgConfig::LIBFFTW3 PkgConfig::LIBFFTW3f PkgConfig::LIBSNDFILE)
    add_test(NAME equalizer-import COMMAND equalizer_import_test)

    if(ENABLE_INTEGRATION_TESTS)
        find_package(Python3 REQUIRED COMPONENTS Interpreter)

        add_test(NAME integration
                 COMMAND Python3::Interpreter ${CMAKE_SOURCE_DIR}/util/tests/integration/run.py
                         --binary $<TARGET_FILE:easyeffects> --artifacts ${CMAKE_BINARY_DIR}/test-results)

        set_tests_properties(integration PROPERTIES TIMEOUT 3600)
    endif()
endif()
