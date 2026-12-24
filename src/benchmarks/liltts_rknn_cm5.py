"""RTF spike for lilTTS on the Orange Pi CM5 (RK3588): ORT CPU baseline vs RKNN NPU vs int8 ORT.

Runs the pinned lilTTS ONNX export (HF skypro1111/liltts, "web" subfolder, rev
b90c3b40bf8aa8c42d68a0ba4537e8d06c985d84) with the production preprocessing
(bot/tts_worker.py liltts-cpu feed: stress_lite lexicon from stress.bin.gz +
phonemize ids/stress, Siren voice, neutral style, speed 1.0, pitch 0/1, 24 kHz)
over the fixed Ukrainian paragraph set from results/direction-benchmark/fixtures/
(war-prologue + explicit-tags joined, 3 repeats each, warm-up first), and writes
results/liltts-rknn/rtf-cm5.json plus a script-generated README.md carrying the
gate decision (openspec liltts-rknn-cm5, task group 1):

  PROCEED only if the ONNX -> RKNN conversion succeeds AND the RKNN median RTF
  is <= 0.5x the ORT-CPU baseline median on the same fixtures; otherwise STOP
  with the exact evidence (unsupported ops or measured numbers).

Stages run as separate processes (one model load at a time: the board has only
~1.6 GB free RAM next to the mova sidecar; stop mova-sidecar before benchmarking
for clean numbers and restart it afterwards):

  compiler venv (quality-lab/liltts/compile312: onnx, onnxsim, rknn-toolkit2):
      inspect    graph ops / input shapes / dynamic axes (+ onnxsim attempt)
      convert    ONNX -> RKNN attempt(s), every error recorded verbatim
      quantize   int8 dynamic-range ORT model (plan B when RKNN fails)
  worker venv (/opt/jetson-tts-worker/.venv: onnxruntime 1.22.1 + rknnlite 2.5.0):
      bench --variant ort-cpu | rknn | int8-ort
  any python:
      report     combine .rtf-work/*.json into rtf-cm5.json + README.md

Usage on the CM5 (from the spike dir holding src/ and results/):

    python src/benchmarks/liltts_rknn_cm5.py inspect  --model-dir /opt/jetson-tts-worker/quality-lab/liltts
    python src/benchmarks/liltts_rknn_cm5.py convert --model-dir /opt/jetson-tts-worker/quality-lab/liltts
    python src/benchmarks/liltts_rknn_cm5.py quantize --model-dir /opt/jetson-tts-worker/quality-lab/liltts
    python src/benchmarks/liltts_rknn_cm5.py bench --variant ort-cpu \
        --model-dir /opt/jetson-tts-worker/quality-lab/liltts \
        --liltts-src /opt/jetson-tts-worker/quality-lab/liltts/liltts-src/src
    python src/benchmarks/liltts_rknn_cm5.py report

Production facts matched (so the integration task can reuse them):
  * frontend: liltts GitHub rev d8733ce1f804728e520334f62e468b21a3ba8883, src/ on
    sys.path; stress_lite.install(gzip.decompress(stress.bin.gz)) then
    phonemize(text) -> .ids / .stress (int64); no digits in the fixtures, so the
    lazy num2words import in liltts.ukrainian.normalize is never triggered.
  * feed (bot/tts_worker.py synthesize, liltts-* engines): tokens/stress int64
    [1, N]; voice int64 [1] = config["voices"].index(voice) (Siren=0, Boyd=1);
    speed float32 [1] = 1.0; pitch_shift 0.0; pitch_range 1.0; style int64 [1]
    (0 = neutral, else config["styles"].index(style)+1); style_strength 1.0;
    style_weights float32 zeros [1, len(styles)+1] = [1, 13].
  * run: session.run(["audio"], feed)[0].reshape(-1); sample_rate 24000
    (config.json); ORT session: intra_op 4 threads, inter_op 1,
    session.intra_op.allow_spinning=0, CPUExecutionProvider.
  * limits: config max_tokens 512 (both fixtures fit one utterance: war-prologue
    451 tokens, explicit-tags-joined 282); the production worker chunks longer
    text at 150 tokens (bot/tts_worker.py chunks -> split_text measure=limit 150).
"""
import argparse
import contextlib
import gzip
import hashlib
import io
import json
import os
import platform
import statistics
import sys
import time
import wave
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

