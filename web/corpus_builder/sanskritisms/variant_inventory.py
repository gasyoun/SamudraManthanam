#!/usr/bin/env python3
r"""H6454 (Z-2, half 2) — variant inventory of one Sanskritism lemma.

Family census: saṃsāra (самсар-/сансар-) across every seg="ru" group of the
canonical parallel JSONLs (`jsonl/<slug>.jsonl`). The handoff asks for the
full inventory of variant pairs of ONE lemma in Russian running text —
transcriptional (с/сс anusvara-reflex), vowel, final -а/-а̄ (macron),
hyphenation, capitalization — each × frequency × source × register ×
translation school.

Commit posture (rights): outputs carry ONLY counts, surface form strings
(morphological variant ids of the lemma family) and bibliographic
attribution. No running text, no group ids with verse content, no quotes.

Dedup rules (probed against group-id sets, H6454 30-12-2026):
  * `X.raw.jsonl` is skipped when a processed `X.jsonl` exists (same text
    pre/post cleanup; kalika/bhagavata/mahabhagavata group sets identical).
  * `devibhagavata-purana-N.jsonl` parts are skipped when the monolith
    `devibhagavata-purana.jsonl` exists — its group set is EXACTLY the union
    of the parts (17261 = 17261, full overlap), so both together double-count.

Usage:
  python variant_inventory.py --out reports/SANSKRITISMS_VARIANT_INVENTORY_2026
"""
import argparse
import collections
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(HERE)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)
from sanskritisms._paths import JSONL_DIR  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')

FAMILY_RE = re.compile(
    r'(?<![A-Za-zĀāЁЁА-Яа-яё])'
    r'([Сс]анса̄?р[а-яё]*|[Сс]амса̄?р[а-яё]*|'
    r'[Сс]ан-са̄?р[а-яё]*|[Сс]ам-са̄?р[а-яё]*|'
    r'[Сс]анса̄?р(?:ъ)?|[Сс]амса̄?р(?:ъ)?)'
    r'(?![A-Za-zĀāЁЁА-Яа-яё])')

STEMS = ('самсар', 'сансар')
# lemma inflections observed/generated for the noun saṃsāra (incl. macron-
# marked and pre-reform ъ variants that this census tests for)
LEMMA_ENDINGS = ('', 'а', 'ы', 'е', 'у', 'ой', 'ъ', 'ōй')
DERIVED_NOUN_PREFIX = 'сансарин', 'самсарин'

# Per-source attribution (H6454). translator/school/register carry an
# `evidence` tag: 'meta' = repo .meta.json credit, 'bib' = curated
# nkrya_showcase_bib.json (H5281), 'series' = academic series attribution,
# 'unattributed' = honest gap, 'unverified' = plausible but not verified.
ATTRIBUTION = {
    '03_mahabharata-aranyakaparva': ('Я. В. Васильков, С. Л. Невелева', 'академический перевод (Наука, ППВ LXXX)', 'академическая', '1987', 'bib'),
    '11_mahabharata-striparva': ('академическая серия Махабхараты', 'академический перевод (Наука/ГРВЛ)', 'академическая', '', 'series'),
    '14_mahabharata-ashvamedhikaparva': ('академическая серия Махабхараты', 'академический перевод (Наука/ГРВЛ)', 'академическая', '', 'series'),
    '18_mahabharata-svargarohanikaparva': ('академическая серия Махабхараты', 'академический перевод (Наука/ГРВЛ)', 'академическая', '', 'series'),
    'mahabharata-stati': ('Баранников, Кальянов, Эрман, Васильков, Невелева, Серебряный', 'академические предисловия/статьи томов', 'академическая', '1950–2017', 'meta'),
    'bhagavadgita-smirnov': ('Б. Л. Смирнов', 'академический перевод (Ашхабад, школа Смирнова)', 'академическая', '1956', 'bib'),
    'bhagavadgita-sementsov': ('В. С. Семенцов', 'академический перевод (Наука, 1985)', 'академическая', '1985', 'bib'),
    'bhagavadgita-burba': ('Д. В. Бурба', 'литературный перевод с грамматическим аппаратом', 'художественная', '2009', 'bib'),
    'bhagavadgita-prabhupada': ('А. Ч. Бхактиведанта Свами Прабхупада (рус. команда О. Киселевой)', 'конфессиональный перевод, через английский (гаудия-вайшнавизм)', 'конфессиональная', '1984', 'bib'),
    'bhagavadgita-radha': ('Р. Т. Блиндерман', 'конфессиональный перевод (бенгальский вайшнавизм, прямой с санскрита)', 'конфессиональная', '2016', 'bib'),
    'bhagavadgita-sharma': ('Шайлендра Шарма', 'конфессионально-йогический комментарий-перевод', 'конфессиональная', '2015', 'bib'),
    'bhagavadgity': ('антология «Сборник переводов 1788–2016»', 'композит: разные школы в одном тексте — НЕ приписывать одной школе', 'смешанная', '1788–2016', 'ingest'),
    'devibhagavata-purana': ('А. Игнатьев', 'независимая научно-издательская школа (Клуб Касталия, 2018)', 'академическая', '2018', 'meta'),
    'bhagavata-purana': ('А. Игнатьев', 'неопубликованный академический перевод', 'академическая', '', 'meta'),
    'kalika-purana': ('А. Игнатьев', 'неопубликованный академический перевод', 'академическая', '', 'meta'),
    'mahabhagavata-purana': ('А. Игнатьев', 'неопубликованный академический перевод', 'академическая', '', 'meta'),
    'shaktisangama-tantra': ('А. Игнатьев', 'неопубликованный академический перевод', 'академическая', '', 'meta'),
    'mahabharata-ignatiev-xvi-xviii-preface': ('А. Игнатьев', 'неопубликованные академические предисловия', 'академическая', '', 'meta'),
    'buddhacharita': ('К. Д. Бальмонт', 'поэтический перевод начала XX в. (расширенное издание)', 'художественная', '1914', 'ingest'),
    'shatakatrayam-serebryakov': ('И. Д. Серебряков', 'академический перевод', 'академическая', '', 'unverified'),
    'yoga-sutry_zagumennov': ('А. Загуменнов', 'йогическая практическая традиция', 'конфессиональная', '', 'unverified'),
}

