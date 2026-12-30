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
#include <pipewire/filter.h>
#include <pipewire/thread-loop.h>
#include <spa/pod/builder.h>
#include <spa/node/io.h>
#include <spa/utils/hook.h>
#include <sys/types.h>
#include <array>
#include <atomic>
#include <mutex>
#include <string>
#include <vector>
#include "filter_port.hpp"

class PluginBase;

namespace pw {
class Manager;
}

/**
 * Prototype. A single PipeWire node that is both our virtual sink and the
 * place where the output effects run. The effects are called in series, in the
 * order given to set_steps. Enabled by the setting singleNodePipeline or by the
 * environment variable EE_SINGLE_NODE=1.
 *
 * External sidechains and the echo canceller need a second input. They get a
 * pair of ports of this node while they are using it.
 */
class SingleNode {
 public:
  SingleNode(pw_core* core, pw_thread_loop* loop);
  SingleNode(const SingleNode&) = delete;
  auto operator=(const SingleNode&) -> SingleNode& = delete;
  SingleNode(const SingleNode&&) = delete;
  auto operator=(const SingleNode&&) -> SingleNode& = delete;
  ~SingleNode();

  static auto enabled() -> bool;

  // The PipeWire thread loop has to be locked when calling create and destroy

  static void create(pw_core* core, pw_thread_loop* loop);

  static void destroy();

  static auto self() -> SingleNode*;

  [[nodiscard]] auto get_node_id() const -> uint;

  /**
   * When this function returns the audio thread does not use the previous steps
   * anymore. So it is safe to reset or destroy them.
   */
  void set_steps(std::vector<PluginBase*> list);

  void update_latency();

  /**
   * Send the audio of a node to the second input of an effect. Nothing is done
   * if the effect is not one of the current steps.
   */
  auto link_probe(const PluginBase* plugin, pw::Manager* pm, const uint& source_node_id) -> std::vector<pw_proxy*>;

  void release_probe(const PluginBase* plugin);

  /**
   * Whether the volume of our sink changes the sound. Only the applications
   * outside of ours know this volume, so we must not set it through the
   * server. It would wait for us, while we are waiting for it.
   */
  void use_volume(const bool& state);

 private:
  struct Port {
    filter_port::State state;
  };

  struct Probe {
    std::string name;

    std::array<Port*, 2U> ports{};

    const PluginBase* user = nullptr;
  };

  pw_thread_loop* loop = nullptr;
  pw_filter* filter = nullptr;
  spa_source* timer = nullptr;

  spa_hook listener{};

  std::array<Port*, 2U> in{}, out{};

  bool has_ports = false;

  std::mutex steps_mutex;

  std::vector<PluginBase*> steps;

  /**
   * Ports are never removed because the audio thread of PipeWire goes through
   * its list of ports without a lock. The ones not in use wait for the next
   * effect. Protected by steps_mutex.
   */
  std::vector<Probe> probes;

  std::array<std::vector<float>, 4U> buffers;

  std::array<std::vector<float>, 2U> probe_buffers;

  // The volume of our sink, as the desktop or another application set it

  std::atomic<bool> volume_in_use = false;
  std::atomic<bool> mute = false;

  std::atomic<float> volume = 1.0F;

  std::array<std::atomic<float>, 2U> channel_volumes = {1.0F, 1.0F};

  std::array<float, 2U> last_gain = {1.0F, 1.0F};  // audio thread only

  auto build_props(spa_pod_builder* b) const -> const spa_pod*;

  void read_props(const spa_pod* param);

  auto add_port(pw_direction direction, const std::string& name, const char* channel) -> Port*;

  void add_ports();

  auto add_probe() -> Probe;

  void add_ports_later(const long& milliseconds);

  static void on_process(void* userdata, spa_io_position* position);

  static void on_param_changed(void* userdata, void* port_data, uint32_t id, const spa_pod* param);

  static void on_state_changed(void* userdata, pw_filter_state old, pw_filter_state state, const char* error);

  static const pw_filter_events events;
};
