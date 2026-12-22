"""Compile a fixed Holos decoder graph with RKNN Toolkit2 on Linux."""

import argparse
from pathlib import Path

import onnx
from onnxsim import simplify
from rknn.api import RKNN


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    model, ok = simplify(onnx.load(args.model))
    if not ok:
        raise RuntimeError("Fixed-shape ONNX simplification failed")
    simplified = args.model.with_suffix(".fixed.onnx")
    onnx.save(model, simplified)
    compiler = RKNN(verbose=False)
    try:
        compiler.config(target_platform="rk3588")
        for stage, status in (
            ("load", lambda: compiler.load_onnx(model=str(simplified))),
            ("build", lambda: compiler.build(do_quantization=False)),
            ("export", lambda: compiler.export_rknn(str(args.model.with_suffix(".rknn")))),
        ):
            result = status()
            print(f"{stage}: {result}", flush=True)
            if result != 0:
                raise RuntimeError(f"RKNN {stage} failed: {result}")
    finally:
        compiler.release()


if __name__ == "__main__":
    main()
