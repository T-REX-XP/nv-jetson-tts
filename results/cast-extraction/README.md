# Cast extraction evidence

- `full-book-mistral.json` — Mistral cast extraction over the Фарбований Лис
  full-book sample (`results/full-book/source.txt`): first chapter + up to 2
  dialogue-dense chapters, 24k character cap, provider `mistral`
  (`meta.model` records the model), 8 characters, `degraded: false`.

Reproduce (never hand-edit these files):

```bash
set -a; . ./.env.mistral; set +a
PYTHONPATH=. python - <<'PY'
import json
from pathlib import Path
from src.books.cast_extraction import extract_cast, sample_chapters

lines = [line.strip() for line in
         Path("results/full-book/source.txt").read_text(encoding="utf-8").splitlines()
         if line.strip()]
chapters = [{"id": f"p{i}", "clips": [{"id": f"{i}-{j}", "text": t}
                                      for j, t in enumerate(lines[i:i+8])]}
            for i in range(0, len(lines), 8)]
sample, digest = sample_chapters(chapters)
rows, meta = extract_cast(sample, "mistral")
meta["sample_hash"] = digest
out = {"description": "Cast extraction on the Фарбований Лис full-book sample",
       "sample_chars": len(sample), "rows": rows, "meta": meta}
Path("results/cast-extraction").mkdir(parents=True, exist_ok=True)
Path("results/cast-extraction/full-book-mistral.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
PY
```

Privacy: the sampled text (≤24k chars) is sent to the Mistral cloud API only
because the provider is explicitly `mistral`; `--provider rules` keeps
everything local.
