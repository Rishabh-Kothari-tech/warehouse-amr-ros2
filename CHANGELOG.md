# Changelog

## v1.1.0 — 18 Dec 2026

A fleet of three robots, and a camera check before every pick.

### Added
- **Fleet:** `fleet_simulation.launch.py` (amr1–amr3 in parking bays, namespaced, prefixed frames on one `/tf`) and
  `fleet_navigation.launch.py` (one map server; AMCL + Nav2 per robot composed in one container each, parameters
  generated from the single-robot file). ADR-0008.
- **Fleet allocation:** `scheduler.fleet_plan`, exact order-to-robot assignment minimising makespan, each share
  sequenced by the exact planner; nearest free robot for single jobs, lowest battery for charging; robots return to
  their bays. ADR-0009.
- **Shelf vision:** `amr_perception` package. 54 product totes of 18 SKUs with label textures; a Webots supervisor rig
  renders randomised shelf images with labels from the segmentation camera; YOLO11n trained on 3 000 renders
  (`scripts/perception/train_detector.py`), exported to ONNX and run on the CPU; `verify_pick` service per robot.
  ADR-0010.
- **Pick verification:** the mission layer checks the shelf before every pick and skips and reports items that are
  not there (stock discrepancy); missions run unverified if perception is off.
- Dashboard: fleet map with per-robot colours, plans and trails, per-robot cards, shelf-camera panel, vision events.
- Interfaces: `VerifyPick` srv; `robot` on `MissionStep` and mission feedback; `fleet_json` on `GetRobotStatus`;
  `makespan_m` on `PlanOrders`; `details` on the mission result.
- Safety case hazards H14–H16; runbook fleet section; CI runs the detector tests and a held-out model check.

### Results
- Detector on 400 held-out renders: mAP50 0.925, mAP50-95 0.83, precision 0.87, recall 0.84.
- Live: 5/5 pick checks correct, including a stock-out; 3-order requests finished 59 % and 65 % sooner than one robot
  doing them one at a time; whole stack 2.5 GB of WSL memory.

### Changed
- Single-robot world and launch files unchanged in use; the robot now carries the camera mast and the LiDAR ignores
  it (`minRange 0.2`).

## v1.0.1 — 11 Dec 2026

### Added
- Overview video of a real Webots run (`docs/media/overview.mp4`), README clip and thumbnail: overhead chase
  camera, whole-warehouse shots, live Nav2 map inset and step tracker built from the mission log.
- `scripts/recording/`: viewpoint switching and desktop recording of Webots from WSL2; `scripts/video/`: video and
  thumbnail compositor.

## v1.0.0 — 27 Nov 2026

First complete release: racked warehouse, on-device agentic layer with verifiers, live operations dashboard, CI.

### Added
- Racked warehouse generated from one layout script (6 bays, 1.8 m aisles, packing, shipping, charging); SLAM map v4.
- Live operations dashboard (map, robot, Nav2 plan, activity feed, KPIs, command box) on http://localhost:8765.
- Grounding verifiers for products, destinations and charge commands; held-out v2 benchmark set.
- Demo recorder and GIF renderer; architecture, safety case, ADRs and runbook; Apache-2.0 licence.
- CI: unit tests and ROS 2 Jazzy colcon build on every push; `scripts/setup.sh`.

### Results
- Hybrid on-device agent: dev 11/12, held-out v1 9/10, held-out v2 10/10, 0 unsafe actions.
- Route optimiser: 22–51 % less driving than one-at-a-time on live requests.

## v0.5 — speed
- Nav2 cruise 0.2 → 0.45 m/s; time-to-collision braking; model kept resident and warmed up.
- Same delivery 97 s → 45 s; agent overhead ≈ 51 s cold → 2–5 s.

## v0.4 — on-device agent
- Ollama backend (Qwen 2.5 3B on a 4 GB GPU); hybrid intent agent with constrained decoding and a product verifier.
- Benchmark with dev and held-out sets and an unsafe-action metric.

## v0.3 — agentic layer
- `amr_interfaces`, `amr_tasks` (mission executor, exact order scheduler on Nav2 path lengths),
  `amr_agent` (Claude tool-use agent, rule fallback, chat CLI, ROS topic node).

## v0.2 — mapping, localization, navigation
- Odometry calibrated (`wheel_separation_multiplier` 1.096; drift 1.3 m → 3 cm per lap).
- SLAM map, AMCL, Nav2 with footprint, collision monitor; obstacle avoidance verified.

## v0.1 — controllers
- Fixed controllers not activating on Jazzy (controller manager received an empty `/robot_description`).
