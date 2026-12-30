#!/usr/bin/env python3
"""Fine-tune the Deep search detector (D-FINE-M) on frames from virat_frames.py.

    python scripts/train/train_detector.py --data data/virat_train --out runs/virat

Writes ``dfine_m_virat.onnx``, with the same inputs and outputs as the stock
detector, so it can be scored and swapped in unchanged. Needs torch,
transformers 4.52 or newer, scipy and onnx (not part of the app's own install).
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

import cv2
import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset

from surveillance.engine.search.object_detector import tiles

BASE = "ustc-community/dfine-medium-obj2coco"
SIZE = 640
# The model's own class numbers, kept so nothing downstream changes.
CLASS_ID = {"person": 0, "bicycle": 1, "car": 2, "motorcycle": 3, "bus": 5, "truck": 7,
            "cat": 15, "dog": 16}


def views(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """What Deep search shows the model: the whole picture and its pieces."""
    return [(0, 0, width, height), *tiles(width, height)]


def crop_boxes(boxes, area, keep: float = 0.4):
    """(class id, x1, y1, x2, y2) boxes as seen inside ``area``, in its pixels."""
    ax1, ay1, ax2, ay2 = area
    out = []
    for name, x1, y1, x2, y2 in boxes:
        cx1, cy1, cx2, cy2 = max(x1, ax1), max(y1, ay1), min(x2, ax2), min(y2, ay2)
        if cx2 - cx1 < 3 or cy2 - cy1 < 3:
            continue
        if (cx2 - cx1) * (cy2 - cy1) >= keep * (x2 - x1) * (y2 - y1):
            out.append((CLASS_ID[name], cx1 - ax1, cy1 - ay1, cx2 - ax1, cy2 - ay1))
    return out


def jitter(area, width: int, height: int, rng: random.Random, amount: float = 0.2):
    """Grow or shrink and shift a view so the same frame is not seen the same way twice."""
    x1, y1, x2, y2 = area
    w, h = x2 - x1, y2 - y1
    scale = rng.uniform(1 - amount, 1 + amount)
    nw, nh = min(int(w * scale), width), min(int(h * scale), height)
    left = x1 + (w - nw) // 2 + int(rng.uniform(-amount, amount) * w)
    top = y1 + (h - nh) // 2 + int(rng.uniform(-amount, amount) * h)
    left, top = min(max(left, 0), width - nw), min(max(top, 0), height - nh)
    return left, top, left + nw, top + nh


class Frames(Dataset):
    def __init__(self, root: Path, per_frame: int = 2):
        self.root = root
        self.records = json.loads((root / "train.json").read_text(encoding="utf-8"))
        self.per_frame = per_frame

    def __len__(self) -> int:
        return len(self.records) * self.per_frame

    def __getitem__(self, index: int):
        rng = random.Random(torch.randint(0, 2**31, (1,)).item())
        record = self.records[index % len(self.records)]
        image = cv2.imread(str(self.root / record["image"]))
        height, width = image.shape[:2]
        area = jitter(rng.choice(views(width, height)), width, height, rng)
        boxes = crop_boxes(record["boxes"], area)
        x1, y1, x2, y2 = area
        piece = cv2.resize(image[y1:y2, x1:x2], (SIZE, SIZE), interpolation=cv2.INTER_LINEAR)
        piece = cv2.cvtColor(piece, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        piece = np.clip(piece * rng.uniform(0.6, 1.3) + rng.uniform(-0.08, 0.08), 0, 1)
        flip = rng.random() < 0.5
        if flip:
            piece = piece[:, ::-1]
        classes, centres = [], []
        for cls, bx1, by1, bx2, by2 in boxes:
            cx, w = (bx1 + bx2) / 2 / (x2 - x1), (bx2 - bx1) / (x2 - x1)
            cy, h = (by1 + by2) / 2 / (y2 - y1), (by2 - by1) / (y2 - y1)
            classes.append(cls)
            centres.append([1 - cx if flip else cx, cy, w, h])
        labels = {"class_labels": torch.tensor(classes, dtype=torch.long),
                  "boxes": torch.tensor(centres, dtype=torch.float32).reshape(-1, 4)}
        return torch.from_numpy(piece.transpose(2, 0, 1).copy()).float(), labels


def collate(batch):
    return torch.stack([b[0] for b in batch]), [b[1] for b in batch]


def freeze_batch_norm(model) -> None:
    """Small batches would wreck the running statistics the model arrived with."""
    for module in model.modules():
        if isinstance(module, torch.nn.modules.batchnorm._BatchNorm):
            module.eval()


def train(model, loader, epochs: int, lr: float, device: str, out: Path) -> None:
    backbone = [p for n, p in model.named_parameters() if "backbone" in n and p.requires_grad]
    rest = [p for n, p in model.named_parameters() if "backbone" not in n and p.requires_grad]
    optimiser = torch.optim.AdamW([{"params": backbone, "lr": lr / 10}, {"params": rest, "lr": lr}],
                                  weight_decay=1e-4)
    steps = max(len(loader) * epochs, 1)
    schedule = torch.optim.lr_scheduler.OneCycleLR(
        optimiser, [lr / 10, lr], total_steps=steps, pct_start=min(0.1, 100 / steps),
        anneal_strategy="cos", div_factor=10, final_div_factor=10)
    for epoch in range(epochs):
        model.train()
        freeze_batch_norm(model)
        total = 0.0
        for step, (pixels, labels) in enumerate(loader):
            labels = [{k: v.to(device) for k, v in item.items()} for item in labels]
            loss = model(pixel_values=pixels.to(device), labels=labels).loss
            if not torch.isfinite(loss):
                raise RuntimeError(f"loss became {loss.item()} at epoch {epoch} step {step}")
            optimiser.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 0.1)
            optimiser.step()
            schedule.step()
            total += loss.item()
            if step % 50 == 0:
                print(f"epoch {epoch + 1} step {step}/{len(loader)} loss {loss.item():.3f}", flush=True)
        print(f"epoch {epoch + 1}: mean loss {total / max(len(loader), 1):.3f}", flush=True)
        model.save_pretrained(out / "checkpoint")


class _Outputs(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, pixel_values):
        result = self.model(pixel_values=pixel_values)
        return result.logits, result.pred_boxes


def fix_position_embeddings(model, example) -> None:
    """Make the position embeddings constants, which they are at one input size.

    Newer transformers work them out in float64, and ONNX Runtime has no ``Cos``
    for that, so a model exported with the sum still inside it will not load.
    """
    modules = [m for m in model.modules() if type(m).__name__ == "DFineSinePositionEmbedding"]
    values = {}
    hooks = [m.register_forward_hook(lambda module, _, out: values.update({module: out.detach()}))
             for m in modules]
    with torch.no_grad():
        model(pixel_values=example)
    for hook in hooks:
        hook.remove()
    for module, value in values.items():
        module.forward = lambda *args, value=value, **kwargs: value


def fix_box_weights(model) -> None:
    """Store the box-placing weights in the file, as the stock detector has them.

    They follow from two trained values. Left as a sum inside the file, the app's
    DirectML workaround (engine/onnx_directml_fix.py) cannot see them, and the
    detector finds nothing on a GPU.
    """
    from transformers.models.d_fine.modeling_d_fine import weighting_function

    decoder = model.model.decoder
    with torch.no_grad():
        value = weighting_function(decoder.max_num_bins, decoder.up, decoder.reg_scale)
    integral = decoder.integral
    integral.register_buffer("fixed_project", value)
    original = integral.forward
    integral.forward = lambda corners, project: original(corners, integral.fixed_project)


def inline_shared_weights(path: Path) -> None:
    """Wire shared weights straight into the steps that use them.

    The exporter stores a weight once and reaches it through ``Identity``, which
    hides it from the DirectML workaround all the same.
    """
    import onnx

    model = onnx.load(str(path))
    graph = model.graph
    weights = {tensor.name for tensor in graph.initializer}
    outputs = {value.name for value in graph.output}
    renamed, kept = {}, []
    for node in graph.node:   # nodes are in order, so chains resolve as they come
        inputs = [renamed.get(name, name) for name in node.input]
        del node.input[:]
        node.input.extend(inputs)
        if node.op_type == "Identity" and inputs[0] in weights and node.output[0] not in outputs:
            renamed[node.output[0]] = inputs[0]
        else:
            kept.append(node)
    del graph.node[:]
    graph.node.extend(kept)
    onnx.save(model, str(path))


def export(model, path: Path) -> None:
    model = model.to("cpu").eval()
    example = torch.zeros(1, 3, SIZE, SIZE)
    fix_position_embeddings(model, example)
    fix_box_weights(model)
    torch.onnx.export(_Outputs(model), (example,), str(path),
                      input_names=["pixel_values"], output_names=["logits", "pred_boxes"],
                      dynamic_axes={name: {0: "batch"} for name in
                                    ("pixel_values", "logits", "pred_boxes")},
                      opset_version=17, dynamo=False)
    inline_shared_weights(path)


def main() -> None:
    from transformers import DFineForObjectDetection

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--lr", type=float, default=5e-5)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(0)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = DFineForObjectDetection.from_pretrained(args.base).to(device)
    loader = DataLoader(Frames(args.data), batch_size=args.batch, shuffle=True, drop_last=True,
                        num_workers=args.workers, collate_fn=collate)
    print(f"training on {device}: {len(loader.dataset)} samples, {len(loader)} steps an epoch")
    train(model, loader, args.epochs, args.lr, device, args.out)
    export(model, args.out / "dfine_m_virat.onnx")
    print("wrote", args.out / "dfine_m_virat.onnx")


if __name__ == "__main__":
    main()
