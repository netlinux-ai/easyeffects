/**
 * Copyright © 2017-2026 Wellington Wallace
 *
 * This file is part of Easy Effects.
 *
 * Easy Effects is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * Easy Effects is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with Easy Effects. If not, see <https://www.gnu.org/licenses/>.
 */

#include <fftw3.h>
#include <kicontheme.h>
#include <klocalizedqmlcontext.h>
#include <qcontainerfwd.h>
#include <qhashfunctions.h>
#include <qnamespace.h>
#include <qobject.h>
#include <qqml.h>
#include <qqmlapplicationengine.h>

#include <qquickstyle.h>
#include <qstringliteral.h>
#include <qtenvironmentvariables.h>
#include <qurl.h>
#include <KAboutData>
#include <KColorSchemeManager>
#include <KIconTheme>
#include <KLocalizedString>
#include <KSignalHandler>
#include <QApplication>
#include <QDir>
#include <QFileInfo>
#include <QLocalServer>
#include <QLoggingCategory>
#include <QProcessEnvironment>
#include <QQuickWindow>
#include <QSystemTrayIcon>
#include <QTimer>
#include <algorithm>
#include <csignal>
#include <cstdlib>
#include <format>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include "autostart.hpp"
#include "command_line_parser.hpp"
#include "config.h"
#include "db_manager.hpp"
#include "global_shortcuts.hpp"
#include "iostream"
#include "kcolor_manager.hpp"
#include "local_client.hpp"
#include "local_server.hpp"
#include "pipeline_type.hpp"
#include "presets_manager.hpp"
#include "pw_manager.hpp"
#include "stream_input_effects.hpp"
#include "stream_output_effects.hpp"
#include "tags_plugin_name.hpp"
#include "test_signals.hpp"
#include "util.hpp"

#ifdef __GLIBC__
#include <malloc.h>
#endif

namespace {

struct CoreServices {
  db::Manager* dbm = nullptr;
  pw::Manager* pwm = nullptr;

  std::unique_ptr<StreamInputEffects> sie;
  std::unique_ptr<StreamOutputEffects> soe;
  std::unique_ptr<GlobalShortcuts> global_shortcuts;

  explicit CoreServices(bool is_primary) {
    util::debug(std::format("easyffects version: {}.{}.{}", VERSION_MAJOR, VERSION_MINOR, VERSION_PATCH));

    if (is_primary) {
      extra_lv2_paths();

      dbm = &db::Manager::self();
      pwm = &pw::Manager::self();

      sie = std::make_unique<StreamInputEffects>(pwm);
      soe = std::make_unique<StreamOutputEffects>(pwm);

      TestSignals::self(pwm);
      tags::plugin_name::Model::self();
      presets::Manager::self();

      global_shortcuts = std::make_unique<GlobalShortcuts>(nullptr);

      initGlobalShortcuts();
    }
  }

  static void extra_lv2_paths() {
    QProcessEnvironment env = QProcessEnvironment::systemEnvironment();

    QString existing_path = env.value("LV2_PATH");

    QStringList search_paths_list;

    search_paths_list << "/usr/lib64/lv2/"
                      << "/usr/local/lib64/lv2"
                      << "/usr/lib/lv2"  // for some reason ARM needs this set
                      << "/usr/local/lib/lv2"
                      << "/usr/lib/x86_64-linux-gnu/lv2/";

    if (!existing_path.isEmpty()) {
      search_paths_list.append(existing_path.split(':'));
    }

    QSet<QString> unique_paths;

    for (auto& p : search_paths_list) {
      QString clean = QDir(p).canonicalPath();

      if (!clean.isEmpty()) {
        unique_paths.insert(clean);
      }
    }

    QStringList final_paths = unique_paths.values();

    QString paths = final_paths.join(":");

    if (qputenv("LV2_PATH", paths.toLocal8Bit())) {
      util::debug(std::format("LV2 search paths: {}", paths.toStdString()));
    } else {
      util::warning("Failed to set LV2 search paths.");
    }
  }

