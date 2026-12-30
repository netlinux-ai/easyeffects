#!/usr/bin/env python3
"""The part of a desktop that shows tray icons and has shortcuts that work everywhere. Each line of the input is a command,
and each one gets a line of JSON as its answer:

  shortcuts        the shortcuts that were asked for
  press NAME       the user presses one of them
  tray             the icon of the tray and the texts of its menu
  activate         the user clicks the icon
  choose TEXT      the user chooses that line of the menu"""

import json
import sys

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

DBusGMainLoop(set_as_default=True)
bus = dbus.SessionBus()
icons, bound = [], []
WATCHER, PORTAL = "org.kde.StatusNotifierWatcher", "org.freedesktop.portal.GlobalShortcuts"


class Watcher(dbus.service.Object):
    @dbus.service.method(WATCHER, in_signature="s", sender_keyword="sender")
    def RegisterStatusNotifierItem(self, item, sender=None):
        icons.append((sender, item if item.startswith("/") else "/StatusNotifierItem"))

    @dbus.service.method(WATCHER, in_signature="s")
    def RegisterStatusNotifierHost(self, host):
        pass

    @dbus.service.signal(WATCHER)
    def StatusNotifierHostRegistered(self):
        pass

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="ss", out_signature="v")
    def Get(self, interface, name):
        return self.GetAll(interface)[name]

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return {"IsStatusNotifierHostRegistered": True, "ProtocolVersion": 0,
                "RegisteredStatusNotifierItems": dbus.Array([a + b for a, b in icons], signature="s")}


class Request(dbus.service.Object):
    @dbus.service.signal("org.freedesktop.portal.Request", signature="ua{sv}")
    def Response(self, code, results):
        pass


class Portal(dbus.service.Object):
    def request(self, sender, options, results):
        path = f"/org/freedesktop/portal/desktop/request/{sender[1:].replace('.', '_')}/{options['handle_token']}"
        r = Request(bus, path)
        GLib.timeout_add(300, lambda: r.Response(0, dbus.Dictionary(results, signature="sv")))
        return dbus.ObjectPath(path)

    @dbus.service.method(PORTAL, in_signature="a{sv}", out_signature="o", sender_keyword="sender")
    def CreateSession(self, options, sender=None):
        self.session = f"/org/freedesktop/portal/desktop/session/{sender[1:].replace('.', '_')}/{options['session_handle_token']}"
        return self.request(sender, options, {"session_handle": self.session})

    @dbus.service.method(PORTAL, in_signature="oa(sa{sv})sa{sv}", out_signature="o", sender_keyword="sender")
    def BindShortcuts(self, session, shortcuts, window, options, sender=None):
        bound[:] = [str(s[0]) for s in shortcuts]
        return self.request(sender, options, {})

    @dbus.service.signal(PORTAL, signature="osta{sv}")
    def Activated(self, session, name, time, options):
        pass


names = [dbus.service.BusName(n, bus) for n in (WATCHER, "org.freedesktop.portal.Desktop")]
watcher, portal = Watcher(bus, "/StatusNotifierWatcher"), Portal(bus, "/org/freedesktop/portal/desktop")


def menu():
    owner, path = icons[-1]
    get = dbus.Interface(bus.get_object(owner, path), dbus.PROPERTIES_IFACE)
    layout = dbus.Interface(bus.get_object(owner, get.Get("org.kde.StatusNotifierItem", "Menu")), "com.canonical.dbusmenu")
    layout.AboutToShow(0)
    lines = [(int(i[0]), i[1]) for i in layout.GetLayout(0, -1, dbus.Array([], signature="s"))[1][2]]
    return layout, get, [(i, str(p.get("label", "")).replace("_", ""), bool(p.get("visible", True)),
                          int(p.get("toggle-state", -1))) for i, p in lines]


def answer(line):
    command, _, value = line.strip().partition(" ")
    if command == "shortcuts":
        return bound
    if command == "press":
        portal.Activated(dbus.ObjectPath(portal.session), value, 0, dbus.Dictionary({}, signature="sv"))
        return True
    if not icons:
        return None
    layout, get, lines = menu()
    if command == "tray":
        return {"icon": str(get.Get("org.kde.StatusNotifierItem", "IconName")),
                "menu": {t: state for _, t, shown, state in lines if t and shown}}
    if command == "activate":
        dbus.Interface(bus.get_object(*icons[-1]), "org.kde.StatusNotifierItem").Activate(0, 0)
        return True
    found = [i for i, t, shown, _ in lines if t == value and shown]
    if found:
        layout.Event(found[0], "clicked", "", 0)
    return bool(found)


def read(source, condition):
    line = sys.stdin.readline()
    if not line:
        loop.quit()
        return False
    try:
        reply = answer(line)
    except Exception as e:
        reply = {"error": str(e)}
    print(json.dumps(reply), flush=True)
    return True


loop = GLib.MainLoop()
GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP, read)
print(json.dumps("ready"), flush=True)
loop.run()
