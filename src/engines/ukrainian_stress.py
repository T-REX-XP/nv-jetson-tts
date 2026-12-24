"""Shared Ukrainian stress front-end for the TTS engines.

Pipeline: an optional verbalizer stage (numbers/dates/times/currency -> words,
lilnormalizer-uk ONNX, sentence-batched with a per-sentence cache) runs first so
the stress chain sees words, not digits; then the stress priority chain (highest
first): explicit/author overrides, context-aware neural tagging (lilstressor-uk
ONNX), dictionary fill (ukrainian-word-stress or a liltts lexicon), optional
naholos hybrid tagger. Every word gets at most one stress mark; engines adapt
the mark character (U+0301 for Supertonic, U+00B4 for the Holos/liltts IPA
pipeline).

Environment (all optional):
  TTS_VERBALIZER=auto|off verbalizer stage; default auto = active when the model
                          files exist (src/prepare/prepare.py lilnormalizer);
                          any failure logs once and the text passes through
  TTS_LILNORMALIZER_DIR=… verbalizer model directory override
                          (default <repo>/.cache/models/lilnormalizer-uk)
  TTS_STRESS_NEURAL=1     enable the neural tagger (needs the ONNX model, see
                          src/prepare/prepare.py lilstressor)
  TTS_LILSTRESSOR_DIR=…   model directory override (default <repo>/.cache/models/lilstressor-uk)
  TTS_STRESS_OVERRIDES=…  per-book JSON {word: marked-form} overrides
  TTS_STRESS_NAHOLOS=…    naholos mode (hybrid/model/dictionary); needs the
                          optional heavy `naholos` package (torch) — offline use

Runtime tuning (openspec engine-tuning-ui): a request may carry a `tuning`
object (neural_stress / dictionary_stress / verbalizer / part_pause_ms).
normalize_tuning() validates it tolerantly, UkrainianFrontEnd.from_tuning()
applies it over the env-derived stages, and FrontendCache keys front-end
builds by the normalized config. Unset keys preserve the env behavior above.
"""
import json
import math
import os
import re
import sys
import time
import unicodedata
from collections import OrderedDict
from pathlib import Path

ACUTE = "́"  # combining acute, emitted after the stressed vowel
ACUTE_ACCENT = "´"  # U+00B4, used by the liltts/Holos pipeline
MODIFIER_PRIME = "ˈ"  # U+02C8
MARKS = ACUTE + ACUTE_ACCENT + MODIFIER_PRIME
WORD = re.compile(r"[А-Яа-яІіЇїЄєҐґ́´ˈ]+(?:['’ʼ`-][А-Яа-яІіЇїЄєҐґ́´ˈ]+)*")


def repo_root():
    return Path(__file__).resolve().parents[2]


def strip_marks(word):
    for mark in MARKS:
        word = word.replace(mark, "")
    return word


def mark_positions(marked):
    """Plain-character offsets after which a mark follows in `marked`."""
    positions, plain = [], 0
    for character in marked:
        if character in MARKS:
            positions.append(plain)
        else:
            plain += 1
    return positions


def apply_marks(word, positions, mark=ACUTE):
    for position in sorted(set(positions), reverse=True):
        word = word[:position] + mark + word[position:]
    return word


def normalize_marks(marked):
    return marked.replace(ACUTE_ACCENT, ACUTE).replace(MODIFIER_PRIME, ACUTE)


def load_overrides(path):
    """{word: marked-form} JSON; accepts any mark character, validates spelling."""
    path = Path(path)
    if not path.is_file():
        return {}
    overrides = {}
    for word, marked in json.loads(path.read_text(encoding="utf-8")).items():
        marked = normalize_marks(marked)
        if strip_marks(marked).casefold() != strip_marks(word).casefold() or ACUTE not in marked:
            raise ValueError(f"Invalid stress override for {word}")
        overrides[strip_marks(word).casefold()] = marked
    return overrides


