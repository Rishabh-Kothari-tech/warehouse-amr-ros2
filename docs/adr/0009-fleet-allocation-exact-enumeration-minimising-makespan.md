# ADR-0009: Fleet allocation by exact enumeration, minimising makespan

**Status:** accepted · 18 Dec 2026

## Context
With several robots, a multi-order request must be split between them, and each robot's share must be sequenced.
Requests are small (2–7 orders) and robots few (2–4), but the split and the sequence interact: the best split
depends on where each robot is now.

## Decision
Enumerate every assignment of orders to idle, localized robots (N^orders, at most 50 000), sequence each robot's
share with the exact single-robot planner of ADR-0005 (cached per subset and robot), and pick the assignment with the
lowest makespan + 0.1 × total distance. Distances from each robot's current pose come from that robot's own Nav2
planner; station-to-station distances are shared. Beyond 50 000 assignments a greedy insertion is used.
The minimum-makespan objective is what a warehouse cares about (when is the last item at packing); the small total
term breaks ties toward less driving.

## Consequences
The allocation is provably optimal for realistic requests: 7 orders over 3 robots (2 187 assignments) take about 0.3 s, 5 orders about 0.01 s. Robots run their legs in
parallel and drive back to their parking bays afterwards. Single-robot requests ("go charge", "go to B2") go to the
nearest free robot, or the lowest-battery robot for charging.
