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
#include "virtual_source.hpp"
#include <pipewire/keys.h>
#include <pipewire/node.h>
#include <pipewire/properties.h>
#include "easyeffects_db.h"
#include "easyeffects_db_streamoutputs.h"
#include "tags_app.hpp"
#include "tags_pipewire.hpp"

namespace pw::virtual_source {

auto needed() -> bool {
  return DbMain::enableInputPipeline() || DbStreamOutputs::linkToVirtualSource();
}

auto create(pw_core* core) -> pw_proxy* {
  pw_properties* props = pw_properties_new(nullptr, nullptr);

  pw_properties_set(props, PW_KEY_APP_ID, tags::app::id);
  pw_properties_set(props, PW_KEY_MEDIA_CLASS, tags::pipewire::media_class::virtual_source);
  pw_properties_set(props, PW_KEY_NODE_NAME, tags::pipewire::ee_source_name);
  pw_properties_set(props, PW_KEY_NODE_DESCRIPTION, "Easy Effects Source");
  pw_properties_set(props, PW_KEY_NODE_VIRTUAL, "true");
  pw_properties_set(props, PW_KEY_NODE_GROUP, "ee_source_group");
  pw_properties_set(props, PW_KEY_NODE_LINK_GROUP, "ee_source_group");
  pw_properties_set(props, "factory.name", "support.null-audio-sink");
  pw_properties_set(props, "audio.position", "FL,FR");
  pw_properties_set(props, "monitor.channel-volumes", DbMain::activateMonitorChannelVolumes() ? "true" : "false");
  pw_properties_set(props, "monitor.passthrough", "true");
  pw_properties_set(props, "priority.session", "0");

  auto* proxy = static_cast<pw_proxy*>(
      pw_core_create_object(core, "adapter", PW_TYPE_INTERFACE_Node, PW_VERSION_NODE, &props->dict, 0));

  pw_properties_free(props);

  return proxy;
}

}  // namespace pw::virtual_source
