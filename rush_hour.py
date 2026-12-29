#!/usr/bin/env python3
"""rush_hour.py on [top=70] [cars=12]   driverless cars launched at you along the nearest roads, at top m/s (70 = 250 km/h)
   rush_hour.py off | show            off removes the cars it made. NPC cars heading your way get kicked too. You can be hurt."""
import contextlib, importlib.machinery, importlib.util, io, math, random, os, signal, struct, subprocess, sys, time
if os.geteuid():
    os.execvp("sudo", ["sudo", sys.executable, "-I", os.path.abspath(__file__), *sys.argv[1:]])
PIDFILE, LOG = "/run/rush-hour.pid", "/run/rush-hour.log"
def running():
    try:
        pid = int(open(PIDFILE).read())
        return pid if b"rush_hour.py" in open(f"/proc/{pid}/cmdline", "rb").read() else 0
    except (OSError, ValueError): return 0
def stop():
    pid = running()
    if pid:
        os.kill(pid, 15)
        for _ in range(150):
            if not running(): break
            time.sleep(.1)
    return pid
a = sys.argv[1:]; do = a[0] if a else ""
if do in ("off", "show"):
    was = stop() if do == "off" else running()
    print(("off now" if do == "off" else "on") if was else "it isn't on")
    try: print(open(LOG).read().strip()[-600:])
    except OSError: pass
    sys.exit()
if do == "on":
    stop(); subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "run", *a[1:]], start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=open(LOG, "w"), stderr=subprocess.STDOUT)
    time.sleep(3); print("rush hour on" if running() else "it didn't start: " + open(LOG).read()); sys.exit()
if do != "run": sys.exit(__doc__)
TOP = max(10.0, min(float(a[1]) if len(a) > 1 else 70.0, 200.0)); MOST = max(1, min(int(a[2]) if len(a) > 2 else 12, 20))
l = importlib.machinery.SourceFileLoader("larpgame", os.path.join(os.path.dirname(os.path.realpath(__file__)), "larpgame.py"))
s = importlib.util.spec_from_loader("larpgame", l); m = importlib.util.module_from_spec(s); l.exec_module(m)
fl = lambda c: struct.unpack("<f", struct.pack("<I", c & 0xFFFFFFFF))[0]
vec = lambda r: (fl(r[0]), fl(r[0] >> 32), fl(r[1]))
yes = lambda r: bool(r and r[0] & 0xFF)
go = [True]
for sig in (15, 2): signal.signal(sig, lambda *_: go.__setitem__(0, False))
g = m.Game(); tids = g.script_threads(1.0); open(PIDFILE, "w").write(str(os.getpid()))
def attach(): return bool(tids) and (g.attach(timeout=1, tids=tids[:1], quiet=True) or g.attach(timeout=2, tids=tids, quiet=True))
def near(me):
    b = g.scratch() - 0x300; g.write(b, bytes(16)); g.call("GET_PED_NEARBY_PEDS", *me, b, 0xFFFFFFFF)
    q = m.rd64(g, b); n = m.rd32(g, q + 8) if q else 0
    raw = g.read(q, 0x40 + 16 * n) if q and 0 < n <= 512 else b""
    at = raw.find(struct.pack("<Q", me[0]))
    while at >= 0 and at % 8: at = raw.find(struct.pack("<Q", me[0]), at + 1)
    return [struct.unpack_from("<QQ", raw, at + 16 * i) for i in range(n) if at + 16 * i + 16 <= len(raw)] if at >= 0 else []
WATCH = "watch" in a; driven = set(); about = 0; MODELS = ["dominator", "gauntlet4", "stallion", "ruiner", "phoenix", "buccaneer", "towtruck", "tulip"]
mine = {}                                                       # car -> [slow since, dead since]
made = failed = launches = wrecks = 0; closest = 999.0; t0 = told = time.time(); retry = 0.0; todo = []
def road(here):                                                 # a spot on a road 45-220 m from you, and the way along it that leads to you
    b = g.scratch() - 0x400
    for _ in range(6):
        t, d = random.random() * 6.2832, random.uniform(70, 150); g.write(b, bytes(0x60))
        if not yes(g.call("GET_CLOSEST_VEHICLE_NODE_WITH_HEADING", *cell(here[0] + d * math.cos(t), here[1] + d * math.sin(t), here[2]), b, b + 0x40, 1, m.f32(3.0), 0)): continue
        x, y, z = struct.unpack("<3f", g.read(b, 12)); h = struct.unpack("<f", g.read(b + 0x40, 4))[0]
        if not all(map(math.isfinite, (x, y, z, h))) or not 45 < math.dist((x, y), here[:2]) < 220 or abs(z - here[2]) > 40: continue
        if abs(h) > 6.3: h = math.radians(h)
        if (here[0] - x) * -math.sin(h) + (here[1] - y) * math.cos(h) < 0: h += math.pi
        return (x, y, z + 1.0), math.remainder(h, 2 * math.pi)
    return None
