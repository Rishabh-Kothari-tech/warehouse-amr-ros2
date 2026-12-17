# ADR-0008: One shared map, namespaced robots, one Nav2 container per robot

**Status:** accepted · 18 Dec 2026

## Context
v1.1 adds a fleet of three AMRs in the same warehouse. Each robot needs its own localization, planner, controller
and safety chain, but they share the building, the map and the station list. The laptop has 4 GB of WSL memory
for Webots controllers, Nav2, the agent and the on-device model.

## Decision
- Every robot runs in its own namespace (`amr1` … `amrN`) with prefixed frames (`amrK/odom`, `amrK/base_footprint`)
  on the single global `/tf`, so one RViz or dashboard sees the whole fleet.
- One `map_server` publishes `/map`; every robot's AMCL and global costmap subscribe to it.
- Each robot's Nav2 stack (AMCL, planner, controller, behaviours, smoother, collision monitor, BT navigator) runs as
  components in one `component_container_isolated`, instead of ~8 processes per robot.
- Per-robot parameters are generated at launch from the single-robot `nav2_params.yaml` by rewriting frame and
  topic keys, so there is one parameter file to tune.
- Fleet names and home bays come from `stations.yaml`, which the world generator writes (ADR-0007).

## Consequences
Adding a robot is one line in the layout script. The single-robot launch files stay unchanged and still work.
Robots see each other on LiDAR and avoid each other through Nav2's local costmap and collision monitor; there is no
central traffic manager yet, so a head-on meeting in a narrow aisle relies on the recovery behaviours.
