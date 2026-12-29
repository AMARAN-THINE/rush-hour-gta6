"""Calls GTA VI (build 1.0.2.1) script functions in a running game on Linux, from outside, with ptrace.

A script thread is stopped where game scripts call functions every frame, the function is called on it, and its
registers are put back. Vehicle creation follows Kerosene and ViceHook: see THIRD-PARTY.md.
"""
import ctypes, json, os, struct, sys, time

BUILD = 1794606036
IMAGE = "larp-image-b99f876b74d4a77f.dll"
NATIVES = os.path.join(os.path.dirname(os.path.realpath(__file__)), "natives.json")
THREAD = "title-main"

PTRACE_GETREGS, PTRACE_SETREGS, PTRACE_GETFPREGS, PTRACE_SETFPREGS = 12, 13, 14, 15
PTRACE_CONT, PTRACE_DETACH, PTRACE_SEIZE, PTRACE_INTERRUPT = 7, 17, 0x4206, 0x4207
PTRACE_POKEUSER = 6
DEBUGREG = 848          # offsetof(struct user, u_debugreg), x86_64
# natives game scripts call every frame: stopping at one of their handlers is a safe point
SAFE_POINTS = ("GET_GAME_TIMER", "GET_FRAME_TIME", "PLAYER_PED_ID", "IS_CONTROL_PRESSED")
WALL, WNOHANG = 0x40000000, 1
FATAL = {4, 7, 8, 11}  # SIGILL, SIGBUS, SIGFPE, SIGSEGV

class Regs(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in (
        "r15 r14 r13 r12 rbp rbx r11 r10 r9 r8 rax rcx rdx rsi rdi orig_rax "
        "rip cs eflags rsp ss fs_base gs_base ds es fs gs").split()]

libc = ctypes.CDLL("libc.so.6", use_errno=True)
libc.ptrace.restype = ctypes.c_long
libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]

def pt(req, tid, addr=0, data=0):
    if libc.ptrace(req, tid, addr, data) == -1:
        e = ctypes.get_errno()
        raise OSError(e, f"ptrace({req}) on {tid}: {os.strerror(e)}")

def wait(tid, timeout):
    end = time.time() + timeout
    while True:
        p, st = os.waitpid(tid, WALL | WNOHANG)
        if p:
            return st
        if time.time() > end:
            return None
        time.sleep(0.0002)

