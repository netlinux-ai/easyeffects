/**
 * Copyright © 2017-2026 Wellington Wallace
 *
 * This file is part of Easy Effects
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

#include "stream_settings.hpp"
#include <qobject.h>
#include <mutex>
#include <utility>
#include "easyeffects_db.h"
#include "easyeffects_db_streaminputs.h"
#include "easyeffects_db_streamoutputs.h"

namespace {

std::mutex settings_mutex;

pw::StreamSettings settings;

void update() {
  pw::StreamSettings copy{.output_device = DbStreamOutputs::outputDevice(),
                          .input_device = DbStreamInputs::inputDevice(),
                          .output_blocklist = DbStreamOutputs::blocklist(),
                          .input_blocklist = DbStreamInputs::blocklist(),
                          .output_sink_blocklist = DbMain::outputSinkBlocklist(),
                          .input_source_blocklist = DbMain::inputSourceBlocklist()};

  std::scoped_lock<std::mutex> lock(settings_mutex);

  std::swap(settings, copy);
}

}  // namespace

namespace pw {

auto stream_settings() -> StreamSettings {
  std::scoped_lock<std::mutex> lock(settings_mutex);

  return settings;
}

void watch_stream_settings(QObject* context) {
  QObject::connect(DbStreamOutputs::self(), &DbStreamOutputs::outputDeviceChanged, context, update);
  QObject::connect(DbStreamInputs::self(), &DbStreamInputs::inputDeviceChanged, context, update);
  QObject::connect(DbStreamOutputs::self(), &DbStreamOutputs::blocklistChanged, context, update);
  QObject::connect(DbStreamInputs::self(), &DbStreamInputs::blocklistChanged, context, update);
  QObject::connect(DbMain::self(), &DbMain::outputSinkBlocklistChanged, context, update);
  QObject::connect(DbMain::self(), &DbMain::inputSourceBlocklistChanged, context, update);

  update();
}

}  // namespace pw