FIXTURES = Path("results/direction-benchmark/fixtures")
SR = 24_000                    # lilTTS output sample rate (config.json sample_rate)
GATE_RATIO = 0.5               # RKNN median RTF must be <= 0.5x the ORT-CPU median
MAX_TOKENS = 512               # config.json max_tokens (fixed-shape conversion axis)
LOG_TAIL = 6000                # verbatim log chars kept per conversion attempt


def paragraphs(fixtures):
    """The fixed reference paragraphs: the war-prologue narration and the
    explicit-tags chapter clips joined, both from the direction benchmark."""
    tags = json.loads((fixtures / "explicit-tags.json").read_text(encoding="utf-8"))
    joined = " ".join(clip["text"] for clip in tags["book"]["chapters"][0]["clips"])
    war = (fixtures / "war-prologue.txt").read_text(encoding="utf-8").strip()
    return [("war-prologue", war), ("explicit-tags-joined", joined)]


def sha256(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def package_versions():
    packages = {}
    for module in ("onnxruntime", "onnx", "onnxsim", "numpy", "rknn-toolkit2",
                   "rknn_toolkit_lite2"):
        try:
            packages[module] = version(module)
        except Exception:
            packages[module] = None
    return packages


def environment():
    env = {"machine": platform.machine(), "cpu_count": os.cpu_count(),
           "python": sys.version.split()[0], "packages": package_versions()}
    try:
        env["governor"] = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor").read_text().strip()
    except Exception:
        env["governor"] = None
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                env["mem_available_mb"] = int(line.split()[1]) // 1024
                break
    except Exception:
        pass
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                env["peak_rss_mb"] = int(line.split()[1]) // 1024
                break
    except Exception:
        pass
    return env


def work_dir(out):
    work = out.parent / ".rtf-work"
    work.mkdir(parents=True, exist_ok=True)
    return work


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# --- inspect ---------------------------------------------------------------------------


def cmd_inspect(args):
    import onnx

    model_path = args.model_dir / "model.onnx"
    model = onnx.load(str(model_path))
    graph = model.graph
    ops = {}
    for node in graph.node:
        ops[node.op_type] = ops.get(node.op_type, 0) + 1

    def dim(value):
        return value.dim_value if value.HasField("dim_value") else value.dim_param

    inputs = [{"name": item.name, "dtype": onnx.TensorProto.DataType.Name(item.type.tensor_type.elem_type),
               "shape": [dim(d) for d in item.type.tensor_type.shape.dim]}
              for item in graph.input]
    outputs = [{"name": item.name, "dtype": onnx.TensorProto.DataType.Name(item.type.tensor_type.elem_type),
                "shape": [dim(d) for d in item.type.tensor_type.shape.dim]}
               for item in graph.output]
    report = {"model": str(model_path), "model_sha256": sha256(model_path),
              "model_bytes": model_path.stat().st_size,
              "ir_version": model.ir_version,
              "opset_imports": [{"domain": item.domain, "version": item.version}
                                for item in model.opset_import],
              "producer": model.producer_name, "producer_version": model.producer_version,
              "nodes": len(graph.node), "initializers": len(graph.initializer),
              "op_counts": dict(sorted(ops.items(), key=lambda kv: -kv[1])),
              "inputs": inputs, "outputs": outputs,
              "dynamic_inputs": [i["name"] for i in inputs
                                 if any(isinstance(d, str) for d in i["shape"])],
              "environment": environment()}
    # onnxsim simplification attempt (quick workaround candidate for conversion).
    simplified = args.model_dir / "model-sim.onnx"
    try:
        import onnxsim
        started = time.monotonic()
        model_sim, ok = onnxsim.simplify(str(model_path))
        report["onnxsim"] = {"ok": bool(ok), "seconds": round(time.monotonic() - started, 2)}
        if ok:
            onnx.save(model_sim, str(simplified))
            report["onnxsim"]["simplified_nodes"] = len(model_sim.graph.node)
            report["onnxsim"]["path"] = str(simplified)
    except Exception as error:
        report["onnxsim"] = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    save_json(work_dir(args.out) / "inspect.json", report)
    print(json.dumps({"nodes": report["nodes"], "ops": report["op_counts"],
                      "dynamic_inputs": report["dynamic_inputs"],
                      "onnxsim": report["onnxsim"]}, ensure_ascii=False))


# --- convert ---------------------------------------------------------------------------


def fixed_input_size_list(inputs, max_tokens):
    """Static shapes for load_onnx: the dynamic token axis pinned to max_tokens;
    speed pinned to [1] (production feeds a scalar speed, shape ['one_or_tokens'])."""
    sizes = []
    for item in inputs:
        shape = []
        for dim in item["shape"]:
            if isinstance(dim, str):
                shape.append(1 if item["name"] == "speed" else max_tokens)
            else:
                shape.append(dim)
        sizes.append(shape)
    return sizes


def attempt_conversion(model_path, inputs, tag, results, max_tokens, use_input_size_list):
    """One load_onnx/build/export attempt; every status and log tail verbatim."""
    from rknn.api import RKNN

    entry = {"tag": tag, "model": str(model_path), "input_size_list": None}
    log = io.StringIO()
    compiler = None
    try:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            compiler = RKNN(verbose=True)
            compiler.config(target_platform="rk3588")
            if use_input_size_list:
                names = [item["name"] for item in inputs]
                sizes = fixed_input_size_list(inputs, max_tokens)
                entry["input_size_list"] = dict(zip(names, sizes))
                status = compiler.load_onnx(model=str(model_path), inputs=names,
                                            input_size_list=sizes)
            else:
                status = compiler.load_onnx(model=str(model_path))
            entry["load_status"] = status
            if status == 0:
                entry["build_status"] = compiler.build(do_quantization=False)
            if entry.get("build_status") == 0:
                output = model_path.with_suffix(".rknn")
                entry["export_status"] = compiler.export_rknn(str(output))
                if entry["export_status"] == 0:
                    entry["rknn_path"] = str(output)
                    entry["rknn_bytes"] = output.stat().st_size
    except Exception as error:
        entry["error"] = f"{type(error).__name__}: {error}"
    finally:
        if compiler is not None:
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                compiler.release()
    entry["log_tail"] = log.getvalue()[-LOG_TAIL:]
    results.append(entry)
    return entry


def cmd_convert(args):
    inspect = load_json(work_dir(args.out) / "inspect.json")
    if inspect is None:
        raise SystemExit("run inspect first (work/inspect.json missing)")
    inputs = inspect["inputs"]
    model_path = args.model_dir / "model.onnx"
    results = []
    # Attempt 1: as-published graph, dynamic shapes (expected to fail on RKNN).
    attempt_conversion(model_path, inputs, "as-published-dynamic", results,
                       args.max_tokens, use_input_size_list=False)
    # Attempt 2: fixed input shapes (token axis pinned to max_tokens).
    attempt_conversion(model_path, inputs, "fixed-shape-%d" % args.max_tokens, results,
                       args.max_tokens, use_input_size_list=True)
    # Attempt 3: onnxsim-simplified graph with fixed shapes, only if it exists.
    simplified = args.model_dir / "model-sim.onnx"
    if simplified.exists():
        attempt_conversion(simplified, inputs, "onnxsim-fixed-shape", results,
                           args.max_tokens, use_input_size_list=True)
    ok = any(entry.get("export_status") == 0 for entry in results)
    report = {"attempts": results, "conversion_ok": ok,
              "rknn_path": next((e["rknn_path"] for e in results if e.get("export_status") == 0), None),
              "environment": environment()}
    save_json(work_dir(args.out) / "convert.json", report)
    print(json.dumps({"conversion_ok": ok,
                      "attempts": [{k: e.get(k) for k in ("tag", "load_status", "build_status",
                                                          "export_status", "error")}
                                   for e in results]}, ensure_ascii=False))


# --- quantize (plan B) -------------------------------------------------------------------


def cmd_quantize(args):
    from onnxruntime.quantization import QuantType, quantize_dynamic

    source = args.model_dir / "model.onnx"
    report = {"source": str(source), "attempts": []}
    # default-ops quantizes Conv too -> ConvInteger, which the production ORT
    # CPU build may not implement; matmul-gemm-only keeps every conv in fp32.
    for tag, filename, kwargs in (
            ("default-ops", "model-int8.onnx", {}),
            ("matmul-gemm-only", "model-int8-matmul.onnx",
             {"op_types_to_quantize": ["MatMul", "Gemm"]})):
        target = args.model_dir / filename
        entry = {"tag": tag, "target": str(target)}
        started = time.monotonic()
        try:
            quantize_dynamic(str(source), str(target), weight_type=QuantType.QInt8, **kwargs)
            entry["ok"] = True
            entry["seconds"] = round(time.monotonic() - started, 2)
            entry["bytes"] = target.stat().st_size
            entry["sha256"] = sha256(target)
        except Exception as error:
            entry["ok"] = False
            entry["error"] = f"{type(error).__name__}: {error}"
        report["attempts"].append(entry)
    report["quantize_ok"] = any(e.get("ok") for e in report["attempts"])
    report["environment"] = environment()
    save_json(work_dir(args.out) / "quantize.json", report)
    print(json.dumps({"quantize_ok": report["quantize_ok"],
                      "attempts": report["attempts"]}, ensure_ascii=False))


# --- bench -------------------------------------------------------------------------------


def production_feed(phonemize, config, text, voice, style, speed):
    """The exact bot/tts_worker.py liltts-* feed for one utterance."""
    import numpy as np

    phones = phonemize(text)
    if len(phones.ids) > config["max_tokens"]:
        raise ValueError(f"{len(phones.ids)} tokens exceed max_tokens {config['max_tokens']}")
    style_id = config["styles"].index(style) + 1 if style != "neutral" else 0
    feed = {
        "tokens": np.asarray([phones.ids], dtype=np.int64),
        "stress": np.asarray([phones.stress], dtype=np.int64),
        "voice": np.asarray([config["voices"].index(voice)], dtype=np.int64),
        "speed": np.asarray([speed], dtype=np.float32),
        "pitch_shift": np.asarray([0.0], dtype=np.float32),
        "pitch_range": np.asarray([1.0], dtype=np.float32),
        "style": np.asarray([style_id], dtype=np.int64),
        "style_strength": np.asarray([1.0], dtype=np.float32),
        "style_weights": np.zeros((1, len(config["styles"]) + 1), dtype=np.float32),
    }
    return feed, len(phones.ids)


def write_wav(path, audio, rate):
    import numpy as np

    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def ort_runner(model_path, threads):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])

    def run(feed):
        audio, durations = session.run(["audio", "durations"], feed)
        return audio, durations

    return run, {"engine": "onnxruntime", "model": str(model_path),
                 "providers": session.get_providers(), "threads": threads}