class Game:
    def __init__(self):
        self.pid = self.img = None
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                for line in open(f"/proc/{pid}/maps"):
                    if line.rstrip().endswith(IMAGE):
                        self.pid, self.img = int(pid), int(line.split("-")[0], 16)
                        break
            except OSError:
                pass
            if self.pid:
                break
        if not self.pid:
            sys.exit("the game isn't running")
        self.fd = os.open(f"/proc/{self.pid}/mem", os.O_RDWR)
        pe = struct.unpack("<I", self.read(self.img + 0x3C, 4))[0]
        if struct.unpack("<I", self.read(self.img + pe + 8, 4))[0] != BUILD:
            sys.exit("not game build v1.0.2.1: nothing called")
        for line in open(f"/proc/{self.pid}/maps"):
            lo, hi = (int(x, 16) for x in line.split()[0].split("-"))
            if lo == self.img + 0x1000:
                self.text = (lo, hi)
        self.natives = json.load(open(NATIVES))["natives"] if "natives" in json.load(open(NATIVES)) else json.load(open(NATIVES))
        # an int3 to return to: the padding after a native handler, checked
        self.trap = self.img + 0x3E8346C
        if self.read(self.trap, 1) != b"\xcc":
            sys.exit("no int3 at the return address: nothing called")

    def read(self, a, n):
        return os.pread(self.fd, n, a)

    def write(self, a, b):
        os.pwrite(self.fd, b, a)

    def threads(self):
        return [int(t) for t in os.listdir(f"/proc/{self.pid}/task")
                if open(f"/proc/{self.pid}/task/{t}/comm").read().strip() == THREAD]

    def arm(self, tids):
        """Hardware breakpoints on the SAFE_POINTS handlers, on each of these threads only."""
        armed = []
        for t in tids:
            try:
                pt(PTRACE_SEIZE, t)
            except OSError:
                continue                     # gone, or traced by someone else
            pt(PTRACE_INTERRUPT, t)
            if wait(t, 1) is None:
                pt(PTRACE_DETACH, t)
                continue
            for i, a in enumerate(self.spots):
                pt(PTRACE_POKEUSER, t, DEBUGREG + 8 * i, a)
            pt(PTRACE_POKEUSER, t, DEBUGREG + 8 * 7, 0x55)   # L0-L3, execute, 1 byte
            pt(PTRACE_CONT, t)
            armed.append(t)
        return armed

    def let_go(self, t):
        """Take the breakpoints off a thread and leave it running (it may be stopped at one)."""
        try:
            pt(PTRACE_INTERRUPT, t)
            st = wait(t, 1)
            sig = 0
            if st is not None and os.WIFSTOPPED(st) and not (st >> 16) and os.WSTOPSIG(st) != 5:
                sig = os.WSTOPSIG(st)        # a signal of its own: deliver it on the way out
            pt(PTRACE_POKEUSER, t, DEBUGREG + 8 * 7, 0)
            pt(PTRACE_POKEUSER, t, DEBUGREG + 8 * 6, 0)
            pt(PTRACE_DETACH, t, 0, sig)
        except OSError:
            pass

    def attach(self, timeout=6.0, tids=None, quiet=False):
        """Stop a script thread at a safe point: the entry of a native a game script is calling.

        2026-12-19: 58 threads are called title-main and the first one listed was being stopped
        wherever it was and made to call natives: the game crashed (image+0x3ea734a, twice), a
        worker thread reading the inventory the ammo natives were changing. The game runs its
        scripts on ~5 of them, in parallel; at a script's native call, calling natives is what
        the game expects. So: hardware breakpoints (per thread, nothing written to the game) on
        the handlers of natives scripts call all the time, and the first thread to reach one is
        used. The others are let go at once."""
        self.spots = [self.img + int(self.natives[n]["rva"], 16) for n in SAFE_POINTS]
        armed = self.arm(tids or self.threads())
        hit, end = None, time.time() + timeout
        while hit is None and time.time() < end and armed:
            for t in armed:
                p, st = os.waitpid(t, WALL | WNOHANG)
                if not p:
                    continue
                if os.WIFEXITED(st) or os.WIFSIGNALED(st):
                    armed.remove(t)
                    break
                sig = os.WSTOPSIG(st)
                r = Regs()
                pt(PTRACE_GETREGS, t, 0, ctypes.addressof(r))
                if sig == 5 and r.rip in self.spots:
                    hit = (t, r)
                    break
                pt(PTRACE_CONT, t, 0, 0 if (st >> 16) else sig)   # pass other signals on
            else:
                time.sleep(0.0002)
        for t in armed:
            if not hit or t != hit[0]:
                self.let_go(t)
        if not hit:
            if quiet:
                return False
            sys.exit(f"no game script ran in {timeout:.0f} s (paused, or loading?): nothing called."
                     " Unpause and run it again.")
        self.tid, self.saved = hit
        pt(PTRACE_POKEUSER, self.tid, DEBUGREG + 8 * 7, 0)
        pt(PTRACE_POKEUSER, self.tid, DEBUGREG + 8 * 6, 0)
        self.fp = ctypes.create_string_buffer(512)
        pt(PTRACE_GETFPREGS, self.tid, 0, ctypes.addressof(self.fp))
        self.at = SAFE_POINTS[self.spots.index(self.saved.rip)]
        return True

    def script_threads(self, seconds=1.0):
        """The threads that run scripts: those that reach a SAFE_POINTS handler in SECONDS."""
        self.spots = [self.img + int(self.natives[n]["rva"], 16) for n in SAFE_POINTS]
        armed, seen = self.arm(self.threads()), {}
        end = time.time() + seconds
        while time.time() < end:
            for t in armed:
                p, st = os.waitpid(t, WALL | WNOHANG)
                if not p or os.WIFEXITED(st) or os.WIFSIGNALED(st):
                    continue
                sig = os.WSTOPSIG(st)
                r = Regs()
                pt(PTRACE_GETREGS, t, 0, ctypes.addressof(r))
                hit = sig == 5 and r.rip in self.spots
                if hit:
                    seen[t] = seen.get(t, 0) + 1
                pt(PTRACE_CONT, t, 0, 0 if (hit or (st >> 16)) else sig)   # the kernel sets RF
            time.sleep(0.0002)
        for t in armed:
            self.let_go(t)
        return sorted(seen, key=lambda t: -seen[t])

    def detach(self):
        pt(PTRACE_SETREGS, self.tid, 0, ctypes.addressof(self.saved))
        pt(PTRACE_SETFPREGS, self.tid, 0, ctypes.addressof(self.fp))
        pt(PTRACE_DETACH, self.tid)

    def call_fn(self, addr, rcx=0, rdx=0, r8=0, r9=0):
        """Call a game function (Windows x64 convention); returns rax, or None on a fault."""
        sp = self.saved.rsp
        stack = ((sp - 0x1000) & ~0xF) - 8
        self.write(stack, struct.pack("<Q", self.trap))
        r = Regs.from_buffer_copy(self.saved)
        r.rip, r.rcx, r.rdx, r.r8, r.r9, r.rsp, r.rax, r.orig_rax = addr, rcx, rdx, r8, r9, stack, 0, 0xFFFFFFFFFFFFFFFF
        pt(PTRACE_SETREGS, self.tid, 0, ctypes.addressof(r))
        pt(PTRACE_CONT, self.tid)
        while True:
            st = wait(self.tid, 10)
            if st is None:
                pt(PTRACE_INTERRUPT, self.tid); wait(self.tid, 2)
                return None
            sig = os.WSTOPSIG(st)
            now = Regs()
            pt(PTRACE_GETREGS, self.tid, 0, ctypes.addressof(now))
            if sig == 5 and now.rip == self.trap + 1:
                return now.rax
            if sig in FATAL:
                return None
            pt(PTRACE_CONT, self.tid, 0, 0 if (st >> 16) else sig)

    def scratch(self):
        """A 16-byte-aligned spot on the stopped thread's stack, clear of the call's own stack."""
        return (self.saved.rsp - 0x600) & ~0xF

    def call(self, name, *cells):
        """Call native NAME with 64-bit cells; returns its 4 return cells, or None on a fault."""
        n = self.natives[name]
        fn = self.img + int(n["rva"], 16)
        if len(cells) != n["args"]:
            raise ValueError(f"{name} takes {n['args']} cells, got {len(cells)}")
        sp = self.saved.rsp
        data = (sp - 0x800) & ~0xF          # ctx, args and ret between the new stack and the old
        args, ret, ctx = data, data + 0x80, data + 0xC0
        self.write(args, struct.pack(f"<{len(cells)}Q", *cells) if cells else b"")
        self.write(ret, bytes(32))
        self.write(ctx, struct.pack("<QQii", args, ret, len(cells), 4))
        stack = ((sp - 0x1000) & ~0xF) - 8   # rsp % 16 == 8 at entry, as after a call
        self.write(stack, struct.pack("<Q", self.trap))
        r = Regs.from_buffer_copy(self.saved)
        r.rip, r.rcx, r.rsp, r.rax, r.orig_rax = fn, ctx, stack, 0, 0xFFFFFFFFFFFFFFFF
        pt(PTRACE_SETREGS, self.tid, 0, ctypes.addressof(r))
        pt(PTRACE_CONT, self.tid)
        while True:
            st = wait(self.tid, 10)
            if st is None:
                pt(PTRACE_INTERRUPT, self.tid)
                wait(self.tid, 2)
                print(f"{name}: no return in 10 s, abandoned", file=sys.stderr)
                return None
            if os.WIFEXITED(st) or os.WIFSIGNALED(st):
                sys.exit("the game thread ended")
            sig = os.WSTOPSIG(st)
            now = Regs()
            pt(PTRACE_GETREGS, self.tid, 0, ctypes.addressof(now))
            if sig == 5 and now.rip == self.trap + 1:
                return struct.unpack("<4Q", self.read(ret, 32))
            if sig in FATAL:
                print(f"{name}: signal {sig} at +{now.rip - self.img:#x}, abandoned", file=sys.stderr)
                return None
            pt(PTRACE_CONT, self.tid, 0, 0 if (st >> 16) else sig)   # pass other signals on

