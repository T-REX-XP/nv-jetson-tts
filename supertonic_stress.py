"""Ukrainian lexical stress for Supertonic's character-level text frontend."""
import json
import re
import sys
import unicodedata
from pathlib import Path

ACUTE = "\u0301"
WORD = re.compile(r"[А-Яа-яІіЇїЄєҐґ\u0301´]+(?:['’ʼ`-][А-Яа-яІіЇїЄєҐґ\u0301´]+)*")


class UkrainianStress:
    def __init__(self, root=None, stressifier=None):
        root = Path(root) if root is not None else None
        if root is not None and (root / "stress").is_dir():
            sys.path.insert(0, str(root / "stress"))
        if stressifier is None:
            from ukrainian_word_stress import Stressifier
            # Avoid assigning arbitrary stress to homographs. An explicit
            # accent or a book/installation override can disambiguate them.
            stressifier = Stressifier(stress_symbol=ACUTE, on_ambiguity="skip", disambiguation="dictionary")
        self.stressifier = stressifier
        self.overrides = {}
        if root is not None and (root / "stress-overrides.json").is_file():
            data = json.loads((root / "stress-overrides.json").read_text(encoding="utf-8"))
            for word, marked in data.items():
                marked = marked.replace("´", ACUTE)
                if marked.replace(ACUTE, "").casefold() != word.casefold() or ACUTE not in marked:
                    raise ValueError(f"Invalid stress override for {word}")
                self.overrides[word.casefold()] = marked

    def annotate(self, text):
        text = unicodedata.normalize("NFC", text)

        def annotate_word(match):
            word = match.group()
            if ACUTE in word or "´" in word:
                return word.replace("´", ACUTE)
            marked = self.overrides.get(word.casefold())
            if marked is not None:
                # Insert marks into the original spelling, preserving case.
                positions = [index - marked[:index].count(ACUTE)
                             for index, character in enumerate(marked) if character == ACUTE]
                for position in reversed(positions):
                    word = word[:position] + ACUTE + word[position:]
                return word
            return self.stressifier(word)

        return WORD.sub(annotate_word, text)