def rknn_runner(model_path, convert, output_names):
    """rknnlite runner; pads inputs to the converted fixed shape and returns
    (audio, durations) mapped by the graph output order from inspect.json."""
    import numpy as np
    from rknnlite.api import RKNNLite

    runner = RKNNLite(verbose=False)
    if runner.load_rknn(str(model_path)) != 0:
        raise RuntimeError(f"rknnlite cannot load {model_path}")
    if runner.init_runtime() != 0:
        raise RuntimeError("rknnlite init_runtime failed")
    fixed = None
    if convert:
        for entry in convert.get("attempts", []):
            if entry.get("export_status") == 0 and entry.get("input_size_list"):
                fixed = entry["input_size_list"]
                break

    def run(feed):
        inputs = []
        for name in ("tokens", "stress", "voice", "speed", "pitch_shift", "pitch_range",
                     "style", "style_strength", "style_weights"):
            value = np.ascontiguousarray(feed[name])
            if fixed and name in fixed:
                target = fixed[name]
                if value.ndim == 2 and value.shape[1] < target[1]:
                    pad = np.zeros((value.shape[0], target[1] - value.shape[1]), dtype=value.dtype)
                    value = np.concatenate([value, pad], axis=1)
                elif value.ndim == 1 and value.shape[0] < target[0]:
                    pad = np.zeros(target[0] - value.shape[0], dtype=value.dtype)
                    value = np.concatenate([value, pad], axis=0)
            if value.dtype == np.int64:
                value = value.astype(np.int32)  # RKNN has no int64 tensors
            inputs.append(value)
        outputs = runner.inference(inputs=inputs)
        mapped = dict(zip(output_names, outputs))
        return mapped.get("audio"), mapped.get("durations")

    return run, {"engine": "rknnlite", "model": str(model_path),
                 "fixed_input_shape": fixed, "output_names": output_names}


