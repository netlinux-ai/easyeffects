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

#pragma once

#include <pipewire/core.h>
#include <pipewire/proxy.h>

namespace pw::virtual_source {

/**
 * Our virtual source is used by the input effects and to share the desktop
 * audio. When none of them is enabled it would be only an useless device in the
 * list shown by other applications.
 */
auto needed() -> bool;

// The PipeWire thread loop has to be locked

auto create(pw_core* core) -> pw_proxy*;

}  // namespace pw::virtual_source
