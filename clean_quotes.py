#!/usr/bin/env python3
"""Riordina quotes.json, elimina i duplicati e segnala le citazioni sospette.

Uso:
    python clean_quotes.py                 # riscrive quotes.json
    python clean_quotes.py --dry-run       # solo report, nessuna scrittura
    python clean_quotes.py -o out.json     # scrive su un altro file
"""

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

DEFAULT_FILE = Path(__file__).with_name("quotes.json")
SIMILARITY_THRESHOLD = 0.85
MIN_LENGTH = 15
MAX_LENGTH = 300
END_PUNCTUATION = (*".!?…»\"”)'’", "[...]", "[…]")


def fold(value: str) -> str:
    """Minuscolo, senza accenti, punteggiatura e spazi multipli."""
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = re.sub(r"[^\w\s]", "", value.casefold())
    return re.sub(r"\s+", " ", value).strip()


def clean_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


APOSTROPHE_ACCENT = re.compile(r"\b([^\W\d_]+)['’](?![^\W\d_])")
OPENING_QUOTE = re.compile(r"(?<!\w)['’]\w")
ACCENTS = {"a": "à", "e": "è", "i": "ì", "o": "ò", "u": "ù"}


def accent_word(word: str) -> str | None:
    """Restituisce la parola accentata se l'apostrofo finale è un accento, altrimenti None."""
    low = word.lower()
    last = low[-1]
    if low == "e":
        accented = "è"
    elif len(low) < 3 or last not in ACCENTS:
        return None  # da', di', fa', po', ne'... sono forme valide con apostrofo
    elif last == "a" and len(low) < 4 and low != "gia":
        return None  # imperativi: sta', dà...
    elif last == "e" and low.endswith("che"):
        accented = "é"  # perché, poiché, finché...
    else:
        accented = ACCENTS[last]
    if len(word) > 1 and word.isupper() or low == "e" and word == "E":
        accented = accented.upper()
    return word[:-1] + accented if low != "e" else accented


def fix_accents(text: str) -> str:
    """Sostituisce gli accenti scritti come apostrofo (perche', E', piu'...)."""
    if OPENING_QUOTE.search(text):
        return text  # apostrofo usato come virgoletta: troppo ambiguo
    return APOSTROPHE_ACCENT.sub(lambda m: accent_word(m.group(1)) or m.group(0), text)


def load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        sys.exit("Errore: il file deve contenere una lista di citazioni.")
    return data


def normalize_entries(
    data: list[dict], warnings: list[str], fixes: list[str], accents: bool = True
) -> list[dict]:
    entries = []
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            warnings.append(f"#{index}: voce non valida (non è un oggetto): {item!r}")
            continue
        text = item.get("text")
        author = item.get("author")
        if not isinstance(text, str) or not text.strip():
            warnings.append(f"#{index}: campo 'text' mancante o vuoto: {item!r}")
            continue
        if not isinstance(author, str) or not author.strip():
            warnings.append(f"#{index}: campo 'author' mancante o vuoto: {text[:60]!r}")
            author = author if isinstance(author, str) else ""
        extra = set(item) - {"text", "author"}
        if extra:
            warnings.append(f"#{index}: campi inattesi {sorted(extra)}: {text[:60]!r}")
        text = clean_spaces(text)
        if accents:
            fixed = fix_accents(text)
            if fixed != text:
                fixes.append(f"#{index}: «{text}» -> «{fixed}»")
                text = fixed
        entry = {k: v for k, v in item.items() if k not in ("text", "author")}
        entry = {"text": text, "author": clean_spaces(author), **entry}
        entry["_index"] = index
        entries.append(entry)
    return entries


def remove_duplicates(entries: list[dict]) -> tuple[list[dict], list[str]]:
    """Rimuove le voci con stesso testo (normalizzato) e stesso autore."""
    seen: dict[tuple[str, str], dict] = {}
    unique, removed = [], []
    for entry in entries:
        key = (fold(entry["text"]), fold(entry["author"]))
        if key in seen:
            removed.append(
                f"#{entry['_index']} duplicato di #{seen[key]['_index']}: "
                f"«{entry['text']}» — {entry['author']}"
            )
        else:
            seen[key] = entry
            unique.append(entry)
    return unique, removed