cell = lambda x, y, z: (m.f32(x) | (m.f32(y) << 32), m.f32(z))
def remove(v): b = g.scratch() - 0x400; g.write(b, struct.pack("<QQ", *v)); g.call("DELETE_VEHICLE", b)
def go_car(v): g.call("SET_VEHICLE_ENGINE_ON", *v, 1, 1, 0); g.call("SET_VEHICLE_FORWARD_SPEED", *v, m.f32(TOP), 0)
try:
    while go[0] and os.path.exists(f"/proc/{g.pid}"):
        if not attach(): time.sleep(.5); tids = g.script_threads(1.0) or tids; continue
        spot = None
        try:
            now = time.time(); me = tuple(g.call("PLAYER_PED_ID")[:2]); here = vec(g.call("GET_ENTITY_COORDS", *me, 0))
            ride = tuple(g.call("GET_VEHICLE_PED_IS_USING", *me, 0)[:2])
            for v, st in list(mine.items()):
                if v == ride: del mine[v]; continue             # you got into it: it's yours
                if not yes(g.call("DOES_ENTITY_EXIST", *v)): del mine[v]; continue
                if yes(g.call("IS_ENTITY_DEAD", *v)):
                    st[1] = st[1] or now
                    if now - st[1] > 8: remove(v); del mine[v]; wrecks += 1
                    continue
                c = vec(g.call("GET_ENTITY_COORDS", *v, 0)); sp = fl(g.call("GET_ENTITY_SPEED", *v)[0]); d = math.dist(c[:2], here[:2]); closest = min(closest, d)
                f = vec(g.call("GET_OFFSET_FROM_ENTITY_IN_WORLD_COORDS", *v, m.f32(0.0) | (m.f32(10.0) << 32), 0))
                coming = (here[0] - c[0]) * (f[0] - c[0]) + (here[1] - c[1]) * (f[1] - c[1]) > 0
                st[0] = (st[0] or now) if sp < 5 else 0
                if d > 230 or (st[0] and now - st[0] > 3) or (not coming and d > 60):
                    r = road(here)                               # missed you or got stuck: back onto a road
                    if r: g.call("SET_ENTITY_COORDS_NO_OFFSET", *v, *cell(*r[0]), 0, 0, 0, 0); g.call("SET_ENTITY_HEADING", *v, m.f32(r[1])); go_car(v); st[0] = 0; launches += 1
                elif coming and sp < TOP: go_car(v)
            if len(mine) < MOST and now > retry: spot = road(here); retry = now + (0 if spot else 2)
        except TypeError: pass                                  # something vanished mid-visit
        finally: g.detach()
        if spot:
            with contextlib.redirect_stdout(io.StringIO()) as said: v = m.spawn_vehicle(g, random.choice(MODELS), spot[0], m.f32(spot[1]), tries=6)
            if v and attach():
                try: go_car(v); mine[tuple(v)] = [0, 0]; made += 1; launches += 1
                finally: g.detach()
            else: failed += 1; retry = time.time() + 1; why = said.getvalue().strip().split("\n")[-1]; print("no car:", why, flush=True)
        elif len(mine) < MOST and now > told + 4: print("no road close enough to you", flush=True)
        if now - told > 5: told = now; print(time.strftime("%T"), f"{len(mine)} cars out, {made} made, {launches} launches, {wrecks} wrecks cleared, closest pass {closest:.0f} m", flush=True)
        time.sleep(.15)
finally:
    for _ in range(5):
        if mine and attach():
            try:
                for v in mine:
                    if yes(g.call("DOES_ENTITY_EXIST", *v)): remove(v)
            finally: g.detach()
            break
    try: os.unlink(PIDFILE)
    except OSError: pass
    print(f"stopped: {made} cars made, {launches} launches in {time.time() - t0:.0f} s", flush=True)
