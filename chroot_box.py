"""Docker-free task sandbox for a Linux VM where we are root but Docker is not available (Colab).

Selected by MECH_BOX=chroot in run_eval.py. Same contract as the Docker backend:
up(setup, daemon) -> name, exec(name, cmd, timeout) -> (rc, combined output), down(name).

Recipe (proven on a Colab CPU VM, kernel 6.6, root, no CAP_NET_ADMIN, mount -t proc and overlayfs denied):
  - a fresh `cp -a` of the image rootfs per box (0.5 s)
  - net ns owned by a throwaway user ns (`unshare -Urn`) so loopback can be brought up; the box joins it with
    `nsenter --net`. It has no other interface, so every outside connect fails.
  - mount + pid + uts + ipc ns via `unshare -m -p -u -i --fork`; pid 1 of the box runs this file with --init:
    private mounts, bind the copy, a pid-ns-correct /proc through the new mount API (fsopen/fsmount; plain mount(2)
    of proc is refused), minimal /dev, pivot_root into the copy and detach the old root, then exec `sleep infinity`.
  - exec = nsenter into the box's namespaces + root, `bash -s` fed from a file, output to a file
    (a background child holding a pipe cannot hang the caller, as with docker exec).
  - down = SIGKILL pid 1 (the kernel kills the whole pid ns), stop the net holder, delete the copy.
"""
import ctypes, os, shutil, signal, subprocess, sys, tempfile, time, uuid

ROOTFS = os.environ.get("MECH_ROOTFS", "/content/rootfs")
BOXES = os.environ.get("MECH_BOXES", "/content/mechboxes")
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
_live = {}  # name -> {"dir", "pid1", "net"}


# ---- inside the box's namespaces (pid 1) -------------------------------------------------------------
def _sys(n, *a):
    r = ctypes.CDLL(None, use_errno=True).syscall(n, *a)
    if r < 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))
    return r


def _mount_proc(target):
    fd = _sys(430, b"proc", 1)       # fsopen
    _sys(431, fd, 6, None, None, 0)  # fsconfig CMD_CREATE
    m = _sys(432, fd, 1, 0)          # fsmount
    _sys(429, m, b"", -100, target.encode(), 4)  # move_mount, F_EMPTY_PATH
    os.close(m)
    os.close(fd)


def _run(*a):
    subprocess.run(a, check=True, stdin=subprocess.DEVNULL)


def init(box, name):
    pidfile = os.path.join(BOXES, name + ".pid")
    with open(pidfile + ".tmp", "w") as f:  # host-view pid: /proc is still the parent's here
        f.write(os.path.basename(os.readlink("/proc/self")))
    os.rename(pidfile + ".tmp", pidfile)
    _run("mount", "--make-rprivate", "/")
    _run("mount", "--bind", box, box)
    _run("mount", "-t", "tmpfs", "-o", "mode=755", "tmpfs", box + "/dev")
    for dev in ("null", "zero", "full", "random", "urandom", "tty"):
        open(f"{box}/dev/{dev}", "w").close()
        _run("mount", "--bind", f"/dev/{dev}", f"{box}/dev/{dev}")
    os.makedirs(box + "/dev/shm", exist_ok=True)
    _run("mount", "-t", "tmpfs", "tmpfs", box + "/dev/shm")
    for src, dst in (("/proc/self/fd", "fd"), ("/proc/self/fd/0", "stdin"), ("/proc/self/fd/1", "stdout"), ("/proc/self/fd/2", "stderr")):
        os.symlink(src, f"{box}/dev/{dst}")
    os.makedirs(box + "/proc", exist_ok=True)
    _mount_proc(box + "/proc")
    for ro in ("/proc/sys", "/proc/sysrq-trigger"):  # keep a box from tuning the VM kernel
        try:
            _run("mount", "--bind", box + ro, box + ro)
            _run("mount", "-o", "remount,bind,ro", box + ro)
        except Exception:
            pass
    subprocess.run(["hostname", name], check=False)
    with open(box + "/etc/hostname", "w") as f:
        f.write(name + "\n")
    with open(box + "/etc/hosts", "w") as f:
        f.write(f"127.0.0.1 localhost\n127.0.0.1 {name}\n")
    os.chdir(box)
    try:  # real root: no chroot escape back to the VM filesystem
        os.makedirs(".old", exist_ok=True)
        _sys(155, b".", b".old")  # pivot_root
    except OSError as e:
        print("pivot_root failed, chroot only:", e, file=sys.stderr)
        os.chroot(box)
        os.chdir("/")
    else:
        os.chdir("/")
        _run("/usr/bin/umount", "-l", "/.old")
        os.rmdir("/.old")
    os.execv("/bin/sleep", ["sleep", "infinity"])


