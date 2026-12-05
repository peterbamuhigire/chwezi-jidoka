#!/usr/bin/env python3
"""Local job supervisor. State is evidence, never authority to replay an action.

This module runs one external command (an agent session, a verification command or a
git push) as a *durable job*: a folder under ``<git-common-dir>/auto-agents/jobs/<id>/``
that outlives the runner process which created it.

Files in a job folder:

* ``spec.json`` -- the job identity: ``job_id`` (the folder name), ``argv``, ``cwd``,
  ``timeout`` (seconds of active time), ``input`` (text fed to stdin), ``login_mode``
  and ``digest`` (SHA-256 over all the other fields). Written once by prepare(); a later
  prepare() with different fields is refused, so a job id can never be reused for a
  different command.
* ``limits.json`` -- optional host-governor limits (memory cap, priority, host marker).
  Deliberately outside the identity.
* ``result.json`` -- the receipt. ``running`` with heartbeats while the job runs, then a
  terminal state: ``passed``, ``failed``, ``cancelled`` or ``timed_out``.
* ``job.mutex`` -- the kernel lease held by the supervisor process for its whole life.
* ``stdin.txt``, ``output.log``, ``supervisor.log`` -- input, combined output, and the
  supervisor's own output.
* ``CANCEL`` -- a marker file; its presence asks the supervisor to kill the job.

The rule throughout: a receipt records what happened; it never authorises running the
action again. A job whose supervisor died without a terminal receipt is reported as
``interrupted`` and is left for the caller (execution.py) to reconcile. Only local file
operations (a JSON replace or read that Windows briefly denies) are ever retried.

Run as a script: ``durable.py worker FOLDER`` is the detached supervisor entry point;
``durable.py status FOLDER`` prints inspect() output.
"""
import argparse
import ctypes
import hashlib
import json
import math
import os
import re
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import time
import uuid

# Windows sharing denials (status watchers, antivirus) are retried for about 8 s
# in total with capped backoff (15 Nov 2026: a 0.3 s budget killed a live agent
# job in one project). Only the local file operation is retried, never the saved action.
SHARING_RETRIES = 40


def sharing_delay(attempt):
    """Return the sleep in seconds before retry number `attempt` (0-based).

    Grows by 20 ms per attempt and is capped at 0.25 s; over SHARING_RETRIES attempts
    the total wait is roughly 8 s.
    """
    return min(0.25, 0.02 * (attempt + 1))


def write_heartbeat(path, value):
    """Best-effort liveness write. A heartbeat is rewritten every 0.25 s, so one denied
    replace is harmless; letting it raise used to fail the job and the Windows job object
    then killed the healthy agent (one project, 18 Nov 2026, WinError 5 on result.json).
    Start and terminal receipts still use write_json and must succeed.

    Returns True when written, False when Windows denied the replace. On other
    platforms a PermissionError is a real fault and is re-raised."""
    try:
        write_json(path, value)
        return True
    except PermissionError:
        if os.name != 'nt':
            raise
        return False


