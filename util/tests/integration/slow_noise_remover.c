// Takes the place of DeepFilterNet in a test. Its audio is always late, and like the real one it ends the whole program
// when that happened 100 times to one instance.

#include <ladspa.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { IN_L, IN_R, OUT_L, OUT_R, PORTS = 10 };

struct plugin {
  LADSPA_Data* port[PORTS];
  unsigned long rate;
  int late;
};

static LADSPA_Handle instantiate(const LADSPA_Descriptor* d, unsigned long rate) {
  struct plugin* p = calloc(1, sizeof(struct plugin));

  p->rate = rate;

  return p;
}

static void connect_port(LADSPA_Handle h, unsigned long port, LADSPA_Data* data) {
  ((struct plugin*)h)->port[port] = data;
}

static void run(LADSPA_Handle h, unsigned long n) {
  struct plugin* p = h;

  memmove(p->port[OUT_L], p->port[IN_L], n * sizeof(LADSPA_Data));
  memmove(p->port[OUT_R], p->port[IN_R], n * sizeof(LADSPA_Data));

  usleep((useconds_t)(1.2e6 * n / p->rate));

  if (++p->late == 100) {
    abort();
  }
}

static void cleanup(LADSPA_Handle h) {
  free(h);
}

#define CONTROL (LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL)

static const LADSPA_PortDescriptor ports[PORTS] = {LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO,
                                                   LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO,
                                                   LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO,
                                                   LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO,
                                                   CONTROL,
                                                   CONTROL,
                                                   CONTROL,
                                                   CONTROL,
                                                   CONTROL,
                                                   CONTROL};

static const char* const names[PORTS] = {"Audio In L",
                                         "Audio In R",
                                         "Audio Out L",
                                         "Audio Out R",
                                         "Attenuation Limit (dB)",
                                         "Min processing threshold (dB)",
                                         "Max ERB processing threshold (dB)",
                                         "Max DF processing threshold (dB)",
                                         "Min Processing Buffer (frames)",
                                         "Post Filter Beta"};

static const LADSPA_PortRangeHint hints[PORTS];

static const LADSPA_Descriptor descriptor = {.Label = "deep_filter_stereo",
                                             .Name = "slow noise remover",
                                             .PortCount = PORTS,
                                             .PortDescriptors = ports,
                                             .PortNames = names,
                                             .PortRangeHints = hints,
                                             .instantiate = instantiate,
                                             .connect_port = connect_port,
                                             .run = run,
                                             .cleanup = cleanup};

const LADSPA_Descriptor* ladspa_descriptor(unsigned long index) {
  return index == 0 ? &descriptor : NULL;
}
