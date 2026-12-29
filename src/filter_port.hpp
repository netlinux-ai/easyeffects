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

#include <pipewire/filter.h>
#include <pipewire/stream.h>
#include <spa/node/io.h>
#include <spa/param/param.h>
#include <atomic>
#include <cstdint>

/**
 * The output ports of our filters.
 *
 * pw_filter puts every block that we give it in a queue, and sends one of them
 * per cycle. While the link of a port is being made nobody takes the block that
 * was sent, the next one stays in the queue, and nothing removes it later. From
 * then on that port is one block late. As the left and right links are not
 * ready at the same moment this separated the channels (issue #4735).
 *
 * So a new block is given only if it is sent in the same cycle. Otherwise we
 * write over the one that is still waiting.
 */

namespace filter_port {

// To be put in the memory that pw_filter reserves for the user in each port. It is filled with zeros.

struct State {
  std::atomic<const spa_io_buffers*> io;

  // The first call to io_changed has arrived

  std::atomic<bool> has_io;

  std::atomic<pw_buffer*> last;
};

inline void on_io_changed(State& state, const uint32_t& id, void* area, const uint32_t& size) {
  if (id != SPA_IO_Buffers) {
    return;
  }

  state.io.store(size >= sizeof(spa_io_buffers) ? static_cast<const spa_io_buffers*>(area) : nullptr);
  state.has_io.store(true);
}

inline void on_remove_buffer(State& state, pw_buffer* buffer) {
  state.last.compare_exchange_strong(buffer, nullptr);
}

/**
 * Where to write the next block of an output port. It is null when the port is
 * not ready. To be called once per cycle, in the audio thread.
 */

inline auto get_output(void* port, State& state, const uint32_t& n_samples) -> float* {
  const auto* io = state.io.load();

  pw_buffer* buffer = nullptr;

  if (state.has_io.load() && (io == nullptr || io->status == SPA_STATUS_HAVE_DATA)) {
    buffer = (io != nullptr) ? state.last.load() : nullptr;
  } else {
    buffer = pw_filter_dequeue_buffer(port);

    state.last.store(buffer);

    if (buffer != nullptr) {
      pw_filter_queue_buffer(port, buffer);
    }
  }

  if (buffer == nullptr) {
    return nullptr;
  }

  auto& data = buffer->buffer->datas[0];

  if (data.data == nullptr || data.maxsize < n_samples * sizeof(float)) {
    return nullptr;
  }

  data.chunk->offset = 0;
  data.chunk->size = n_samples * sizeof(float);
  data.chunk->stride = sizeof(float);
  data.chunk->flags = 0;

  return static_cast<float*>(data.data);
}

}  // namespace filter_port