def write_json(path, value):
    """Atomically replace `path` with `value` as indented JSON.

    The data goes to a uniquely named temporary file in the same folder, is flushed and
    fsync'd, then moved over the target with os.replace(), so a reader (or a crash) sees
    either the old file or the complete new one, never a partial write. On POSIX the
    folder is fsync'd as well so the rename itself survives power loss. NaN and infinity
    are rejected (allow_nan=False). On Windows a PermissionError from the replace (a
    reader or antivirus holding the old file) is retried up to SHARING_RETRIES times;
    after that, or at once on other platforms, the temporary file is removed and the
    error is raised.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temp.open('w', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    # Windows readers/AV may briefly deny replacement while holding the old file.
    # Retry only this local replace, never the operation whose receipt it records.
    for attempt in range(SHARING_RETRIES):
        try:
            os.replace(temp, path)
            break
        except PermissionError:
            if os.name != 'nt' or attempt == SHARING_RETRIES - 1:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(sharing_delay(attempt))
    if os.name != 'nt':
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def read_json(path):
    """Read and parse a JSON file, retrying only a Windows sharing denial.

    Raises FileNotFoundError, json.JSONDecodeError or a persistent PermissionError
    unchanged; missing or corrupt evidence is never treated as empty.
    """
    # Retry only a Windows sharing denial on this read, never the saved action.
    # Missing/corrupt evidence and persistent denial remain explicit failures.
    path = Path(path)
    for attempt in range(SHARING_RETRIES):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except PermissionError:
            if os.name != 'nt' or attempt == SHARING_RETRIES - 1:
                raise
            time.sleep(sharing_delay(attempt))


class Busy(RuntimeError):
    """Raised when a Lease is already held by another handle (the message is the lock path)."""
    pass


class Lease:
    """Kernel-owned lock: automatically released on process death, no PID stealing.

    Keep the lock file permanently. Unlinking a locked file permits a second inode
    and therefore a second owner on POSIX. A separate marker supports old updaters.

    The lock is taken without waiting: fcntl.flock(LOCK_EX | LOCK_NB) on POSIX, and a
    non-blocking msvcrt byte-range lock on the first byte on Windows (the file is given
    one byte so that range exists). Use it as a context manager; entering raises Busy if
    another process (or another handle in this process) holds it. Because the operating
    system drops the lock when the holding process dies, a crashed supervisor or runner
    never leaves a stale lock behind, and no PID file has to be judged alive or dead.
    """
    def __init__(self, path):
        """Remember the lock file path; nothing is opened until __enter__."""
        self.path = Path(path)
        self.file = None

    def __enter__(self):
        """Create the file if needed, take the lock and return self; raise Busy if held."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open('a+b')
        if self.path.stat().st_size == 0:
            self.file.write(b'0')
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.file.close()
            self.file = None
            raise Busy(str(self.path)) from error
        return self

    def __exit__(self, *_):
        """Release the lock and close the file. The file itself is kept (see the class note)."""
        if self.file is not None:
            if os.name == 'nt':
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_UN)
            self.file.close()
            self.file = None


def held(path):
    """Return True when another handle holds the lease at `path`.

    Probes by briefly taking and releasing the lock, so it also creates the file if it
    is missing. Used by the governor and gate slots to tell live markers from stale ones.
    """
    try:
        with Lease(path):
            return False
    except Busy:
        return True


def detached(argv, cwd, log):
    """Start `argv` in `cwd` as a process that outlives its parent; return the Popen.

    stdin is closed and stdout/stderr are appended to `log`. On POSIX the child gets a
    new session (so a terminal hang-up does not reach it); on Windows it gets a new
    process group and a hidden console. Used for the run supervisor (`driver.py start`)
    and for each job's worker process (launch()).
    """
    kwargs = {'start_new_session': True} if os.name != 'nt' else {
        # A hidden console (not DETACHED_PROCESS, which has none): console children such as git, php
        # and the agent CLI inherit it instead of each opening a new visible window.
        'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        'startupinfo': subprocess.STARTUPINFO(),
    }
    if os.name == 'nt':
        kwargs['startupinfo'].dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs['startupinfo'].wShowWindow = subprocess.SW_HIDE
    with Path(log).open('ab', buffering=0) as output:
        return subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=output, stderr=subprocess.STDOUT,
                                close_fds=True, **kwargs)


PRIORITY_CLASSES = {'normal': 0x20, 'below_normal': 0x4000, 'idle': 0x40}
NICE_LEVELS = {'normal': 0, 'below_normal': 10, 'idle': 19}


