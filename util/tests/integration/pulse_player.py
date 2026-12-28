#!/usr/bin/env python3
"""A player that behaves like a web browser: it uses the PulseAudio library and keeps its stream when it is paused.

It plays 440 Hz in the left channel and 620 Hz in the right one, and reads orders from the standard input: pause,
play, quit and clock. The last one prints during some seconds the real time and the position that the server
tells, that is what browsers use to choose the picture of a video.
"""

import ctypes
import math
import os
import sys
import time
from array import array

RATE = 48000
pa = ctypes.CDLL("libpulse.so.0")
P = ctypes.c_void_p


class Spec(ctypes.Structure):
    _fields_ = [("format", ctypes.c_int), ("rate", ctypes.c_uint32), ("channels", ctypes.c_uint8)]


class Buffer(ctypes.Structure):
    _fields_ = [(x, ctypes.c_uint32) for x in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


def function(name, result, *arguments):
    f = getattr(pa, name)
    f.restype, f.argtypes = result, arguments
    return f


Write = ctypes.CFUNCTYPE(None, P, ctypes.c_size_t, P)
loop_new = function("pa_threaded_mainloop_new", P)
loop_start = function("pa_threaded_mainloop_start", ctypes.c_int, P)
loop_api = function("pa_threaded_mainloop_get_api", P, P)
lock = function("pa_threaded_mainloop_lock", None, P)
unlock = function("pa_threaded_mainloop_unlock", None, P)
context_new = function("pa_context_new", P, P, ctypes.c_char_p)
context_connect = function("pa_context_connect", ctypes.c_int, P, ctypes.c_char_p, ctypes.c_int, P)
context_state = function("pa_context_get_state", ctypes.c_int, P)
stream_new = function("pa_stream_new", P, P, ctypes.c_char_p, ctypes.POINTER(Spec), P)
stream_state = function("pa_stream_get_state", ctypes.c_int, P)
set_write = function("pa_stream_set_write_callback", None, P, Write, P)
connect = function("pa_stream_connect_playback", ctypes.c_int, P, ctypes.c_char_p, ctypes.POINTER(Buffer),
                   ctypes.c_int, P, P)
write = function("pa_stream_write", ctypes.c_int, P, ctypes.c_char_p, ctypes.c_size_t, P, ctypes.c_int64, ctypes.c_int)
get_time = function("pa_stream_get_time", ctypes.c_int, P, ctypes.POINTER(ctypes.c_uint64))
cork = function("pa_stream_cork", P, P, ctypes.c_int, P, P)

# Both tones repeat every 0.05 s, so one block can be sent again and again
BLOCK = array("f", (0.1 * math.sin(2 * math.pi * f * i / RATE) for i in range(RATE // 20) for f in (440, 620))).tobytes()
position = 0


@Write
def on_write(stream, size, _):
    global position
    size -= size % 8
    data = (BLOCK * (size // len(BLOCK) + 2))[position:position + size]
    position = (position + size) % len(BLOCK)
    write(stream, data, size, None, 0, 0)


def wait(state, ready, bad, what):
    end = time.monotonic() + 10
    while True:
        lock(loop)
        value = state()
        unlock(loop)
        if value == ready:
            return
        if value in bad or time.monotonic() > end:
            sys.exit(f"{what} is in state {value}")
        time.sleep(0.01)


loop = loop_new()
context = context_new(loop_api(loop), sys.argv[1].encode())
context_connect(context, None, 0, None)
loop_start(loop)
wait(lambda: context_state(context), 4, (5, 6), "the connection")
lock(loop)
stream = stream_new(context, sys.argv[1].encode(), ctypes.byref(Spec(5, RATE, 2)), None)  # 5 is a 32 bits float
set_write(stream, on_write, None)
size = RATE * 8 // 10
connect(stream, sys.argv[2].encode() if len(sys.argv) > 2 else None,
        ctypes.byref(Buffer(2 ** 32 - 1, size, 2 ** 32 - 1, 2 ** 32 - 1, 2 ** 32 - 1)), 0x2000 | 2 | 8, None, None)
unlock(loop)
wait(lambda: stream_state(stream), 2, (3, 4), "the stream")
print("ready", flush=True)
for line in sys.stdin:
    order = line.strip()
    if order == "quit":
        os._exit(0)  # without waiting for the thread of the library
    if order.startswith("clock"):
        end = time.monotonic() + float(order.split()[1])
        while time.monotonic() < end:
            value = ctypes.c_uint64()
            lock(loop)
            good = get_time(stream, ctypes.byref(value)) == 0
            now = time.monotonic()
            unlock(loop)
            if good:
                print(now, value.value / 1e6)
            time.sleep(0.016)
        print("end", flush=True)
        continue
    lock(loop)
    cork(stream, int(order == "pause"), None, None)
    unlock(loop)
