"""Vocabulary import and explicit, conservative answer matching."""
import csv
import io
import json
import re
import unicodedata
import uuid
import itertools


def normalize(value, ignore_accents=False):
    value = unicodedata.normalize('NFKC', value).casefold()
    value = value.translate(str.maketrans({'’': "'", '‘': "'", '–': '-', '—': '-'}))
    value = ' '.join(value.split()).strip(' .!?')
    if ignore_accents:
        value = ''.join(c for c in unicodedata.normalize('NFD', value)
                        if not unicodedata.combining(c))
    return value


def split_parts(value):
    """Split on commas outside parentheses: 'a (x, y), b' -> ['a (x, y)', 'b']."""
    parts, depth, current = [], 0, ''
    for char in value:
        depth += (char == '(') - (char == ')')
        if char == ',' and depth <= 0:
            parts.append(current)
            current = ''
        else:
            current += char
    parts.append(current)
    return [p.strip() for p in parts if p.strip()]


def _variants(part):
    """A part as written, without its (...) groups, and with only the brackets removed."""
    without = re.sub(r'\s*\([^)]*\)\s*', ' ', part)
    unbracketed = part.replace('(', '').replace(')', '')
    return {v for v in (part, without, unbracketed) if v.strip()}


def _canonical(value, ignore_accents):
    # A comma counts as a space, so 'a,b', 'a, b' and 'a b' are all the same.
    return ' '.join(normalize(value, ignore_accents).replace(',', ' ').split())


def matches(answer, expected, ignore_accents=False):
    """`|` separates alternatives (one is enough); `,` separates parts that are
    all required, in any order. A part's (...) text is optional."""
    actual = _canonical(answer, ignore_accents)
    if not actual:
        return False
    for alternative in expected.split('|'):
        parts = split_parts(alternative)
        if not parts:
            continue
        orders = itertools.permutations(parts) if len(parts) <= 5 else [parts]
        for order in orders:
            for combo in itertools.product(*(_variants(p) for p in order)):
                if actual == _canonical(' '.join(combo), ignore_accents):
                    return True
    return False


def display_answer(expected):
    return ' of '.join(x.strip() for x in expected.split('|') if x.strip())


def parse_pairs(text, kind='paste'):
    if kind == 'json':
        data = json.loads(text.lstrip('\ufeff'))
        rows = data.get('pairs') if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError('JSON: gebruik een lijst of een object met een pairs-lijst.')
    else:
        text = text.lstrip('\ufeff')
        if not text.strip():
            raise ValueError('De woordenlijst is leeg.')
        first = text.splitlines()[0]
        separator = '\t' if '\t' in first else ';' if ';' in first else ',' if ',' in first else '='
        raw = list(csv.reader(io.StringIO(text), delimiter=separator))
        raw = [r for r in raw if any(x.strip() for x in r)]
        header = [x.strip().casefold() for x in raw[0]]
        if header in (['nl', 'en'], ['front', 'back'], ['source', 'target']):
            raw = raw[1:]
        rows = raw
    result = []
    seen = set()
    for i, row in enumerate(rows, 1):
        if isinstance(row, dict):
            left = row.get('nl', row.get('front', row.get('source')))
            right = row.get('en', row.get('back', row.get('target')))
        elif isinstance(row, list) and len(row) == 2:
            left, right = row
        else:
            raise ValueError(f'Woordpaar {i}: verwacht precies twee velden.')
        if not isinstance(left, str) or not isinstance(right, str) or not left.strip() or not right.strip():
            raise ValueError(f'Woordpaar {i}: beide woorden moeten niet-lege tekst zijn.')
        left, right = left.strip(), right.strip()
        if any(not x.strip() for value in (left, right) for x in value.split('|')):
            raise ValueError(f'Woordpaar {i}: lege alternatieve vertaling.')
        pair = (left, right)
        if pair not in seen:
            result.append({'id': 'vocab-' + uuid.uuid4().hex, 'front': left,
                           'back': right, 'tags': [], 'source': 'user'})
            seen.add(pair)
    if not result:
        raise ValueError('De woordenlijst bevat geen woordparen.')
    return result


def make_deck(name, cards, source_language='NL', target_language='EN'):
    if not name.strip() or not source_language.strip() or not target_language.strip():
        raise ValueError('Vul naam en beide talen in.')
    return {'name': name.strip(), 'kind': 'vocabulary',
            'source_language': source_language.strip(), 'target_language': target_language.strip(),
            'cards': cards, 'description': 'Woordenlijst', 'summary': ''}


# A mix combines several decks into one virtual deck for practice. Its card ids
# are '<deck><MIX_SEP><card id>' so every answer is stored on the real deck.
MIX_SEP = '\x1f'


def mix_deck(name, decks):
    """Virtual vocabulary deck containing the cards of all `decks`."""
    first = decks[0]
    return {'name': name, 'kind': 'vocabulary', 'mix': [d['name'] for d in decks],
            'source_language': first.get('source_language', 'NL'),
            'target_language': first.get('target_language', 'EN'),
            'cards': [{**card, 'id': f"{d['name']}{MIX_SEP}{card['id']}"}
                      for d in decks for card in d.get('cards', [])]}


def split_card_id(deck, cid):
    """(real deck, real card id) for a card id of `deck`, which may be a mix."""
    real_deck, sep, real_id = str(cid).partition(MIX_SEP)
    return (real_deck, real_id) if sep else (deck, str(cid))
