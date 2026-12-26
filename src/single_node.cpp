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

#include "single_node.hpp"
#include <pipewire/keys.h>
#include <pipewire/loop.h>
#include <pipewire/properties.h>
#include <spa/param/audio/format-utils.h>
#include <spa/param/latency-utils.h>
#include <spa/param/param.h>
#include <spa/param/props.h>
#include <spa/pod/builder.h>
#include <algorithm>
#include <cstdlib>
#include <memory>
#include <span>
#include <string_view>
#include <utility>
#include "easyeffects_db.h"
#include "plugin_base.hpp"
#include "tags_app.hpp"
#include "tags_pipewire.hpp"
#include "util.hpp"

namespace {

std::unique_ptr<SingleNode> instance;

auto audio_format() -> spa_audio_info_raw {
  spa_audio_info_raw info{};

  info.format = SPA_AUDIO_FORMAT_F32P;
  info.rate = 48000;
  info.channels = 2;
  info.position[0] = SPA_AUDIO_CHANNEL_FL;
  info.position[1] = SPA_AUDIO_CHANNEL_FR;

  return info;
}

}  // namespace

const pw_filter_events SingleNode::events = [] {
  pw_filter_events e{};

  e.version = PW_VERSION_FILTER_EVENTS;
  e.state_changed = SingleNode::on_state_changed;
  e.process = SingleNode::on_process;

  return e;
}();

auto SingleNode::enabled() -> bool {
  static const bool value = [] {
    // The environment variable has priority because it is useful in tests

    if (const auto* v = std::getenv("EE_SINGLE_NODE"); v != nullptr) {
      return std::string_view(v) == "1";
    }

    return DbMain::singleNodePipeline();
  }();

  return value;
}

void SingleNode::create(pw_core* core, pw_thread_loop* loop) {
  instance = std::make_unique<SingleNode>(core, loop);
}

void SingleNode::destroy() {
  instance.reset();
}

auto SingleNode::self() -> SingleNode* {
  return instance.get();
}

SingleNode::SingleNode(pw_core* core, pw_thread_loop* loop) : loop(loop) {
  for (auto& b : buffers) {
    b.reserve(8192U);
  }

  silence_left.reserve(8192U);
  silence_right.reserve(8192U);

  auto* props = pw_properties_new(nullptr, nullptr);

  pw_properties_set(props, PW_KEY_APP_ID, tags::app::id);
  pw_properties_set(props, PW_KEY_NODE_NAME, tags::pipewire::ee_sink_name);
  pw_properties_set(props, PW_KEY_NODE_DESCRIPTION, "Easy Effects Sink");
  pw_properties_set(props, PW_KEY_NODE_VIRTUAL, "true");
  pw_properties_set(props, PW_KEY_NODE_GROUP, "ee_sink_group");
  pw_properties_set(props, PW_KEY_NODE_LINK_GROUP, "ee_sink_group");
  pw_properties_set(props, PW_KEY_MEDIA_CLASS, tags::pipewire::media_class::sink);
  pw_properties_set(props, "audio.position", "FL,FR");
  pw_properties_set(props, "audio.channels", "2");
  pw_properties_set(props, "priority.session", "0");

  // Being linked to the output device must not keep it awake

  pw_properties_set(props, PW_KEY_NODE_PASSIVE, "out");

  filter = pw_filter_new(core, tags::pipewire::ee_sink_name, props);

  pw_filter_add_listener(filter, &listener, &events, this);

  timer = pw_loop_add_timer(
      pw_thread_loop_get_loop(loop),
      [](void* userdata, [[maybe_unused]] uint64_t expirations) { static_cast<SingleNode*>(userdata)->add_ports(); },
      this);

  // The session manager ignores a sink that does not announce its format

  std::array<uint8_t, 2048U> buffer{};

  spa_pod_builder b{};

  spa_pod_builder_init(&b, buffer.data(), buffer.size());

  auto info = audio_format();

  std::array<float, 2U> volumes = {1.0F, 1.0F};
  std::array<uint32_t, 2U> map = {SPA_AUDIO_CHANNEL_FL, SPA_AUDIO_CHANNEL_FR};

  std::array<const spa_pod*, 3U> params{};

  params[0] = spa_format_audio_raw_build(&b, SPA_PARAM_EnumFormat, &info);
  params[1] = spa_format_audio_raw_build(&b, SPA_PARAM_Format, &info);

  spa_pod_frame frame{};

  spa_pod_builder_push_object(&b, &frame, SPA_TYPE_OBJECT_Props, SPA_PARAM_Props);
  spa_pod_builder_prop(&b, SPA_PROP_volume, 0);
  spa_pod_builder_float(&b, 1.0F);
  spa_pod_builder_prop(&b, SPA_PROP_mute, 0);
  spa_pod_builder_bool(&b, false);
  spa_pod_builder_prop(&b, SPA_PROP_channelVolumes, 0);
  spa_pod_builder_array(&b, sizeof(float), SPA_TYPE_Float, volumes.size(), volumes.data());
  spa_pod_builder_prop(&b, SPA_PROP_channelMap, 0);
  spa_pod_builder_array(&b, sizeof(uint32_t), SPA_TYPE_Id, map.size(), map.data());

  params[2] = static_cast<const spa_pod*>(spa_pod_builder_pop(&b, &frame));

  if (pw_filter_connect(filter, PW_FILTER_FLAG_RT_PROCESS, params.data(), params.size()) != 0) {
    util::warning("single node: cannot connect to PipeWire");
  }
}