def f32(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]

def murmur64(name):
    """A GTA VI model key: the low 64 bits of MurmurHash3 x64_128 (seed 0) of the lowercase name
    (vicehook docs/SPAWNING.md; checked: rhino 0x833F7939ECB6A4E3, player_story000_00 0x6B13B6B43F959856)."""
    data, M = name.lower().encode(), (1 << 64) - 1
    rotl = lambda x, r: ((x << r) | (x >> (64 - r))) & M
    def fmix(k):
        k ^= k >> 33; k = (k * 0xff51afd7ed558ccd) & M; k ^= k >> 33; k = (k * 0xc4ceb9fe1a85ec53) & M
        return k ^ (k >> 33)
    c1, c2 = 0x87c37b91114253d5, 0x4cf5ad432745937f
    h1 = h2 = 0
    n, nb = len(data), len(data) // 16
    for i in range(nb):
        k1 = int.from_bytes(data[i*16:i*16+8], "little"); k2 = int.from_bytes(data[i*16+8:i*16+16], "little")
        k1 = rotl((k1 * c1) & M, 31); h1 ^= (k1 * c2) & M
        h1 = rotl(h1, 27); h1 = (h1 + h2) & M; h1 = (h1 * 5 + 0x52dce729) & M
        k2 = rotl((k2 * c2) & M, 33); h2 ^= (k2 * c1) & M
        h2 = rotl(h2, 31); h2 = (h2 + h1) & M; h2 = (h2 * 5 + 0x38495ab5) & M
    t = data[nb*16:]; k1 = k2 = 0
    for i in range(len(t) - 1, 7, -1): k2 ^= t[i] << ((i - 8) * 8)
    if len(t) > 8: h2 ^= (rotl((k2 * c2) & M, 33) * c1) & M
    for i in range(min(len(t), 8) - 1, -1, -1): k1 ^= t[i] << (i * 8)
    if len(t) > 0: h1 ^= (rotl((k1 * c1) & M, 31) * c2) & M
    h1 ^= n; h2 ^= n; h1 = (h1 + h2) & M; h2 = (h2 + h1) & M
    h1 = fmix(h1); h2 = fmix(h2); h1 = (h1 + h2) & M
    return h1

