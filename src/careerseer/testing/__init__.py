"""Test support shipped with the package.

A fake clock, a scripted transport and the determinism harness (design section 15). Nothing
here touches the network or the real clock.
"""

from __future__ import annotations

from careerseer.testing.clock import FakeClock
from careerseer.testing.transport import Reply, ScriptedTransport

__all__ = ["FakeClock", "Reply", "ScriptedTransport"]
