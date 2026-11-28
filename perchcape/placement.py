from . import solver


def assign(snapshot, branch, moving, reserves, deadline_seconds=0.0, hints=None):
    """Place a whole wave atomically.

    deadline_seconds == 0 keeps the legacy greedy-only behaviour; a positive
    deadline runs the backtracking rescue search when the greedy pass fails.
    Returns (moves, blocker, report); the legacy tuple is available via
    solver.greedy for callers that only need the original contract.
    """
    if deadline_seconds <= 0:
        moves, blocker = solver.greedy(snapshot, branch, moving, reserves)
        return moves, blocker, None
    return solver.search(snapshot, branch, moving, reserves, deadline_seconds, hints)
