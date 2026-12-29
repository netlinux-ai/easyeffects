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

#include <pipewire/core.h>
#include <pipewire/extensions/metadata.h>
#include <pipewire/proxy.h>
#include <pipewire/thread-loop.h>
#include <qobject.h>
#include <qtmetamacros.h>
#include <qtypes.h>
#include <spa/utils/defs.h>
#include <spa/utils/hook.h>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <map>
#include <string>

namespace pw {

class MetadataManager : public QObject {
  Q_OBJECT

 public:
  explicit MetadataManager() = default;
  ~MetadataManager() override = default;

  MetadataManager(const MetadataManager&) = delete;
  auto operator=(const MetadataManager&) -> MetadataManager& = delete;
  MetadataManager(const MetadataManager&&) = delete;
  auto operator=(const MetadataManager&&) -> MetadataManager& = delete;

  auto register_metadata(pw_registry* registry, uint32_t id, const char* type, const spa_dict* props) -> bool;

  void set_property(uint32_t id, const char* key, const char* type, const char* value) const;

  void clear_property(uint32_t id, const char* key) const;

  void destroy_metadata();

  /**
   * Ask for all the values again. While a program is connecting to the metadata
   * PipeWire does not send the changes to the others. So we may have lost some
   * of them. To be called with PipeWire's loop locked.
   */
  void refresh(pw_registry* registry);

  // Where a stream has to be linked to, and when that was decided

  struct Target {
    std::string value;

    std::chrono::steady_clock::time_point time;
  };

  // To be used only in PipeWire's thread. It returns null if the stream does not have a target.

  [[nodiscard]] auto get_target(uint32_t stream_id) const -> const Target*;

  void forget_target(uint32_t stream_id);

  [[nodiscard]] auto default_sink_is_easyeffects_sink() const -> bool {
    return default_sink_is_easyeffects_sink_value.load(std::memory_order_relaxed);
  }

  [[nodiscard]] auto default_source_is_easyeffects_source() const -> bool {
    return default_source_is_easyeffects_source_value.load(std::memory_order_relaxed);
  }

 Q_SIGNALS:
  // Emitted in PipeWire's thread
  void streamTargetChanged(uint32_t id);

  void defaultSinkChanged(const QString& name);
  void defaultSourceChanged(const QString& name);
  void eeSinkIsDefaultChanged(bool is_default);
  void eeSourceIsDefaultChanged(bool is_default);

 private:
  pw_metadata* metadata = nullptr;

  uint32_t metadata_id = SPA_ID_INVALID;

  std::map<uint32_t, Target> targets, old_targets;

  auto bind(pw_registry* registry, uint32_t id) -> bool;

  std::atomic_bool default_sink_is_easyeffects_sink_value = false;
  std::atomic_bool default_source_is_easyeffects_source_value = false;

  spa_hook metadata_listener{};

  const struct pw_metadata_events metadata_events = {
      .version = PW_VERSION_METADATA_EVENTS,
      .property = on_metadata_property,
  };

  static auto on_metadata_property(void* data, uint32_t id, const char* key, const char* type, const char* value)
      -> int;
};

}  // namespace pw
