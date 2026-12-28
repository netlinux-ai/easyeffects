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

#pragma once

#include <qobject.h>
#include <QString>
#include <QStringList>

namespace pw {

/**
 * PipeWire's thread needs these settings when an application starts to play or
 * to record. It must not read them directly from the database. If the main
 * thread changes a text while another thread is reading it, the memory of the
 * application is damaged.
 */
struct StreamSettings {
  QString output_device;
  QString input_device;

  // Applications

  QStringList output_blocklist;
  QStringList input_blocklist;

  // Devices

  QStringList output_sink_blocklist;
  QStringList input_source_blocklist;
};

// A copy that can be used in any thread

auto stream_settings() -> StreamSettings;

// Keep the copy updated. To be called once, in the main thread.

void watch_stream_settings(QObject* context);

}  // namespace pw