def cmd_bench(args):
    try:
        run_bench(args)
    except Exception as error:
        import traceback
        work = work_dir(args.out)
        save_json(work / f"bench-{args.tag}.json",
                  {"variant": args.variant, "tag": args.tag,
                   "error": f"{type(error).__name__}: {error}",
                   "traceback_tail": traceback.format_exc()[-LOG_TAIL:],
                   "environment": environment()})
        print(json.dumps({"variant": args.variant, "tag": args.tag,
                          "error": f"{type(error).__name__}: {error}"}, ensure_ascii=False))
        raise SystemExit(1)


def run_bench(args):
    import numpy as np

    sys.path.insert(0, str(args.liltts_src))
    from liltts import stress_lite
    from liltts.text import phonemize

    config = json.loads((args.model_dir / "config.json").read_text(encoding="utf-8"))
    stress_lite.install(gzip.decompress((args.model_dir / "stress.bin.gz").read_bytes()))
    rate = config["sample_rate"]
    hop = config.get("hop", 256)
    work = work_dir(args.out)
    convert = load_json(work / "convert.json")
    inspect = load_json(work / "inspect.json")
    output_names = [o["name"] for o in inspect["outputs"]] if inspect else ["audio", "durations"]

    if args.variant == "ort-cpu":
        run, engine = ort_runner(args.model_dir / "model.onnx", args.threads)
    elif args.variant == "int8-ort":
        run, engine = ort_runner(Path(args.int8_model), args.threads)
    else:
        rknn_path = args.rknn_model or (convert or {}).get("rknn_path")
        if not rknn_path:
            raise SystemExit("no converted .rknn (run convert first)")
        run, engine = rknn_runner(Path(rknn_path), convert, output_names)
    engine["variant"] = args.variant
    engine["tag"] = args.tag

    report = {"variant": args.variant, "tag": args.tag, "engine": engine, "voice": args.voice,
              "style": args.style, "speed": args.speed, "sample_rate": rate,
              "threads": args.threads, "repeats": args.repeats,
              "environment": environment(), "paragraphs": []}
    all_rtfs, all_inference_rtfs = [], []
    for name, text in paragraphs(args.fixtures):
        feed, tokens = production_feed(phonemize, config, text, args.voice, args.style, args.speed)

        def synthesize():
            started = time.monotonic()
            feed_now, _ = production_feed(phonemize, config, text, args.voice, args.style, args.speed)
            frontend = time.monotonic() - started
            started_run = time.monotonic()
            audio, durations = run(feed_now)
            wall_run = time.monotonic() - started_run
            audio = np.asarray(audio, dtype=np.float32).reshape(-1)
            raw_samples = int(audio.size)
            # A fixed-shape RKNN export pads the audio output; the durations
            # output (frames per token) gives the real length: sum * hop samples.
            trimmed = False
            if durations is not None:
                real = int(np.asarray(durations, dtype=np.int64).sum()) * hop
                if 0 < real < raw_samples:
                    audio = audio[:real]
                    trimmed = True
            return audio, frontend, wall_run, raw_samples, trimmed

        # Warm-up (unmeasured): first-touch caches, thread pool, NPU context.
        warm, _, _, _, _ = synthesize()
        if not warm.size:
            raise RuntimeError(f"warm-up for {name} produced no audio")
        runs = []
        for repeat in range(args.repeats):
            audio, frontend, wall_run, raw_samples, trimmed = synthesize()
            wall = frontend + wall_run
            seconds = audio.size / rate
            if seconds <= 0:
                raise RuntimeError(f"{name} repeat {repeat} produced no audio")
            runs.append({"repeat": repeat, "wall_seconds": round(wall, 3),
                         "inference_seconds": round(wall_run, 3),
                         "frontend_seconds": round(frontend, 3),
                         "audio_seconds": round(seconds, 3),
                         "audio_samples": int(audio.size),
                         "audio_samples_raw": raw_samples,
                         "padded_output_trimmed": trimmed,
                         "rtf": round(wall / seconds, 3),
                         "inference_rtf": round(wall_run / seconds, 3)})
            all_rtfs.append(runs[-1]["rtf"])
            all_inference_rtfs.append(runs[-1]["inference_rtf"])
        write_wav(args.out.parent / f"{name}-{args.tag}-repeat.wav", audio, rate)
        report["paragraphs"].append({"name": name, "chars": len(text), "tokens": tokens,
                                     "audio_seconds": round(audio.size / rate, 3),
                                     "repeats": runs,
                                     "median_rtf": round(statistics.median(r["rtf"] for r in runs), 3),
                                     "median_inference_rtf": round(
                                         statistics.median(r["inference_rtf"] for r in runs), 3),
                                     "sample_wav": f"{name}-{args.tag}-repeat.wav"})
        save_json(work / f"bench-{args.tag}.json", report)  # checkpoint per paragraph
    report["median_rtf"] = round(statistics.median(all_rtfs), 3)
    report["median_inference_rtf"] = round(statistics.median(all_inference_rtfs), 3)
    report["max_rtf"] = max(all_rtfs)
    report["environment"] = environment()
    save_json(work / f"bench-{args.tag}.json", report)
    print(json.dumps({"variant": args.variant, "tag": args.tag, "median_rtf": report["median_rtf"],
                      "median_inference_rtf": report["median_inference_rtf"]}, ensure_ascii=False))


