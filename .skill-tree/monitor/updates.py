"""One serial observer per project. The desktop uses explicit snapshots only."""
from __future__ import annotations

import os
import select
from time import monotonic

from access import binding, missing
from snapshot import INDEX, observe, require


class DirectoryChanges:
    """Optional BSD directory signal for the isolated experiment, never a polling fallback."""

    def __init__(self, source):
        if not hasattr(select, 'kqueue'):
            raise OSError('unsupported')
        require(binding(source.root) == source.binding, 'owner-changed')
        parent = (source.root / INDEX).parent
        require(parent.resolve(strict=True) == parent, 'unsafe-parent')
        self.parent = parent
        self.original = observe(parent)
        self.fd = None
        self.queue = select.kqueue()
        try:
            self.fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            info = os.fstat(self.fd)
            require(self.original == ('dir', info.st_dev, info.st_ino), 'directory-changed')
            self.lost = select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME | select.KQ_NOTE_REVOKE
            watch = select.kevent(self.fd, filter=select.KQ_FILTER_VNODE,
                                  flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                  fflags=self.lost | select.KQ_NOTE_WRITE)
            self.queue.control([watch], 0, 0)
        except BaseException:
            self.close()
            raise

    def wait(self, seconds):
        events = self.queue.control(None, 1, seconds)
        if events:
            event = events[0]
            if (event.flags & (select.KQ_EV_ERROR | select.KQ_EV_EOF) or event.fflags & self.lost
                    or self.parent.resolve(strict=True) != self.parent or observe(self.parent) != self.original):
                raise OSError('resync-required')
        return bool(events)

    def close(self):
        self.queue.close()
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


class Observer:
    """Single event loop. Construction and selection never subscribe to changes."""

    def __init__(self, source, *, window=0.5, clock=monotonic):
        self.source = source
        self.window = window
        self.clock = clock
        self.visible = True
        self.closed = self.reading = False
        self.signal = self.deadline = None
        self.epoch = 0
        self.latest = missing()

    def _unconfirmed(self):
        return missing(self.latest if self.latest['version'] is not None else None)

    def snapshot(self):
        """Open, manual refresh, project selection or resync. Always return a full response."""
        if self.closed or not self.visible:
            return self._unconfirmed()
        if self.reading:
            self.invalidate()
            return self._unconfirmed()
        # Clear only work covered by this read. A concurrent invalidation arms
        # the next deadline, even when the file generation remains unchanged.
        self.deadline = None
        epoch = self.epoch
        self.reading = True
        try:
            result = self.source.snapshot()
        except (OSError, ValueError, RuntimeError):
            result = self._unconfirmed()
        finally:
            self.reading = False
        if epoch != self.epoch:
            return self._unconfirmed()
        self.latest = result
        return result

    def invalidate(self):
        if self.visible and not self.closed and self.deadline is None:
            self.deadline = self.clock() + self.window

    def due(self):
        """One consumer per source. Only publish a changed generation or freshness state."""
        if self.reading or self.deadline is None or self.clock() < self.deadline:
            return None
        prior, epoch = self.latest, self.epoch
        result = self.snapshot()
        if (epoch != self.epoch or
                (result['status'], result['version']) == (prior['status'], prior['version'])):
            return None
        return result

    def _cancel(self):
        self.epoch += 1
        self.deadline = None
        if self.signal is not None:
            self.signal.close()
            self.signal = None

    def lost(self):
        """Preserve the previous observation visibly stale until an explicit resync."""
        self._cancel()
        self.latest = self._unconfirmed()
        return self.latest

    def hide(self):
        self.visible = False
        self._cancel()

    def show(self):
        self.visible = not self.closed
        return self.snapshot()

    def close(self):
        self.closed = True
        self.hide()

    def connect(self, factory=DirectoryChanges):
        """Experiment only. Subscribe before resync to avoid a lost change on reconnect."""
        if self.closed or not self.visible:
            return self._unconfirmed()
        if self.signal is None:
            try:
                self.signal = factory(self.source)
            except (OSError, ValueError):
                return self.lost()
        return self.snapshot()

    def receive(self, timeout):
        """Wait for one native signal or the batch deadline. No background thread."""
        if self.signal is None or self.reading:
            return None
        if self.deadline is not None:
            timeout = min(timeout, max(0, self.deadline - self.clock()))
        try:
            if self.signal.wait(timeout):
                self.invalidate()
        except (OSError, ValueError):
            return self.lost()
        return self.due()