def read_limits(folder):
    """Optional host-governor limits for this job (not part of the job's identity).

    Returns {} when `limits.json` is missing or unreadable, else a dict with a
    sanitised `memory_mb` (positive int, else 0 meaning no cap), `priority` (a key of
    PRIORITY_CLASSES, else 'normal') and `host_marker` (a lock path, or None).
    """
    try:
        value = read_json(Path(folder) / 'limits.json')
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    memory_mb = value.get('memory_mb')
    priority = value.get('priority')
    marker = value.get('host_marker')
    return {'memory_mb': memory_mb if type(memory_mb) is int and memory_mb > 0 else 0,
            'priority': priority if priority in PRIORITY_CLASSES else 'normal',
            'host_marker': marker if isinstance(marker, str) and marker else None}


def windows_job(limits=None):
    """Windows only. Return the job-object handle (raises OSError via WinError on failure).

Put this dedicated supervisor in a kill-on-close job BEFORE spawning work.

    The non-inherited handle lives until this process exits. Descendants cannot
    break away. If nested assignment is unavailable, fail before executing work.
    `limits` may add a job-wide committed-memory cap (`memory_mb`) and a priority
    class (`priority`) that every process in the job inherits.
    """
    from ctypes import wintypes as w
    class Basic(ctypes.Structure):
        """JOBOBJECT_BASIC_LIMIT_INFORMATION."""
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong),
                    ('PerJobUserTimeLimit', ctypes.c_longlong), ('LimitFlags', w.DWORD),
                    ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', w.DWORD),
                    ('Affinity', ctypes.c_size_t), ('PriorityClass', w.DWORD),
                    ('SchedulingClass', w.DWORD)]
    class IO(ctypes.Structure):
        """IO_COUNTERS."""
        _fields_ = [(name, ctypes.c_ulonglong) for name in
                    ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                     'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]
    class Extended(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION (information class 9)."""
        _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', IO),
                    ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                    ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.SetInformationJobObject.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.AssignProcessToJobObject.restype = w.BOOL
    handle = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    limits = limits or {}
    if limits.get('memory_mb'):
        info.BasicLimitInformation.LimitFlags |= 0x200  # JOB_OBJECT_LIMIT_JOB_MEMORY
        info.JobMemoryLimit = limits['memory_mb'] * 1024 * 1024
    if limits.get('priority', 'normal') != 'normal':
        info.BasicLimitInformation.LimitFlags |= 0x20  # JOB_OBJECT_LIMIT_PRIORITY_CLASS
        info.BasicLimitInformation.PriorityClass = PRIORITY_CLASSES[limits['priority']]
    if not handle or not kernel.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    return handle  # Deliberately not closed until supervisor process exit.


# PHP's own 'Allowed memory size ... exhausted' is its memory_limit, not the job cap, so it is not listed.
OUT_OF_MEMORY = ('memoryerror', 'out of memory', 'cannot allocate memory',
                 'heap out of memory', 'std::bad_alloc', 'outofmemoryerror', 'insufficient memory',
                 'not enough memory', 'paging file is too small')


def out_of_memory(log):
    """True when the end of a job's output shows a failed memory allocation.

    Reads only the last 4000 bytes of `log` and matches the OUT_OF_MEMORY phrases
    case-insensitively. Used with the peak figure to decide whether a failed gate hit its
    memory cap.
    """
    return any(term in tail(log).lower() for term in OUT_OF_MEMORY)


def job_peak_mb(handle):
    """Peak committed memory of the whole job in MB (Windows), or None.

    Reads PeakJobMemoryUsed from the job object created by windows_job(); returns None
    when the query fails.
    """
    from ctypes import wintypes as w
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: basic (64 bytes on 64-bit), IO (48), then four SIZE_T
    # fields; the call needs the exact structure size.
    size = ctypes.sizeof(ctypes.c_size_t)
    basic = 64 if size == 8 else 48
    buffer = (ctypes.c_byte * (basic + 48 + 4 * size))()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    kernel.QueryInformationJobObject.restype = w.BOOL
    if not kernel.QueryInformationJobObject(handle, 9, buffer, ctypes.sizeof(buffer), None):
        return None
    offset = basic + 48 + 3 * size  # PeakJobMemoryUsed is the fourth SIZE_T
    return ctypes.c_size_t.from_buffer(buffer, offset).value // (1024 * 1024)


SUSPEND_GAP = 30.0  # seconds without a supervisor tick (normally 0.25 s) count as host sleep


class ActiveClock:
    """Job time that excludes host sleep or hibernation.

    Two projects, 26 Nov 2026: a laptop went into Modern Standby for two hours.
    The frozen gate then "timed out" on wake and blocked the run, and an agent
    session lost most of its budget. The supervisor ticks every 0.25 s, so a gap
    longer than SUSPEND_GAP between ticks is time the host was not running; it
    is recorded as suspended, not spent. Wall-clock deltas work on every host
    (Windows' monotonic clock counts sleep, Linux's does not); a backwards clock
    step counts as zero.

    `active` and `suspended` are running totals in seconds; the worker compares
    `active` with the job's timeout and reports `suspended` in the receipt so the run
    budget can be credited (execution.credit_suspension).
    """

    def __init__(self, now=time.time, gap=SUSPEND_GAP):
        """Start counting from now(). `now` and `gap` are injectable for tests."""
        self._now, self.gap = now, gap
        self.last = now()
        self.active = 0.0
        self.suspended = 0.0

    def tick(self):
        """Add the time since the previous tick to `active`, or to `suspended` when the
        gap exceeds `gap`; return the active total in seconds."""
        now = self._now()
        delta = max(0.0, now - self.last)
        self.last = now
        if delta > self.gap:
            self.suspended += delta
        else:
            self.active += delta
        return self.active


def keep_awake():
    """Ask Windows not to idle-sleep while this supervisor runs (best effort).

    The request ends when the supervisor exits. It does not override a closed
    lid, the power button or a user's explicit sleep; ActiveClock covers those.
    """
    if os.name != 'nt':
        return False
    try:
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
    except (AttributeError, OSError):
        return False


def tail(path, limit=4000):
    """Return the last `limit` bytes of a file decoded as UTF-8 (errors replaced); '' if missing."""
    try:
        with Path(path).open('rb') as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - limit))
            return stream.read(limit).decode('utf-8', errors='replace')
    except FileNotFoundError:
        return ''


def boot_identity():
    """Evidence for restart reconciliation, not a claim about service/data freshness.

    Returns a string that changes when the host reboots, or None if it cannot be read:
    the last boot time (UTC, ISO format) on Windows via PowerShell/CIM, the boot
    session UUID or boot time on macOS and BSD via sysctl, and
    /proc/sys/kernel/random/boot_id on Linux. execution.py compares it with the value
    saved in the journal to tell whether a reboot happened since the last run.
    """
    if os.name == 'nt':
        try:
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                '(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString("o")'],
                capture_output=True, text=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    elif sys.platform == 'darwin' or 'bsd' in sys.platform:
        # macOS: kern.bootsessionuuid is unique per boot; BSDs (and older macOS) fall back to kern.boottime.
        for key in ('kern.bootsessionuuid', 'kern.boottime'):
            try:
                result = subprocess.run(['sysctl', '-n', key], capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.TimeoutExpired):
                continue
            value = result.stdout.strip() if result.returncode == 0 else ''
            if not value:
                continue
            if key == 'kern.bootsessionuuid':
                return value
            seconds = re.search(r'sec\s*=\s*(\d+)', value)
            micros = re.search(r'usec\s*=\s*(\d+)', value)
            if seconds:
                return f"boottime:{seconds.group(1)}.{micros.group(1) if micros else '0'}"
    else:
        try:
            return Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        except OSError:
            pass
    return None


def prepare(folder, argv, cwd, timeout, input_text=None, login_mode='inherit'):
    """Fix a job's identity by writing `spec.json`; return the spec dict.

    `timeout` is in seconds of active time (host sleep excluded); `login_mode` 'plan'
    makes the worker strip API-key variables so the agent CLI uses its subscription
    login, 'inherit' passes the environment unchanged. Calling prepare() again for an
    existing folder is allowed only with identical fields; otherwise ValueError, because
    reusing a job id for a different command would let one receipt vouch for another
    action. Nothing is started here; see launch() and wait().
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    spec = {'job_id': folder.name, 'argv': argv, 'cwd': str(Path(cwd).resolve()), 'timeout': timeout,
            'input': input_text, 'login_mode': login_mode}
    spec['digest'] = spec_digest(spec)
    path = folder / 'spec.json'
    if path.exists():
        if read_spec(folder) != spec:
            raise ValueError('Job identity reused with different command, input or configuration')
    else:
        write_json(path, spec)
    return spec


def spec_digest(spec):
    """Hash every immutable execution field, excluding only the stored digest.

    SHA-256 of the fields as JSON with sorted keys; returns the hex digest.
    """
    payload = {key: value for key, value in spec.items() if key != 'digest'}
    encoded = json.dumps(payload, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()


def read_spec(folder):
    """Load and validate the job identity before trusting it for execution.

    Checks the exact key set, field types, that `job_id` equals the folder name, that
    `cwd` is absolute, that `timeout` is finite and positive, and that the stored
    digest matches. Returns the spec dict; raises ValueError otherwise.
    """
    folder = Path(folder)
    spec = read_json(folder / 'spec.json')
    expected = {'job_id', 'argv', 'cwd', 'timeout', 'input', 'login_mode', 'digest'}
    if not isinstance(spec, dict) or set(spec) != expected:
        raise ValueError('Job specification has an invalid shape: ' + str(folder))
    if (spec['job_id'] != folder.name or not isinstance(spec['argv'], list) or
            not spec['argv'] or not isinstance(spec['argv'][0], str) or not spec['argv'][0] or
            not all(isinstance(arg, str) for arg in spec['argv']) or
            not isinstance(spec['cwd'], str) or not Path(spec['cwd']).is_absolute() or
            type(spec['timeout']) not in (int, float) or not math.isfinite(spec['timeout']) or
            spec['timeout'] <= 0 or (spec['input'] is not None and not isinstance(spec['input'], str)) or
            spec['login_mode'] not in ('inherit', 'plan') or not isinstance(spec['digest'], str) or
            spec['digest'] != spec_digest(spec)):
        raise ValueError('Job specification identity or fields are invalid: ' + str(folder))
    return spec


def launch(folder):
    """Start the detached supervisor (`durable.py worker FOLDER`) for a prepared job.

    Returns the Popen. Its output goes to `supervisor.log` in the job folder.
    """
    folder = Path(folder).resolve()
    return detached([sys.executable, '-B', str(Path(__file__).resolve()), 'worker', str(folder)],
                    folder, folder / 'supervisor.log')


def inspect(folder):
    """Return the job's current status dict without changing anything on disk.

    The status is `result.json` (or {'state': 'prepared'} if absent) plus:
    `supervisor_active` (whether a process holds `job.mutex`), `log`, and when the
    output log exists `output_bytes` and `last_output_at` (its mtime). If the lease is
    free we take it briefly so the snapshot cannot race with a starting supervisor. A
    receipt that says `running` while no supervisor holds the lease is reported as
    `interrupted`: the job may have had side effects, so it must be reconciled, never
    replayed. Raises ValueError when the receipt's digest or job id does not match the
    spec.
    """
    folder = Path(folder)
    spec = read_spec(folder)
    def snapshot():
        """Read the receipt, or report 'prepared' when none has been written yet."""
        return read_json(folder / 'result.json') if (folder / 'result.json').exists() else {'state': 'prepared'}
    try:
        with Lease(folder / 'job.mutex'):
            status = snapshot()
            active = False
    except Busy:
        status = snapshot()
        active = True
    if status['state'] != 'prepared':
        if status.get('digest') != spec.get('digest') or status.get('job_id') != folder.name:
            raise ValueError('Job receipt identity does not match its specification: ' + str(folder))
    status['supervisor_active'] = active
    if not active and status['state'] == 'running':
        status = {**status, 'state': 'interrupted', 'reason': 'Supervisor exited without a terminal receipt; reconcile before replay.'}
    status['log'] = str(folder / 'output.log')
    if (folder / 'output.log').exists():
        status['output_bytes'] = (folder / 'output.log').stat().st_size
        status['last_output_at'] = (folder / 'output.log').stat().st_mtime
    return status


def wait(folder, observe=None, cancel=None, poll=0.25):
    """Reattach to a durable job; callers may disappear without terminating it.

    Launches the supervisor only if the job is still `prepared`, then polls inspect()
    every `poll` seconds. `observe(status)` is called on each poll; when `cancel()`
    returns true a CANCEL marker is written. Returns the final status once a terminal
    state is recorded and the supervisor has exited (so the Windows job object has
    killed any child processes). Raises RuntimeError if a supervisor it launched exited
    without ever writing a receipt.
    """
    folder = Path(folder)
    # A prepared job has no side effects until the worker holds its kernel lease.
    # Concurrent launches race on that lease and re-read the terminal receipt.
    status = inspect(folder)
    process = launch(folder) if status['state'] == 'prepared' else None
    while True:
        status = inspect(folder)
        if observe:
            observe(status)
        if cancel and cancel():
            (folder / 'CANCEL').touch()
        if status['state'] in ('passed', 'failed', 'cancelled', 'timed_out', 'interrupted'):
            # Wait for supervisor exit so the Windows job has killed any surviving children.
            if not status['supervisor_active']:
                if process is not None:
                    process.wait(timeout=10)
                return status
        if process is not None and process.poll() is not None and status['state'] == 'prepared':
            raise RuntimeError('Supervisor could not start; inspect ' + str(folder / 'supervisor.log'))
        time.sleep(poll)


def worker(folder):
    """Supervise one job to completion; the body of `durable.py worker FOLDER`.

    Takes `job.mutex` (waiting up to 5 s in case an inspector holds it briefly), refuses
    to run if any receipt already exists, writes a `running` receipt, applies the limits
    from `limits.json`, starts the command and heartbeats every 0.25 s until it exits,
    is cancelled or uses up its active-time timeout. Then it records the exit code, the
    peak memory and whether a memory cap was hit, and writes the terminal receipt.
    Returns 0 when the job was supervised (whatever its outcome), 2 when the lease could
    not be taken or an unexpected error occurred (a `failed` receipt is written then).
    """
    folder = Path(folder)
    # An inspector briefly holds the same lease to read a consistent terminal
    # snapshot. Do not mistake that reader for an already-started supervisor.
    until = time.monotonic() + 5
    while True:
        try:
            lease = Lease(folder / 'job.mutex').__enter__()
            break
        except Busy:
            if (folder / 'result.json').exists():
                return 0
            if time.monotonic() >= until:
                return 2
            time.sleep(.05)
    # Hold lease through process exit: terminal receipt alone is insufficient while
    # the Windows job may still have live descendants.
    try:
        if (folder / 'result.json').exists():
            return 0  # Never replay an interrupted/finished job under the same identity.
        spec = read_spec(folder)
        # --- Start receipt: from here a crash leaves evidence that the job may have run.
        started = time.time()
        state = {'state': 'running', 'job_id': folder.name, 'started_at': started, 'heartbeat_at': started,
                 'pid': os.getpid(), 'digest': spec['digest']}
        write_json(folder / 'result.json', state)
        if (folder / 'CANCEL').exists():
            state.update(state='cancelled', exit_code=None, finished_at=time.time())
            write_json(folder / 'result.json', state)
            return 0
        # --- Limits and containment: priority, memory cap, host-governor marker.
        limits = read_limits(folder)
        if os.name != 'nt':
            limits['memory_mb'] = 0  # the job-object cap exists only on Windows
        host_hold = None
        if limits.get('host_marker'):
            # Keep this job counted by the host memory governor for as long as it runs,
            # even if the runner that launched it exits. Released with this process.
            try:
                host_hold = Lease(limits['host_marker']).__enter__()
            except (Busy, OSError):
                host_hold = None
        job_handle = windows_job(limits) if os.name == 'nt' else None
        # --- Environment: in plan mode the agent must use its subscription login, not API keys.
        env = os.environ.copy()
        if spec['login_mode'] == 'plan':
            for key in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'):
                env.pop(key, None)
        # File stdin avoids pipe deadlocks and survives the launching client's exit.
        input_path = folder / 'stdin.txt'
        input_path.write_text(spec.get('input') or '', encoding='utf-8')
        with input_path.open('rb') as source, (folder / 'output.log').open('ab', buffering=0) as output:
            command = list(spec['argv'])
            command[0] = shutil.which(command[0]) or command[0]
            nice = NICE_LEVELS.get(limits.get('priority', 'normal'), 0)
            child = subprocess.Popen(command, cwd=spec['cwd'], stdin=source,
                                     stdout=output, stderr=subprocess.STDOUT, env=env,
                                     start_new_session=(os.name != 'nt'),
                                     preexec_fn=(lambda: os.nice(nice)) if os.name != 'nt' and nice else None)
            state['child_pid'] = child.pid
            state['keep_awake'] = keep_awake()
            # --- Supervision loop: timeout counts active time only, so host sleep is not spent.
            clock = ActiveClock()
            terminal = None
            while child.poll() is None:
                active = clock.tick()
                if clock.suspended:
                    state['suspended_seconds'] = round(clock.suspended, 1)
                if (folder / 'CANCEL').exists():
                    terminal = 'cancelled'
                elif active >= spec['timeout']:
                    terminal = 'timed_out'
                if terminal:
                    child.kill()
                    break
                state['heartbeat_at'] = time.time()
                try:
                    write_heartbeat(folder / 'result.json', state)
                except MemoryError:
                    pass  # the child is at the job's memory cap; the next tick or the receipt will write
                time.sleep(0.25)
            # --- Cleanup and accounting: kill the process group, measure peak memory.
            code = child.wait()
            if os.name != 'nt':
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            peak = None
            try:
                if job_handle is not None:
                    peak = job_peak_mb(job_handle)
                else:
                    import resource
                    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
                    peak = rss // (1024 * 1024) if sys.platform == 'darwin' else rss // 1024
            except (OSError, ImportError, ValueError):
                pass
            if peak:
                state['peak_memory_mb'] = peak
            cap = limits.get('memory_mb')
            if cap and code != 0 and terminal is None and (
                    (peak and peak >= cap * 0.9) or out_of_memory(folder / 'output.log')):
                state['memory_cap_hit'] = cap
                output.write(('\n[jidoka] This job reached its memory cap of %d MB and its allocations failed. '
                              'Reduce the memory the checks use (for example run fewer test processes at once), '
                              'or raise memory.gate_limit_mb in auto-agents/config.json.\n' % cap).encode('utf-8'))
            # --- Terminal receipt (must succeed; uses write_json, not write_heartbeat).
            state.update(state=terminal or ('passed' if code == 0 else 'failed'), exit_code=code,
                         finished_at=time.time(), heartbeat_at=time.time())
            write_json(folder / 'result.json', state)
        return 0
    except Exception as error:
        # Any unexpected fault becomes a failed receipt with the reason, never a silent exit.
        write_json(folder / 'result.json', {'state': 'failed', 'exit_code': None,
                   'job_id': folder.name, 'digest': locals().get('spec', {}).get('digest'),
                   'reason': str(error), 'finished_at': time.time()})
        return 2
    finally:
        # Do not release early: on Windows the OS closes the job and lock handles
        # together when this standalone process exits.
        pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['worker', 'status'])
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    if args.action == 'worker':
        sys.exit(worker(args.folder))
    print(json.dumps(inspect(args.folder), indent=2))
