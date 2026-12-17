#!/usr/bin/env python3
"""Train the SKU detector on the synthetic Webots data, export it to ONNX and score it on a held-out set.

    python3 scripts/perception/train_detector.py --train ~/amr_dataset/train --test ~/amr_dataset/test

* train: images rendered by the DatasetRig (seed 1); 10% of them are held back for validation during training
* test:  a separate render (different seed, so different shelf layouts, lighting and viewpoints) never seen in
         training; its scores are the ones reported
Writes src/amr_perception/models/sku_detector.onnx and docs/eval/perception.json.
"""
import argparse
import json
import os
import random
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def split(train_dir: Path, work: Path, val_frac=0.1, seed=0):
    imgs = sorted((train_dir / 'images').glob('*.jpg'))
    random.Random(seed).shuffle(imgs)
    n_val = max(1, int(len(imgs) * val_frac))
    for part, items in (('val', imgs[:n_val]), ('train', imgs[n_val:])):
        for sub in ('images', 'labels'):
            (work / part / sub).mkdir(parents=True, exist_ok=True)
        for im in items:
            for src, sub in ((im, 'images'), (train_dir / 'labels' / (im.stem + '.txt'), 'labels')):
                dst = work / part / sub / src.name
                if not dst.exists():
                    os.symlink(src, dst)
    return len(imgs) - n_val, n_val


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--train', default='~/amr_dataset/train')
    ap.add_argument('--test', default='~/amr_dataset/test')
    ap.add_argument('--epochs', type=int, default=30)
    ap.add_argument('--batch', type=int, default=8)   # 16 at 640 px overflows a 4 GB GPU in FP32
    ap.add_argument('--imgsz', type=int, default=512)
    ap.add_argument('--model', default='yolo11n.pt')
    ap.add_argument('--work', default='~/amr_dataset/work')
    ap.add_argument('--skip-train', action='store_true',
                    help='reuse <work>/runs/sku/weights/best.pt: only score on the test set, export and report')
    args = ap.parse_args()
    from ultralytics import YOLO

    train_dir, test_dir = Path(args.train).expanduser(), Path(args.test).expanduser()
    work = Path(args.work).expanduser()
    names = (train_dir / 'classes.txt').read_text().split()
    if args.skip_train:
        n_train = len(list((work / 'train' / 'images').iterdir()))
        n_val = len(list((work / 'val' / 'images').iterdir()))
    else:
        shutil.rmtree(work, ignore_errors=True)
        n_train, n_val = split(train_dir, work)
    data = work / 'data.yaml'
    data.write_text(f'path: {work}\ntrain: train/images\nval: val/images\nnames: {json.dumps(names)}\n')
    test_yaml = work / 'test.yaml'
    test_yaml.write_text(f'path: {test_dir}\ntrain: images\nval: images\nnames: {json.dumps(names)}\n')

    t0 = time.time()
    if not args.skip_train:
        model = YOLO(args.model)
        model.train(data=str(data), epochs=args.epochs, imgsz=args.imgsz, batch=args.batch, device=0, workers=2,
                    project=str(work / 'runs'), name='sku', exist_ok=True, patience=15, plots=False, verbose=False,
                    hsv_h=0.0, fliplr=0.0, mosaic=1.0)   # no hue shift / flips: colour and label text identify a SKU
    train_s = time.time() - t0
    run = work / 'runs' / 'sku'
    best = run / 'weights' / 'best.pt'
    epochs_run = args.epochs
    csv = run / 'results.csv'
    if csv.exists():  # ultralytics logs cumulative training time and epoch per row
        rows = [dict(zip([h.strip() for h in csv.read_text().splitlines()[0].split(',')], r.split(',')))
                for r in csv.read_text().splitlines()[1:] if r.strip()]
        if rows:
            epochs_run = int(float(rows[-1].get('epoch', epochs_run)))
            if args.skip_train and 'time' in rows[-1]:
                train_s = float(rows[-1]['time'])
    model = YOLO(str(best))
    m = model.val(data=str(test_yaml), imgsz=args.imgsz, batch=args.batch, device=0, split='val', plots=False,
                  verbose=False)
    per_class = {names[int(c)]: round(float(ap50), 3) for c, ap50 in zip(m.box.ap_class_index, m.box.ap50)}
    onnx = Path(model.export(format='onnx', imgsz=args.imgsz, opset=12, simplify=False, dynamic=False))
    dst = ROOT / 'src/amr_perception/models/sku_detector.onnx'
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(onnx, dst)

    n_test = len(list((test_dir / 'images').glob('*.jpg')))
    report = {'model': args.model, 'imgsz': args.imgsz, 'epochs_run': epochs_run,
              'images': {'train': n_train, 'val': n_val, 'held_out_test': n_test}, 'classes': len(names),
              'held_out': {'mAP50': round(float(m.box.map50), 4), 'mAP50_95': round(float(m.box.map), 4),
                           'precision': round(float(m.box.mp), 4), 'recall': round(float(m.box.mr), 4)},
              'per_class_AP50': per_class, 'train_minutes': round(train_s / 60, 1),
              'onnx_mb': round(dst.stat().st_size / 1e6, 2)}
    out = ROOT / 'docs/eval/perception.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