def implicit_overrides(text):
    """Author-placed marks in the source text become top-priority overrides."""
    found = {}
    for match in WORD.finditer(text):
        word = match.group()
        if any(mark in word for mark in MARKS):
            marked = normalize_marks(word)
            plain = strip_marks(marked)
            if ACUTE in marked and plain.casefold() not in found:
                found[plain.casefold()] = marked
    return found


def neural_model_dir():
    configured = os.environ.get("TTS_LILSTRESSOR_DIR", "").strip()
    if configured:
        return Path(configured)
    cache = repo_root() / ".cache" / "models" / "lilstressor-uk"
    return cache if (cache / "model.onnx").is_file() else None


def neural_enabled():
    return os.environ.get("TTS_STRESS_NEURAL", "").strip().lower() not in ("", "0", "off", "false", "no")


class NeuralStress:
    """Context-aware sentence-level stress via lilstressor-uk (ONNX Runtime, CPU)."""

    def __init__(self, model_dir=None, threads=1):
        from lilstressor import OnnxStressor  # pip: lilstressor-uk (MIT code)
        model_dir = Path(model_dir) if model_dir else neural_model_dir()
        if model_dir is None or not (model_dir / "model.onnx").is_file():
            raise FileNotFoundError(
                "lilstressor-uk model.onnx missing; run: python src/prepare/prepare.py lilstressor")
        self.stressor = OnnxStressor.from_pretrained(str(model_dir), threads=threads)

    def annotate(self, text, mark=ACUTE):
        return self.stressor.stress_text(text, mark=mark)

    def analyze(self, text, mark=ACUTE):
        return self.stressor.analyze(text, mark=mark)


def _load_neural(threads=1):
    """NeuralStress or None; a load failure logs once to stderr and fails open
    (stderr, never stdout: the bridge worker's stdout is the JSON protocol
    channel — bot/src/worker.rs pipes it line-by-line)."""
    try:
        return NeuralStress(threads=threads)
    except Exception as error:
        print(f"Neural stress unavailable: {error}", file=sys.stderr, flush=True)
        return None


def build_neural_from_env(threads=1):
    """NeuralStress when TTS_STRESS_NEURAL is on and the model loads, else None."""
    if not neural_enabled():
        return None
    return _load_neural(threads=threads)


# --- Verbalizer stage: lilnormalizer-uk (numbers/dates/times/currency -> words) ---

SENTENCE = re.compile(r"(?<=[.!?…])\s+|\n+")
# Sentences without these pass through untouched (plain prose and author-placed
# stress marks stay byte-identical; the model never sees what it cannot corrupt).
VERBALIZABLE = re.compile(r"[0-9₴$€£№%‰°℃]")
_TAG_O, _TAG_B, _TAG_I, _TAG_E, _TAG_S = 0, 1, 2, 3, 4
_SENT_CUT = re.compile(r"[.!?…]+[\"»)\]]*\s+")


def verbalizer_model_dir():
    configured = os.environ.get("TTS_LILNORMALIZER_DIR", "").strip()
    if configured:
        return Path(configured)
    cache = repo_root() / ".cache" / "models" / "lilnormalizer-uk"
    return cache if (cache / "encoder.onnx").is_file() else None


def verbalizer_enabled():
    return os.environ.get("TTS_VERBALIZER", "").strip().lower() not in ("off", "0", "false", "no")


_verbalizer_warned = False


def warn_verbalizer_once(message):
    global _verbalizer_warned
    if not _verbalizer_warned:
        _verbalizer_warned = True
        print(f"Verbalizer pass-through: {message}", file=sys.stderr, flush=True)


def _load_verbalizer(threads=1):
    """Verbalizer or None; a load failure logs to stderr and fails open."""
    try:
        return Verbalizer(threads=threads)
    except Exception as error:
        print(f"Verbalizer unavailable: {error}", file=sys.stderr, flush=True)
        return None


