"""Split existing Piper ONNX voices into a dynamic encoder and fixed-window decoder.

The generated ONNX files can be submitted to RKNN Toolkit2 on a supported build
host. This script validates numerical parity with the original using ONNX Runtime;
it does not claim that a Rockchip compiler or physical NPU has run the graphs.
"""
import argparse
import json
from pathlib import Path
import time

import numpy as np
import onnx
import onnxruntime as ort
from onnx import TensorProto, helper, utils
from piper_tts import PiperVoice


PROMPT = ("за вікном кружляє сніг, а в старому будинку потріскують дрова в каміні. "
          "сьогодні ми розповімо цікаву історію про далеку подорож додому.")


def build(model_path, output, window, context):
    source = onnx.load(model_path)
    graph = source.graph
    upsamplers = [node for node in graph.node if node.op_type == "ConvTranspose"]
    first = upsamplers[0]
    boundary = first.input[0]
    channels = next(tensor.dims[0] for tensor in graph.initializer if tensor.name == first.input[1])
    hop = int(np.prod([next(attr.ints[0] for attr in node.attribute if attr.name == "strides")
                       for node in upsamplers]))
    # Split after the speaker-conditioned pre-convolution and activation. All
    # speaker embeddings stay on the encoder side of the boundary.
    graph.value_info.append(helper.make_tensor_value_info(boundary, TensorProto.FLOAT, [1, channels, "frames"]))
    extractor = utils.Extractor(source)
    encoder = extractor.extract_model([value.name for value in graph.input], [boundary])
    decoder = extractor.extract_model([boundary], [value.name for value in graph.output])
    fixed = onnx.ModelProto()
    fixed.CopyFrom(decoder)
    dim = fixed.graph.input[0].type.tensor_type.shape.dim[2]
    dim.ClearField("dim_param")
    dim.dim_value = window
    # Piper's final Unsqueeze only adapts the tensor for the original API.
    # The streaming decoder consumes flattened PCM, so keep its rank-three
    # waveform output and avoid a layout-only operation on the NPU.
    last = fixed.graph.node[-1]
    if last.op_type == "Unsqueeze" and last.output[0] == fixed.graph.output[0].name:
        waveform = last.input[0]
        del fixed.graph.node[-1]
        fixed.graph.output[0].CopyFrom(helper.make_tensor_value_info(
            waveform, TensorProto.FLOAT, [1, 1, window * hop]))
    prefix = output / model_path.stem
    prefix.mkdir(parents=True, exist_ok=True)
    for model, name in [(encoder, "encoder.onnx"), (decoder, "decoder.onnx"), (fixed, f"decoder-{window}.onnx")]:
        onnx.checker.check_model(model)
        onnx.save(model, prefix / name)

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    voice = PiperVoice.load(model_path)
    ids = voice.phonemes_to_ids(voice.phonemize(PROMPT)[0])
    inputs = {"input": np.asarray([ids], np.int64), "input_lengths": np.asarray([len(ids)], np.int64),
              "scales": np.asarray([0.0, 1.0, 0.0], np.float32)}
    if "sid" in [value.name for value in graph.input]:
        inputs["sid"] = np.asarray([1], np.int64)
    session = lambda path: ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
    baseline = session(model_path).run(None, inputs)[0].reshape(-1)
    start = time.monotonic()
    latent = session(prefix / "encoder.onnx").run(None, inputs)[0]
    encoder_seconds = time.monotonic()-start
    direct = session(prefix / "decoder.onnx").run(None, {boundary: latent})[0].reshape(-1)
    if baseline.shape != direct.shape or not np.allclose(baseline, direct, atol=1e-4, rtol=1e-4):
        raise ValueError(f"{model_path.name}: split graph does not match the baseline")
    if latent.shape[2] < window:
        raise ValueError(f"Test utterance shorter than {window} latent frames")

    static = session(prefix / f"decoder-{window}.onnx")
    stride = window - context * 2
    chunks = []
    first_chunk = None
    started = time.monotonic()
    for s in range(0, latent.shape[2], stride):
        e = min(s + stride, latent.shape[2])
        a = min(max(0, s-context), latent.shape[2]-window)
        block = static.run(None, {boundary: latent[:, :, a:a+window]})[0].reshape(-1)
        chunks.append(block[(s-a)*hop:(e-a)*hop])
        if first_chunk is None:
            first_chunk = time.monotonic()-started
    streamed = np.concatenate(chunks)
    assert streamed.shape == direct.shape
    report = {"voice": model_path.stem, "onnx_opset": source.opset_import[0].version,
              "boundary_name": boundary, "channels": channels, "hop_samples": hop,
              "window_frames": window, "context_frames": context, "stride_frames": stride,
              "test_latent_frames": latent.shape[2], "audio_samples": direct.size,
              "full_vs_split_max_error": float(np.max(np.abs(baseline-direct))),
              "stream_vs_full_max_error": float(np.max(np.abs(streamed-direct))),
              "stream_vs_full_correlation": float(np.corrcoef(streamed,direct)[0,1]),
              "decoder_operators": sorted({node.op_type for node in fixed.graph.node}),
              "encoder_seconds_cpu_including_session_load": encoder_seconds,
              "first_decoder_chunk_seconds_cpu": first_chunk,
              "decoder_device": "desktop ONNX Runtime CPU", "rknn_conversion_tested": False}
    print(json.dumps(report, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=Path(".cache/models/piper-split"))
    parser.add_argument("--window", type=int, default=30)
    parser.add_argument("--context", type=int, default=8)
    parser.add_argument("--report", type=Path, default=Path("results/studio-nano/piper-split-30.json"))
    args = parser.parse_args()
    if not 0 < args.context * 2 < args.window:
        parser.error("context must be positive and smaller than half the window")
    results = [build(model, args.output, args.window, args.context) for model in args.models]
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