SingleNode::~SingleNode() {
  pw_loop_destroy_source(pw_thread_loop_get_loop(loop), timer);

  spa_hook_remove(&listener);

  pw_filter_destroy(filter);
}

void SingleNode::on_state_changed(void* userdata,
                                  [[maybe_unused]] pw_filter_state old,
                                  pw_filter_state state,
                                  const char* error) {
  auto* self = static_cast<SingleNode*>(userdata);

  if (state == PW_FILTER_STATE_ERROR) {
    util::warning(std::string("single node: ") + (error != nullptr ? error : "unknown error"));
  }

  if (state == PW_FILTER_STATE_PAUSED && !self->has_ports) {
    /**
     * WirePlumber configures the node and then waits for new ports. It only
     * links streams to us if they show up after that. pw_filter does not tell
     * us when this configuration happens, so the prototype just waits.
     */

    self->has_ports = true;

    timespec value = {.tv_sec = 0, .tv_nsec = 700000000};
    timespec interval = {.tv_sec = 0, .tv_nsec = 0};

    pw_loop_update_timer(pw_thread_loop_get_loop(self->loop), self->timer, &value, &interval, false);
  }
}

void SingleNode::add_ports() {
  auto add = [this](pw_direction direction, const char* name, const char* channel) {
    auto* props = pw_properties_new(nullptr, nullptr);

    pw_properties_set(props, PW_KEY_FORMAT_DSP, "32 bit float mono audio");
    pw_properties_set(props, PW_KEY_PORT_NAME, name);
    pw_properties_set(props, "audio.channel", channel);

    return static_cast<Port*>(
        pw_filter_add_port(filter, direction, PW_FILTER_PORT_FLAG_MAP_BUFFERS, sizeof(Port), props, nullptr, 0));
  };

  std::array<Port*, 2U> new_in = {add(PW_DIRECTION_INPUT, "playback_FL", "FL"),
                                  add(PW_DIRECTION_INPUT, "playback_FR", "FR")};

  std::array<Port*, 2U> new_out = {add(PW_DIRECTION_OUTPUT, "monitor_FL", "FL"),
                                   add(PW_DIRECTION_OUTPUT, "monitor_FR", "FR")};

  {
    std::scoped_lock<std::mutex> lock(steps_mutex);

    in = new_in;
    out = new_out;
  }

  std::array<uint8_t, 1024U> buffer{};

  spa_pod_builder b{};

  spa_pod_builder_init(&b, buffer.data(), buffer.size());

  auto info = audio_format();

  spa_pod_frame frame{};

  spa_pod_builder_push_object(&b, &frame, SPA_TYPE_OBJECT_ParamPortConfig, SPA_PARAM_PortConfig);
  spa_pod_builder_prop(&b, SPA_PARAM_PORT_CONFIG_direction, 0);
  spa_pod_builder_id(&b, SPA_DIRECTION_INPUT);
  spa_pod_builder_prop(&b, SPA_PARAM_PORT_CONFIG_mode, 0);
  spa_pod_builder_id(&b, SPA_PARAM_PORT_CONFIG_MODE_dsp);
  spa_pod_builder_prop(&b, SPA_PARAM_PORT_CONFIG_monitor, 0);
  spa_pod_builder_bool(&b, true);
  spa_pod_builder_prop(&b, SPA_PARAM_PORT_CONFIG_format, 0);
  spa_format_audio_raw_build(&b, SPA_PARAM_Format, &info);

  const auto* param = static_cast<const spa_pod*>(spa_pod_builder_pop(&b, &frame));

  pw_filter_update_params(filter, nullptr, &param, 1);
}