def find_suspects(entries: list[dict]) -> list[str]:
    suspects = []

    # Stesso testo, autori diversi
    by_text = defaultdict(list)
    for e in entries:
        by_text[fold(e["text"])].append(e)
    for group in by_text.values():
        if len(group) > 1:
            authors = ", ".join(f"#{e['_index']} {e['author'] or '(vuoto)'}" for e in group)
            suspects.append(f"Stesso testo con autori diversi [{authors}]: «{group[0]['text']}»")

    # Testi molto simili (probabili duplicati con piccole differenze)
    folded = [fold(e["text"]) for e in entries]
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            if folded[i] == folded[j]:
                continue
            matcher = SequenceMatcher(None, folded[i], folded[j], autojunk=False)
            if (
                matcher.real_quick_ratio() >= SIMILARITY_THRESHOLD
                and matcher.quick_ratio() >= SIMILARITY_THRESHOLD
                and matcher.ratio() >= SIMILARITY_THRESHOLD
            ):
                a, b = entries[i], entries[j]
                suspects.append(
                    f"Testi molto simili ({matcher.ratio():.0%}): "
                    f"#{a['_index']} «{a['text']}» ({a['author']}) ~ "
                    f"#{b['_index']} «{b['text']}» ({b['author']})"
                )

    # Controlli sulla singola voce
    for e in entries:
        text, author, ref = e["text"], e["author"], f"#{e['_index']}"
        label = f"{ref} «{text[:70]}{'…' if len(text) > 70 else ''}» — {author}"
        if len(text) < MIN_LENGTH:
            suspects.append(f"Testo troppo corto: {label}")
        if len(text) > MAX_LENGTH:
            suspects.append(f"Testo molto lungo ({len(text)} caratteri): {label}")
        if not text.endswith(END_PUNCTUATION):
            suspects.append(f"Manca la punteggiatura finale: {label}")
        if text[0].islower():
            suspects.append(f"Inizia con la minuscola: {label}")
        if "'" in text and "’" in text:
            suspects.append(f"Apostrofi misti (' e ’): {label}")
        if re.search(r"\s[,.;:!?]", text) or re.search(r"[,;:!?][^\s\d\"”»)'’]", text):
            suspects.append(f"Spaziatura sospetta intorno alla punteggiatura: {label}")
        if re.search(r"(?<!\.)\.\.(?!\.)|\.{4,}|[!?]{3,}|\b(\w+)\s+\1\b", text, re.IGNORECASE):
            suspects.append(f"Punteggiatura o parola ripetuta: {label}")
        if re.search(r"\b[EeAaOoUuIi]'(?=\s)|\bE'\b", text):
            suspects.append(f"Accento reso con apostrofo (es. E' invece di È): {label}")
        if re.search(r"[\ufffd\u00c3\u00c2]|\\u[0-9a-f]{4}", text + author):
            suspects.append(f"Possibile errore di codifica: {label}")
        if not author:
            suspects.append(f"Autore mancante: {label}")
        elif len(author) < 3 or re.search(r"[\d@#_/\\]", author) or author.islower():
            suspects.append(f"Autore sospetto: {label}")
        if re.match(r"^[\"“«].*[\"”»]$", text):
            suspects.append(f"Testo racchiuso tra virgolette: {label}")

    return suspects


def sort_key(entry: dict):
    return (fold(entry["author"]), entry["author"], fold(entry["text"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", type=Path, default=DEFAULT_FILE, help="file JSON di input")
    parser.add_argument("-o", "--output", type=Path, help="file di output (default: sovrascrive l'input)")
    parser.add_argument("--no-fix-accents", action="store_true", help="non correggere gli accenti scritti con l'apostrofo")
    parser.add_argument("--dry-run", action="store_true", help="mostra il report senza scrivere")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    original = load(args.file)
    warnings: list[str] = []
    fixes: list[str] = []
    entries = normalize_entries(original, warnings, fixes, accents=not args.no_fix_accents)
    unique, removed = remove_duplicates(entries)
    unique.sort(key=sort_key)
    suspects = warnings + find_suspects(unique)

    if fixes:
        print(f"Accenti corretti ({len(fixes)}):")
        for line in fixes:
            print(f"  ~ {line}")
        print()
    if removed:
        print(f"Duplicati rimossi ({len(removed)}):")
        for line in removed:
            print(f"  - {line}")
        print()
    if suspects:
        print(f"Sospetti da verificare ({len(suspects)}):")
        for line in suspects:
            print(f"  ! {line}")
        print()

    if not args.dry_run:
        output = args.output or args.file
        result = [{k: v for k, v in e.items() if k != "_index"} for e in unique]
        with output.open("w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print(f"Scritto: {output}")

    print(f"Citazioni lette:    {len(original)}")
    print(f"Duplicati rimossi:  {len(removed)}")
    print(f"Accenti corretti:   {len(fixes)}")
    print(f"Totale citazioni:   {len(unique)}")


if __name__ == "__main__":
    main()
