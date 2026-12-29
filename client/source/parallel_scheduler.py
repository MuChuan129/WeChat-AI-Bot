"""Bounded, transport-agnostic ordered scheduler for Group Relay.

The thread constructing this object is the sole UI owner. Only it may enqueue,
prepare, inspect, acknowledge or invalidate tasks. Network work receives an
opaque captured payload via its closure and a pure admission function. It
must invoke that function immediately before its single transport attempt;
it must not perform UI, draft or send operations. A result is not a send.
"""
from collections import OrderedDict, deque
from dataclasses import dataclass, field
import threading
import time

from bridge import Blocked, SkipQuestion, WindowMinimized
from fallback_provider import ConfirmedQuotaExhausted
from plan import ConfirmedQuotaAfterOutput
from image_input import LocalImageError


class _Cancelled(Exception):
    pass


class _PrimaryPaused(Exception):
    pass


@dataclass(frozen=True)
class LocalImageBeforeAdmission:
    """A known local image validation failed before any transport permit.

    Only the serial owner can turn this marker into a fixed local notice.
    It is not a worker answer and does not grant any admission.
    """


@dataclass(frozen=True)
class Task:
    sequence: int
    key: str
    payload: object = field(repr=False, compare=False)
    dependency: str | None = None
    deadline: float = 0.0


@dataclass(frozen=True)
class Outcome:
    task: Task
    route: str | None
    kind: str
    value: object = field(default=None, repr=False, compare=False)
    error: Blocked | None = field(default=None, repr=False, compare=False)


@dataclass
class _Slot:
    task: Task
    state: str = "queued"
    route: str | None = None
    admitted: bool = False
    stop: threading.Event = field(default_factory=threading.Event, repr=False)
    result: Outcome | None = field(default=None, repr=False)


@dataclass
class _Gate:
    slot: _Slot = field(repr=False)
    route: str
    deadline: float
    done: threading.Event = field(default_factory=threading.Event, repr=False)
    error: Exception | None = field(default=None, repr=False)


class _CancelView:
    """Read-only cancellation view combining a task and whole-listener stop."""
    def __init__(self, whole, local):
        self._whole, self._local = whole, local

    def is_set(self):
        return self._whole.is_set() or self._local.is_set()

    def wait(self, timeout=None):
        end = None if timeout is None else time.monotonic() + max(0, timeout)
        while not self.is_set():
            left = None if end is None else end - time.monotonic()
            if left is not None and left <= 0:
                return self.is_set()
            self._local.wait(.05 if left is None else min(.05, left))
        return True


