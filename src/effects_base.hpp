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

#pragma once

#include <kconfigskeleton.h>
#include <pipewire/proxy.h>
#include <qlist.h>
#include <qobject.h>
#include <qpoint.h>
#include <qtmetamacros.h>
#include <qtypes.h>
#include <QString>
#include <chrono>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>
#include "output_level.hpp"
#include "pipeline_type.hpp"
#include "plugin_base.hpp"
#include "pw_manager.hpp"
#include "spectrum.hpp"
#include "spectrum_dsp.hpp"

class EffectsBaseWorker : public QObject {
  Q_OBJECT
};

class EffectsBase : public QObject {
  Q_OBJECT
  QML_ELEMENT
  QML_UNCREATABLE("Use the c++ instance")

  Q_PROPERTY(bool filtersLinked MEMBER filtersLinked NOTIFY filtersLinkedChanged)

 public:
  EffectsBase(pw::Manager* pipe_manager, PipelineType pipe_type);
  EffectsBase(const EffectsBase&) = delete;
  auto operator=(const EffectsBase&) -> EffectsBase& = delete;
  EffectsBase(const EffectsBase&&) = delete;
  auto operator=(const EffectsBase&&) -> EffectsBase& = delete;
  ~EffectsBase() override;

  const std::string log_tag;

  pw::Manager* pm = nullptr;

  PipelineType pipeline_type;

  std::shared_ptr<OutputLevel> output_level;
  std::shared_ptr<Spectrum> spectrum;

  auto get_plugins_map() -> std::map<QString, std::unique_ptr<PluginBase>>&;

  Q_INVOKABLE QVariant getPluginInstance(const QString& pluginName);

  Q_INVOKABLE [[nodiscard]] double getPipeLineRate() const;

  Q_INVOKABLE [[nodiscard]] uint getPipeLineLatency();

  Q_INVOKABLE [[nodiscard]] float getOutputLevelLeft() const;

  Q_INVOKABLE [[nodiscard]] float getOutputLevelRight() const;

  Q_INVOKABLE void requestSpectrumData();

  Q_INVOKABLE void setUpdateLevelMeters(const bool& state);

  Q_INVOKABLE void setSpectrumBypass(const bool& state);

 Q_SIGNALS:
  void pipelineChanged();
  void newSpectrumData(QList<QPointF> newData, double rangeMin, double rangeMax);
  void filtersLinkedChanged();

 protected:
  bool filtersLinked = false;

  std::map<QString, std::unique_ptr<PluginBase>> plugins;

  std::vector<pw_proxy*> list_proxies, list_proxies_listen_mic;

  // Our node that is linked to the device of the user

  uint device_neighbour = SPA_ID_INVALID;

  // The last device that we were linked to

  uint64_t used_device = SPA_ID_INVALID;

  /**
   * Turn the effects on when the device changes, if the user wants that. The
   * devices that are found when we start are not a change (issue #4691). It
   * returns true if the filters are going to be connected by the change of the
   * global bypass.
   */
  auto reset_bypass_for_device(const pw::NodeInfo& device) const -> bool;

  EffectsBaseWorker* baseWorker;

  QThread workerThread;

  void create_filters_if_necessary();

  void remove_unused_filters();

  void activate_filters();

  void deactivate_filters();

  /**
   * Remove every link of our filters. It has to be called before disconnecting
   * them from PipeWire. The identifiers of removed objects are used again right
   * away. So destroying a link that is already gone can destroy an object of
   * another application.
   */
  void remove_links();

  /**
   * The session manager recreates the ports of a device when it is restarted or
   * when the device gets another format. The links to the old ports are lost and
   * nobody but us can make them again. The function repair is called when this
   * happens.
   */
  void watch_links(std::function<void()> repair);

  virtual auto apps_want_to_play() -> bool = 0;

  /**
   * When the applications pause, our effects stop with the last sounds still
   * inside. Remove them. Otherwise they would be heard when something else
   * starts to play (issue #5514).
   */
  void clear_old_sound_soon();

  /**
   * Call this when no application wants to play anymore. The countdown starts
   * at the first such call. Calls during the countdown do not change it.
   */
  void unlink_when_inactive(const int& seconds);

  // Call this when an application wants to play. The countdown is over.

  void cancel_inactivity_countdown();

  virtual void unlink_after_inactivity() = 0;

  // Whether an application has been playing since the last time that the effects were cleared

  bool has_old_sound = false;

 private:
  [[nodiscard]] auto links_were_lost() const -> bool;

  uint repair_attempts = 0U;

  QTimer* old_sound_timer = nullptr;

  QTimer* inactivity_timer = nullptr;

  int cached_spectrum_npoints = -1;
  float cached_spectrum_min_freq = -1.0F;
  float cached_spectrum_max_freq = -1.0F;
  bool cached_spectrum_log_axis = false;

  std::vector<double> cached_spectrum_x_axis;
  std::vector<double> cached_spectrum_band_edges;
  std::vector<double> cached_spectrum_levels;

  spectrum_dsp::AutoRange spectrum_auto_range;

  std::optional<std::chrono::steady_clock::time_point> last_spectrum_frame_time;
};
