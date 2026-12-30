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
#include <spa/pod/iter.h>
#include <spa/pod/builder.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <chrono>
#include <cstdlib>
#include <memory>
#include <span>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include "easyeffects_db.h"
#include "plugin_base.hpp"
#include "pw_manager.hpp"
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
  e.param_changed = SingleNode::on_param_changed;
  e.process = SingleNode::on_process;

  e.io_changed = [](void*, void* port, uint32_t id, void* area, uint32_t size) {
    if (port != nullptr) {
      filter_port::on_io_changed(static_cast<Port*>(port)->state, id, area, size);
    }
  };

  e.remove_buffer = [](void*, void* port, pw_buffer* buffer) {
    if (port != nullptr) {
      filter_port::on_remove_buffer(static_cast<Port*>(port)->state, buffer);
    }
  };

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

  for (auto& b : probe_buffers) {
    b.reserve(8192U);
  }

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

  volume_in_use = DbMain::activateMonitorChannelVolumes();

  std::array<const spa_pod*, 3U> params{};

  params[0] = spa_format_audio_raw_build(&b, SPA_PARAM_EnumFormat, &info);
  params[1] = spa_format_audio_raw_build(&b, SPA_PARAM_Format, &info);

  params[2] = build_props(&b);

  if (pw_filter_connect(filter, PW_FILTER_FLAG_RT_PROCESS, params.data(), params.size()) != 0) {
    util::warning("single node: cannot connect to PipeWire");
  }
}

auto SingleNode::build_props(spa_pod_builder* b) const -> const spa_pod* {
  std::array<float, 2U> volumes = {channel_volumes[0], channel_volumes[1]};
  std::array<uint32_t, 2U> map = {SPA_AUDIO_CHANNEL_FL, SPA_AUDIO_CHANNEL_FR};

  spa_pod_frame frame{};

  spa_pod_builder_push_object(b, &frame, SPA_TYPE_OBJECT_Props, SPA_PARAM_Props);
  spa_pod_builder_prop(b, SPA_PROP_volume, 0);
  spa_pod_builder_float(b, volume);
  spa_pod_builder_prop(b, SPA_PROP_mute, 0);
  spa_pod_builder_bool(b, mute);
  spa_pod_builder_prop(b, SPA_PROP_channelVolumes, 0);
  spa_pod_builder_array(b, sizeof(float), SPA_TYPE_Float, volumes.size(), volumes.data());
  spa_pod_builder_prop(b, SPA_PROP_channelMap, 0);
  spa_pod_builder_array(b, sizeof(uint32_t), SPA_TYPE_Id, map.size(), map.data());

  return static_cast<const spa_pod*>(spa_pod_builder_pop(b, &frame));
}

void SingleNode::read_props(const spa_pod* param) {
  if (!spa_pod_is_object_type(param, SPA_TYPE_OBJECT_Props)) {
    return;
  }

  bool changed = false;

  const spa_pod_prop* prop = nullptr;

  SPA_POD_OBJECT_FOREACH(reinterpret_cast<const spa_pod_object*>(param), prop) {
    if (prop->key == SPA_PROP_volume) {
      if (float v = 0.0F; spa_pod_get_float(&prop->value, &v) == 0 && std::isfinite(v)) {
        volume = v;
        changed = true;
      }
    } else if (prop->key == SPA_PROP_mute) {
      if (bool v = false; spa_pod_get_bool(&prop->value, &v) == 0) {
        mute = v;
        changed = true;
      }
    } else if (prop->key == SPA_PROP_channelVolumes) {
      std::array<float, SPA_AUDIO_MAX_CHANNELS> v{};

      const auto n = spa_pod_copy_array(&prop->value, SPA_TYPE_Float, v.data(), v.size());

      if (n > 0U && std::isfinite(v[0]) && std::isfinite(v[1])) {
        channel_volumes[0] = v[0];
        channel_volumes[1] = n > 1U ? v[1] : v[0];
        changed = true;
      }
    }
  }

  if (!changed) {
    return;
  }

  // The others want to know the new volume

  std::array<uint8_t, 1024U> buffer{};

  spa_pod_builder b{};

  spa_pod_builder_init(&b, buffer.data(), buffer.size());

  const auto* props = build_props(&b);

  pw_filter_update_params(filter, nullptr, &props, 1);
}

void SingleNode::use_volume(const bool& state) {
  volume_in_use = state;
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
    // Usually on_param_changed comes first. This is for systems without a session manager.

    self->add_ports_later(3000);
  }
}

void SingleNode::on_param_changed(void* userdata, void* port_data, uint32_t id, const spa_pod* param) {
  /**
   * With this parameter the session manager asks for ports. It sends audio to
   * us only if new ones show up after the request. We are asked again when the
   * session manager is restarted.
   */

  if (port_data == nullptr && id == SPA_PARAM_PortConfig && param != nullptr) {
    static_cast<SingleNode*>(userdata)->add_ports_later(0);
  }

  if (port_data == nullptr && id == SPA_PARAM_Props && param != nullptr) {
    static_cast<SingleNode*>(userdata)->read_props(param);
  }
}

void SingleNode::add_ports_later(const long& milliseconds) {
  // A time of zero would disable the timer

  timespec value = {.tv_sec = milliseconds / 1000, .tv_nsec = ((milliseconds % 1000) * 1000000) + 1};
  timespec interval = {.tv_sec = 0, .tv_nsec = 0};

  pw_loop_update_timer(pw_thread_loop_get_loop(loop), timer, &value, &interval, false);
}

