"""Compile a fixed-window Piper decoder with the x86-64 RKNN Toolkit2."""

import argparse
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from rknn.api import RKNN


def compile_decoder(path, simulate):
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    info = session.get_inputs()[0]
    shape = info.shape
    if len(shape) != 3 or not all(isinstance(n, int) for n in shape):
        raise ValueError(f"{path}: expected fixed [1, channels, frames] input, got {shape}")
    output = path.with_suffix(".rknn")
    compiler = RKNN(verbose=False)
    report = {"onnx": str(path), "input": info.name, "shape": shape, "target": "rk3588"}
    try:
        compiler.config(target_platform="rk3588")
        status = compiler.load_onnx(model=str(path), inputs=[info.name], input_size_list=[shape])
        report["load_status"] = status
        if status != 0:
            return report
        status = compiler.build(do_quantization=False)
        report["build_status"] = status
        if status != 0:
            return report
        status = compiler.export_rknn(str(output))
        report["export_status"] = status
        if status != 0:
            return report
        report["rknn_bytes"] = output.stat().st_size
        if simulate:
            status = compiler.init_runtime()
            report["simulator_status"] = status
            if status == 0:
                data = np.random.default_rng(42).standard_normal(shape).astype(np.float32) * 0.1
                expected = session.run(None, {info.name: data})[0].reshape(-1)
                actual = compiler.inference(inputs=[data], data_format=["nchw"])[0].reshape(-1)
                report["output_samples"] = int(actual.size)
                if actual.shape == expected.shape:
                    report["simulator_max_error"] = float(np.max(np.abs(actual - expected)))
                    report["simulator_correlation"] = float(np.corrcoef(actual, expected)[0, 1])
    except Exception as error:
        report["error"] = str(error)
    finally:
        compiler.release()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", type=Path)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--report", default=Path("results/studio-nano/piper-rknn-compile.json"), type=Path)
    args = parser.parse_args()
    results = [compile_decoder(path, args.simulate) for path in args.models]
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    if any(result.get("export_status") != 0 for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