def build_verbalizer_from_env(threads=1):
    """Verbalizer when TTS_VERBALIZER is not off and the model loads, else None."""
    if not verbalizer_enabled():
        return None
    return _load_verbalizer(threads=threads)


def sentence_pieces(text):
    """[(chunk, is_sentence)] covering text exactly; each separator rides with
    the sentence it follows, so joining the chunks reproduces the text."""
    pieces, pos = [], 0
    for match in SENTENCE.finditer(text):
        if match.start() > pos:
            pieces.append((text[pos:match.start()], True))
        pieces.append((text[match.start():match.end()], False))
        pos = match.end()
    if pos < len(text):
        pieces.append((text[pos:], True))
    return pieces


class _Vocab:
    """Char vocabulary with UTF-8 byte fallback, from the model's onnx/config.json."""

    def __init__(self, config):
        specials = config["specials"]
        self.bos, self.eos = specials["BOS"], specials["EOS"]
        self.byte0, self.first = specials["BYTE0"], specials["FIRST_CHAR"]
        self.chars = list(config["vocab_chars"])
        self.char_to_id = {char: self.first + index for index, char in enumerate(self.chars)}

    def encode(self, text):
        """Token ids and, per token, the index of its source character."""
        ids, offs = [], []
        for k, char in enumerate(text):
            token = self.char_to_id.get(char)
            if token is None:  # unseen code points encode losslessly as UTF-8 bytes
                ids.extend(self.byte0 + b for b in char.encode("utf-8"))
                offs.extend([k] * len(char.encode("utf-8")))
            else:
                ids.append(token)
                offs.append(k)
        return ids, offs

    def decode(self, ids):
        out, buf = [], bytearray()
        for i in ids:
            if i == self.eos:
                break
            if self.byte0 <= i < self.first:
                buf.append(i - self.byte0)
                continue
            if buf:
                out.append(buf.decode("utf-8", errors="replace"))
                buf = bytearray()
            if i >= self.first:
                out.append(self.chars[i - self.first])
        if buf:
            out.append(buf.decode("utf-8", errors="replace"))
        return "".join(out)


def _spans_from_tags(tags):
    """Spans of a (legal) BIOES tag list; an illegal run is cut at the break."""
    spans, start = [], None
    for k, tag in enumerate(tags):
        if tag == _TAG_S:
            spans.append((k, k + 1))
            start = None
        elif tag == _TAG_B:
            start = k
        elif tag == _TAG_E and start is not None:
            spans.append((start, k + 1))
            start = None
        elif tag == _TAG_O:
            start = None
    return spans


def _plan_windows(text, max_len, overlap):
    """Windows of <= max_len chars whose cores partition the text (upstream
    lilnormalizer windowing.py): whole sentences pack into a core, with half the
    overlap of context on each side."""
    n = len(text)
    if n <= max_len:
        return [(0, n, 0, n)]
    cuts = sorted({0, n, *(match.end() for match in _SENT_CUT.finditer(text))})
    windows, a, half = [], 0, overlap // 2
    while a < n:
        fits = [c for c in cuts if a < c <= a + max_len - overlap]
        if fits:
            b = max(fits)
            windows.append((max(0, a - half), min(n, b + half), a, b))
            a = b
            continue
        b = min(c for c in cuts if c > a)  # one sentence longer than max_len
        pos, lo = a, a
        while True:
            end = min(pos + max_len, b)
            hi = b if end == b else end - overlap // 2
            windows.append((pos, end, lo, hi))
            if end == b:
                break
            nxt = end - overlap
            for k in range(nxt, min(nxt + half, hi)):
                if text[k].isspace():
                    nxt = k + 1
                    break
            pos, lo = nxt, hi
        a = b
    return windows


