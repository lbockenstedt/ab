"""Serialize fix admission with an automatic self-update's checkout and restart."""
import functools
import threading


_condition = threading.Condition()
_local = threading.local()
_active = 0
_barrier = None  # None, "checking", "recovery", or "restart"


def track(function):
    """Count running fix owners, including nested work, until their cleanup finishes."""
    # Wrap every public fix entry without changing its call signature.
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        """Wait for an update transaction before admitting a new fix owner."""
        global _active
        import pr_state_owner
        pr_state_owner.require_owner()
        depth = getattr(_local, "depth", 0)
        # Admission and the updater's idle check share the same condition.
        with _condition:
            while not depth and _barrier is not None:
                _condition.wait()
            pr_state_owner.require_owner()
            if not depth:
                _active += 1
            _local.depth = depth + 1
        # An exception must release the outermost ownership as well.
        try:
            return function(*args, **kwargs)
        finally:
            with _condition:
                _local.depth -= 1
                if not depth:
                    _active -= 1
                    _condition.notify_all()
    return wrapped


def begin_update(force=False):
    """Reserve admissions atomically; an override may interrupt existing owners."""
    global _barrier
    import pr_state_owner
    pr_state_owner.require_owner()
    with _condition:
        if _barrier not in (None, "recovery") or (_active and not force):
            return False
        _barrier = "checking"
        return True


def finish_update(outcome):
    """Release on a safe checkout, or retain the barrier through recovery/restart."""
    global _barrier
    if outcome not in ("safe", "recovery", "restart"):
        raise ValueError("invalid update barrier outcome")
    with _condition:
        _barrier = None if outcome == "safe" else outcome
        if _barrier is None:
            _condition.notify_all()
