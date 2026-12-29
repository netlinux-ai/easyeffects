/*
 * A sound card for the tests, with jacks that can be plugged and unplugged.
 *
 * Write "<index> <out|in> <device> <name> <yes|no> <description>" to its standard input to change the active route
 * of one of its devices. It prints its id when PipeWire knows it, and "ok" after each order.
 */

#include <errno.h>
#include <pipewire/pipewire.h>
#include <spa/monitor/device.h>
#include <spa/monitor/utils.h>
#include <spa/param/param.h>
#include <spa/param/route.h>
#include <spa/pod/builder.h>
#include <spa/pod/filter.h>
#include <stdio.h>
#include <string.h>

#define MAX_ROUTES 4

struct route {
  int used, index, device;
  uint32_t direction, available;
  char name[64], description[128];
};

static struct {
  struct pw_main_loop* loop;
  struct spa_device device;
  struct spa_hook_list hooks;
  struct spa_param_info params[1];
  struct route routes[MAX_ROUTES];
  struct pw_proxy* proxy;
  struct spa_hook proxy_listener;
  const char* name;
} card;

static void emit_info(uint64_t change) {
  const struct spa_dict_item items[] = {
      {PW_KEY_DEVICE_NAME, card.name},        {PW_KEY_DEVICE_DESCRIPTION, card.name}, {PW_KEY_DEVICE_API, "alsa"},
      {PW_KEY_MEDIA_CLASS, "Audio/Device"},   {PW_KEY_DEVICE_BUS_PATH, "pci-0000:00:1f.3"},
      {SPA_KEY_DEVICE_BUS_ID, "usb-0:1+test"}};
  const struct spa_dict dict = SPA_DICT_INIT_ARRAY(items);
  struct spa_device_info info = SPA_DEVICE_INFO_INIT();
  info.change_mask = change;
  info.props = &dict;
  info.params = card.params;
  info.n_params = 1;
  spa_device_emit_info(&card.hooks, &info);
}

static int add_listener(void* object, struct spa_hook* listener, const struct spa_device_events* events, void* data) {
  struct spa_hook_list save;
  spa_hook_list_isolate(&card.hooks, &save, listener, events, data);
  emit_info(SPA_DEVICE_CHANGE_MASK_PROPS | SPA_DEVICE_CHANGE_MASK_PARAMS);
  spa_hook_list_join(&card.hooks, &save);
  return 0;
}

static int sync_device(void* object, int seq) {
  spa_device_emit_result(&card.hooks, seq, 0, 0, NULL);
  return 0;
}

static int enum_params(void* object, int seq, uint32_t id, uint32_t start, uint32_t num, const struct spa_pod* filter) {
  if (id != SPA_PARAM_Route) {
    return -ENOENT;
  }

  for (uint32_t n = start, count = 0; n < MAX_ROUTES && count < num; n++) {
    const struct route* r = &card.routes[n];
    uint8_t buffer[2048];
    struct spa_pod_builder b = SPA_POD_BUILDER_INIT(buffer, sizeof(buffer));
    struct spa_result_device_params result = {.id = id, .index = n, .next = n + 1};
    if (!r->used) {
      continue;
    }
    struct spa_pod* param = spa_pod_builder_add_object(
        &b, SPA_TYPE_OBJECT_ParamRoute, id, SPA_PARAM_ROUTE_index, SPA_POD_Int(r->index), SPA_PARAM_ROUTE_direction,
        SPA_POD_Id(r->direction), SPA_PARAM_ROUTE_device, SPA_POD_Int(r->device), SPA_PARAM_ROUTE_name,
        SPA_POD_String(r->name), SPA_PARAM_ROUTE_description, SPA_POD_String(r->description),
        SPA_PARAM_ROUTE_available, SPA_POD_Id(r->available));
    if (spa_pod_filter(&b, &result.param, param, filter) >= 0) {
      spa_device_emit_result(&card.hooks, seq, 0, SPA_RESULT_TYPE_DEVICE_PARAMS, &result);
      count++;
    }
  }
  return 0;
}