  void initGlobalShortcuts() const {
    auto shortcuts = global_shortcuts.get();

    auto bind = [shortcuts] {
      util::debug("XDG Global Shortcuts experimental feature is enabled for this session.");

      /**
       * const auto session = qEnvironmentVariable("XDG_SESSION_DESKTOP");
       * const auto desktop = qEnvironmentVariable("XDG_CURRENT_DESKTOP");
       *
       * We used session and desktop constants to enable global shortcuts
       * on KDE only when xdgGlobalShortcutsBound = false, but in recent
       * versions it seems the binding should always be made as on other
       * desktop environments. See issue #3834.
       */

      shortcuts->bind_shortcuts();
    };

    QObject::connect(shortcuts, &GlobalShortcuts::bindShortcuts, [bind] {
      if (DbMain::xdgGlobalShortcuts()) {
        bind();
      }
    });

    QObject::connect(DbMain::self(), &DbMain::xdgGlobalShortcutsChanged, [bind] {
      if (DbMain::xdgGlobalShortcuts()) {
        bind();
      } else {
        DbMain::setXdgGlobalShortcutsBound(false);
      }
    });
  }
};

struct UiState {
  QQuickWindow* window = nullptr;
};

}  // namespace

static void initGlobalBypass(StreamInputEffects& sie, StreamOutputEffects& soe) {
  auto* bypass_coalescer = new QTimer(DbMain::self());

  bypass_coalescer->setSingleShot(true);

  auto update_bypass_state = [&] {
    soe.set_bypass();
    sie.set_bypass();

    util::debug((DbMain::bypass() ? "Enabling global bypass" : "Disabling global bypass"));
  };

  update_bypass_state();

  QObject::connect(bypass_coalescer, &QTimer::timeout, DbMain::self(), update_bypass_state);

  QObject::connect(DbMain::self(), &DbMain::bypassChanged, bypass_coalescer,
                   [bypass_coalescer] { bypass_coalescer->start(0); });
}

static void initQml(QQmlApplicationEngine& engine,
                    Autostart& autostart,
                    LocalServer& server,
                    UiState& ui,
                    bool& show_window) {
  KLocalization::setupLocalizedContext(&engine);

  engine.setInitialProperties({
      {"applicationName", APPLICATION_NAME},
      {"applicationId", APPLICATION_ID},
      {"canUseSysTray", QSystemTrayIcon::isSystemTrayAvailable()},
  });

  QObject::connect(&engine, &QQmlApplicationEngine::objectCreated, [&](QObject* object, const QUrl& url) {
    if (url.toString() == "qrc:/qt/qml/ee/ui/contents/ui/Main.qml") {
      ui.window = qobject_cast<QQuickWindow*>(object);

      if (ui.window) {
        ui.window->setPersistentGraphics(false);
        ui.window->setPersistentSceneGraph(false);

        if (show_window && !DbMain::noWindowAfterStarting()) {
          ui.window->show();
          ui.window->raise();
          ui.window->requestActivate();
        } else {
          ui.window->hide();
        }

        autostart.set_window(ui.window);

        QObject::connect(ui.window, &QQuickWindow::visibleChanged, [&](bool visible) {
          if (!visible) {
            util::debug("Asking Qt to clear QML's engine cache");

            ui.window->close();

            ui.window->releaseResources();

            /**
             * Hiding the window triggers Main.qml's onVisibleChanged, which
             * calls pageStack.clear(). StackView only schedules the items it
             * owns for deletion (deleteLater), it does not destroy them
             * synchronously. Forcing a GC pass here, before those deferred
             * deletions are processed, can make the V4 garbage collector walk
             * QML list properties (e.g. StackView's children) of objects still
             * stuck mid-teardown, crashing inside QQmlVMEResolvedList. Defer
             * the cache trim/GC by one event loop turn so pending deleteLater
             * teardown finishes first.
             */
            QTimer::singleShot(0, &engine, [&engine] {
              engine.trimComponentCache();
              engine.collectGarbage();

#ifdef __GLIBC__
              malloc_trim(0);
#endif
            });
          }
        });
      }
    }
  });

  QObject::connect(&server, &LocalServer::onShowWindow, [&] {
    show_window = true;

    if (ui.window) {
      ui.window->show();
      ui.window->raise();
      ui.window->requestActivate();
    }
  });

  QObject::connect(&server, &LocalServer::onHideWindow, [&] {
    show_window = false;

    if (ui.window) {
      ui.window->hide();
    }
  });

  engine.loadFromModule("ee.ui", "Main");

  if (engine.rootObjects().isEmpty()) {
    throw std::runtime_error("Failed to load QML UI");
  }
}