class ParallelScheduler:
    """At most three active model threads, ordered delivery and no UI workers.

    dependency is the stable verified speaker key. Two different non-null
    speakers may compute concurrently from the last *committed* history; a
    null dependency is a global barrier. Same-speaker work waits for the
    prior head to be acknowledged, not merely for model completion. This
    lets prepare() capture the correct newly confirmed conversation context.

    Routes are 'primary'/'fallback'. A primary quota refusal accepted from
    an admitted request latches that provider for the listening run. Pending
    primary tasks or tasks denied by admission are rerouted without sending
    a primary request. In-flight admitted ones may complete, or separately
    return an exact quota refusal; ordinary/partial/error results never retry.
    A confirmed partial quota latches only future routing, never its own task.
    """
    RECENT_KEYS = 4096

    def __init__(self, cancel, *, max_workers=2, max_pending=8, ttl=300,
                 clock=time.monotonic, gate_timeout=15):
        if (type(max_workers) is not int or not 1 <= max_workers <= 3
                or type(max_pending) is not int or not max_workers <= max_pending <= 32
                or not isinstance(ttl,(int,float)) or not 0 < ttl <= 300
                or not isinstance(gate_timeout,(int,float)) or not 0 < gate_timeout <= 15):
            raise ValueError("invalid scheduler bounds")
        self.cancel = cancel
        self.max_workers = max_workers
        self.max_pending = max_pending
        self.ttl = ttl
        self.clock = clock
        self.gate_timeout = gate_timeout
        self._owner = threading.get_ident()
        self._lock = threading.RLock()
        self._changed = threading.Event()
        self._slots = OrderedDict()
        self._known = OrderedDict()
        self._gates = deque()
        self._sequence = 0
        self._running = 0
        self._quota = None
        self._closed = False
        self._halted = False
        self._fatal = None
        self._paused = False

    def _on_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("only the serial UI owner may coordinate the scheduler")

    @property
    def pending_count(self):
        with self._lock:
            return len(self._slots)

    @property
    def running_count(self):
        with self._lock:
            return self._running

    @property
    def queued(self):
        with self._lock:
            return sum(s.state in ("queued","preparing") for s in self._slots.values())

    @property
    def inflight(self):
        return self.running_count

    def has_capacity(self):
        return self.can_enqueue()

    def fatal_error(self):
        with self._lock:
            return self._controlled_error(self._fatal) if self._fatal is not None else None

    @property
    def quota_error(self):
        with self._lock:
            return (ConfirmedQuotaExhausted(self._quota)
                    if self._quota is not None else None)

    @property
    def halted(self):
        with self._lock:
            return self._halted

    @property
    def paused(self):
        with self._lock:
            return self._paused

    def can_enqueue(self):
        self._on_owner()
        with self._lock:
            self._expire_locked()
            return (not self._closed and not self._halted and not self._paused
                    and not self.cancel.is_set() and len(self._slots) < self.max_pending)

    def enqueue(self, key, payload, dependency=None, *, expires_at=None):
        """Return a new Task or None (capacity, duplicate, stop or expiry)."""
        self._on_owner()
        if not isinstance(key,str) or not key or (
                dependency is not None and (not isinstance(dependency,str) or not dependency)):
            raise Blocked("并行提问锚点或依赖无效，已停止。")
        with self._lock:
            self._expire_locked()
            if (not self.can_enqueue() or key in self._known):
                return None
            now = self.clock()
            deadline = now + self.ttl
            if expires_at is not None:
                if not isinstance(expires_at,(int,float)):
                    raise Blocked("并行提问有效期无效，已停止。")
                deadline = min(deadline, expires_at)
            if deadline <= now:
                return None
            self._sequence += 1
            task = Task(self._sequence,key,payload,dependency,deadline)
            self._slots[task.sequence] = _Slot(task)
            self._known[key] = None
            while len(self._known) > self.RECENT_KEYS:
                self._known.popitem(last=False)
            self._changed.set()
            return task

    def _set_result_locked(self, slot, kind, value=None, error=None):
        slot.state = "ready"
        slot.result = Outcome(slot.task,slot.route,kind,value,error)
        self._changed.set()

    def _expire_locked(self):
        now = self.clock()
        stopped = self.cancel.is_set() or self._closed
        for slot in self._slots.values():
            if stopped or (now >= slot.task.deadline and
                           (slot.state != "ready" or slot.result.kind == "success")):
                slot.stop.set()
                self._set_result_locked(slot,"cancelled" if stopped else "expired")

    def _available_locked(self):
        if (self._closed or self._halted or self._paused or self.cancel.is_set()
                or self._running >= self.max_workers):
            return None
        # Ready-but-not-acknowledged answers still hold their dependency.
        earlier = []
        for slot in self._slots.values():
            dep = slot.task.dependency
            if (slot.state == "queued"
                    and not any(dep is None or old is None or old == dep for old in earlier)):
                return slot
            earlier.append(dep)
        return None

    @staticmethod
    def _controlled_error(exc):
        # Never retain worker tracebacks, HTTP payloads or arbitrary errors.
        # Providers emit only our fixed messages through Blocked subclasses.
        if isinstance(exc,(ConfirmedQuotaExhausted,ConfirmedQuotaAfterOutput)):
            # A quota exception outside the admitted-primary routing branch
            # is not evidence for this scheduler to activate another provider.
            return Blocked("无法确认本次配额信号的来源，已停止。")
        if isinstance(exc,Blocked):
            try:
                return type(exc)(str(exc))
            except Exception:
                pass
        return Blocked("并行模型请求异常，已停止。")

    def _error_locked(self, slot, exc):
        error = self._controlled_error(exc)
        self._set_result_locked(slot,"error",error=error)
        if isinstance(error,WindowMinimized):
            self._paused = True
        elif not isinstance(error,SkipQuestion):
            self._halted = True
            if self._fatal is None:
                self._fatal = error
            # No additional call may be admitted after a hard failure. Already
            # admitted transport requests cannot be withdrawn but later work
            # will not be scheduled. Queued heads cannot deadlock the error.
            for other in self._slots.values():
                if other is not slot and other.state in ("queued","preparing"):
                    other.stop.set()
                    self._set_result_locked(other,"cancelled")
                elif other is not slot and other.state == "running" and not other.admitted:
                    other.stop.set()

    def dispatch(self, prepare):
        """Run owner-only preflight and start eligible transport workers.

        prepare(task, route) returns a callable(cancel_view, before).
        The callable must invoke before() immediately before its single
        transport attempt. It may return an immutable result object. A local
        answer needing no transport should be supplied using complete_local().
        """
        self._on_owner()
        launched = 0
        while True:
            with self._lock:
                self._expire_locked()
                slot = self._available_locked()
                if slot is None:
                    return launched
                route = "fallback" if self._quota is not None else "primary"
                slot.route = route
                slot.state = "preparing"
            try:
                work = prepare(slot.task,route)
                if not callable(work):
                    raise SkipQuestion("本题未获准生成，已跳过。")
            except Exception as exc:
                with self._lock:
                    if (self._slots.get(slot.task.sequence) is slot and
                            slot.state == "preparing"):
                        self._error_locked(slot,exc)
                continue
            with self._lock:
                self._expire_locked()
                if (self._slots.get(slot.task.sequence) is not slot or slot.state != "preparing"):
                    continue
                if self._halted or self._paused or self._closed or self.cancel.is_set():
                    slot.stop.set()
                    self._set_result_locked(slot,"cancelled")
                    continue
                if route == "primary" and self._quota is not None:
                    # Quota latched during serial preflight; discard the
                    # primary captured closure and redo owner checks.
                    slot.state = "queued"
                    slot.route = None
                    continue
                slot.state = "running"
                slot.admitted = False
                self._running += 1
                try:
                    threading.Thread(target=self._worker,args=(slot,route,work),
                                     name="GroupRelay-model",daemon=True).start()
                except Exception as exc:
                    self._running -= 1
                    self._error_locked(slot,exc)
                else:
                    launched += 1

    def complete_local(self, task, value):
        """Set a precomputed, non-transport answer on an owner-created task."""
        self._on_owner()
        with self._lock:
            self._expire_locked()
            slot=self._slots.get(task.sequence)
            if (slot is None or slot.task is not task or slot.state not in ("queued","preparing")
                    or self._closed or self._halted or self._paused or self.cancel.is_set()):
                return False
            slot.route="local"
            self._set_result_locked(slot,"success",value)
            return True

    def _gate_error_locked(self, slot, route):
        if (self.cancel.is_set() or slot.stop.is_set() or self._closed or self._paused
                or self._halted or self.clock() >= slot.task.deadline
                or self._slots.get(slot.task.sequence) is not slot or slot.state != "running"):
            return _Cancelled()
        if route == "primary" and self._quota is not None and not slot.admitted:
            return _PrimaryPaused()
        return None

    @staticmethod
    def _resolve_gate(gate, error=None):
        if not gate.done.is_set():
            gate.error=error
            gate.done.set()

    def service_gates(self, validate, *, max_gates=None):
        """Run live, serial owner validation immediately before worker transport.

        A worker cannot obtain admission by itself: its before() waits on the
        owner, and quota, cancellation and expiry are rechecked after validation.
        This also services a backup adapter's additional before() checks.
        """
        self._on_owner()
        if max_gates is not None and (type(max_gates) is not int or max_gates < 1):
            raise ValueError("invalid gate limit")
        count=0
        while max_gates is None or count < max_gates:
            with self._lock:
                self._expire_locked()
                if not self._gates:
                    return count
                gate=self._gates.popleft()
                if gate.done.is_set():
                    continue
                slot,route=gate.slot,gate.route
                error=self._gate_error_locked(slot,route)
                if error is not None:
                    self._resolve_gate(gate,error)
                    count+=1
                    continue
                if time.monotonic() >= gate.deadline:
                    error=Blocked("并行模型等待本机核验超时，未发送。")
                    self._error_locked(slot,error)
                    self._resolve_gate(gate,error)
                    count+=1
                    continue
            # Owner-only UI validation; the scheduler lock is deliberately
            # released so another admitted worker can report a quota failure.
            error=None
            try:
                validate(slot.task,route)
            except Exception as exc:
                error=self._controlled_error(exc)
            with self._lock:
                count+=1
                if gate.done.is_set():
                    continue
                current=self._gate_error_locked(slot,route)
                if error is not None and current is None:
                    self._error_locked(slot,error)
                elif current is not None:
                    error=current
                elif time.monotonic() >= gate.deadline:
                    error=Blocked("并行模型等待本机核验超时，未发送。")
                    self._error_locked(slot,error)
                else:
                    # This is the primary transport start linearization point.
                    # Later quota/cancellation cannot retract an admitted call.
                    slot.admitted=True
                self._resolve_gate(gate,error)
        return count

    def _worker(self, slot, route, work):
        cancel = _CancelView(self.cancel,slot.stop)

        def before():
            with self._lock:
                error=self._gate_error_locked(slot,route)
                if error is not None:
                    raise error
                gate=_Gate(slot,route,time.monotonic()+self.gate_timeout)
                self._gates.append(gate)
                self._changed.set()
            while not gate.done.wait(.025):
                with self._lock:
                    error=self._gate_error_locked(slot,route)
                    if error is None and time.monotonic() >= gate.deadline:
                        error=Blocked("并行模型等待本机核验超时，未发送。")
                    if error is not None:
                        self._resolve_gate(gate,error)
            with self._lock:
                if gate.error is not None:
                    raise gate.error
                # An already granted primary admission is not repeated, but
                # the worker still observes cancellation or invalidation.
                error=self._gate_error_locked(slot,route)
                if error is not None:
                    raise error

        value = exc = None
        try:
            if cancel.is_set():
                raise _Cancelled()
            value = work(cancel,before)
        except Exception as error:
            exc = error
        finally:
            with self._lock:
                self._running -= 1
                confirmed_partial = (route == "primary" and slot.admitted
                                     and type(exc) is ConfirmedQuotaAfterOutput)
                if self._quota is None and route == "primary" and slot.admitted:
                    if type(exc) is ConfirmedQuotaExhausted:
                        self._quota = str(exc)
                    elif confirmed_partial:
                        # A terminal, consistent quota signal can stop future
                        # primaries even if this answer produced output. The
                        # partial task itself is never routed to backup.
                        # Do not retain the provider exception or traceback.
                        self._quota = exc.quota_message
                self._expire_locked()
                current = self._slots.get(slot.task.sequence)
                if current is slot and slot.state == "running":
                    if self._closed or cancel.is_set() or isinstance(exc,_Cancelled):
                        self._set_result_locked(slot,"cancelled")
                    elif (route == "primary" and
                          ((slot.admitted and type(exc) is ConfirmedQuotaExhausted)
                           or (not slot.admitted and isinstance(exc,_PrimaryPaused)))):
                        # Only the owner may re-prepare as a fresh,
                        # separately authorized backup. No automatic API call.
                        if self._halted or self._paused:
                            self._set_result_locked(slot,"cancelled")
                        else:
                            slot.state = "queued"
                            slot.route = None
                            slot.admitted = False
                    elif confirmed_partial:
                        # FIFO error, not fatal and never a resubmission. Copy
                        # only the controlled skip text, never its exception.
                        self._error_locked(slot,SkipQuestion(str(exc)))
                    elif route=="primary" and type(exc) is LocalImageError and not slot.admitted:
                        # The trusted local image validator runs before
                        # credential/admission. The owner can choose a fixed
                        # no-picture notice; never accept an arbitrary result
                        # from a worker that did not complete its before gate.
                        slot.route="local"
                        self._set_result_locked(slot,"success",LocalImageBeforeAdmission())
                    elif isinstance(exc,LocalImageError):
                        self._error_locked(slot,SkipQuestion("本次图片提交状态无法确认，未回群。"))
                    elif exc is not None:
                        self._error_locked(slot,exc)
                    elif not slot.admitted:
                        self._error_locked(slot,Blocked("模型任务未通过传输准入，已停止。"))
                    elif value is None or (isinstance(value,str) and not value.strip()):
                        self._error_locked(slot,SkipQuestion("未获得有效回答，已跳过。"))
                    else:
                        self._set_result_locked(slot,"success",value)
                self._changed.set()
        # Threads have no UI callbacks and never send, even if their owner
        # invalidated the task or a transport request was already in flight.

    def peek_ready(self):
        """Only the FIFO head, retained until explicit owner acknowledgement."""
        self._on_owner()
        with self._lock:
            self._expire_locked()
            slot = next(iter(self._slots.values()),None)
            return slot.result if slot is not None and slot.state == "ready" else None

    def finish(self, task):
        """Acknowledge a verified send or an intentional, safe local discard."""
        self._on_owner()
        with self._lock:
            slot=next(iter(self._slots.values()),None)
            if slot is None or slot.task is not task or slot.state != "ready":
                raise Blocked("并行回答顺序校验失败，已停止。")
            self._slots.pop(task.sequence)
            slot.stop.set()
            self._changed.set()

    def invalidate(self):
        """Lose queued/ready answers on a UI gap; do not clear quota or replay."""
        self._on_owner()
        with self._lock:
            for slot in self._slots.values():
                slot.stop.set()
            self._slots.clear()
            while self._gates:
                self._resolve_gate(self._gates.popleft(),_Cancelled())
            self._paused = False
            self._changed.set()

    def close(self):
        """Non-blocking cancellation. Daemon network threads may still finish."""
        self._on_owner()
        with self._lock:
            self._closed = True
            self.invalidate()

    def wait(self,timeout=.05):
        """Let the serial owner wait briefly for model progress without UI work."""
        self._on_owner()
        if self.cancel.is_set():
            return True
        changed=self._changed.wait(max(0,timeout))
        self._changed.clear()
        return changed