# --- report ------------------------------------------------------------------------------


def read_wav_samples(path):
    """Mono 16-bit PCM WAV -> list of floats in [-1, 1]."""
    import array
    with wave.open(str(path), "rb") as handle:
        frames = handle.getnframes()
        data = array.array("h")
        data.frombytes(handle.readframes(frames))
    return [sample / 32768.0 for sample in data]


def envelope(samples, frame=240):
    """10 ms RMS envelope at 24 kHz (robust to small misalignment)."""
    import math
    return [math.sqrt(sum(v * v for v in samples[i:i + frame]) / frame)
            for i in range(0, len(samples) - frame, frame)]


def correlation(x, y):
    n = min(len(x), len(y))
    if n == 0:
        return None
    x, y = x[:n], y[:n]
    mx, my = sum(x) / n, sum(y) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(x, y))
    vx = sum((a - mx) ** 2 for a in x)
    vy = sum((b - my) ** 2 for b in y)
    return round(cov / (vx * vy) ** 0.5, 4) if vx * vy > 0 else None


def quality_report(out_dir, benches):
    """Waveform agreement of each variant's sample WAV against the ort-cpu
    reference for the same paragraph (script-generated from the saved WAVs)."""
    import math
    reference = benches.get("ort-cpu")
    if not reference:
        return None
    quality = {}
    for paragraph in reference.get("paragraphs", []):
        name = paragraph["name"]
        ref_path = out_dir / paragraph.get("sample_wav", "")
        if not ref_path.exists():
            continue
        ref = read_wav_samples(ref_path)
        ref_env = envelope(ref)
        ref_peak = max(abs(v) for v in ref) if ref else 0.0
        ref_rms = math.sqrt(sum(v * v for v in ref) / len(ref)) if ref else 0.0
        entry = {"reference": "ort-cpu", "reference_peak": round(ref_peak, 4),
                 "reference_rms": round(ref_rms, 5), "variants": {}}
        for tag, data in benches.items():
            if tag == "ort-cpu":
                continue
            match = next((p for p in data.get("paragraphs", []) if p["name"] == name), None)
            if not match or not (out_dir / match.get("sample_wav", "")).exists():
                continue
            other = read_wav_samples(out_dir / match["sample_wav"])
            peak = max(abs(v) for v in other) if other else 0.0
            rms = math.sqrt(sum(v * v for v in other) / len(other)) if other else 0.0
            entry["variants"][tag] = {
                "sample_correlation": correlation(ref, other),
                "envelope_correlation": correlation(ref_env, envelope(other)),
                "peak": round(peak, 4), "rms": round(rms, 5),
                "peak_ratio_vs_reference": round(peak / ref_peak, 4) if ref_peak else None,
                "audio_seconds": match.get("audio_seconds"),
            }
        quality[name] = entry
    return quality