# ---- on the VM host: the same three calls as the Docker backend ---------------------------------------
def _enter(pid1, *cmd):
    return ["nsenter", "-t", str(pid1), "-m", "-u", "-i", "-n", "-p", "-r", "env", "-i", "HOME=/root", "PATH=" + PATH,
            "TERM=xterm", "HOSTNAME=box", *cmd]


def up(setup, daemon=None):
    name = "mech-" + uuid.uuid4().hex[:8]
    os.makedirs(BOXES, exist_ok=True)
    box = os.path.join(BOXES, name)
    subprocess.run(["cp", "-a", ROOTFS, box], check=True)
    net = subprocess.Popen(["unshare", "-Urn", "bash", "-c", "ip link set lo up; exec sleep infinity"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    nsfile = f"/proc/{net.pid}/ns/net"
    base = os.readlink("/proc/self/ns/net")
    for _ in range(100):  # wait until the holder has really unshared
        try:
            if os.readlink(nsfile) != base:
                break
        except OSError:
            pass
        time.sleep(0.05)
    time.sleep(0.2)  # lo up
    holder = subprocess.Popen(["nsenter", f"--net={nsfile}", "unshare", "-m", "-p", "-u", "-i", "--fork", sys.executable, "-I", os.path.abspath(__file__),
                               "--init", box, name], stdin=subprocess.DEVNULL, stdout=open(box + ".log", "w"), stderr=subprocess.STDOUT, start_new_session=True,
                              # a minimal env: the model runs as root in this PID namespace and can read /proc/1/environ
                              env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "MECH_BOXES": BOXES, "MECH_ROOTFS": ROOTFS})
    pidfile = os.path.join(BOXES, name + ".pid")
    pid1 = None
    for _ in range(200):
        if os.path.exists(pidfile):
            pid1 = int(open(pidfile).read())
            break
        time.sleep(0.05)
    _live[name] = {"dir": box, "pid1": pid1, "net": net, "holder": holder}
    if pid1 is None:
        log = open(box + ".log").read()[-500:]
        down(name)
        raise RuntimeError("box init did not start: " + log)
    for _ in range(100):  # init finished when pid 1 is the sleep
        try:
            if open(f"/proc/{pid1}/comm").read().strip() == "sleep":
                break
        except OSError:
            pass
        time.sleep(0.05)
    if setup:
        rc, out = _exec(pid1, setup + "\n", 60, cwd="/")
        if rc:
            log = open(box + ".log").read()[-500:]
            down(name)
            raise RuntimeError(f"setup failed {rc}: {out[-500:]} | init log: {log}")
    if daemon:
        subprocess.Popen(_enter(pid1, "bash", "-c", "cd /; " + daemon), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        time.sleep(1.5)
    return name


def _exec(pid1, cmd, timeout, cwd="/root"):
    argv = _enter(pid1, "bash", "-c", 'cd "$1" && exec bash -s', "_", cwd)
    with tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout:
        fin.write(cmd.encode())
        fin.seek(0)
        p = subprocess.Popen(argv, stdin=fin, stdout=fout, stderr=subprocess.STDOUT)
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            return 124, "command timed out after 30s"
        fout.seek(0)
        return rc, fout.read().decode("utf-8", "replace")


def exec_(name, cmd, timeout=30):
    return _exec(_live[name]["pid1"], cmd + "\n", timeout)


def down(name):
    b = _live.pop(name, None)
    if not b:
        return
    if b["pid1"]:
        try:
            os.kill(b["pid1"], signal.SIGKILL)  # kills every process in the box's pid ns
        except OSError:
            pass
    for p in (b["net"], b["holder"]):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.wait()
    for _ in range(40):  # wait until the box's mount ns is gone before touching the copy
        if not any(l.split()[4].startswith(b["dir"]) for l in open("/proc/self/mountinfo")):
            break
        time.sleep(0.05)
    for f in (b["dir"] + ".pid", b["dir"] + ".log"):
        try:
            os.remove(f)
        except OSError:
            pass
    if b["dir"].startswith(BOXES + "/") and not any(b["dir"] in l for l in open("/proc/self/mountinfo")):
        shutil.rmtree(b["dir"], ignore_errors=True)


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--init":
    init(sys.argv[2], sys.argv[3])