auto SingleNode::get_node_id() const -> uint {
  return pw_filter_get_node_id(filter);
}

void SingleNode::set_steps(std::vector<PluginBase*> list) {
  {
    // The audio thread waits at most for this swap

    std::scoped_lock<std::mutex> lock(steps_mutex);

    steps.swap(list);
  }

  update_latency();
}

void SingleNode::update_latency() {
  // Called by the audio thread too. The actual update is done by the main loop.

  pw_loop_invoke(
      pw_thread_loop_get_loop(loop),
      []([[maybe_unused]] spa_loop* l, [[maybe_unused]] bool async, [[maybe_unused]] uint32_t seq,
         [[maybe_unused]] const void* data, [[maybe_unused]] size_t size, void* userdata) -> int {
        auto* self = static_cast<SingleNode*>(userdata);

        spa_process_latency_info info{};

        {
          std::scoped_lock<std::mutex> lock(self->steps_mutex);

          for (auto* step : self->steps) {
            info.ns += static_cast<int64_t>(step->latency_value * 1000000000.0F);
          }
        }

        std::array<uint8_t, 512U> buffer{};

        spa_pod_builder b{};

        spa_pod_builder_init(&b, buffer.data(), buffer.size());

        const spa_pod* param = spa_process_latency_build(&b, SPA_PARAM_ProcessLatency, &info);

        return pw_filter_update_params(self->filter, nullptr, &param, 1);
      },
      0, nullptr, 0, false, this);
}

void SingleNode::on_process(void* userdata, spa_io_position* position) {
  auto* self = static_cast<SingleNode*>(userdata);

  const auto n_samples = position->clock.duration;
  const auto rate = position->clock.rate.denom;

  if (n_samples == 0 || rate == 0) {
    return;
  }

  std::scoped_lock<std::mutex> lock(self->steps_mutex);

  if (self->out[1] == nullptr) {
    return;
  }

  if (self->silence_left.size() != n_samples) {
    for (auto& b : self->buffers) {
      b.resize(n_samples);
    }

    self->silence_left.resize(n_samples);
    self->silence_right.resize(n_samples);
  }

  // Effects can change their input. So we never give them PipeWire's buffers.

  for (size_t c = 0U; c < 2U; c++) {
    const auto* data = static_cast<const float*>(pw_filter_get_dsp_buffer(self->in[c], n_samples));

    if (data != nullptr) {
      std::copy_n(data, n_samples, self->buffers[c].begin());
    } else {
      std::ranges::fill(self->buffers[c], 0.0F);
    }
  }

  std::span<float> left_in(self->buffers[0]);
  std::span<float> right_in(self->buffers[1]);
  std::span<float> left_out(self->buffers[2]);
  std::span<float> right_out(self->buffers[3]);

  for (auto* step : self->steps) {
    if (rate != step->rate || n_samples != step->n_samples) {
      step->rate = rate;
      step->n_samples = n_samples;

      step->setup();
    }

    if (step->enable_probe) {
      std::ranges::fill(self->silence_left, 0.0F);
      std::ranges::fill(self->silence_right, 0.0F);

      std::span<float> probe_left(self->silence_left);
      std::span<float> probe_right(self->silence_right);

      step->process(left_in, right_in, left_out, right_out, probe_left, probe_right);
    } else {
      step->process(left_in, right_in, left_out, right_out);
    }

    // The output of this step is the input of the next one

    std::swap(left_in, left_out);
    std::swap(right_in, right_out);
  }

  auto* left = static_cast<float*>(pw_filter_get_dsp_buffer(self->out[0], n_samples));
  auto* right = static_cast<float*>(pw_filter_get_dsp_buffer(self->out[1], n_samples));

  if (left != nullptr) {
    std::ranges::copy(left_in, left);
  }

  if (right != nullptr) {
    std::ranges::copy(right_in, right);
  }
}
