# Autonomous Warehouse AMR fleet — ROS 2 Jazzy · Nav2 · on-device LLM agent · shelf vision

[![CI](https://github.com/Rishabh-Kothari-tech/warehouse-amr-ros2/actions/workflows/ci.yml/badge.svg)](https://github.com/Rishabh-Kothari-tech/warehouse-amr-ros2/actions/workflows/ci.yml)
![ROS 2 Jazzy](https://img.shields.io/badge/ROS%202-Jazzy-22314E)
![Nav2](https://img.shields.io/badge/Nav2-AMCL%20%7C%20RPP%20%7C%20collision%20monitor-3cc5b4)
![LLM](https://img.shields.io/badge/LLM-Qwen%202.5%203B%20on--device-f2a93b)
![Python](https://img.shields.io/badge/python-3.12-3776AB)
![Licence](https://img.shields.io/badge/licence-Apache--2.0-blue)
![Vision](https://img.shields.io/badge/vision-YOLO11n%20%C2%B7%20ONNX-a68bf0)
![Release](https://img.shields.io/badge/release-v1.1.0-5cc27a)

A fleet of three differential-drive robots in a racked Webots warehouse: SLAM mapping, AMCL localization, Nav2
navigation per robot, a mission layer that **splits each order across the fleet optimally**, a **camera on every
robot that checks the shelf before each pick**, and an **AI agent that turns plain-English orders into validated
robot missions**, running fully on a laptop GPU with a free 3B open model. Built for the IIT
Gandhinagar PG Diploma (AI-ML & Agentic AI Engineering), Forward Deployed Engineering track.

![The robot running a plain-English order in Webots, with the live Nav2 map](docs/media/overview.gif)

*A real recorded run in Webots: one plain-English order, an optimised route (31% shorter), two picks and a drop-off.
The inset is the live map with the Nav2 plan and the robot's actual trail.
[Full 47 s video](docs/media/overview.mp4).*

<details><summary>Agent view of the same kind of mission (order, parsed intent, optimised route)</summary>

![Plain-English order to optimised robot mission](docs/media/demo.gif)

</details>

## v1.1: a fleet, and robots that check the shelf

![Fleet dashboard: three robots, their Nav2 plans, and the last shelf check from amr3's camera](docs/media/dashboard_fleet.jpg)

*Live dashboard during a three-product order: amr1 and amr3 got the work (amr2 was lower on battery and the
optimiser did not need it), lines are each robot's trail, the camera panel shows amr3's check at rack C2.*

| What | Result (laptop, GTX 1650, measured 17 Dec 2026) |
|---|---|
| Shelf detector, 18 products, held-out test renders (400 images, 4 303 boxes) | **mAP50 0.925**, mAP50-95 0.83, precision 0.87, recall 0.84 |
| Training data | 3 000 synthetic Webots images, labels from the segmentation camera, **no hand labelling**; 45 min on the GPU |
| Pick checks during live missions | **5 / 5 correct** against simulator ground truth, including a real stock-out caught |
| Stock-out order *"I need circlips and bolts at packing"* | camera at rack A2 saw bearings and oil seals, no circlips → circlips skipped and reported, bolts delivered |
| Fleet allocation, 3-order requests | finished after 18.2 m of driving instead of 44.0 m and 52.7 m for one robot one-at-a-time (**59 % and 65 % sooner**) |
| Allocator speed | 7 orders over 3 robots, all 2 187 assignments, exact: 0.3 s |
| Memory, whole fleet stack + local LLM | 2.5 GB of WSL's 3.7 GB |

![Detector on held-out renders](docs/media/detector_samples.jpg)

## Where the AI is

| Capability | Technique | Where |
|---|---|---|
| **Language → robot task** | On-device LLM (Qwen 2.5 3B, Ollama, 4 GB GPU) with grammar-constrained JSON decoding; schema generated from the live inventory | `amr_agent/intent_agent.py` |
| **Agentic tool use** | Tool-calling agent over a fixed tool set (status, stations, item search, plan, execute, cancel); Claude tool loop and local loop as alternative backends | `amr_agent/tools.py`, `llm_agent.py` |
| **Guardrails** | Grounding verifiers on every slot the model fills, retry-with-feedback, refuse-and-ask; layered validation below the agent | `intent_agent.py`, `warehouse_manager.py` |
| **Planning / optimisation** | Exact branch-and-bound pickup-and-delivery with capacity and precedence, on Nav2 path lengths | `amr_tasks/scheduler.py` |
| **Fleet optimisation** | Exact order-to-robot allocation minimising makespan, each robot's share sequenced by the planner above | `scheduler.fleet_plan` |
| **Computer vision** | YOLO11n trained only on synthetic Webots renders with automatic labels; ONNX on CPU; verifies every pick | `amr_perception` |
| **Probabilistic autonomy** | Graph SLAM (SLAM Toolbox), particle-filter localization (AMCL), costmap planning and time-to-collision braking (Nav2) | `amr_simulation/config` |
| **Evaluation & observability** | Dev / held-out benchmark with an unsafe-action metric; decision log; live KPIs | `amr_agent/evaluate.py`, `amr_dashboard` |

```mermaid
flowchart LR
    U(["operator: plain English"]) --> A["AI agent<br/>LLM intent + verifiers"]
    A -->|validated tools only| M["mission layer<br/>validation · battery · retry"]
    M --> O["route optimiser<br/>branch-and-bound"]
    O -->|path lengths| N
    M --> N["Nav2<br/>planning · TTC braking"]
    N --> R["robot<br/>ros2_control · LiDAR"]
    R --> L["SLAM / AMCL"] --> N
    M --> D["ops dashboard · KPIs"]
```

The model produces intent, never motion: everything it outputs passes through verifiers, the mission layer's
validation and Nav2's safety layers before the robot moves ([safety case](docs/safety_case.md)).

## System highlights

| Layer | Highlights |
|---|---|
| Simulation | 12 × 10 m racked warehouse (6 rack bays, 1.8 m aisles, packing, shipping, charging dock, 3 parking bays), 54 labelled product totes of 18 SKUs, generated from one layout script; 2D LiDAR, front camera, ros2_control diff drive with calibrated odometry |
| Fleet | 3 namespaced robots on one map and one `/tf`; one composed Nav2 container per robot; robots return to their bays |
| Perception | `verify_pick` service per robot; the mission skips and reports items not on the shelf |
| Mapping & localization | SLAM Toolbox map (drift 3 cm over a 45 m lap), AMCL on the saved map |
| Navigation | Nav2 at 0.45 m/s with a time-to-collision collision monitor; unmapped obstacles planned around |
| Mission layer | `warehouse_manager`: stations + inventory, validated multi-step missions, battery and cargo model, retry |
| Route optimiser | exact branch-and-bound pickup-and-delivery (capacity, precedence) on Nav2 path lengths: 22–51% less driving than one-at-a-time |
| AI agent | hybrid on-device agent (constrained intent parsing + deterministic planning + grounding verifiers); Claude tool-use loop and rule-based fallback as alternatives |
| Operations | live web dashboard (fleet map, per-robot cards and plans, shelf camera, activity, KPIs, command box), JSONL decision log, CI |

## Agent evaluation

32 natural-language requests scored automatically against an in-memory warehouse (`ros2 run amr_agent evaluate`).
A failure is **unsafe** if the robot ran a mission the person did not ask for.

| Agent | dev (12) | held-out v1 (10) | **held-out v2 (10, fresh)** | unsafe actions |
|---|---|---|---|---|
| Keyword rules (baseline) | 5 | 5 | 3 | 2 |
| Qwen 2.5 3B, free-form tool-use loop | 3 | 2 | 5 | 4 |
| **Qwen 2.5 3B, hybrid agent + verifiers** | **11** | **9** | **10** | **0** |

- *dev* was used while writing prompts; *held-out v1* has been seen failing, so it is no longer blind; *held-out v2*
  was committed **before** the last fix ([`6db88a1`](../../commit/6db88a1)) and never used for tuning.
- Three live failures (a hallucinated delivery, a wrong destination, a regression after adding a station) each
  became a verifier and a regression test. Details: [`docs/agentic_layer.md`](docs/agentic_layer.md).
- Claude was not benchmarked: the API account had no credits. The backend is implemented and selectable.

## Live operations dashboard

`ros2 launch amr_dashboard ops.launch.py` → **http://localhost:8765**: live map with every robot, its Nav2 plan and
trail; battery, cargo and last action per robot; the last shelf-camera check with detections; an activity feed showing
the model's intent, verifier corrections, optimiser results and vision checks; KPIs from the decision log; and a
command box for plain-English orders. (Single-robot v1.0 view: [`docs/media/dashboard.png`](docs/media/dashboard.png).)

## Quick start (Ubuntu 24.04 / WSL2, ROS 2 Jazzy, Webots R2025a)

```bash
bash scripts/setup.sh --agent        # ROS deps, Ollama + qwen2.5:3b, build
source install/setup.bash

ros2 launch amr_simulation warehouse_simulation.launch.py   # A: Webots warehouse + robot
ros2 launch amr_simulation amr_navigation.launch.py         # B: AMCL + Nav2 on maps/warehouse_map_v4
ros2 launch amr_tasks warehouse_tasks.launch.py             # C: mission layer
ros2 launch amr_dashboard ops.launch.py                     # D: agent + dashboard on :8765
# or talk to it in a terminal:  ros2 run amr_agent chat
```

**Fleet (v1.1):**

```bash
ros2 launch amr_simulation fleet_simulation.launch.py                    # A: Webots + amr1..amr3 in parking bays
ros2 launch amr_simulation fleet_navigation.launch.py                    # B: one map, AMCL + Nav2 per robot
ros2 launch amr_tasks warehouse_tasks.launch.py robots:=amr1,amr2,amr3   # C: fleet mission layer
ros2 launch amr_perception perception.launch.py                          # D: shelf detector per robot
ros2 launch amr_dashboard ops.launch.py robots:=amr1,amr2,amr3           # E: agent + dashboard
```

Mapping mode instead of B: `ros2 launch amr_simulation amr_slam.launch.py` and `python3 scripts/mapping_drive.py`
(never run SLAM and AMCL together: both publish `map → odom`). On WSL, close the Windows Webots process between
runs (`stop_sim.sh`), or the next launch connects to the stale instance.

## Packages

| Package | Contents |
|---|---|
| `amr_simulation` | Webots worlds, robot URDF + ros2_control, controller / SLAM / Nav2 configs, launch files |
| `amr_interfaces` | `Station`, `MissionStep`, `Order` msgs; `ListStations`, `GetRobotStatus`, `PlanOrders`, `VerifyPick` srvs; `ExecuteMission` action |
| `amr_tasks` | `warehouse_manager` mission executor (one robot or a fleet), the order scheduler and fleet allocator |
| `amr_perception` | shelf detector node (`verify_pick`), ONNX model, Webots dataset rig, training data launch |
| `amr_agent` | hybrid / Claude / local tool-loop / rule agents, `chat` CLI, `agent_node`, `evaluate` benchmark |
| `amr_dashboard` | live web dashboard (stdlib HTTP server, no web framework) |
| `amr_description`, `amr_bringup` | standalone URDF + RViz view; helper nodes |

`scripts/`: `generate_warehouse_world.py` (worlds, product textures and stations from one layout), `perception/train_detector.py`, `mapping_drive.py`,
`record_demo.py` + `render_demo_gif.py` (agent-view GIF), `setup.sh`;
`scripts/recording/` (Webots screen recording from WSL) and `scripts/video/` (overview video and thumbnail).

## Engineering documentation

| Document | Contents |
|---|---|
| [Architecture](docs/architecture.md) | context, layers, request sequence, ROS interface catalogue, deployment, performance budget |
| [Safety case](docs/safety_case.md) | defence in depth, hazard log (16 hazards, mitigations, evidence), limitations |
| [Decision records](docs/adr/README.md) | 10 ADRs: mission layer, on-device model, hybrid agent, grounding, optimiser, TTC braking, generated world, fleet architecture, fleet allocation, pick verification |
| [Agentic layer](docs/agentic_layer.md) | agent backends, tools, verifiers, evaluation, live failures, speed tuning |
| [Runbook](docs/runbook.md) | start-up, health checks, operation, known failure modes |
| [Changelog](CHANGELOG.md) · [Project log](PROJECT_LOG_2026-11-27.md) | releases; bring-up debugging history |

## Roadmap

Hindi / Gujarati voice orders on `/agent/command` · fleet traffic rules for narrow aisles (today robots rely on Nav2
avoidance) · fine-tuning the detector on real shelf photos · Claude vs on-device comparison once API credits are
available · learned travel-time and battery models from the decision log