DEFAULT_ATTR = ('', 'неатрибутированный перевод', 'неопределённая', '', 'unattributed')


def attribution(slug):
    key = slug
    if key not in ATTRIBUTION and key.endswith('.raw'):
        key = key[:-4]
    return ATTRIBUTION.get(key, DEFAULT_ATTR)


def select_sources(jsonl_dir):
    """Slugs to count, after dedupe. Returns {slug: path}."""
    names = sorted(n for n in os.listdir(jsonl_dir) if n.endswith('.jsonl'))
    have = {n[:-len('.jsonl')] for n in names}
    selected = {}
    for n in names:
        slug = n[:-len('.jsonl')]
        if slug.endswith('.raw') and slug[:-4] in have:
            continue  # raw twin of a processed source
        if re.match(r'devibhagavata-purana-\d+$', slug) and 'devibhagavata-purana' in have:
            continue  # parts duplicate the monolith exactly (probed)
        selected[slug] = os.path.join(jsonl_dir, n)
    return selected


def classify(surface):
    """(stem, form_class, macron, hyphen, prereform) for one surface."""
    low = surface.lower()
    stem = 'самсар' if low.startswith('самсар') else 'сансар'
    macron = 'ā' in low
    hyphen = '-' in low
    prereform = low.endswith('ъ')
    rest = low.replace('-', '').replace('ā', 'а')
    core = 'самсар' if stem == 'самсар' else 'сансар'
    if rest.startswith(DERIVED_NOUN_PREFIX):
        form_class = 'derived_noun (сансарин)'
    elif rest != core and rest not in (core + e for e in LEMMA_ENDINGS):
        form_class = 'derived_adjective (сансарный/-ический)'
    else:
        form_class = 'lemma_inflected'
    return stem, form_class, macron, hyphen, prereform


def is_sentence_initial(text, start):
    i = start - 1
    while i >= 0 and text[i] in ' \t\n\r«"(':
        i -= 1
    return i < 0 or text[i] in '.!?' or text[i] == '…'


def scan(jsonl_dir):
    rows = collections.Counter()   # (axis_value, form_class, surface, slug) -> n
    per_source = collections.defaultdict(collections.Counter)  # slug -> stem counts
    caps = collections.Counter()   # slug -> {capitalized_mid, capitalized_sentence}
    n_groups = 0
    n_tokens_seen = 0
    for slug, path in select_sources(jsonl_dir).items():
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get('deleted') or rec.get('seg') != 'ru':
                    continue
                text = (rec.get('text') or '')
                if text:
                    n_groups += 1
                for m in FAMILY_RE.finditer(text):
                    n_tokens_seen += 1
                    surface = m.group(1)
                    stem, form_class, macron, hyphen, prereform = classify(surface)
                    per_source[slug][stem] += 1
                    if surface[0].isupper():
                        kind = 'sentence_initial' if is_sentence_initial(text, m.start()) else 'capitalized_mid'
                        caps[slug + ':' + kind] += 1
                    if hyphen:
                        axis = 'hyphenated'
                    elif macron:
                        axis = 'macron_а̄'
                    elif prereform:
                        axis = 'prereform_ъ'
                    else:
                        axis = stem  # plain anusvara-reflex axis
                    rows[(axis, form_class, surface.lower(), slug)] += 1
    return rows, per_source, caps, n_groups, n_tokens_seen


