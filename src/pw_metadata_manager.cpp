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

#include "pw_metadata_manager.hpp"

#include <pipewire/context.h>
#include <pipewire/core.h>
#include <pipewire/extensions/metadata.h>
#include <pipewire/keys.h>
#include <pipewire/properties.h>
#include <pipewire/proxy.h>
#include <pipewire/thread-loop.h>
#include <pipewire/type.h>
#include <qobject.h>
#include <qtmetamacros.h>
#include <qtypes.h>
#include <spa/utils/dict.h>
#include <spa/utils/hook.h>
#include <spa/utils/result.h>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <format>
#include <nlohmann/json.hpp>
#include <nlohmann/json_fwd.hpp>
#include <string>
#include <utility>
#include "tags_pipewire.hpp"
#include "util.hpp"

namespace pw {

MetadataManager::MetadataManager() {
  core_events.version = PW_VERSION_CORE_EVENTS;

  core_events.done = [](void* data, uint32_t id, int seq) {
    if (auto* const mm = static_cast<MetadataManager*>(data); id == PW_ID_CORE) {
      mm->last_seq = seq;

      pw_thread_loop_signal(mm->thread_loop, false);
    }
  };

  core_events.error = [](void* data, uint32_t id, [[maybe_unused]] int seq, int res, const char* message) {
    util::warning(std::format("Error in the connection of the metadata: {} {}", spa_strerror(res), message));

    if (auto* const mm = static_cast<MetadataManager*>(data); id == PW_ID_CORE && res == -EPIPE) {
      mm->failed = true;

      pw_thread_loop_signal(mm->thread_loop, false);
    }
  };

  registry_events.version = PW_VERSION_REGISTRY_EVENTS;

  registry_events.global = [](void* data, uint32_t id, [[maybe_unused]] uint32_t permissions, const char* type,
                              [[maybe_unused]] uint32_t version, const spa_dict* props) {
    if (id != SPA_ID_INVALID && std::strcmp(type, PW_TYPE_INTERFACE_Metadata) == 0) {
      static_cast<MetadataManager*>(data)->register_metadata(id, props);
    }
  };
}

auto MetadataManager::connect_to_server(pw_context* context, pw_thread_loop* loop) -> bool {
  thread_loop = loop;

  core = pw_context_connect(context, nullptr, 0);

  if (core == nullptr) {
    return false;
  }

  pw_core_add_listener(core, &core_listener, &core_events, this);  // NOLINT

  registry = pw_core_get_registry(core, PW_VERSION_REGISTRY, 0);

  if (registry == nullptr) {
    return false;
  }

  pw_registry_add_listener(registry, &registry_listener, &registry_events, this);  // NOLINT

  return true;
}

void MetadataManager::sync() {
  if (core == nullptr || failed) {
    return;
  }

  const auto seq = pw_core_sync(core, PW_ID_CORE, 0);  // NOLINT

  if (seq < 0) {
    return;
  }

  // The answer depends on the session manager, that may be stopped

  timespec end;

  pw_thread_loop_get_time(thread_loop, &end, 3 * SPA_NSEC_PER_SEC);

  while (last_seq != seq && !failed) {
    if (pw_thread_loop_timed_wait_full(thread_loop, &end) != 0) {
      util::warning("The session manager is not answering");

      return;
    }
  }
}

void MetadataManager::register_metadata(uint32_t id, const spa_dict* props) {
  if (const auto* name = spa_dict_lookup(props, PW_KEY_METADATA_NAME)) {
    util::debug(std::format("Found metadata: {}", name));

    if (std::strcmp(name, "default") == 0) {
      if (metadata != nullptr) {
        util::debug("A new default metadata is available. We will use it");
      }

      targets.clear();

      if (bind(id)) {
        util::debug("Successfully registered default metadata");
      } else {
        util::warning("pw_registry_bind returned a null metadata object");
      }
    }
  }
}

auto MetadataManager::bind(uint32_t id) -> bool {
  if (metadata != nullptr) {
    spa_hook_remove(&metadata_listener);

    pw_proxy_destroy(reinterpret_cast<pw_proxy*>(metadata));
  }

  metadata_id = id;

  metadata =
      static_cast<pw_metadata*>(pw_registry_bind(registry, id, PW_TYPE_INTERFACE_Metadata, PW_VERSION_METADATA, 0));

  if (metadata == nullptr) {
    return false;
  }

  pw_metadata_add_listener(metadata, &metadata_listener, &metadata_events, this);  // NOLINT

  return true;
}

void MetadataManager::refresh() {
  if (metadata == nullptr || failed) {
    return;
  }

  old_targets = std::move(targets);

  targets.clear();

  bind(metadata_id);
}

auto MetadataManager::on_metadata_property(void* data,
                                           uint32_t id,
                                           const char* key,
                                           const char* type,
                                           const char* value) -> int {
  auto* const mm = static_cast<MetadataManager*>(data);

  const std::string str_key = (key != nullptr) ? key : "";
  const std::string str_value = (value != nullptr) ? value : "";
  const std::string str_type = (type != nullptr) ? type : "";

  util::debug(std::format("New metadata property: {}, {}, {}, {}", id, str_key, str_type, str_value));

  if (id != PW_ID_CORE && (key == nullptr || str_key == "target.object")) {
    if (str_value.empty() || str_value == "-1") {
      mm->targets.erase(id);
      mm->old_targets.erase(id);
    } else {
      // After a refresh the values that we already knew are not a new decision

      const auto old = mm->old_targets.find(id);

      const auto known = old != mm->old_targets.end() && old->second.value == str_value;

      mm->targets[id] = {.value = str_value, .time = known ? old->second.time : std::chrono::steady_clock::now()};

      Q_EMIT mm->streamTargetChanged(id);
    }
  }

  // Default devices are global metadata. Per-node properties must not change
  // the state used to select our output/input device.
  if (id != PW_ID_CORE) {
    return 0;
  }

  if ((key == nullptr || str_key == "default.audio.sink") && str_value.empty() &&
      mm->default_sink_is_easyeffects_sink_value.exchange(false, std::memory_order_relaxed)) {
    Q_EMIT mm->eeSinkIsDefaultChanged(false);
  }

  if ((key == nullptr || str_key == "default.audio.source") && str_value.empty() &&
      mm->default_source_is_easyeffects_source_value.exchange(false, std::memory_order_relaxed)) {
    Q_EMIT mm->eeSourceIsDefaultChanged(false);
  }

  if (str_value.empty()) {
    return 0;
  }

  // Handle specific metadata properties
  if (str_key == "default.audio.sink") {
    std::string v;

    try {
      v = nlohmann::json::parse(str_value).value("name", "");
    } catch (...) {
      return 0;
    }
    const auto is_easyeffects_sink = v == tags::pipewire::ee_sink_name;
    const auto was_easyeffects_sink =
        mm->default_sink_is_easyeffects_sink_value.exchange(is_easyeffects_sink, std::memory_order_relaxed);

    if (is_easyeffects_sink) {
      if (was_easyeffects_sink != is_easyeffects_sink) {
        Q_EMIT mm->eeSinkIsDefaultChanged(true);
      }

      return 0;
    }

    if (was_easyeffects_sink) {
      Q_EMIT mm->eeSinkIsDefaultChanged(false);
    }

    util::debug(std::format("New default output device: {}", v));

    Q_EMIT mm->defaultSinkChanged(QString::fromStdString(v));
  }

  if (str_key == "default.audio.source") {
    std::string v;

    try {
      v = nlohmann::json::parse(str_value).value("name", "");
    } catch (...) {
      return 0;
    }
    const auto is_easyeffects_source = v == tags::pipewire::ee_source_name;
    const auto was_easyeffects_source =
        mm->default_source_is_easyeffects_source_value.exchange(is_easyeffects_source, std::memory_order_relaxed);

    if (is_easyeffects_source) {
      if (was_easyeffects_source != is_easyeffects_source) {
        Q_EMIT mm->eeSourceIsDefaultChanged(true);
      }

      return 0;
    }

    if (was_easyeffects_source) {
      Q_EMIT mm->eeSourceIsDefaultChanged(false);
    }

    util::debug(std::format("New default input device: {}", v));

    Q_EMIT mm->defaultSourceChanged(QString::fromStdString(v));
  }

  return 0;
}

void MetadataManager::set_property(uint32_t id, const char* key, const char* type, const char* value) const {
  if (metadata == nullptr) {
    return;
  }

  pw_metadata_set_property(metadata, id, key, type, value);  // NOLINT
}

void MetadataManager::clear_property(uint32_t id, const char* key) const {
  if (metadata == nullptr) {
    return;
  }

  pw_metadata_set_property(metadata, id, key, nullptr, nullptr);  // NOLINT
}

auto MetadataManager::get_target(uint32_t stream_id) const -> const Target* {
  if (const auto it = targets.find(stream_id); it != targets.end()) {
    return &it->second;
  }

  // After a refresh the answer of the server takes some time

  const auto it = old_targets.find(stream_id);

  return it != old_targets.end() ? &it->second : nullptr;
}

void MetadataManager::forget_target(uint32_t stream_id) {
  targets.erase(stream_id);

  old_targets.erase(stream_id);
}

void MetadataManager::destroy_metadata() {
  if (metadata != nullptr) {
    util::debug("Destroying PipeWire metadata...");

    spa_hook_remove(&metadata_listener);

    pw_proxy_destroy(reinterpret_cast<pw_proxy*>(metadata));

    metadata = nullptr;
  }

  if (registry != nullptr) {
    spa_hook_remove(&registry_listener);

    pw_proxy_destroy(reinterpret_cast<pw_proxy*>(registry));

    registry = nullptr;
  }

  if (core != nullptr) {
    spa_hook_remove(&core_listener);

    pw_core_disconnect(core);

    core = nullptr;
  }
}

}  // namespace pw
