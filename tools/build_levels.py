"""Порядок новых слов: от простых к сложным.

Для каждого слова из words.txt считаются две вещи:
1. Уровень CEFR (A1 = 1 … C2 = 6) из библиотеки cefrpy (основа — список CEFR-J).
   У выражения из нескольких слов уровень = уровень самого трудного слова + 1:
   фразу из простых слов всё равно надо выучить как целое.
   Слова, которых нет в cefrpy, получают уровень по частоте.
2. Частотность по шкале Zipf из библиотеки wordfreq: 7 — «the», 6 — «time», 5 — «issue», 3 — «embankment».
   У выражения оценка на 1 ниже, чем даёт wordfreq: он считает слова фразы независимыми и завышает частоту.
   Глагол «to …» оценивается не выше, чем его формы -s, -ed, -ing (и формы из verbs.txt) плюс 0,3:
   «to found» (основать) пишется как found от find, но от этого не становится частым.

Слова идут по уровню (A1, A2, B1, …), внутри уровня — от частых к редким.
Пишет order.json вида {"слово": место в очереди}. Приложение по нему даёт новые слова.
Запуск вручную: pip install wordfreq cefrpy && python tools/build_levels.py
"""
import json
import re
from pathlib import Path

from cefrpy import CEFRAnalyzer
from wordfreq import zipf_frequency

ROOT = Path(__file__).resolve().parent.parent
PHRASE_LEVEL_UP = 1.0
PHRASE_FREQ_DOWN = 1.0
VOWELS = set('aeiou')
CEFR = CEFRAnalyzer()


def entries(text):
    """Английские слова из words.txt — разбор как в приложении."""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('//') or line.startswith('#'):
            continue
        if ';' in line:
            parts = line.split(';')
        elif '\t' in line:
            parts = line.split('\t')
        else:
            parts = re.split(r'\s[-–—]\s', line)
        parts = [p.strip() for p in parts]
        if len(parts) < 2 or not any(parts[1:]):
            continue
        yield parts[0]


def key_of(en):
    return re.sub(r'\s+', ' ', en.lower()).strip()


def irregular_forms():
    """Формы неправильных глаголов из verbs.txt: {'go': {'went', 'gone'}}."""
    out = {}
    path = ROOT / 'verbs.txt'
    if not path.exists():
        return out
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('//') or line.startswith('#'):
            continue
        parts = [p.strip() for p in line.split('|')]
        if len(parts) >= 3 and re.fullmatch(r'[a-z]+', parts[0].lower()):
            out[parts[0].lower()] = {f.strip().lower() for p in parts[1:3] for f in p.split('/') if f.strip()}
    return out


IRREGULAR = irregular_forms()


def verb_forms(v):
    forms = set(IRREGULAR.get(v, ()))
    if re.search(r'(s|x|z|ch|sh)$', v):
        forms.add(v + 'es')
    elif re.search(r'[^aeiou]y$', v):
        forms.add(v[:-1] + 'ies')
    else:
        forms.add(v + 's')
    if v.endswith('e'):
        forms.add(v + 'd')
        forms.add(v[:-2] + 'ying' if v.endswith('ie') else (v + 'ing' if v.endswith('ee') else v[:-1] + 'ing'))
    elif re.search(r'[^aeiou]y$', v):
        forms.update({v[:-1] + 'ied', v + 'ing'})
    else:
        forms.update({v + 'ed', v + 'ing'})
        if len(v) >= 3 and v[-1] not in VOWELS | {'w', 'x', 'y'} and v[-2] in VOWELS and v[-3] not in VOWELS:
            forms.update({v + v[-1] + 'ed', v + v[-1] + 'ing'})   # stop — stopped
    return forms


def tokens(text):
    out = []
    for t in re.split(r'[\s-]+', text.replace('’', "'")):
        t = t.strip(".,!?\"'")
        if t in ("can't", 'cannot'):
            t = 'can'
        elif t == "won't":
            t = 'will'
        else:
            t = re.sub(r"n't$", '', t)
            t = re.sub(r"'(s|re|m|ll|d|ve)$", '', t)
        if t:
            out.append(t)
    return out


def level_from_freq(z):
    for limit, level in ((4.7, 2.0), (4.2, 3.0), (3.7, 4.0), (3.2, 5.0)):
        if z >= limit:
            return level
    return 6.0


def word_level(word, verb=False):
    level = CEFR.get_word_pos_level_float(word, 'VB') if verb else None
    if level is None:
        level = CEFR.get_average_word_level_float(word)
    if level is None:
        level = level_from_freq(zipf_frequency(word, 'en'))
    return float(level)


def measure(en):
    """(уровень, частотность) слова или выражения; у вариантов через «/» берётся самый простой."""
    best = None
    verb = en.lower().startswith('to ')
    for variant in re.sub(r'\([^)]*\)', ' ', en.lower()).split('/'):
        text = re.sub(r'^to\s+', '', variant.strip()).strip()
        toks = tokens(text)
        if not toks:
            continue
        freq = zipf_frequency(text, 'en')
        if len(toks) > 1:
            level = min(6.0, max(word_level(t) for t in toks) + PHRASE_LEVEL_UP)
            freq -= PHRASE_FREQ_DOWN
        else:
            level = word_level(toks[0], verb)
            if verb and re.fullmatch(r'[a-z]+', toks[0]):
                forms = max((zipf_frequency(x, 'en') for x in verb_forms(toks[0])), default=0.0)
                freq = min(freq, forms + 0.3)
        cand = (round(level * 2) / 2, -round(max(freq, 0.0), 2))
        if best is None or cand < best:
            best = cand
    return best or (6.0, 0.0)


def main():
    seen, rows = set(), []
    for i, en in enumerate(entries((ROOT / 'words.txt').read_text(encoding='utf-8'))):
        key = key_of(en)
        if key and key not in seen:
            seen.add(key)
            rows.append((measure(en), i, key))
    rows.sort()
    order = {key: n + 1 for n, (_, _, key) in enumerate(rows)}
    target = ROOT / 'order.json'
    data = json.dumps(order, ensure_ascii=False, separators=(',', ':')) + '\n'
    if not target.exists() or target.read_text(encoding='utf-8') != data:
        target.write_text(data, encoding='utf-8')
        print(f'order.json: {len(order)} слов')
    else:
        print('order.json не изменился')


if __name__ == '__main__':
    main()