def main(argv=None):
    ap = argparse.ArgumentParser(description='H6454 variant inventory (saṃsāra family).')
    ap.add_argument('--out', default=os.path.join(HERE, '..', '..', '..', 'reports',
                                                  'SANSKRITISMS_VARIANT_INVENTORY_2026'),
                    help='artifact path prefix (adds .tsv/.json)')
    ap.add_argument('--jsonl-dir', default=JSONL_DIR)
    a = ap.parse_args(argv)

    rows, per_source, caps, n_groups, n_tokens = scan(a.jsonl_dir)

    # ---- per-row records ----------------------------------------------------
    records = []
    for (axis, form_class, surface, slug), n in sorted(rows.items()):
        tr, school, register, date, evidence = attribution(slug)
        records.append({
            'variant_axis': 'самсар/сансар (анусвара)' if axis in STEMS else axis,
            'variant_value': axis,
            'form_class': form_class,
            'surface': surface,
            'count': n,
            'source_slug': slug,
            'translator': tr,
            'school': school,
            'register': register,
            'date_trans': date,
            'attribution_evidence': evidence,
        })

    # ---- totals per axis / register / school --------------------------------
    def total(pred):
        return sum(r['count'] for r in records if pred(r))

    totals = {
        'stem_самсар': total(lambda r: r['variant_value'] == 'самсар'),
        'stem_сансар': total(lambda r: r['variant_value'] == 'сансар'),
        'macron_а̄': total(lambda r: r['variant_value'] == 'macron_а̄'),
        'hyphenated': total(lambda r: r['variant_value'] == 'hyphenated'),
        'prereform_ъ': total(lambda r: r['variant_value'] == 'prereform_ъ'),
        'capitalized_all': sum(caps.values()),
        'derived': total(lambda r: r['form_class'] != 'lemma_inflected'),
    }
    reg_tab = collections.Counter()
    school_tab = collections.Counter()
    for r in records:
        reg_tab[(r['register'], r['variant_value'])] += r['count']
        school_tab[(r['school'], r['variant_value'])] += r['count']

    # unique attribution tuples + slug->index map
    attr_idx = {}
    atup = []
    for slug in sorted(per_source):
        t = attribution(slug)
        if t not in atup:
            atup.append(t)
        attr_idx[slug] = atup.index(t)

    out_json = {
        '_about': 'H6454 half 2: variant inventory of the saṃsāra (самсар-/сансар-) '
                  'lemma family across seg="ru" running text of the canonical '
                  'parallel JSONL corpus. Counts + lemma identifiers only; no '
                  'running text (rights posture, H760/H754). Regenerate: '
                  'python web/corpus_builder/sanskritisms/variant_inventory.py',
        'lemma': 'saṃsāra',
        'corpus': {'groups_with_text': n_groups, 'family_tokens': n_tokens,
                   'sources_counted': len(per_source)},
        'totals': totals,
        'register_x_variant': [{'register': k[0], 'variant': k[1], 'count': v}
                               for k, v in sorted(reg_tab.items())],
        'school_x_variant': [{'school': k[0], 'variant': k[1], 'count': v}
                             for k, v in sorted(school_tab.items())],
        'capitalized': dict(sorted(caps.items())),
        # attribution: unique tuples + slug->index map (compact JSON,
        # token-size-gate friendly)
        'attribution_tuples': atup,
        'attribution_map': {slug: idx for slug, idx in attr_idx.items()},
        'rows': [[r['variant_value'], r['form_class'], r['surface'], r['count'],
                  r['source_slug']] for r in records],
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out + '.json', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(out_json, f, ensure_ascii=False, indent=1)

    tsv = ['variant_value\tform_class\tcount\tsource_slug\ttranslator\tschool\tregister\tdate_trans\tattribution_evidence']
    for r in records:
        tsv.append('\t'.join([r['variant_value'], r['form_class'], str(r['count']),
                              r['source_slug'], r['translator'], r['school'],
                              r['register'], r['date_trans'], r['attribution_evidence']]))
    with open(a.out + '.tsv', 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(tsv) + '\n')

    print('family tokens:', n_tokens, '| sources:', len(per_source))
    print(json.dumps(totals, ensure_ascii=False, indent=1))
    print('TSV:', a.out + '.tsv')
    print('JSON:', a.out + '.json')
    return 0


if __name__ == '__main__':
    sys.exit(main())
