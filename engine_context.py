"""Adapt the pinned Freefall planner to receive private hints over stdin."""
import sys

from freefall import server
from freefall.cli import main


class ContextSession(server.Session):
    def brain(self, provider=None, decider=None, planning=False, model=None):
        brain = super().brain(provider, decider, planning, model)
        if planning and hint:
            brain.hints.append(hint)
            brain.private_hints.append(hint)
        return brain


if __name__ == "__main__":
    hint = sys.stdin.read()
    server.Session = ContextSession
    sys.argv[0] = "freefall-brain"
    sys.exit(main())