# Vehicle creation, as Kerosene's src/spawn.cpp (MIT) and vicehook docs/SPAWNING.md (MIT) for 1.0.2.1:
# VI_CREATE_VEHICLE_ASYNC returns a task, not a vehicle; the task type token is the calling script
# program's own (looked up by the type's hash in its type table); the task is pinned with the engine's
# strong-handle helper or the GC takes it; it is done at status 5 with the vehicle at +0x28; the pin is
# released only then (released while running, it corrupted the heap in their tests), on the same thread.
VEH_TASK = 0xB160382E3F59FF92
PIN_RVA, UNPIN_RVA = 0x381A110, 0x205D410

def rd64(g, a):
    try:
        return struct.unpack("<Q", g.read(a, 8))[0] if 0x10000 <= a < 0x7FFFFFFFFFFF else 0
    except OSError:
        return 0

def rd32(g, a):
    try:
        return struct.unpack("<I", g.read(a, 4))[0] if 0x10000 <= a < 0x7FFFFFFFFFFF else 0
    except OSError:
        return 0

def readable(g, a, n):
    try:
        return a >= 0x10000 and len(g.read(a, n)) == n
    except OSError:
        return False

def in_image(g, a):
    if not hasattr(g, "img_hi"):
        pe = rd32(g, g.img + 0x3C)
        g.img_hi = g.img + rd32(g, g.img + pe + 0x18 + 0x38)
    return g.img <= a < g.img_hi

def script_program(g):
    """On the stopped script thread: (TLS block, program) of the script it is running, or None.
    Kerosene's currentProgram: the TLS slot whose block has a script context at +0x1478 with its
    vtable and fn[4] in the game image, fn[4](context) giving a program with type ranges."""
    tls = rd64(g, g.saved.gs_base + 0x58)
    for k in range(128):
        blk = rd64(g, tls + 8 * k) if tls else 0
        ctx = rd64(g, blk + 0x1478) if blk else 0
        vt = rd64(g, ctx) if ctx else 0
        f4 = rd64(g, vt + 0x20) if vt and in_image(g, vt) else 0
        if not f4 or not in_image(g, f4):
            continue
        prog = g.call_fn(f4, rcx=ctx)
        count = rd32(g, prog + 0x144) if prog else 0
        if 0 < count <= 64 and readable(g, rd64(g, prog + 0x148), 24):
            return blk, prog
    return None

