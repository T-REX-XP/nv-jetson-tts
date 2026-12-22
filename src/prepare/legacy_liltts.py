"""Expand liltts LayerNormalization operations for the opset-16 Jetson runtime."""

import argparse
from pathlib import Path

import onnx
from onnx import TensorProto, helper, numpy_helper, version_converter


def expand_layer_norm(node, index):
    # This intentionally supports the public liltts FP32 export's exact schema.
    attrs = {a.name: helper.get_attribute_value(a) for a in node.attribute}
    if attrs.get("axis", -1) != -1 or len(node.input) != 3 or len(node.output) != 1:
        raise ValueError(f"Unsupported layer normalization: {node.name}")
    if attrs.get("stash_type", 1) != 1:
        raise ValueError(f"Unsupported stash type: {node.name}")
    x, scale, bias = node.input
    prefix = f"__legacy_ln_{index}"
    mean, centered, squared, variance, epsilon, adjusted, stddev, normalized, scaled = (
        f"{prefix}_{part}" for part in
        ("mean", "centered", "squared", "variance", "epsilon", "adjusted", "stddev", "normalized", "scaled")
    )
    eps = helper.make_tensor(epsilon, TensorProto.FLOAT, [], [attrs.get("epsilon", 1e-5)])
    op = helper.make_node
    return [
        op("ReduceMean", [x], [mean], axes=[-1], keepdims=1),
        op("Sub", [x, mean], [centered]),
        op("Mul", [centered, centered], [squared]),
        op("ReduceMean", [squared], [variance], axes=[-1], keepdims=1),
        op("Constant", [], [epsilon], value=eps),
        op("Add", [variance, epsilon], [adjusted]),
        op("Sqrt", [adjusted], [stddev]),
        op("Div", [centered, stddev], [normalized]),
        op("Mul", [normalized, scale], [scaled]),
        op("Add", [scaled, bias], list(node.output)),
    ]


def expand_overlap_add(node, index, constants):
    # liltts's iSTFT uses kernel 1024, stride 256, one output channel and no padding.
    # Evaluate each frame with GEMM, shift its four 256-sample blocks and sum.
    attrs = {a.name: helper.get_attribute_value(a) for a in node.attribute}
    kernel, stride = attrs.get("kernel_shape"), attrs.get("strides")
    if (kernel != [1024] or stride != [256] or attrs.get("group", 1) != 1
            or attrs.get("dilations", [1]) != [1] or attrs.get("pads", [0, 0]) != [0, 0]
            or len(node.input) != 2 or attrs.get("output_padding", [0]) != [0]):
        raise ValueError(f"Unsupported transposed convolution: {node.name}")
    weights = numpy_helper.to_array(constants[node.input[1]])
    if weights.ndim != 3 or weights.shape[1:] != (1, 1024):
        raise ValueError(f"Unsupported weight dimensions: {weights.shape}")
    prefix = f"__legacy_overlap_{index}"
    op = helper.make_node

    def integer(name, values, shape):
        return op("Constant", [], [name], value=helper.make_tensor(name, TensorProto.INT64, shape, values))

    matrix, frames, patches, shape, blocks = (prefix + "_" + key for key in
                                             ("matrix", "frames", "patches", "shape", "blocks"))
    nodes = [
        op("Constant", [], [matrix], value=numpy_helper.from_array(weights[:, 0, :], name=matrix)),
        op("Transpose", [node.input[0]], [frames], perm=[0, 2, 1]),
        op("MatMul", [frames, matrix], [patches]),
        integer(shape, [0, 0, 4, 256], [4]),
        op("Reshape", [patches, shape], [blocks]),
    ]
    padded = []
    for phase in range(4):
        sub = f"{prefix}_phase{phase}"
        pick, pads, selected, shifted = (sub + "_" + key for key in ("pick", "pads", "selected", "shifted"))
        nodes.extend([
            integer(pick, [phase], []),
            op("Gather", [blocks, pick], [selected], axis=2),
            integer(pads, [0, phase, 0, 0, 3 - phase, 0], [6]),
            op("Pad", [selected, pads], [shifted], mode="constant"),
        ])
        padded.append(shifted)
    combined, combined_shape = prefix + "_sum", prefix + "_outshape"
    nodes.extend([
        op("Sum", padded, [combined]),
        integer(combined_shape, [0, 1, -1], [3]),
        op("Reshape", [combined, combined_shape], list(node.output)),
    ])
    return nodes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--overlap-add", action="store_true", help="Expand the two iSTFT transposed convolutions into GEMM and overlap-add")
    args = parser.parse_args()
    model = onnx.load(args.source)
    if [(item.domain, item.version) for item in model.opset_import] != [("", 17)]:
        raise ValueError("Expected the published opset-17 liltts model")
    nodes = []
    count = 0
    overlaps = 0
    replaced_weights = set()
    constants = {item.name: item for item in model.graph.initializer}
    for node in model.graph.node:
        if node.op_type == "Constant":
            for attribute in node.attribute:
                if attribute.name == "value":
                    constants[node.output[0]] = helper.get_attribute_value(attribute)
    for node in model.graph.node:
        if node.op_type == "LayerNormalization":
            nodes.extend(expand_layer_norm(node, count))
            count += 1
        elif args.overlap_add and node.op_type == "ConvTranspose":
            nodes.extend(expand_overlap_add(node, overlaps, constants))
            replaced_weights.add(node.input[1])
            overlaps += 1
        else:
            nodes.append(node)
    used = {value for node in nodes for value in node.input}
    nodes = [node for node in nodes if not (node.op_type == "Constant" and node.output[0] in replaced_weights
                                          and node.output[0] not in used)]
    for index, node in enumerate(nodes):
        if not node.name:
            node.name = f"__legacy_rewritten_node_{index}"
    del model.graph.node[:]
    model.graph.node.extend(nodes)
    converted = version_converter.convert_version(model, 16)
    onnx.checker.check_model(converted)
    onnx.save(converted, args.destination)
    print(f"Expanded {count} LayerNormalization and {overlaps} ConvTranspose nodes. Saved {args.destination}")


if __name__ == "__main__":
    main()