auto SingleNode::add_port(pw_direction direction, const std::string& name, const char* channel) -> Port* {
  auto* props = pw_properties_new(nullptr, nullptr);

  pw_properties_set(props, PW_KEY_FORMAT_DSP, "32 bit float mono audio");
  pw_properties_set(props, PW_KEY_PORT_NAME, name.c_str());
  pw_properties_set(props, "audio.channel", channel);

  return static_cast<Port*>(
      pw_filter_add_port(filter, direction, PW_FILTER_PORT_FLAG_MAP_BUFFERS, sizeof(Port), props, nullptr, 0));
}

auto SingleNode::add_probe() -> Probe {
  Probe probe;

  {
    std::scoped_lock<std::mutex> lock(steps_mutex);

    probe.name = "probe_" + util::to_string(probes.size() + 1U);
  }

  /**
   * WirePlumber sends audio to the ports whose channel is the best match, and a
   * channel it does not know is a better match than ours for players without a
   * channel layout. A known channel that is not in use by players keeps them
   * away.
   */

  probe.ports = {add_port(PW_DIRECTION_INPUT, probe.name + "_FL", "BLC"),
                 add_port(PW_DIRECTION_INPUT, probe.name + "_FR", "BRC")};

  std::scoped_lock<std::mutex> lock(steps_mutex);

  probes.push_back(probe);

  return probe;
}

void SingleNode::add_ports() {
  if (has_ports) {
    // Any new port is enough for the session manager. The next effect that needs a second input will use these.

    add_probe();

    return;
  }

  has_ports = true;

  std::array<Port*, 2U> new_in = {add_port(PW_DIRECTION_INPUT, "playback_FL", "FL"),
                                  add_port(PW_DIRECTION_INPUT, "playback_FR", "FR")};

  std::array<Port*, 2U> new_out = {add_port(PW_DIRECTION_OUTPUT, "monitor_FL", "FL"),
                                   add_port(PW_DIRECTION_OUTPUT, "monitor_FR", "FR")};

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

auto SingleNode::link_probe(const PluginBase* plugin, pw::Manager* pm, const uint& source_node_id)
    -> std::vector<pw_proxy*> {
  std::string name;

  {
    std::scoped_lock<std::mutex> lock(steps_mutex);

    if (std::ranges::find(steps, plugin) == steps.end()) {
      return {};
    }

    if (auto it = std::ranges::find(probes, nullptr, &Probe::user); it != probes.end()) {
      it->user = plugin;

      name = it->name;
    }
  }

  if (name.empty()) {
    pm->lock();

    name = add_probe().name;

    pm->sync_wait_unlock();

    std::scoped_lock<std::mutex> lock(steps_mutex);

    std::ranges::find(probes, name, &Probe::name)->user = plugin;
  }

  // New ports take some time to be known by the link manager

  for (int n = 0; !pm->has_port(get_node_id(), name + "_FR"); n++) {
    if (pm->connection_lost || n > 1000) {
      util::warning("single node: the ports of " + name + " are not available");

      return {};
    }

    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }

  return pm->link_nodes(source_node_id, get_node_id(), true, name);
}

void SingleNode::release_probe(const PluginBase* plugin) {
  std::scoped_lock<std::mutex> lock(steps_mutex);

  if (auto it = std::ranges::find(probes, plugin, &Probe::user); it != probes.end()) {
    it->user = nullptr;
  }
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

  if (self->buffers[0].size() != n_samples) {
    for (auto& b : self->buffers) {
      b.resize(n_samples);
    }

    for (auto& b : self->probe_buffers) {
      b.resize(n_samples);
    }
  }

  // Effects can change their input. So we never give them PipeWire's buffers.

  auto read = [n_samples](Port* port, std::vector<float>& buffer) {
    const auto* data = port != nullptr ? static_cast<const float*>(pw_filter_get_dsp_buffer(port, n_samples)) : nullptr;

    if (data != nullptr) {
      std::copy_n(data, n_samples, buffer.begin());

      util::silence_broken_samples(buffer);
    } else {
      std::ranges::fill(buffer, 0.0F);
    }
  };

  read(self->in[0], self->buffers[0]);
  read(self->in[1], self->buffers[1]);

  for (size_t c = 0U; c < 2U; c++) {
    const auto gain =
        !self->volume_in_use ? 1.0F : (self->mute ? 0.0F : self->volume.load() * self->channel_volumes[c].load());

    auto& last = self->last_gain[c];

    if (gain == 1.0F && last == 1.0F) {
      continue;
    }

    // It changes little by little, otherwise there would be a click

    const auto step = (gain - last) / static_cast<float>(n_samples);

    for (size_t n = 0U; n < n_samples; n++) {
      self->buffers[c][n] *= last + (step * static_cast<float>(n + 1U));
    }

    last = gain;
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
      const auto probe = std::ranges::find(self->probes, step, &Probe::user);

      // Without a link the second input is silent

      for (size_t c = 0U; c < 2U; c++) {
        read(probe != self->probes.end() ? probe->ports[c] : nullptr, self->probe_buffers[c]);
      }

      std::span<float> probe_left(self->probe_buffers[0]);
      std::span<float> probe_right(self->probe_buffers[1]);

      step->process(left_in, right_in, left_out, right_out, probe_left, probe_right);
    } else {
      step->process(left_in, right_in, left_out, right_out);
    }

    util::silence_broken_samples(left_out);
    util::silence_broken_samples(right_out);

    // The output of this step is the input of the next one

    std::swap(left_in, left_out);
    std::swap(right_in, right_out);
  }

  auto* left = filter_port::get_output(self->out[0], self->out[0]->state, n_samples);
  auto* right = filter_port::get_output(self->out[1], self->out[1]->state, n_samples);

  if (left != nullptr) {
    std::ranges::copy(left_in, left);
  }

  if (right != nullptr) {
    std::ranges::copy(right_in, right);
  }
}