def task_token(g, prog, type_hash):
    """Kerosene's tokenScan: the token of type TYPE_HASH in the program's type ranges, or 0."""
    tab, count = rd64(g, prog + 0x148), rd32(g, prog + 0x144)
    want = struct.pack("<Q", type_hash)
    for i in range(min(count, 64)):
        e = tab + 24 * i
        recs, base, end = rd64(g, rd64(g, e) + 0x30), rd32(g, e + 0x10), rd32(g, e + 0x14)
        if not recs or end <= base or end - base > 200000:
            continue
        for first in range(base, end, 1024):
            n = min(1024, end - first)
            try:
                blob = g.read(recs + (first - base) * 136, n * 136)
            except OSError:
                break
            at = blob.find(want)
            while at >= 0:
                if (at - 0x10) % 136 == 0:
                    return first + (at - 0x10) // 136
                at = blob.find(want, at + 1)
    return 0

def spawn_vehicle(g, model, pos, heading, tries=40):
    """Make a vehicle; returns its entity (2 cells) or None, saying why. Leaves g detached."""
    key = murmur64(model)
    for attempt in range(tries):
        if not g.attach(timeout=3, quiet=True):
            continue
        try:
            found = script_program(g)
            token = task_token(g, found[1], VEH_TASK) if found else 0
            if not token:
                continue                 # this script's program has no vehicle task type: another
            blk, prog = found
            cells = [key, 0, 0, 0xFFFFFFFF00000000, f32(pos[0]) | (f32(pos[1]) << 32), f32(pos[2]),
                     heading, 0x10100, 0, 0, 0xBF80000000000000, 0, 0, token]
            r = g.call("VI_CREATE_VEHICLE_ASYNC", *cells)
            task = r[0] if r else 0
            if not readable(g, task, 0x40):
                print("the create native returned no task"); return None
            holder = g.scratch()
            g.write(holder, bytes(32))
            g.call_fn(g.img + PIN_RVA, rcx=holder, rdx=task)
            held = g.read(holder, 32)
            handle = struct.unpack("<I", held[:4])[0]
            heap, tid = rd64(g, blk + 0x1470), g.tid
            print(f"create asked (program {rd32(g, prog + 0x10):08X}, token {token}, thread {tid}), task held as {handle:#x}", flush=True)
        finally:
            g.detach()
        if not handle:
            print("couldn't hold the task (no handle)"); return None
        # wait for the game to finish it: status 5 (follow the strong slot: the GC moves the task)
        end, obj, st = time.time() + 12, 0, 0
        while time.time() < end:
            slots, stride = rd64(g, heap + 0x1610), rd32(g, heap + 0x161C)
            obj = rd64(g, slots + ((handle >> 4) & 0xFFFFFF) * stride) & 0x00FFFFFFFFFFFFFF if slots and stride else 0
            st = (rd64(g, obj + 0x10) >> 16) & 0xFF if obj else 0
            if st == 5:
                break
            time.sleep(0.03)
        if st != 5:
            print(f"the game hadn't made it after 12 s (status {st}); left held"); return None
        err, a, b = rd64(g, obj + 0x20), rd64(g, obj + 0x28), rd64(g, obj + 0x30)
        # release the pin on the same thread, with the same heap context
        for _ in range(20):
            if not g.attach(timeout=2, tids=[tid], quiet=True):
                continue
            try:
                tls = rd64(g, g.saved.gs_base + 0x58)
                if any(rd64(g, rd64(g, tls + 8 * k) + 0x1470) == heap for k in range(128) if rd64(g, tls + 8 * k)):
                    spot = g.scratch()
                    g.write(spot, held)
                    g.call_fn(g.img + UNPIN_RVA, rcx=spot, rdx=0)
                    print("task let go", flush=True)
                    break
            finally:
                g.detach()
        if err:
            print("the game refused it"); return None
        return (a, b) if (a or b) else None
    print(f"no script program with the vehicle task type in {tries} tries")
    return None
