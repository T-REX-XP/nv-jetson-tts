"""Adapt the published Holos FP32 streaming decoder for legacy CUDA or RKNN."""

import argparse
from pathlib import Path

import onnx
from onnx import TensorProto, helper, numpy_helper
import numpy as np


def convert(source, destination, frames=None):
    model = onnx.load(source)
    graph = model.graph
    if model.ir_version != 10 or [(o.domain, o.version) for o in model.opset_import] != [("", 20)]:
        raise ValueError("Expected the pinned Holos opset-20 window decoder")
    if [v.name for v in graph.input] != ["acoustic_tokens", "frame_to_token", "f0", "energy", "source", "voice"]:
        raise ValueError("Unexpected decoder input schema")
    # Perform token-to-frame indexing on the host. This removes variable-length
    # indexing from the accelerator and makes window shapes independent of text.
    inputs = list(graph.input)[2:]
    graph.ClearField("input")
    graph.input.extend([helper.make_tensor_value_info("index_select", TensorProto.FLOAT,
                                                     [1, 512, frames or "window_frames"]), *inputs])
    graph.initializer.append(numpy_helper.from_array(np.array(2, dtype=np.int64), "__holos_frame_axis"))
    nodes = []
    for node in graph.node:
        if node.name in ("node_Reshape_8", "node_index_select"):
            continue
        if node.name == "node_Shape_0":
            node.input[0] = "index_select"
            node.ClearField("attribute")
        if node.name == "node_sym_size_int_91":
            node.input[1] = "__holos_frame_axis"
        if node.op_type == "LayerNormalization":
            # Holos uses affine scale without bias and normalizes its last axis.
            attrs = {a.name: helper.get_attribute_value(a) for a in node.attribute}
            if len(node.input) != 2 or attrs.get("axis") != -1 or len(node.output) != 1:
                raise ValueError(f"Unexpected LayerNormalization: {node.name}")
            x, scale = node.input
            p = "__holos_" + node.name
            eps = numpy_helper.from_array(np.array(attrs["epsilon"], np.float32), p + "_epsilon")
            graph.initializer.append(eps)
            op = helper.make_node
            nodes.extend([
                op("ReduceMean", [x], [p+"_mean"], axes=[-1], keepdims=1),
                op("Sub", [x, p+"_mean"], [p+"_centered"]),
                op("Mul", [p+"_centered", p+"_centered"], [p+"_squared"]),
                op("ReduceMean", [p+"_squared"], [p+"_variance"], axes=[-1], keepdims=1),
                op("Add", [p+"_variance", eps.name], [p+"_adjusted"]),
                op("Sqrt", [p+"_adjusted"], [p+"_stddev"]),
                op("Div", [p+"_centered", p+"_stddev"], [p+"_normalized"]),
                op("Mul", [p+"_normalized", scale], list(node.output)),
            ])
            continue
        if node.op_type == "Split":
            # All splits in this decoder are into two equal, even-size parts.
            for attr in list(node.attribute):
                if attr.name == "num_outputs":
                    if attr.i != 2 or len(node.output) != 2:
                        raise ValueError(f"Unexpected Split: {node.name}")
                    node.attribute.remove(attr)
        if node.op_type == "Resize":
            for attr in list(node.attribute):
                if attr.name in ("antialias", "keep_aspect_ratio_policy"):
                    if (attr.name == "antialias" and attr.i != 0) or (
                        attr.name == "keep_aspect_ratio_policy" and attr.s != b"stretch"
                    ):
                        raise ValueError("Unexpected Resize semantics")
                    node.attribute.remove(attr)
        nodes.append(node)
    graph.ClearField("node")
    graph.node.extend(nodes)
    # The exporter records shape metadata from one example, so re-infer it.
    graph.ClearField("value_info")
    if frames:
        for value, length in zip(graph.input[1:4], [frames*2, frames*2, frames*600]):
            value.type.tensor_type.shape.dim[1].dim_value = length
        graph.output[0].type.tensor_type.shape.dim[1].dim_value = frames*600
    used = {name for node in graph.node for name in node.input}
    for item in list(graph.initializer):
        if item.name not in used:
            graph.initializer.remove(item)
    model.opset_import[0].version = 16
    model.ir_version = 8
    onnx.checker.check_model(model)
    destination.parent.mkdir(parents=True, exist_ok=True)
    onnx.save(model, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--frames", type=int)
    args = parser.parse_args()
    convert(args.source, args.destination, args.frames)