static int set_param(void* object, uint32_t id, uint32_t flags, const struct spa_pod* param) {
  return 0;  // the session manager sets volumes, that nobody hears
}

static const struct spa_device_methods methods = {
    SPA_VERSION_DEVICE_METHODS,
    .add_listener = add_listener,
    .sync = sync_device,
    .enum_params = enum_params,
    .set_param = set_param,
};

static void on_bound(void* data, uint32_t id) {
  printf("%u\n", id);
  fflush(stdout);
}

static const struct pw_proxy_events proxy_events = {PW_VERSION_PROXY_EVENTS, .bound = on_bound};

static void on_input(void* data, int fd, uint32_t mask) {
  char line[512], direction[8], available[8];
  struct route r = {.used = 1};

  if (fgets(line, sizeof(line), stdin) == NULL) {
    pw_main_loop_quit(card.loop);
    return;
  }
  if (sscanf(line, "%d %7s %d %63s %7s %127[^\n]", &r.index, direction, &r.device, r.name, available, r.description) != 6) {
    fprintf(stderr, "not understood: %s", line);
    return;
  }
  r.direction = strcmp(direction, "out") == 0 ? SPA_DIRECTION_OUTPUT : SPA_DIRECTION_INPUT;
  r.available = strcmp(available, "yes") == 0 ? SPA_PARAM_AVAILABILITY_yes : SPA_PARAM_AVAILABILITY_no;

  int slot = -1;
  for (int n = 0; n < MAX_ROUTES; n++) {
    if (!card.routes[n].used) slot = n;
  }
  for (int n = 0; n < MAX_ROUTES; n++) {  // each device has one active route
    if (card.routes[n].used && card.routes[n].device == r.device && card.routes[n].direction == r.direction) slot = n;
  }
  if (slot < 0) {
    return;
  }
  card.routes[slot] = r;
  card.params[0].flags ^= SPA_PARAM_INFO_SERIAL;  // this is how others notice the change
  emit_info(SPA_DEVICE_CHANGE_MASK_PARAMS);
  printf("ok\n");
  fflush(stdout);
}

int main(int argc, char* argv[]) {
  pw_init(&argc, &argv);
  card.name = argc > 1 ? argv[1] : "card";
  setvbuf(stdin, NULL, _IONBF, 0);  // the loop has to see every line that is waiting

  spa_hook_list_init(&card.hooks);
  card.device.iface = SPA_INTERFACE_INIT(SPA_TYPE_INTERFACE_Device, SPA_VERSION_DEVICE, &methods, &card);
  card.params[0] = SPA_PARAM_INFO(SPA_PARAM_Route, SPA_PARAM_INFO_READWRITE);

  card.loop = pw_main_loop_new(NULL);
  struct pw_loop* loop = pw_main_loop_get_loop(card.loop);
  struct pw_context* context = pw_context_new(loop, NULL, 0);
  struct pw_core* core = pw_context_connect(context, NULL, 0);
  if (core == NULL) {
    fprintf(stderr, "there is no PipeWire\n");
    return 1;
  }

  const struct spa_dict_item items[] = {{PW_KEY_DEVICE_NAME, card.name}, {PW_KEY_MEDIA_CLASS, "Audio/Device"}};
  card.proxy = pw_core_export(core, SPA_TYPE_INTERFACE_Device, &SPA_DICT_INIT_ARRAY(items), &card.device, 0);
  if (card.proxy == NULL) {
    fprintf(stderr, "the card could not be exported\n");
    return 1;
  }
  pw_proxy_add_listener(card.proxy, &card.proxy_listener, &proxy_events, NULL);
  pw_loop_add_io(loop, 0, SPA_IO_IN | SPA_IO_HUP, false, on_input, NULL);

  pw_main_loop_run(card.loop);
  pw_context_destroy(context);
  pw_main_loop_destroy(card.loop);
  return 0;
}
