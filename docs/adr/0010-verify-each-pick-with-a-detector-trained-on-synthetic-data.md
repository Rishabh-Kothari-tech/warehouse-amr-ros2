# ADR-0010: Verify each pick with a camera detector trained on synthetic data

**Status:** accepted · 18 Dec 2026

## Context
Until v1.0 the mission layer trusted the inventory: if the list said "circlips at rack C1", the robot picked them.
Real warehouses have stock-outs and misplaced totes. Labelling shelf images by hand for 18 products is slow.

## Decision
- Each robot carries a front camera. On arrival at a pick station the mission layer calls
  `/<robot>/perception/verify_pick`; if the requested product is not detected, the pick and its drop are skipped and
  a stock discrepancy is reported to the agent and the dashboard.
- The detector (YOLO11n, 18 classes) is trained only on synthetic images rendered by a supervisor rig in Webots:
  products are shuffled, hidden, jittered and re-lit per frame, and the labels come from the camera's segmentation
  image, so they cover only the visible pixels of each tote.
- Training uses the GPU; the exported ONNX model runs on the CPU with onnxruntime, leaving the GPU to the
  on-device language model.
- If perception is not running, missions proceed unverified (logged), so the feature can be switched off.

## Consequences
No hand labelling, and the dataset can be regenerated when the layout changes. The sim-to-real gap is real: a physical
deployment would need real images for fine-tuning, but the verification contract (service, skip-and-report) stays.