def _merge_spans(spans):
    """Sort by start and drop any span overlapping an earlier kept one."""
    out = []
    for span in sorted(spans):
        if out and span[0] < out[-1][1]:
            continue
        out.append(span)
    return out


def _splice(text, spans):
    """Replace non-overlapping [start, end) spans by their replacement, right to left."""
    for start, end, replacement in sorted(spans, key=lambda span: span[0], reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


class Verbalizer:
    """Sentence-level verbalization via lilnormalizer-uk (ONNX Runtime, CPU).

    Runs the model's three KV-cached FP32 graphs (encoder -> span planner ->
    single-step decoder loop); sentences repeat in books, so verbalized
    sentences are kept in a bounded LRU cache. Also usable standalone:
    Verbalizer()(text) or normalize_batch([...])."""

    CACHE_SIZE = 1024

    def __init__(self, model_dir=None, threads=1):
        import numpy as np
        import onnxruntime as ort
        self.np = np
        model_dir = Path(model_dir) if model_dir else verbalizer_model_dir()
        if model_dir is None or not (model_dir / "encoder.onnx").is_file():
            raise FileNotFoundError(
                "lilnormalizer-uk ONNX files missing; run: python src/prepare/prepare.py lilnormalizer")
        self.config = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
        self.vocab = _Vocab(self.config)
        self.trans = np.asarray(self.config["crf"]["trans"], dtype=np.float32)
        self.crf_start = np.asarray(self.config["crf"]["start"], dtype=np.float32)
        self.crf_end = np.asarray(self.config["crf"]["end"], dtype=np.float32)
        self.ctx = int(self.config["ctx"])
        self.max_len = int(self.config.get("max_len", 320))
        self.overlap = int(self.config.get("overlap", 64))
        self.max_decode = int(self.config["max_decode"])
        self.d = int(self.config["d"])
        self.heads = int(self.config["heads"])
        self.dh = int(self.config["dh"])
        self.dec_layers = int(self.config["dec_layers"])
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        self.encoder = ort.InferenceSession(str(model_dir / "encoder.onnx"), options, providers=providers)
        self.planner = ort.InferenceSession(str(model_dir / "spans.onnx"), options, providers=providers)
        self.decoder = ort.InferenceSession(str(model_dir / "decoder_step.onnx"), options, providers=providers)
        self.cache = OrderedDict()  # sentence -> verbalized sentence (LRU)

    def normalize_batch(self, texts):
        """Batch entry (the model card's pattern): sentences in, verbalized out."""
        return [self.normalize(text) for text in texts]

    def normalize(self, text):
        """Verbalize one text; spans are detected per window, then decoded in parallel."""
        if not text:
            return text
        np = self.np
        replaced = []
        for start, end, core_lo, core_hi in _plan_windows(text, self.max_len, self.overlap):
            chunk = text[start:end]
            ids, offs = self.vocab.encode(chunk)
            if not ids:
                continue
            ids_arr = np.asarray([ids], dtype=np.int64)
            mask = np.ones_like(ids_arr, dtype=bool)
            hidden, emissions = self.encoder.run(None, {"ids": ids_arr, "mask": mask})
            sb, ss, se, meta = [], [], [], []
            for ts, te in _spans_from_tags(self._viterbi(emissions[0], len(ids))):
                cs = offs[ts] + start
                ce = min(offs[te - 1] + 1, len(chunk)) + start
                if core_lo <= cs < core_hi:  # keep each span in exactly one window
                    sb.append(0)
                    ss.append(ts)
                    se.append(te)
                    meta.append((cs, ce))
            if not sb:
                continue
            replaced.extend(self._decode_spans(hidden, mask, sb, ss, se, meta, len(ids)))
        return _splice(text, replaced)

    def _viterbi(self, emissions, length):
        """CRF Viterbi over the BIOES emissions of one window."""
        np = self.np
        n = self.trans.shape[0]
        score = self.crf_start + emissions[0]
        back = []
        for t in range(1, length):
            cand = score[:, None] + self.trans
            bp = cand.argmax(axis=0)
            score = cand[bp, np.arange(n)] + emissions[t]
            back.append(bp)
        score = score + self.crf_end
        tag = int(score.argmax())
        path = [tag]
        for t in range(length - 2, -1, -1):
            tag = int(back[t][tag])
            path.append(tag)
        return path[::-1]

    def _decode_spans(self, hidden, mask, sb, ss, se, meta, length):
        """Autoregressive decode of every span of a window, batched with a shared KV cache."""
        np = self.np
        count = len(sb)
        win_w = max(min(length, e + self.ctx) - max(0, s - self.ctx) for s, e in zip(ss, se))
        out = self.planner.run(None, {
            "hidden": hidden, "mask": mask,
            "sb": np.asarray(sb, dtype=np.int64), "ss": np.asarray(ss, dtype=np.int64),
            "se": np.asarray(se, dtype=np.int64), "win_w": np.asarray([win_w], dtype=np.int64)})
        prefix, mem_mask, cross_k, cross_v = out[6], out[7], out[8], out[9]
        zeros_vec = np.zeros((count, self.d), dtype=np.float32)
        zeros_tok = np.zeros((count,), dtype=np.int64)
        bos_tok = np.full((count,), self.vocab.bos, dtype=np.int64)
        # pos 0 and 1 condition on the planner's prefix; pos 2 feeds BOS.
        _, key, value = self.decoder.run(None, {
            "tok_id": zeros_tok, "prefix_vec": prefix[:, 0, :],
            "use_prefix": np.asarray([True], dtype=bool), "pos": np.asarray([0], dtype=np.int64),
            "past_k": np.zeros((self.dec_layers, count, self.heads, 1, self.dh), dtype=np.float32),
            "past_v": np.zeros((self.dec_layers, count, self.heads, 1, self.dh), dtype=np.float32),
            "past_valid": np.asarray([False], dtype=bool),
            "cross_k": cross_k, "cross_v": cross_v, "mem_mask": mem_mask})
        _, key1, value1 = self.decoder.run(None, {
            "tok_id": zeros_tok, "prefix_vec": prefix[:, 1, :],
            "use_prefix": np.asarray([True], dtype=bool), "pos": np.asarray([1], dtype=np.int64),
            "past_k": key, "past_v": value, "past_valid": np.asarray([True], dtype=bool),
            "cross_k": cross_k, "cross_v": cross_v, "mem_mask": mem_mask})
        past_k = np.concatenate([key, key1], axis=3)
        past_v = np.concatenate([value, value1], axis=3)
        logits, key2, value2 = self.decoder.run(None, {
            "tok_id": bos_tok, "prefix_vec": zeros_vec,
            "use_prefix": np.asarray([False], dtype=bool), "pos": np.asarray([2], dtype=np.int64),
            "past_k": past_k, "past_v": past_v, "past_valid": np.ones((2,), dtype=bool),
            "cross_k": cross_k, "cross_v": cross_v, "mem_mask": mem_mask})
        past_k = np.concatenate([past_k, key2], axis=3)
        past_v = np.concatenate([past_v, value2], axis=3)
        max_lens = [min(16 * (e - s) + 32, self.max_decode) for s, e in zip(ss, se)]
        active = list(range(count))
        outputs = [[] for _ in range(count)]
        pos, step = 3, 0
        while active:
            tokens = logits.argmax(axis=-1)
            keep, next_tokens = [], []
            for j, index in enumerate(active):
                token = self.vocab.eos if step >= max_lens[index] else int(tokens[j])
                if token == self.vocab.eos:
                    continue
                outputs[index].append(token)
                keep.append(j)
                next_tokens.append(token)
            if not keep:
                break
            if len(keep) < len(active):  # finished spans leave the batch
                idx = np.asarray(keep, dtype=np.int64)
                past_k, past_v = past_k[:, idx], past_v[:, idx]
                cross_k, cross_v, mem_mask = cross_k[:, idx], cross_v[:, idx], mem_mask[idx]
                active = [active[j] for j in keep]
            logits, step_k, step_v = self.decoder.run(None, {
                "tok_id": np.asarray(next_tokens, dtype=np.int64),
                "prefix_vec": np.zeros((len(active), self.d), dtype=np.float32),
                "use_prefix": np.asarray([False], dtype=bool), "pos": np.asarray([pos], dtype=np.int64),
                "past_k": past_k, "past_v": past_v,
                "past_valid": np.ones((past_k.shape[3],), dtype=bool),
                "cross_k": cross_k, "cross_v": cross_v, "mem_mask": mem_mask})
            past_k = np.concatenate([past_k, step_k], axis=3)
            past_v = np.concatenate([past_v, step_v], axis=3)
            pos += 1
            step += 1
        return [(start, end, self.vocab.decode(seq)) for (start, end), seq in zip(meta, outputs)]

    def __call__(self, text):
        """Verbalize the sentences that contain numbers/currency; rest passes through."""
        pieces, groups = [], OrderedDict()
        for chunk, is_sentence in sentence_pieces(text):
            if is_sentence and VERBALIZABLE.search(chunk):
                cached = self.cache.get(chunk)
                if cached is not None:
                    self.cache.move_to_end(chunk)
                    pieces.append(cached)
                    continue
                groups.setdefault(chunk, []).append(len(pieces))
                pieces.append(chunk)  # placeholder until the batch returns
            else:
                pieces.append(chunk)
        if groups:
            for chunk, verbalized in zip(groups, self.normalize_batch(list(groups))):
                if not verbalized.strip():
                    verbalized = chunk  # empty/garbage output: keep the original sentence
                self.cache[chunk] = verbalized
                self.cache.move_to_end(chunk)
                while len(self.cache) > self.CACHE_SIZE:
                    self.cache.popitem(last=False)
                for position in groups[chunk]:
                    pieces[position] = verbalized
        return "".join(pieces)


# --- Runtime tuning (openspec engine-tuning-ui 2.1) ---

#: Boolean tuning keys a request may carry. The coordinator validates strictly
#: against its capabilities map; workers normalize tolerantly.
BOOL_TUNING_KEYS = ("neural_stress", "dictionary_stress", "verbalizer")


def normalize_tuning(tuning):
    """Normalized tuning config for one request.

    Returns a dict carrying only the recognized keys with type-checked values;
    unknown keys and invalid values are dropped (workers stay fail-open — the
    coordinator rejects them at PUT time). Unset keys stay absent so the
    env-derived behavior is preserved. `part_pause_ms` must be a finite,
    non-negative number (a JSON boolean is not a number here).
    """
    if not isinstance(tuning, dict):
        return {}
    normalized = {}
    for key in BOOL_TUNING_KEYS:
        value = tuning.get(key)
        if isinstance(value, bool):
            normalized[key] = value
    pause = tuning.get("part_pause_ms")
    if (isinstance(pause, (int, float)) and not isinstance(pause, bool)
            and math.isfinite(pause) and pause >= 0):
        normalized["part_pause_ms"] = float(pause)
    return normalized


class UkrainianFrontEnd:
    """Verbalizer + override > neural > dictionary > naholos chain with per-word attribution."""

    def __init__(self, mark=ACUTE, overrides=None, overrides_path=None, neural=None,
                 dictionary=None, naholos_mode=None, verbalizer=None, threads=1):
        self.mark = mark
        self.overrides = dict(overrides or {})
        if overrides_path:
            self.overrides.update(load_overrides(overrides_path))
        self.neural = neural
        self.verbalizer = verbalizer
        self.dictionary = dictionary  # callable(word) -> ACUTE-marked or unchanged word
        self.naholos = None
        if naholos_mode:
            from naholos import Naholos  # optional heavy dependency (torch), offline use
            self.naholos = Naholos(mode=naholos_mode)
        self.stats = {}

    @classmethod
    def from_env(cls, mark=ACUTE, dictionary=None, threads=1):
        overrides_path = os.environ.get("TTS_STRESS_OVERRIDES", "").strip() or None
        naholos_mode = os.environ.get("TTS_STRESS_NAHOLOS", "").strip().lower() or None
        return cls(mark=mark, overrides_path=overrides_path,
                   neural=build_neural_from_env(threads=threads),
                   verbalizer=build_verbalizer_from_env(threads=threads),
                   dictionary=dictionary, naholos_mode=naholos_mode)

    @classmethod
    def from_tuning(cls, mark=ACUTE, dictionary=None, tuning=None, threads=1):
        """from_env with per-request tuning overrides (openspec engine-tuning-ui 2.1).

        Unset keys keep the env-derived stages exactly like from_env; a set key
        forces its stage on (fail-open, like the env builders) or off. The
        override/naholos env settings are untouched. `dictionary_stress=False`
        drops the dictionary stage; `part_pause_ms` is not a front-end stage —
        the caller applies it at assembly time.
        """
        tuning = normalize_tuning(tuning)
        overrides_path = os.environ.get("TTS_STRESS_OVERRIDES", "").strip() or None
        naholos_mode = os.environ.get("TTS_STRESS_NAHOLOS", "").strip().lower() or None
        if "neural_stress" in tuning:
            neural = _load_neural(threads=threads) if tuning["neural_stress"] else None
        else:
            neural = build_neural_from_env(threads=threads)
        if "verbalizer" in tuning:
            verbalizer = _load_verbalizer(threads=threads) if tuning["verbalizer"] else None
        else:
            verbalizer = build_verbalizer_from_env(threads=threads)
        if not tuning.get("dictionary_stress", True):
            dictionary = None
        return cls(mark=mark, overrides_path=overrides_path, neural=neural,
                   verbalizer=verbalizer, dictionary=dictionary, naholos_mode=naholos_mode)

    def __call__(self, text):
        """Drop-in alias so the front-end replaces callable stress providers."""
        return self.annotate(text)

    def verbalize(self, text):
        """Verbalizer stage: numbers/dates/times/currency -> words, before stress.

        Fail-open by contract: any stage failure logs once and the text passes
        through unchanged, so synthesis never fails because of verbalization.
        """
        if self.verbalizer is None:
            return text
        try:
            return self.verbalizer(text)
        except Exception as error:
            warn_verbalizer_once(f"{type(error).__name__}: {error}")
            return text

    def annotate(self, text):
        started = time.perf_counter()
        text = unicodedata.normalize("NFC", text)
        verbalizer_ms = 0.0
        if self.verbalizer is not None:
            tick = time.perf_counter()
            text = self.verbalize(text)
            verbalizer_ms = (time.perf_counter() - tick) * 1000
        # Author-placed marks are occurrence-level overrides (heteronyms like
        # за́мок/замо́к may need different stress per occurrence), so target them
        # by (word form, occurrence index) instead of applying them globally.
        targets, seen = {}, {}
        for match in WORD.finditer(text):
            word = match.group()
            key = strip_marks(word).casefold()
            seen[key] = seen.get(key, 0) + 1
            if any(mark in word for mark in MARKS):
                targets[(key, seen[key])] = normalize_marks(word)
        counts = {"override": 0, "neural": 0, "dictionary": 0, "naholos": 0, "unmarked": 0}
        unmarked = []
        neural_ms = 0.0
        if self.neural is not None:
            tick = time.perf_counter()
            text = self.neural.annotate(text, mark=self.mark)
            neural_ms = (time.perf_counter() - tick) * 1000
        seen = {}

        def fill(match):
            word = match.group()
            plain = strip_marks(word)
            key = plain.casefold()
            seen[key] = seen.get(key, 0) + 1
            marked = targets.get((key, seen[key])) or self.overrides.get(key)
            if marked is not None:
                counts["override"] += 1
                return apply_marks(plain, mark_positions(marked), self.mark)
            if any(mark in word for mark in MARKS):
                counts["neural"] += 1
                return word
            if self.dictionary is not None:
                filled = normalize_marks(self.dictionary(plain))
                if ACUTE in filled:
                    counts["dictionary"] += 1
                    return filled if self.mark == ACUTE else filled.replace(ACUTE, self.mark)
            if self.naholos is not None:
                filled = self.naholos(plain)
                if ACUTE in filled:
                    counts["naholos"] += 1
                    return filled if self.mark == ACUTE else filled.replace(ACUTE, self.mark)
            counts["unmarked"] += 1
            if len(unmarked) < 25:
                unmarked.append(plain)
            return word

        result = WORD.sub(fill, text)
        total_ms = (time.perf_counter() - started) * 1000
        self.stats = {"words": sum(counts.values()), "counts": counts, "verbalizer_ms": round(verbalizer_ms, 2),
                      "neural_ms": round(neural_ms, 2), "total_ms": round(total_ms, 2), "unmarked_sample": unmarked}
        return result


class FrontendCache:
    """Config-keyed cache of front-end builds (openspec engine-tuning-ui 2.1).

    Keyed by the normalized tuning config; the empty config is the env-derived
    default. Bounded: past `limit` distinct configs the least-recently-used
    build is evicted, so a handful of admin configs cannot pin several ONNX
    sessions in the worker's RAM.
    """

    def __init__(self, builder, limit=4):
        self.builder = builder
        self.limit = max(1, int(limit))
        self._entries = OrderedDict()  # cache key -> frontend

    @staticmethod
    def key(tuning):
        return json.dumps(normalize_tuning(tuning), sort_keys=True)

    def get(self, tuning):
        """The frontend for `tuning`, built on the first miss of its config."""
        key = self.key(tuning)
        frontend = self._entries.get(key)
        if frontend is None:
            frontend = self.builder(normalize_tuning(tuning))
            self._entries[key] = frontend
            while len(self._entries) > self.limit:
                self._entries.popitem(last=False)
        self._entries.move_to_end(key)
        return frontend


def build_liltts_frontend(dictionary, threads=1):
    """UkrainianFrontEnd wired for the lilTTS bridge (bot/tts_worker.py liltts-* engines).

    Mark convention: MODIFIER_PRIME (U+02C8, ``ˈ``) after the stressed vowel — the pinned
    reference's own convention (liltts/ukrainian.py:23 ``STRESS = "ˈ"``). The reference
    phonemize() accepts it directly: normalize() maps author marks U+0301/U+00B4/U+02C8 to
    ``ˈ`` after the vowel (ukrainian.py:196-216) and stress_text() keeps given marks while
    filling unmarked words from the dictionary (ukrainian.py:276-287), so marks placed here
    survive into the model's stress ids and override the dictionary first-reading.

    `dictionary` is called per word and must return the word with an ACUTE mark or
    unchanged (e.g. ``stress_lite.DictionaryStress(lexicon, stress_symbol=ACUTE)``); it
    stays the fallback while the neural tagger (TTS_STRESS_NEURAL=1) fills heteronyms and
    out-of-dictionary words, and author marks keep top priority. Environment is read by
    UkrainianFrontEnd.from_env (TTS_STRESS_NEURAL, TTS_VERBALIZER, TTS_STRESS_OVERRIDES,
    TTS_STRESS_NAHOLOS, …); every stage is fail-open, so a missing model never breaks
    synthesis — the dictionary remains the floor.
    """
    return UkrainianFrontEnd.from_env(mark=MODIFIER_PRIME, dictionary=dictionary, threads=threads)
