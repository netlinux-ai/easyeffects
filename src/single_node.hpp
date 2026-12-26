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
#include <spa/node/io.h>
#include <spa/utils/hook.h>
#include <sys/types.h>
#include <array>
#include <mutex>
#include <vector>

class PluginBase;

/**
 * Prototype. A single PipeWire node that is both our virtual sink and the
 * place where the output effects run. The effects are called in series, in the
 * order given to set_steps. Enabled by the setting singleNodePipeline or by the
 * environment variable EE_SINGLE_NODE=1.
 *
 * Known limits: external sidechains and the echo canceller probe get silence.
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

 private:
  struct Port {
    int unused;
  };

  pw_thread_loop* loop = nullptr;
  pw_filter* filter = nullptr;
  spa_source* timer = nullptr;

  spa_hook listener{};

  std::array<Port*, 2U> in{}, out{};

  bool has_ports = false;

  std::mutex steps_mutex;

  std::vector<PluginBase*> steps;

  std::array<std::vector<float>, 4U> buffers;

  std::vector<float> silence_left, silence_right;

  void add_ports();

  static void on_process(void* userdata, spa_io_position* position);

  static void on_state_changed(void* userdata, pw_filter_state old, pw_filter_state state, const char* error);

  static const pw_filter_events events;
};