static int runSecondaryInstance(const QLockFile& lockFile,
                                KAboutData& about,
                                QApplication& app,
                                CommandLineParser& parser,
                                bool& show_window) {
  auto local_client = std::make_unique<LocalClient>();

  QObject::connect(&parser, &CommandLineParser::onQuit, [&] {
    local_client->quit_app();
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onHideWindow, [&] {
    local_client->hide_window();
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onLoadPreset,
                   [&](PipelineType type, QString preset) { local_client->load_preset(type, preset.toStdString()); });

  QObject::connect(&parser, &CommandLineParser::onSetMicrophoneMonitoring, [&](const bool& state) {
    local_client->setMicrophoneMonitoring(state);
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onGetMicrophoneMonitoring, [&] {
    auto state = local_client->getMicrophoneMonitoring();
    std::cout << state.toStdString() << '\n';
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onToggleMicrophoneMonitoring, [&] {
    local_client->toggleMicrophoneMonitoring();
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onSetAudioSharing, [&](const bool& state) {
    local_client->setAudioSharing(state);
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onGetAudioSharing, [&] {
    auto state = local_client->getAudioSharing();
    std::cout << state.toStdString() << '\n';
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onToggleAudioSharing, [&] {
    local_client->toggleAudioSharing();
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onSetGlobalBypass, [&](const bool& state) {
    local_client->setGlobalBypass(state);
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onGetGlobalBypass, [&] {
    auto state = local_client->getGlobalBypass();
    std::cout << state.toStdString() << '\n';
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onToggleGlobalBypass, [&] {
    local_client->toggleGlobalBypass();
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onGetLastLoadedPreset, [&](PipelineType type) {
    auto preset = local_client->getLastLoadedPreset(type);
    std::cout << preset.toStdString() << '\n';
    show_window = false;
  });

  QObject::connect(&parser, &CommandLineParser::onGetLastLoadedInputOutputPreset, [&] {
    auto input_preset = local_client->getLastLoadedPreset(PipelineType::input);
    auto output_preset = local_client->getLastLoadedPreset(PipelineType::output);

    std::cout << "input: " << input_preset.toStdString() << '\n';
    std::cout << "output: " << output_preset.toStdString() << '\n';

    show_window = false;
  });

  parser.set_is_primary(false);
  parser.process(about, &app);
  parser.process_hide_window(show_window);
  parser.process_events();
  parser.process_debug_option();

  // If we do this before process_debug_option we won't see any log message
  util::handle_lock_file_error(lockFile);

  if (show_window) {
    local_client->show_window();
  }

  return parser.get_exit_code();
}

/**
 * Commands like --version, or the ones sent to an instance that is already
 * running, do not need a display. But Qt ends the program when there is none.
 * This way they also work in a text terminal. See issue #5277.
 *
 * Returns true if there is no display and we can do only that.
 */
static auto prepare_for_no_display(int argc, char* argv[]) -> bool {
  for (const auto* name : {"QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET"}) {
    if (!qEnvironmentVariableIsEmpty(name)) {
      return false;
    }
  }

  const auto is_command = [](const char* argument) {
    const auto text = std::string_view(argument);

    return text.starts_with("-") && text != "-w" && text != "--hide-window" && text != "--debug" &&
           text != "--service-mode" && text != "--gapplication-service";
  };

  if (std::none_of(argv + 1, argv + argc, is_command)) {
    return false;
  }

  qputenv("QT_QPA_PLATFORM", "offscreen");

  return true;
}

/**
 * The user may have chosen a style that is not installed, or that exists only
 * for Qt Widgets. Our window can't be loaded with it. See issue #5464.
 */
static auto choose_quick_style(const QStringList& import_paths) -> QString {
  const auto is_installed = [&](const QString& style) {
    return std::ranges::any_of(import_paths, [&](const QString& path) {
      return QFileInfo::exists(path + "/QtQuick/Controls/" + style + "/qmldir") ||
             QFileInfo::exists(path + "/" + QString(style).replace('.', '/') + "/qmldir");
    });
  };

  auto wanted = qEnvironmentVariable("QT_QUICK_CONTROLS_STYLE");

  if (!wanted.isEmpty()) {
    if (!wanted.contains('.')) {
      wanted[0] = wanted[0].toUpper();
    }

    if (is_installed(wanted)) {
      return wanted;
    }

    util::warning(std::format("The Qt Quick Controls style {} is not installed. Using ours", wanted.toStdString()));
  }

  const auto ours = QStringLiteral("org.kde.desktop");

  return (is_installed(ours) || !is_installed("Fusion")) ? ours : QStringLiteral("Fusion");
}

int main(int argc, char* argv[]) {
#ifdef HAS_FFTW_THREADS

  /**
   * Some LV2 plugins, like the one used by Autotune, share the FFTW library
   * with us. Its planner is not thread safe by default, and the plugins do not
   * know about our mutex.
   */

  fftw_make_planner_thread_safe();
  fftwf_make_planner_thread_safe();

#endif

  const auto only_commands = prepare_for_no_display(argc, argv);

  QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);
  QLoggingCategory::setFilterRules("easyeffects.debug=false");

  KIconTheme::initTheme();

  // Set the desktop app ID before QApplication startup so portal integration
  // does not try to re-register a different/late app ID on the same bus.
  QGuiApplication::setDesktopFileName(QStringLiteral(APPLICATION_ID));

  QGuiApplication::setWindowIcon(QIcon::fromTheme(QStringLiteral(APPLICATION_ID)));

  QApplication app(argc, argv);

  auto* signalHandler = KSignalHandler::self();
  signalHandler->watchSignal(SIGINT);
  signalHandler->watchSignal(SIGTERM);
  QObject::connect(signalHandler, &KSignalHandler::signalReceived, &app, &QCoreApplication::quit);

  if (DbMain::englishLanguage()) {
    KLocalizedString::setLanguages({QStringLiteral("C")});
  }

  KLocalizedString::setApplicationDomain(APPLICATION_DOMAIN);

  KAboutData about(QStringLiteral(APPLICATION_DOMAIN), QStringLiteral(APPLICATION_NAME),
                   QStringLiteral(PROJECT_VERSION), i18n("Global audio effects"), KAboutLicense::GPL_V3,
                   i18n("© 2017-2026 Easy Effects Team"));

  about.addAuthor(i18n("Wellington Wallace"), i18nc("@info:credit", "Developer"),
                  QStringLiteral("wellingtonwallace@gmail.com"));

  about.setTranslator(i18nc("NAME OF TRANSLATORS", "Your names"), i18nc("EMAIL OF TRANSLATORS", "Your emails"));
  about.setBugAddress("https://github.com/wwmm/easyeffects/issues");
  about.setHomepage("https://github.com/wwmm/easyeffects");
  about.setProgramLogo(APPLICATION_ID);
  about.setDesktopFileName(APPLICATION_ID);
  about.setOrganizationDomain(ORGANIZATION_DOMAIN);

  KAboutData::setApplicationData(about);

  KColorSchemeManager::instance();

  // Parsing command line options

  auto cmd_parser = std::make_unique<CommandLineParser>(about);

  QObject::connect(cmd_parser.get(), &CommandLineParser::onReset, [&] { db::Manager::self().resetAll(); });

  // Checking if there is already an instance running

  auto lockFile = util::get_lock_file();

  bool show_window = true;

  if (!lockFile->isLocked()) {
    // Used only by an instance started when one is already running

    return runSecondaryInstance(*lockFile, about, app, *cmd_parser, show_window);
  }

  cmd_parser->process(about, &app);
  cmd_parser->process_debug_option();  // if we take too long to process this one we will miss debug messages
  cmd_parser->process_hide_window(show_window);

  // If we do this before process_debug_option we won't see any log message
  util::handle_lock_file_error(*lockFile);

  if (cmd_parser->ends_at_once()) {
    cmd_parser->process_events();

    return cmd_parser->get_exit_code();
  }

  if (only_commands) {
    std::cerr << i18n("Easy Effects is not running, and it cannot be started without a display.").toStdString() << '\n';

    return EXIT_FAILURE;
  }

  UiState ui;

  // Core managers
  CoreServices core(true);

  // Main instance services
  auto local_server = std::make_unique<LocalServer>();
  auto autostart = std::make_unique<Autostart>(nullptr);
  auto color_manager = std::make_unique<KColorManager>();

  // theme initialization

  if (DbMain::forceBreezeTheme()) {
    QApplication::setStyle(QStringLiteral("breeze"));
  }

  QQmlApplicationEngine engine;

  QQuickStyle::setStyle(choose_quick_style(engine.importPathList()));

  // Starting the local socket server

  local_server->startServer();  // it has to be done after "QApplication app(argc, argv)"

  QObject::connect(local_server.get(), &LocalServer::onQuitApp, [&] { QApplication::quit(); });

  initGlobalBypass(*core.sie, *core.soe);

  QObject::connect(&app, &QApplication::aboutToQuit, [&] { db::Manager::self().saveAll(); });

  QObject::connect(cmd_parser.get(), &CommandLineParser::onHideWindow, [&] {
    show_window = false;

    if (ui.window) {
      ui.window->hide();
    }
  });

  QObject::connect(cmd_parser.get(), &CommandLineParser::onInitQML,
                   [&] { initQml(engine, *autostart, *local_server, ui, show_window); });

  cmd_parser->process_events();

  if (const auto code = cmd_parser->get_exit_code(); code != EXIT_SUCCESS) {
    // The command was not valid. So there is nothing to stay running for.

    QTimer::singleShot(0, &app, [code] { QCoreApplication::exit(code); });
  }

  return QApplication::exec();
}
