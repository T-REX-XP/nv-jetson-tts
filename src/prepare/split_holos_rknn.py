"""Split the fixed Holos window at the acoustic features before the vocoder."""

import argparse
from pathlib import Path

import numpy as np
import onnx
from onnx import numpy_helper, shape_inference
from onnx.utils import Extractor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    model = onnx.load(args.model)
    frames = model.graph.input[0].type.tensor_type.shape.dim[2].dim_value
    if frames <= 0:
        raise ValueError("A fixed-size aligned window is required")
    graph = model.graph
    # The crop length is known for a fixed window; the vocoder need not
    # receive the acoustic input just to recover the frame count.
    for node in list(graph.node):
        if node.name == "node_sym_size_int_91":
            graph.node.remove(node)
            graph.initializer.append(numpy_helper.from_array(np.array(frames, np.int64), "sym_size_int_91"))
    model = shape_inference.infer_shapes(model)
    feature = next(v for v in model.graph.value_info if v.name == "div_4")
    feature.type.tensor_type.shape.dim[0].dim_value = 1
    extractor = Extractor(model)
    for name, inputs, outputs in (
        ("acoustic", ["index_select", "f0", "energy", "voice"], ["div_4"]),
        ("vocoder", ["div_4", "source", "voice"], ["audio"]),
    ):
        part = extractor.extract_model(inputs, outputs)
        onnx.checker.check_model(part)
        onnx.save(part, args.model.with_suffix(f".{name}.onnx"))


if __name__ == "__main__":
    main()
