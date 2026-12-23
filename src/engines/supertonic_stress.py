"""Ukrainian lexical stress for Supertonic's character-level text frontend.

Delegates to the shared front-end (src/engines/ukrainian_stress.py): explicit
and author-placed overrides, optional context-aware neural tagging
(TTS_STRESS_NEURAL=1), then the ukrainian-word-stress dictionary. Homographs
stay unmarked unless an override or the neural tagger disambiguates them.
"""
import sys
from pathlib import Path

try:
    from src.engines.ukrainian_stress import (ACUTE, UkrainianFrontEnd, load_overrides)
except ImportError:  # flat layout fallback
    from ukrainian_stress import ACUTE, UkrainianFrontEnd, load_overrides


class UkrainianStress:
    def __init__(self, root=None, stressifier=None, neural=None):
        root = Path(root) if root is not None else None
        if root is not None and (root / "stress").is_dir():
            sys.path.insert(0, str(root / "stress"))
        if stressifier is None:
            try:
                from ukrainian_word_stress import Stressifier
                # Avoid assigning arbitrary stress to homographs. An explicit
                # accent or a book/installation override can disambiguate them.
                stressifier = Stressifier(stress_symbol=ACUTE, on_ambiguity="skip",
                                          disambiguation="dictionary")
            except ImportError:
                print("ukrainian-word-stress unavailable; neural/override stress only", flush=True)
        self.stressifier = stressifier
        self.overrides = {}
        if root is not None and (root / "stress-overrides.json").is_file():
            self.overrides = load_overrides(root / "stress-overrides.json")
        self.frontend = UkrainianFrontEnd(mark=ACUTE, overrides=self.overrides,
                                         neural=neural, dictionary=stressifier)

    def annotate(self, text):
        return self.frontend.annotate(text)

    @property
    def stats(self):
        return self.frontend.stats