def cmd_report(args):
    work = work_dir(args.out)
    inspect = load_json(work / "inspect.json")
    convert = load_json(work / "convert.json")
    quantize = load_json(work / "quantize.json")
    benches = {}
    for path in sorted(work.glob("bench-*.json")):
        data = load_json(path)
        if data:
            benches[data.get("tag", path.stem.removeprefix("bench-"))] = data

    ort = benches.get("ort-cpu")
    rknn = benches.get("rknn")
    int8_ok = [data for tag, data in benches.items()
               if tag.startswith("int8") and "median_rtf" in data]
    int8 = int8_ok[0] if int8_ok else None
    conversion_ok = bool(convert and convert.get("conversion_ok"))
    rknn_ran = rknn is not None and "median_rtf" in rknn
    gate_ratio = None
    if ort and "median_rtf" in ort and rknn_ran:
        gate_ratio = round(rknn["median_rtf"] / ort["median_rtf"], 4)
    passed = conversion_ok and rknn_ran and gate_ratio is not None and gate_ratio <= GATE_RATIO
    decision = "PROCEED" if passed else "STOP"
    if not conversion_ok:
        reason = "ONNX -> RKNN conversion failed (see convert attempts: unsupported ops/errors verbatim)"
    elif not rknn_ran:
        reason = "conversion reported ok but the RKNN benchmark did not run"
    elif gate_ratio is None:
        reason = "missing ORT-CPU baseline for the ratio"
    else:
        reason = (f"RKNN median RTF {rknn['median_rtf']} vs ORT-CPU {ort['median_rtf']} "
                  f"(ratio {gate_ratio} vs gate <= {GATE_RATIO})")

    report = {
        "change": "openspec/changes/liltts-rknn-cm5 (task group 1 spike)",
        "gate": {"rule": f"conversion succeeds AND RKNN median RTF <= {GATE_RATIO}x ORT-CPU median",
                 "decision": decision, "reason": reason,
                 "conversion_ok": conversion_ok, "rknn_benchmarked": rknn_ran,
                 "rknn_to_ort_ratio": gate_ratio,
                 "ort_cpu_median_rtf": ort.get("median_rtf") if ort else None,
                 "rknn_median_rtf": rknn.get("median_rtf") if rknn_ran else None,
                 "int8_ort_median_rtf": int8["median_rtf"] if int8 else None},
        "production_preprocessing": {
            "frontend": "liltts GitHub rev d8733ce1f804728e520334f62e468b21a3ba8883 src/ on sys.path; "
                        "stress_lite.install(gzip.decompress(stress.bin.gz)); phonemize(text).ids/.stress",
            "feed": "tokens/stress int64 [1,N]; voice int64 [1] (Siren=0); speed 1.0; pitch_shift 0.0; "
                    "pitch_range 1.0; style int64 [1] (0=neutral); style_strength 1.0; "
                    "style_weights float32 zeros [1,13]",
            "run": "session.run(['audio'], feed)[0].reshape(-1); sample_rate 24000",
            "ort_session": "intra_op 4 threads, inter_op 1, allow_spinning=0, CPUExecutionProvider",
            "limits": "max_tokens 512 (fixtures fit one utterance: 451 + 282 tokens); production "
                      "worker chunks longer text at 150 tokens (bot/tts_worker.py split_text)",
            "source": "bot/tts_worker.py synthesize/chunks + src/benchmarks/benchmark.py load_model",
        },
        "model": {"dir": str(args.model_dir),
                  "model_onnx_sha256": inspect["model_sha256"] if inspect else None,
                  "hf_revision": "b90c3b40bf8aa8c42d68a0ba4537e8d06c985d84 (web subfolder)",
                  "liltts_src_revision": "d8733ce1f804728e520334f62e468b21a3ba8883"},
        "inspection": inspect,
        "conversion": convert,
        "quantization": quantize,
        "quality": quality_report(args.out.parent, benches),
        "variants": {name: {k: data[k] for k in ("variant", "tag", "engine", "voice", "style", "speed",
                                                 "sample_rate", "threads", "median_rtf",
                                                 "median_inference_rtf", "max_rtf", "paragraphs",
                                                 "error", "traceback_tail", "environment") if k in data}
                     for name, data in benches.items()},
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    save_json(args.out, report)
    write_readme(args.out.parent / "README.md", report)
    print(json.dumps(report["gate"], ensure_ascii=False))


def write_readme(path, report):
    gate = report["gate"]
    lines = ["# lilTTS RKNN spike on the CM5 (script-generated)", "",
             f"Decision: **{gate['decision']}** - {gate['reason']}.", "",
             f"Gate rule: {gate['rule']}.", "",
             "| variant | median RTF | median inference RTF | max RTF |",
             "|---|---|---|---|"]
    for name, data in report["variants"].items():
        if "median_rtf" in data:
            lines.append(f"| {name} | {data['median_rtf']} | {data['median_inference_rtf']} | {data['max_rtf']} |")
        else:
            lines.append(f"| {name} | FAILED | - | - |")
    lines += ["", "| variant | paragraph | tokens | audio s | repeats (RTF) | median RTF |",
              "|---|---|---|---|---|---|"]
    for name, data in report["variants"].items():
        for p in data.get("paragraphs", []):
            repeats = ", ".join(str(r["rtf"]) for r in p["repeats"])
            lines.append(f"| {name} | {p['name']} | {p['tokens']} | {p['audio_seconds']} | "
                         f"{repeats} | {p['median_rtf']} |")
    for name, data in report["variants"].items():
        if "error" in data:
            lines += ["", f"## {name} failed", "", f"`{data['error']}`", ""]
    quality = report.get("quality") or {}
    if quality:
        lines += ["", "## Waveform agreement vs the ort-cpu reference (from the sample WAVs)", "",
                  "| paragraph | variant | sample corr | envelope corr | peak | peak ratio |",
                  "|---|---|---|---|---|---|"]
        for name, entry in quality.items():
            for tag, q in entry["variants"].items():
                lines.append(f"| {name} | {tag} | {q['sample_correlation']} | "
                             f"{q['envelope_correlation']} | {q['peak']} | "
                             f"{q['peak_ratio_vs_reference']} |")
    conv = report.get("conversion") or {}
    if conv.get("attempts"):
        lines += ["", "## Conversion attempts (verbatim statuses)", ""]
        for entry in conv["attempts"]:
            lines.append(f"- `{entry['tag']}`: load={entry.get('load_status')} "
                         f"build={entry.get('build_status')} export={entry.get('export_status')}"
                         + (f" error={entry['error']}" if entry.get("error") else ""))
    insp = report.get("inspection") or {}
    if insp.get("op_counts"):
        lines += ["", f"Graph: {insp['nodes']} nodes, opset "
                  f"{[(o['domain'], o['version']) for o in insp['opset_imports']]}, "
                  f"dynamic inputs: {insp['dynamic_inputs']}.",
                  "", "Top ops: " + ", ".join(f"{k} x{v}" for k, v in
                                               list(insp["op_counts"].items())[:12]) + "."]
    lines += ["", "Production preprocessing matched: " + report["production_preprocessing"]["feed"],
              "", "Evidence: rtf-cm5.json, .rtf-work/*.json (inspect/convert/quantize/bench), "
                  "sample WAVs next to this file. Generated by src/benchmarks/liltts_rknn_cm5.py; "
                  "not hand-edited.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


# --- main --------------------------------------------------------------------------------


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--fixtures", type=Path, default=FIXTURES,
                        help="fixture directory (default: repo results/direction-benchmark/fixtures)")
    common.add_argument("--out", type=Path, default=Path("results/liltts-rknn/rtf-cm5.json"))
    common.add_argument("--model-dir", type=Path,
                        default=Path("/opt/jetson-tts-worker/quality-lab/liltts"),
                        help="staged model dir (model.onnx, config.json, stress.bin.gz)")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)

    for stage in ("inspect", "convert", "quantize"):
        sub.add_parser(stage, parents=[common]).set_defaults(stage=stage)

    bench = sub.add_parser("bench", parents=[common])
    bench.add_argument("--variant", required=True, choices=("ort-cpu", "rknn", "int8-ort"))
    bench.add_argument("--tag", default=None,
                       help="evidence tag (default: the variant name); work file bench-<tag>.json")
    bench.add_argument("--liltts-src", type=Path,
                       default=Path("/opt/jetson-tts-worker/quality-lab/liltts/liltts-src/src"))
    bench.add_argument("--rknn-model", default=None, help="explicit .rknn path (default: from convert.json)")
    bench.add_argument("--int8-model", default=None,
                       help="explicit int8 ONNX path (default: <model-dir>/model-int8.onnx)")
    bench.add_argument("--threads", type=int, default=4)
    bench.add_argument("--repeats", type=int, default=3)
    bench.add_argument("--voice", default="Siren")
    bench.add_argument("--style", default="neutral")
    bench.add_argument("--speed", type=float, default=1.0)
    bench.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    bench.set_defaults(stage="bench")

    convert = sub.choices["convert"]
    convert.add_argument("--max-tokens", type=int, default=MAX_TOKENS)

    sub.add_parser("report", parents=[common]).set_defaults(stage="report")

    args = parser.parse_args()
    if args.stage == "bench":
        if args.tag is None:
            args.tag = args.variant
        if args.int8_model is None:
            args.int8_model = str(args.model_dir / "model-int8.onnx")
    if args.stage == "inspect":
        cmd_inspect(args)
    elif args.stage == "convert":
        cmd_convert(args)
    elif args.stage == "quantize":
        cmd_quantize(args)
    elif args.stage == "bench":
        cmd_bench(args)
    else:
        cmd_report(args)


if __name__ == "__main__":
    main()
