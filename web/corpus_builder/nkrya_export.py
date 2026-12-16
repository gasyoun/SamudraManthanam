#!/usr/bin/env python
r"""H754 -- НКРЯ parallel-corpus triple export (para-XML + TMX 1.4b + TSV).
H6371 -- 4th emitter: Sanskrit-side CoNLL-U from DCS path B (--conllu).

Reads the canonical verse-aligned JSONL for a pilot source
(`web/corpus_builder/jsonl/<slug>.jsonl`), groups by the alignment `group` key,
keeps only groups that carry BOTH a Sanskrit (`seg=sa`) and a Russian
translation (`seg=ru`) side with non-empty text, and emits three byte-identical,
timestamp-free artifacts per source:

  1. НКРЯ parallel-corpus **para-XML** (best guess -- see "НКРЯ XML MODEL" below)
  2. **TMX 1.4b** (one <tu> per pair, tuv xml:lang="ru"/"sa")
  3. **TSV** (group_id, sa_iast, sa_slp1, ru, flags)

The upstream alignment (ALIGNMENT_SPEC.md) links blocks, not necessarily
individual sentences. For duplicate/placeholder screening use nkrya_stage.py. This module is a pure
consumer -- no aligner, no HTML re-parse, no LLM, no clock inside the artifact,
so the same JSONL yields byte-identical output.

Segments that are NOT exported as pairs (counted + flagged in the report, never
silently dropped):
  * `seg=ru` groups with no Sanskrit side  -> monolingual-RU (report `mono_ru`)
  * `seg=sa` groups with no Russian side    -> untranslated  (report `mono_sa`)
  * `seg=comm1..commN`                       -> Russian commentary (report `commentary`)

Text is emitted VERBATIM from the JSONL `text` field (the canonical verse,
dandas + ॥n॥ verse numbers preserved) -- NOT the cleaned/token-stripped form
build_l0.py uses for word alignment. A faithful parallel corpus keeps the verse
surface intact; the SLP1 machine key rides along as an attribute/column/prop.

Prior art consumed (H754 handoff): the pair-extraction + TMX skeleton mirror
SanskritLexicography/RussianTranslation/src/build_l0.py + build_tmx.py. New here:
per-source output, the НКРЯ para-XML emitter, the TSV emitter, and the
bibliographic header from each source's `<slug>.meta.json` sidecar.

RIGHTS: the pilot sources are in-copyright modern Russian academic translations;
the export artifacts (XML/TMX/TSV) are gitignored exactly like the L0/L1 TM.
Only this generator + PILOT_VALIDATION.md are committed. No public release before
per-translator clearance (/publish-safety-check).

НКРЯ XML MODEL (BEST GUESS for the body -- the file most likely revised after
НКРЯ answers the format question, roadmap Wave 5; the HEADER uses НКРЯ's real
parallel-corpus meta field names since H5281 -- see NKRYA_HEADER_FIELDS):
  * Root <document corpus="parallel" subcorpus="sanskrit-russian"> with a
    <header> of НКРЯ meta fields and a <body> of alignment units.
  * One block = <para id=GROUP unit="block">, holding exactly two <se>
    (sentence/segment) children: the Sanskrit se first, then the Russian se
    (source-before-target, the НКРЯ convention for a source-language corpus).
  * Sanskrit se: <se lang="san" script="iast" slp1="SLP1">IAST</se> -- the
    printed IAST surface is the element text, the SLP1 machine key an attribute
    (IAST until НКРЯ answers the script question, MG P5 23-09-2026).
  * Russian se: <se lang="rus">...</se> -- НКРЯ's own `lang_search` code (the
    PARA search-form lists "hin"/"rus"). The TMX layer keeps ISO "sa"/"ru" in
    xml:lang. One place to change: LANG_SA_XML / LANG_RU_XML.

Usage:
  python nkrya_export.py --source 03_mahabharata-aranyakaparva --out nkrya-parallel/export
  python nkrya_export.py --all-pilot --out nkrya-parallel/export
  python nkrya_export.py --all-pilot --out DIR --quiet
  python nkrya_export.py --showcase --inline-ana --out DIR   # H5281 витрина
"""
import argparse
import collections
import json
import os
import re
import sys
from xml.sax.saxutils import escape, quoteattr

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

VERSION = '0.3.0'

HERE = os.path.dirname(os.path.abspath(__file__))
JSONL_DIR = os.path.join(HERE, 'jsonl')
# The desktop client's per-source meta (231 files, `credit` on 204) — the base
# layer under the 54 curated web/corpus_builder/<slug>.meta.json sidecars
# (H5281: reading only the sidecars left RIGHTS_TABLE translator-less on 127/131).
INDEX_META_DIR = os.path.join(os.path.dirname(os.path.dirname(HERE)),
                              'Index', 'lib', 'x86_64-win64', 'Data')
SHOWCASE_BIB = os.path.join(HERE, 'nkrya_showcase_bib.json')

PILOT_SOURCES = [
    '03_mahabharata-aranyakaparva',
    '01_ramayana-balakanda',
    '02_ramayana-ayodhyakanda',
    '03_ramayana-aranyakanda',
]

# H5281 showcase (MG P3 «витрина», 23-09-2026): Rigveda I–X, the ten Gītā
# translations, MBh III, Rām I–III. Curated bibliography: SHOWCASE_BIB.
SHOWCASE_SOURCES = (
    ['%02d_rigveda' % i for i in range(1, 11)]
    + ['bhagavadgita-%s' % t for t in ('1788', '1909', '1914', 'smirnov',
                                       'sementsov', 'erman', 'burba',
                                       'prabhupada', 'radha', 'sharma')]
    + PILOT_SOURCES)

# lang tokens -- НКРЯ's own `lang_search` codes (PARA search-form: "hin", "rus").
LANG_SA_XML = 'san'
LANG_RU_XML = 'rus'
LANG_SA_TMX = 'sa'   # ISO 639-1 for the TMX xml:lang
LANG_RU_TMX = 'ru'

CYR = re.compile('[Ѐ-ӿԀ-ԯⷠ-ⷿꙀ-ꚟ]')
_NATKEY = re.compile(r'(\d+)')


def has_cyr(s):
    return bool(s) and bool(CYR.search(s))


def natural_key(s):
    """Deterministic natural-order key for a canonical group id so 3.1.2 sorts
    before 3.1.10. Splits into (text, int, text, int, ...) chunks."""
    parts = _NATKEY.split(s or '')
    return tuple((int(p) if p.isdigit() else p) for p in parts)


def iter_groups(path):
    """Yield (group, {seg: record}) for one work's JSONL in file order, skipping
    deleted rows. Mirrors build_l0.iter_groups."""
    by_group = collections.OrderedDict()
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get('deleted'):
                continue
            by_group.setdefault(e.get('group'), {})[e.get('seg')] = e
    for g, d in by_group.items():
        yield g, d


def _txt(rec):
    return (rec.get('text') or '').strip() if rec else ''


def group_flags(group, d):
    """Small, documented flag set carried on every emitted pair.
      range : the passage spans several verses (e.g. 3.1.1-7)
      comm  : the group carries >=1 Russian commentary note (excluded from pairs)
    """
    flags = []
    sa = d.get('sa') or {}
    passage = sa.get('passage') or group.split(':', 1)[-1]
    if '-' in passage:
        flags.append('range')
    if any(seg and seg.startswith('comm') for seg in d):
        flags.append('comm')
    return flags


def classify(path):
    """Single pass over a source: returns (pairs, stats).

    pairs: list of dicts {group, sa_iast, sa_slp1, ru, flags} for groups with
           both a non-empty Sanskrit and Russian side, sorted by natural group id.
    stats: counts of pairs / mono_ru / mono_sa / commentary / empty_side.
    """
    pairs = []
    mono_ru = mono_sa = commentary = empty_side = 0
    for group, d in iter_groups(path):
        sa = d.get('sa')
        ru = d.get('ru')
        sa_txt = _txt(sa)
        ru_txt = _txt(ru)
        # count commentary notes (never exported as pairs)
        commentary += sum(1 for seg in d if seg and seg.startswith('comm'))
        # a group that DECLARES a side (key present) but left its text empty is a
        # defect -> flagged, never emitted, and kept distinct from a side that is
        # genuinely absent (no key at all -> that's mono_ru / mono_sa below).
        declared_empty = (sa is not None and not sa_txt) or (ru is not None and not ru_txt)
        if declared_empty:
            empty_side += 1
        if sa_txt and ru_txt:
            pairs.append({
                'group': group,
                'sa_iast': sa_txt,
                'sa_slp1': (sa.get('slp1') or '').strip(),
                'ru': ru_txt,
                'flags': group_flags(group, d),
            })
        elif declared_empty:
            pass  # already counted as empty_side; not a clean monolingual unit
        elif ru_txt and sa is None:
            mono_ru += 1   # Russian-only: no Sanskrit side present at all
        elif sa_txt and ru is None:
            mono_sa += 1   # untranslated: no Russian side present at all
    pairs.sort(key=lambda p: natural_key(p['group']))
    stats = {
        'pairs': len(pairs),
        'mono_ru': mono_ru,
        'mono_sa': mono_sa,
        'commentary': commentary,
        'empty_side': empty_side,
    }
    return pairs, stats


# ---------------------------------------------------------------------------
# emitters (all deterministic, no clock)
# ---------------------------------------------------------------------------

_BIB_CACHE = {}


def load_showcase_bib(path=SHOWCASE_BIB):
    if path not in _BIB_CACHE:
        _BIB_CACHE[path] = (json.load(open(path, encoding='utf-8'))['sources']
                            if path and os.path.exists(path) else {})
    return _BIB_CACHE[path]


def _index_meta(slug, index_meta_dir):
    for ext in ('.html.meta.json', '.htm.meta.json', '.meta.json'):
        path = os.path.join(index_meta_dir, slug + ext)
        if os.path.exists(path):
            return json.load(open(path, encoding='utf-8'))
    return {}


def load_meta(slug, meta_dir=HERE, index_meta_dir=INDEX_META_DIR,
              bib_path=SHOWCASE_BIB):
    """Three layers, later wins: desktop Index meta (broad coverage) <- the
    curated corpus_builder sidecar <- the H5281 showcase bibliography (stored
    under meta['nkrya']). Empty sidecar values never blank a base value."""
    meta = dict(_index_meta(slug, index_meta_dir)) if index_meta_dir else {}
    path = os.path.join(meta_dir, slug + '.meta.json')
    if os.path.exists(path):
        side = json.load(open(path, encoding='utf-8'))
        meta.update({k: v for k, v in side.items() if v not in (None, '', [])})
    bib = load_showcase_bib(bib_path).get(slug)
    if bib:
        meta['nkrya'] = dict(bib)
    if not meta:
        return {'slug': slug, 'needs_review': True}
    meta.setdefault('slug', slug)
    return meta


# Old guessed header tag -> НКРЯ parallel-corpus meta field
# (/api/v1/para-lex-gramm/search-form, PARA, probed 23-09-2026):
#   title -> headers_all · author -> authors_all · translator (kept)
#   date_source_ce -> created · year -> date_trans · lang_source -> lang_orig
#   + sphere, words. NKRYa has no field for title_orig, translator_role,
#   publisher, imprint, series, lang_target, period, provenance, rights,
#   bibliography_status: those ride in the package manifest, not the header.
NKRYA_HEADER_FIELDS = ('headers_all', 'authors_all', 'created', 'translator',
                       'lang_orig', 'date_trans', 'sphere', 'words')


def ru_word_count(pairs):
    return sum(len(re.findall(r'\w+', p['ru'])) for p in pairs)


def nkrya_fields(meta, pairs):
    """Ordered (НКРЯ field, value) pairs for one source. The curated showcase
    bibliography wins; otherwise the raw meta is mapped as-is (credit strings
    unnormalised, `year` = the printing's year) and sphere/created stay empty."""
    b = meta.get('nkrya') or {}
    comp = meta.get('composition_date_ce')
    vals = {
        'headers_all': b.get('headers_all') or meta.get('title_ru'),
        'authors_all': b.get('authors_all') if b else meta.get('author_orig'),
        'created': b.get('created') or (str(comp) if comp not in (None, '', 0) else ''),
        'translator': b.get('translator') or meta.get('credit'),
        'lang_orig': b.get('lang_orig') or 'san',
        'date_trans': b.get('date_trans') or meta.get('year'),
        'sphere': b.get('sphere', ''),
        'words': ru_word_count(pairs),
    }
    return [(k, vals[k]) for k in NKRYA_HEADER_FIELDS]


def _hdr_field(tag, val):
    if val in (None, ''):
        return ''
    return '    <%s>%s</%s>\n' % (tag, escape(str(val)), tag)


def nkrya_xml(slug, pairs, meta, inline_ana=False, dcs=None):
    """НКРЯ parallel-corpus para-XML (best guess -- see module docstring).

    With `inline_ana`, each `<se>` carries per-token НКРЯ `<w><ana lex= gr=/>`
    markup instead of plain text — the shared H905/H906 scheme (see
    `inline_ana.py`). The Russian side is annotated whenever pymorphy3 is
    available; the Sanskrit side only for verses whose DCS gold attaches to the
    surface words end-to-end, and stays plain text otherwise — never guessed.
    Returns the XML string; `ana_stats` is filled in place when passed."""
    head = ['<?xml version="1.0" encoding="UTF-8"?>\n']
    head.append('<document corpus="parallel" subcorpus="sanskrit-russian" '
                'slug=%s>\n' % quoteattr(slug))
    head.append('  <header>\n')
    for tag, val in nkrya_fields(meta, pairs):
        head.append(_hdr_field(tag, val))
    out = []
    ia = ru_mod = None
    stats = {'sa_paras': 0, 'sa_inline': 0, 'ru_paras': 0, 'ru_inline': 0}
    if inline_ana:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import inline_ana as ia
        import ru_morph as ru_mod
    for p in pairs:
        flags = ' flags=%s' % quoteattr(','.join(p['flags'])) if p['flags'] else ''
        out.append('    <para id=%s unit="block"%s>\n' % (quoteattr(p['group']), flags))
        sa_body, ru_body = escape(p['sa_iast']), escape(p['ru'])
        sa_attr = ''
        if inline_ana:
            stats['sa_paras'] += 1
            stats['ru_paras'] += 1
            if dcs is not None and dcs.available:
                passage = p['group'].split(':', 1)[1] if ':' in p['group'] else ''
                gold = dcs.gold_tokens(slug, passage)
                marked = ia.annotate_sa(p['sa_iast'], gold) if gold else None
                if marked is not None:
                    sa_body = marked
                    sa_attr = ' ana="dcs-ud"'
                    stats['sa_inline'] += 1
            if ru_mod.available():
                ru_body = ia.annotate_ru(p['ru'], ru_mod.analyze(p['ru']))
                stats['ru_inline'] += 1
        ru_attr = ' ana="opencorpora"' if inline_ana and ru_body != escape(p['ru']) else ''
        out.append('      <se lang="%s" script="iast" slp1=%s%s>%s</se>\n'
                   % (LANG_SA_XML, quoteattr(p['sa_slp1']), sa_attr, sa_body))
        out.append('      <se lang="%s"%s>%s</se>\n'
                   % (LANG_RU_XML, ru_attr, ru_body))
        out.append('    </para>\n')
    out.append('  </body>\n')
    out.append('</document>\n')
    if stats['sa_inline']:
        head.append('    <!-- Sanskrit <w><ana/> from the Digital Corpus of Sanskrit '
                    '(O. Hellwig, http://www.sanskrit-linguistics.org/dcs/), '
                    'CC BY 4.0 -->\n')
    head.append('  </header>\n')
    head.append('  <body>\n')
    nkrya_xml.last_ana_stats = stats
    return ''.join(head + out)


def tmx(slug, pairs, meta):
    """TMX 1.4b -- one <tu> per pair, no creationdate (determinism)."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n']
    out.append('<tmx version="1.4">\n')
    out.append(' <header\n')
    out.append('   creationtool="nkrya_export.py"\n')
    out.append('   creationtoolversion=%s\n' % quoteattr(VERSION))
    out.append('   segtype="block"\n')
    out.append('   o-tmf="jsonl"\n')
    out.append('   adminlang="en"\n')
    out.append('   srclang=%s\n' % quoteattr(LANG_SA_TMX))
    out.append('   datatype="plaintext"\n')
    out.append('   o-encoding="UTF-8">\n')
    out.append('  <prop type="slug">%s</prop>\n' % escape(slug))
    for tag, val in nkrya_fields(meta, pairs):
        if val not in (None, ''):
            out.append('  <prop type="%s">%s</prop>\n' % (tag, escape(str(val))))
    out.append('  <prop type="x-rights">%s</prop>\n' % escape(str(meta.get('rights') or '')))
    out.append(' </header>\n')
    out.append(' <body>\n')
    for p in pairs:
        out.append('  <tu tuid=%s segtype="block">\n' % quoteattr(p['group']))
        out.append('   <prop type="group">%s</prop>\n' % escape(p['group']))
        out.append('   <prop type="slp1">%s</prop>\n' % escape(p['sa_slp1']))
        if p['flags']:
            out.append('   <prop type="flags">%s</prop>\n' % escape(','.join(p['flags'])))
        out.append('   <tuv xml:lang="%s"><seg>%s</seg></tuv>\n'
                   % (LANG_SA_TMX, escape(p['sa_iast'])))
        out.append('   <tuv xml:lang="%s"><seg>%s</seg></tuv>\n'
                   % (LANG_RU_TMX, escape(p['ru'])))
        out.append('  </tu>\n')
    out.append(' </body>\n')
    out.append('</tmx>\n')
    return ''.join(out)


def _tsv_cell(s):
    # TSV: strip tab/newline from cell content so the row shape is invariant.
    return re.sub(r'[\t\r\n]+', ' ', s or '')


def tsv(pairs):
    """TSV: group_id, sa_iast, sa_slp1, ru, flags -- one row per pair."""
    out = ['group_id\tsa_iast\tsa_slp1\tru\tflags\n']
    for p in pairs:
        out.append('\t'.join([
            _tsv_cell(p['group']),
            _tsv_cell(p['sa_iast']),
            _tsv_cell(p['sa_slp1']),
            _tsv_cell(p['ru']),
            ','.join(p['flags']),
        ]) + '\n')
    return ''.join(out)


def sa_units(path):
    """Every group carrying a non-empty Sanskrit side, translated or not —
    {group, sa_iast, sa_slp1}, in natural group order.

    Deliberately NOT derived from classify()'s `pairs`. A pair requires BOTH a
    Sanskrit and a Russian side, because it models the *bilingual* unit; but the
    Sanskrit morphology layer depends only on the Sanskrit side, so binding it to
    `pairs` silently discarded every untranslated source. That is exactly what
    happened to the GRETIL-ingested Rāmāyaṇa yuddha/uttarakāṇḍa (H906): both are
    Sanskrit-only, so they produced zero pairs and were written up as "0% DCS
    coverage — the ref mapper doesn't parse their passage convention", when in
    fact their passages align to DCS at 100.0% / 99.9%. Keeping this list
    separate is the fix and the guard against the same class of bug.
    """
    units = []
    for group, d in iter_groups(path):
        sa = d.get('sa')
        sa_txt = _txt(sa)
        if not sa_txt:
            continue
        units.append({
            'group': group,
            'sa_iast': sa_txt,
            'sa_slp1': (sa.get('slp1') or '').strip(),
        })
    units.sort(key=lambda u: natural_key(u['group']))
    return units


def sa_morph_tsv(units, slug, dcs):
    """Per-token Sanskrit morphology layer, anchored on DCS gold (H906): one row
    per DCS-aligned SA token — group_id, verse, tok_index, form, lemma, upos,
    case, gender, number. Verses DCS does not cover produce no rows (reported as
    a coverage gap). Additive companion; the inline НКРЯ `<w><ana/>` fold is the
    shared H905/H906 per-token scheme, deferred until agreed.

    Takes SA units (see sa_units), not bilingual pairs — an untranslated
    Sanskrit source still gets its gold morphology."""
    out = ['group_id\tverse\ttok_index\tform\tlemma\tupos\tcase\tgender\tnumber\n']
    for p in units:
        passage = p['group'].split(':', 1)[1] if ':' in p['group'] else ''
        for t in dcs.gold_tokens(slug, passage):
            out.append('\t'.join([
                _tsv_cell(p['group']), str(t['verse']), str(t['idx']),
                _tsv_cell(t['form']), _tsv_cell(t['lemma']), t['upos'],
                t['case'], t['gender'], t['number'],
            ]) + '\n')
    return ''.join(out)


def ru_morph_tsv(pairs):
    """Per-token Russian morphology layer (H905): one row per RU token, in
    (pair, text) order — group_id, tok_index, surface, lemma, pos, case,
    number. Deterministic (see ru_morph.analyze). Additive companion to the
    para-XML/TMX/TSV; the inline НКРЯ `<w><ana/>` fold is the H906-coordinated
    step."""
    import ru_morph
    out = ['group_id\ttok_index\tsurface\tlemma\tpos\tcase\tnumber\n']
    for p in pairs:
        for i, t in enumerate(ru_morph.analyze(p['ru'])):
            out.append('\t'.join([
                _tsv_cell(p['group']), str(i),
                _tsv_cell(t['surface']), _tsv_cell(t['lemma']),
                t['pos'], t['case'], t['number'],
            ]) + '\n')
    return ''.join(out)


# Upstream ingest sentinel: a seg=ru record whose whole text is this marker
# declares the Russian side ABSENT (54 records in 6 sources, e.g. Rām
# 1:27.28), not "Russian text to annotate". The annotation layer must treat
# it as no side — otherwise it surfaces as a phantom "empty side" the gate
# cannot honestly clear. classify()'s pair semantics are untouched (their
# sentinel handling is the frozen H754/H821 export behavior; see the H6402
# report's open-questions note).
NO_RUS_SENTINEL = '{no rus data}'


def ru_units(path):
    """Every group carrying a non-empty Russian side, bilingual or not —
    {group, ru}, in natural group order.

    The RU annotation layer (W9.2 / H6402) keys off this list, NOT
    classify()'s bilingual `pairs` — the H906 lesson applied to the Russian
    side: a monolingual-RU group (no Sanskrit side present) is still Russian
    text the corpus must be self-sufficient on, so it still gets its
    annotation. Binding the layer to `pairs` would silently blank every
    Russian-only passage exactly the way the SA layer blanked the
    untranslated yuddha/uttarakāṇḍa.

    The upstream `{no rus data}` sentinel counts as NO Russian side (see
    NO_RUS_SENTINEL)."""
    units = []
    for group, d in iter_groups(path):
        ru_txt = _txt(d.get('ru'))
        if not ru_txt or ru_txt == NO_RUS_SENTINEL:
            continue
        units.append({'group': group, 'ru': ru_txt})
    units.sort(key=lambda u: natural_key(u['group']))
    return units


def ru_anno_tsv(units, annotator):
    """W9.2 (H6402): the Russian-side per-text annotation sidecar — one row
    per Cyrillic token of every Russian-bearing group, mirroring the Sanskrit
    W7/H906 emitter shape: group_id, tok_index, surface, lemma, pos, case,
    number, lemma_src (pymorphy / sanskritizm / sanskritizm-amb / unknown).

    Deterministic (see ru_annotate). Returns (tsv_text, stats) — the stats
    feed the per-source coverage report in export_report.json."""
    out = ['group_id\ttok_index\tsurface\tlemma\tpos\tcase\tnumber\tlemma_src\n']
    tokens = overrides = ambiguous = unknown = annotated_groups = 0
    for u in units:
        rows = annotator.annotate(u['ru'])
        if rows:
            annotated_groups += 1
        for i, t in enumerate(rows):
            tokens += 1
            if t['lemma_src'] == 'sanskritizm':
                overrides += 1
            elif t['lemma_src'] == 'sanskritizm-amb':
                overrides += 1
                ambiguous += 1
            elif t['lemma_src'] == 'unknown':
                unknown += 1
            out.append('\t'.join([
                _tsv_cell(u['group']), str(i),
                _tsv_cell(t['surface']), _tsv_cell(t['lemma']),
                t['pos'], t['case'], t['number'], t['lemma_src'],
            ]) + '\n')
    stats = {
        'ru_anno_stack': annotator.stack,
        'ru_anno_stack_src': annotator.stack_src,
        'ru_anno_pymorphy_available': annotator.pymorphy_available,
        'ru_anno_groups': len(units),
        'ru_anno_groups_annotated': annotated_groups,
        'ru_anno_tokens': tokens,
        'ru_anno_sanskritizm_overrides': overrides,
        'ru_anno_sanskritizm_ambiguous': ambiguous,
        'ru_anno_unknown_tokens': unknown,
        # zero-empty-sides gate input: groups with RU text but no token rows
        'ru_anno_empty_side_groups': len(units) - annotated_groups,
    }
    return ''.join(out), stats


def vidyut_diff_tsv(units, slug, dcs, analyzer):
    """The vidyut second-opinion diff against DCS gold (H906): per DCS-aligned
    group, run vidyut on the same SLP1 passage and pair tokens on the sandhi-
    folded form. Returns (tsv_text, agg) — the per-token TSV plus the aggregate
    agreement summary (form-match rate + per-feature agreement) that feeds the
    committed report. DCS is gold, vidyut is the second opinion; disagreements
    are reported, never used to override DCS.

    Takes SA units (see sa_units), not bilingual pairs — same reason as
    sa_morph_tsv."""
    import vidyut_diff
    out = ['group_id\tstatus\tform\tdcs_lemma\tvid_lemma\tdcs_upos\tvid_upos\t'
           'dcs_case\tvid_case\tdcs_gender\tvid_gender\tdcs_number\tvid_number\t'
           'lemma_agree\tpos_agree\tcase_agree\tgender_agree\tnumber_agree\n']
    all_counts = []
    for p in units:
        passage = p['group'].split(':', 1)[1] if ':' in p['group'] else ''
        gold = dcs.gold_tokens(slug, passage)
        if not gold:
            continue
        rows, counts = vidyut_diff.diff_group(gold, p['sa_slp1'], analyzer)
        all_counts.append(counts)
        for r in rows:
            out.append('\t'.join([
                _tsv_cell(p['group']), r['status'], _tsv_cell(r.get('form', '')),
                _tsv_cell(r.get('dcs_lemma', '')), _tsv_cell(r.get('vid_lemma', '')),
                r.get('dcs_upos', ''), r.get('vid_upos', ''),
                r.get('dcs_case', ''), r.get('vid_case', ''),
                r.get('dcs_gender', ''), r.get('vid_gender', ''),
                r.get('dcs_number', ''), r.get('vid_number', ''),
                _agree_cell(r.get('lemma_agree')), _agree_cell(r.get('pos_agree')),
                _agree_cell(r.get('case_agree')), _agree_cell(r.get('gender_agree')),
                _agree_cell(r.get('number_agree')),
            ]) + '\n')
    return ''.join(out), vidyut_diff.aggregate(all_counts)


def _agree_cell(v):
    """TSV cell for a tri-state agreement flag: 1 / 0 / '' (not comparable)."""
    return '' if v is None else ('1' if v else '0')


# ------------------------------------------------------- 4th emitter: CoNLL-U

CONLLU_PROVENANCE = (
    '# source_1 = Samudra Manthanam canonical JSONL (verse surface + group\n'
    '#             keys), web/corpus_builder/jsonl/<slug>.jsonl\n'
    '# source_2 = The Digital Corpus of Sanskrit (Oliver Hellwig,\n'
    '#             http://www.sanskrit-linguistics.org/dcs/), CC BY 4.0 —\n'
    '#             lemma/UPOS/FEATS per token from the pinned snapshot\n'
    '#             gasyoun/dcs-conllu via the W2 three-tier text-keyed\n'
    '#             crosswalk (nkrya_annotate.py tiers: exact/sandhi/fuzzy)\n'
    '# note = CoNLL-U emitter (H6371, Wave 7): sandhi is modeled as\n'
    '#        multiword-token range rows (sandhied surface = range row,\n'
    '#        desandhied words = interior rows); only DCS-crosswalk-covered\n'
    '#        lines are emitted — MBh full, Rām partial by construction\n'
    '#        (W2 finding). Official UD inclusion is a follow-up decision.\n')


def _surface_join(rows):
    """Reconstruct a sentence surface from CoNLL-U rows exactly the way
    conllu_validate.py does: range-row FORM covers its interior words; all
    other word FORMs join with single spaces."""
    surface = []
    in_range_hi = None
    for cols in rows:
        cid = cols[0] if cols else ''
        if '-' in cid:
            m = re.match(r'^(\d+)-(\d+)$', cid)
            in_range_hi = int(m.group(2)) if m else None
            surface.append(cols[1])
        else:
            wid = int(cid) if cid.isdigit() else None
            if in_range_hi is not None and wid is not None and wid <= in_range_hi:
                continue  # interior word: covered by the range FORM
            in_range_hi = None
            surface.append(cols[1])
    return ' '.join(surface)


def conllu(units, slug, dcs_conllu):
    """4th emitter (H6371, Wave 7): Sanskrit-side CoNLL-U from DCS path B.

    One CoNLL-U sentence per DCS-covered half-verse line, through the W2
    three-tier text-keyed crosswalk (see dcs_conllu.py). UPOS rides the
    explicit DCS->UD table (dcs_conllu.DCS_UPOS_MAP; unmapped tags pass
    through verbatim and are counted, never coerced); lemma/FEATS pass
    through verbatim (DCS feature extensions inventoried in the stats).
    Returns (conllu_text, stats) — deterministic, no clock.
    """
    import nkrya_annotate as na
    from dcs_conllu import map_upos
    out = ['# newdoc id = %s\n' % slug, CONLLU_PROVENANCE]
    st = {
        'conllu_dcs_scope': dcs_conllu.available_for(slug),
        'conllu_groups': 0, 'conllu_groups_full': 0,
        'conllu_groups_partial': 0, 'conllu_groups_zero': 0,
        'conllu_lines': 0, 'conllu_lines_exact': 0, 'conllu_lines_sandhi': 0,
        'conllu_lines_fuzzy': 0, 'conllu_lines_unmatched': 0,
        'conllu_lines_ambiguous': 0, 'conllu_sentences': 0,
        'conllu_words': 0, 'conllu_mwt_ranges': 0,
        'conllu_lemma_empty': 0, 'conllu_lemma_bad': 0,
        'conllu_text_mismatch': 0,
        'conllu_unmapped_upos': {},
        'conllu_feat_extensions': {},
    }
    unmapped = collections.Counter()
    feat_ext = collections.Counter()
    if not st['conllu_dcs_scope']:
        return ''.join(out), st
    ok_lemma = re.compile(r"^[a-zA-Zāīūṛṝḷḹṅñṭḍṇśṣṃḥ' -]+$")
    for u in units:
        st['conllu_groups'] += 1
        lines = na.split_lines(u['sa_iast'])
        st['conllu_lines'] += len(lines)
        matched = 0
        for i, ln in enumerate(lines, 1):
            tier, sent, ambiguous = dcs_conllu.match(slug, ln)
            if tier is None:
                st['conllu_lines_unmatched'] += 1
                continue
            matched += 1
            st['conllu_lines_' + tier] += 1
            if ambiguous:
                st['conllu_lines_ambiguous'] += 1
            st['conllu_sentences'] += 1
            sid = re.sub(r'\s+', '_', '%s:L%d' % (u['group'], i))
            out.append('# sent_id = %s\n' % sid)
            # DCS's own # text can disagree with its token rows (77/32,655
            # pilot sentences: unanalyzed words present in text, absent from
            # tokens). We never edit DCS data: the reconstructable surface is
            # the # text (validator E8 checks it), DCS's original rides as
            # # dcs_text and the mismatch is counted, never hidden.
            text_surface = _surface_join(sent.rows)
            if text_surface != sent.text:
                st['conllu_text_mismatch'] += 1
                out.append('# text = %s\n' % text_surface)
                out.append('# dcs_text = %s\n' % sent.text)
            else:
                out.append('# text = %s\n' % sent.text)
            out.append('# source_passage = %s\n'
                       % (u['group'].split(':', 1)[1] if ':' in u['group']
                          else u['group']))
            out.append('# source_line = %s\n' % ln)
            out.append('# dcs_sent_id = %s\n' % sent.sent_id)
            out.append('# dcs_chapter = %s\n' % sent.chapter)
            out.append('# dcs_match = %s\n' % tier)
            out.append('# dcs_ambiguous = %s\n' % ('yes' if ambiguous else 'no'))
            for row in sent.rows:
                cols = list(row)
                if len(cols) == 10 and '-' not in cols[0] and '.' not in cols[0]:
                    st['conllu_words'] += 1
                    if cols[2] in ('', '_'):
                        st['conllu_lemma_empty'] += 1
                    elif not ok_lemma.match(cols[2]):
                        st['conllu_lemma_bad'] += 1
                    mapped, bad = map_upos(cols[3])
                    if bad:
                        unmapped[cols[3]] += 1
                    cols[3] = mapped
                    if cols[5] not in ('', '_'):
                        for f in cols[5].split('|'):
                            k, _, v = f.partition('=')
                            if k == 'Formation' or (k == 'Case' and v == 'Cpd'):
                                feat_ext[f] += 1
                elif len(cols) == 10 and '-' in cols[0]:
                    st['conllu_mwt_ranges'] += 1
                out.append('\t'.join(cols) + '\n')
            out.append('\n')
        if matched == len(lines) and lines:
            st['conllu_groups_full'] += 1
        elif matched:
            st['conllu_groups_partial'] += 1
        else:
            st['conllu_groups_zero'] += 1
    st['conllu_unmapped_upos'] = dict(sorted(unmapped.items()))
    st['conllu_feat_extensions'] = dict(sorted(feat_ext.items()))
    return ''.join(out), st


# ---------------------------------------------------------------------------
# driver
# ---------------------------------------------------------------------------

def _write(path, text):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def _sanskritisms_artifact(slug, jsonl_path, sanskritisms_ctx):
    """H760 Wave 3 wiring: the per-source proper-name index, added into the
    same export bundle as the para-XML/TMX/TSV triple. Import is local so
    nkrya_export has no hard dependency on the sanskritisms package unless
    --with-sanskritisms is actually requested."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from sanskritisms.extract import ExtractionContext, build_name_index, extract_source

    ctx = sanskritisms_ctx or ExtractionContext()
    extraction = extract_source(jsonl_path, ctx=ctx)
    index = build_name_index(extraction, ctx)
    return ctx, json.dumps(index, ensure_ascii=False, indent=2) + '\n'


def export_source(slug, out_dir, jsonl_dir=JSONL_DIR, meta_dir=HERE, write=True,
                   with_sanskritisms=False, sanskritisms_ctx=None,
                   with_ru_morph=False, with_sa_morph=False, dcs_gold=None,
                   with_vidyut_diff=False, vidyut_analyzer=None,
                   with_inline_ana=False, with_ru_annotate=False,
                   ru_annotator=None, with_conllu=False, dcs_conllu=None):
    """Export one source into out_dir/<slug>/. Returns a stats dict (also
    written as export_report.json when write=True).

    with_sanskritisms=True additionally writes <slug>.sanskritisms_index.json
    into the same directory (H760 Wave 3 deliverable 3: wire the указатели
    into the export frame). sanskritisms_ctx lets a caller reuse one
    ExtractionContext (lemma pool + reverse index) across many sources
    instead of rebuilding it per call.
    """
    jsonl_path = os.path.join(jsonl_dir, slug + '.jsonl')
    if not os.path.exists(jsonl_path):
        raise FileNotFoundError(jsonl_path)
    meta = load_meta(slug, meta_dir)
    pairs, stats = classify(jsonl_path)
    if with_inline_ana and dcs_gold is None:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from dcs_align import DcsGold
        dcs_gold = DcsGold()
    artifacts = {
        slug + '.nkrya.xml': nkrya_xml(slug, pairs, meta,
                                       inline_ana=with_inline_ana, dcs=dcs_gold),
        slug + '.tmx': tmx(slug, pairs, meta),
        slug + '.tsv': tsv(pairs),
    }
    inline_ana_stats = {}
    if with_inline_ana:
        s = getattr(nkrya_xml, 'last_ana_stats', {}) or {}
        inline_ana_stats = {'inline_ana': dict(s)}
    if with_sanskritisms:
        sanskritisms_ctx, index_json = _sanskritisms_artifact(slug, jsonl_path, sanskritisms_ctx)
        artifacts[slug + '.sanskritisms_index.json'] = index_json
    if with_ru_morph:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        artifacts[slug + '.ru_morph.tsv'] = ru_morph_tsv(pairs)
    ru_anno_stats = {}
    if with_ru_annotate:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from ru_annotate import RuAnnotator
        annotator = ru_annotator or RuAnnotator()
        anno_text, ru_anno_stats = ru_anno_tsv(ru_units(jsonl_path), annotator)
        artifacts[slug + '.ru_anno.tsv'] = anno_text
    # The SA-side layers key off every Sanskrit-bearing group, NOT the bilingual
    # pairs — an untranslated source (GRETIL yuddha/uttarakāṇḍa) still has gold.
    units = sa_units(jsonl_path) if (with_sa_morph or with_vidyut_diff
                                     or with_conllu) else []
    conllu_stats = {}
    if with_conllu:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        if dcs_conllu is None:
            from dcs_conllu import DcsConllu
            dcs_conllu = DcsConllu()
        conllu_text, conllu_stats = conllu(units, slug, dcs_conllu)
        artifacts[slug + '.sa.conllu'] = conllu_text
    sa_morph_stats = {}
    if with_sa_morph:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        if dcs_gold is None:
            from dcs_align import DcsGold
            dcs_gold = DcsGold()
        artifacts[slug + '.sa_morph.tsv'] = sa_morph_tsv(units, slug, dcs_gold)
        covered = sum(1 for p in units
                      if dcs_gold.gold_tokens(
                          slug, p['group'].split(':', 1)[1] if ':' in p['group'] else ''))
        sa_morph_stats = {
            'sa_morph_dcs_available': dcs_gold.available,
            'sa_morph_units': len(units),
            'sa_morph_units_covered': covered,
            # kept under the old key so existing dashboards don't break; it now
            # counts SA units, which is a superset of the bilingual pairs.
            'sa_morph_pairs_covered': covered,
        }
    vidyut_diff_stats = {}
    if with_vidyut_diff:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        if dcs_gold is None:
            from dcs_align import DcsGold
            dcs_gold = DcsGold()
        if vidyut_analyzer is None:
            from vidyut_diff import VidyutAnalyzer
            vidyut_analyzer = VidyutAnalyzer()
        diff_text, diff_agg = vidyut_diff_tsv(units, slug, dcs_gold, vidyut_analyzer)
        artifacts[slug + '.vidyut_diff.tsv'] = diff_text
        vidyut_diff_stats = {
            'vidyut_available': vidyut_analyzer.available,
            'vidyut_diff': diff_agg,
        }
    report = {
        'slug': slug,
        'exporter_version': VERSION,
        'title': (meta.get('nkrya') or {}).get('headers_all') or meta.get('title_ru') or slug,
        'translator': (meta.get('nkrya') or {}).get('translator') or meta.get('credit'),
        'year': meta.get('year'),
        'publisher': (meta.get('nkrya') or {}).get('publisher') or meta.get('publisher'),
        'rights': meta.get('rights'),
        'nkrya_header': dict(nkrya_fields(meta, pairs)),
        'needs_review': meta.get('needs_review', True),
        **stats,
        **sa_morph_stats,
        **vidyut_diff_stats,
        **ru_anno_stats,
        **conllu_stats,
        **inline_ana_stats,
        'files': sorted(artifacts),
    }
    if write:
        dest = os.path.join(out_dir, slug)
        os.makedirs(dest, exist_ok=True)
        for name, text in artifacts.items():
            _write(os.path.join(dest, name), text)
        _write(os.path.join(dest, 'export_report.json'),
               json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    report['_artifacts'] = artifacts  # in-memory only, not serialized
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description='НКРЯ parallel triple export (H754).')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--source', help='one pilot slug')
    g.add_argument('--all-pilot', action='store_true',
                   help='export all %d pilot sources' % len(PILOT_SOURCES))
    g.add_argument('--showcase', action='store_true',
                   help='export the %d H5281 showcase sources (витрина)' % len(SHOWCASE_SOURCES))
    g.add_argument('--all-ru', action='store_true',
                   help='export EVERY seg=ru source (discover_ru_sources; ~131) — Wave 4 full-corpus freeze (H821)')
    ap.add_argument('--out', required=True, help='output directory')
    ap.add_argument('--with-sanskritisms', action='store_true',
                     help='also write <slug>.sanskritisms_index.json (H760 Wave 3)')
    ap.add_argument('--ru-morph', action='store_true',
                    help='also write <slug>.ru_morph.tsv — per-token RU morphology '
                         'layer, lemma/POS/case/number via pymorphy3 (H905)')
    ap.add_argument('--ru-annotate', action='store_true',
                    help='also write <slug>.ru_anno.tsv — the W9.2 Russian-side '
                         'per-text annotation sidecar: pymorphy-family lemma/POS/'
                         'morph per token (9.1-verdict stack, pymorphy '
                         'deterministic default) with санскритизм-lexicon lemma '
                         'overrides and normalized name-index forms (H6402)')
    ap.add_argument('--sa-morph', action='store_true',
                     help='also write <slug>.sa_morph.tsv — per-token SA morphology '
                          'anchored on DCS gold (lemma/upos/case/gender/number); needs '
                          'the local DCS sqlite (set $DCS_SQLITE) (H906)')
    ap.add_argument('--vidyut-diff', action='store_true',
                     help='also write <slug>.vidyut_diff.tsv — the vidyut second-opinion '
                          'diff against DCS gold (form-match + per-feature agreement); '
                          'needs the local DCS sqlite AND the vidyut data pack '
                          '(set $VIDYUT_DATA) (H906)')
    ap.add_argument('--conllu', action='store_true',
                    help='also write <slug>.sa.conllu — the 4th emitter: '
                         'Sanskrit-side CoNLL-U from DCS path B via the W2 '
                         'three-tier crosswalk (UPOS+lemma+FEATS per token, '
                         'sandhi as multiword-token ranges); needs the '
                         'sibling dcs-conllu sparse clone (or $DCS_CONLLU) '
                         '(H6371, Wave 7)')
    ap.add_argument('--dcs-conllu-dir', default=None,
                    help='dcs-conllu files/ directory (default: sibling '
                         'clone ~/Documents/GitHub/dcs-conllu/files or $DCS_CONLLU)')
    ap.add_argument('--inline-ana', action='store_true',
                     help='fold the morphology INTO the para-XML as НКРЯ '
                          '<w><ana lex= gr=/> per token (shared H905/H906 '
                          'scheme). RU via pymorphy3; SA only where the DCS '
                          'gold attaches to the surface end-to-end, plain text '
                          'otherwise — never guessed (H906)')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args(argv)

    if a.all_ru:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from sanskritisms.extract import discover_ru_sources
        # Raw ingest intermediates are not additional editions.
        slugs = [s for s in discover_ru_sources() if not s.endswith(('.raw', '.sanskrit'))]
    elif a.all_pilot:
        slugs = PILOT_SOURCES
    elif a.showcase:
        slugs = SHOWCASE_SOURCES
    else:
        slugs = [a.source]
    sanskritisms_ctx = None
    if a.with_sanskritisms:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from sanskritisms.extract import ExtractionContext
        sanskritisms_ctx = ExtractionContext()  # built once, reused across slugs
    ru_annotator = None
    if a.ru_annotate:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from ru_annotate import RuAnnotator
        ru_annotator = RuAnnotator()  # one pool+reverse-index, reused across slugs
        if not a.quiet:
            print('ru_anno stack: %s (%s)' % (ru_annotator.stack,
                                              ru_annotator.stack_src))
    dcs_gold = None
    if a.sa_morph or a.vidyut_diff or a.inline_ana:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from dcs_align import DcsGold
        dcs_gold = DcsGold()  # one read-only DCS connection, reused across slugs
        if not dcs_gold.available and not a.quiet:
            print('DCS sqlite not found (set $DCS_SQLITE); DCS-anchored layers '
                  'will be empty.')
    vidyut_analyzer = None
    if a.vidyut_diff:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from vidyut_diff import VidyutAnalyzer
        vidyut_analyzer = VidyutAnalyzer()  # one Chedaka, reused across slugs
        if not vidyut_analyzer.available and not a.quiet:
            print('--vidyut-diff: vidyut data pack not found (set $VIDYUT_DATA); '
                  'vidyut_diff.tsv will be empty.')
    dcs_conllu = None
    if a.conllu:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        from dcs_conllu import DcsConllu, DCS_CONLLU_DIR
        dcs_conllu = (DcsConllu(a.dcs_conllu_dir) if a.dcs_conllu_dir
                      else DcsConllu())
        if not dcs_conllu.available and not a.quiet:
            print('dcs-conllu clone not found (sibling %s or --dcs-conllu-dir; '
                  'sparse-clone recipe in dcs_conllu.py docstring); the '
                  'CoNLL-U layer will be scope-empty.'
                  % DCS_CONLLU_DIR)
    reports = []
    for slug in slugs:
        r = export_source(slug, a.out, with_sanskritisms=a.with_sanskritisms,
                           sanskritisms_ctx=sanskritisms_ctx,
                           with_ru_morph=a.ru_morph,
                           with_sa_morph=a.sa_morph, dcs_gold=dcs_gold,
                           with_vidyut_diff=a.vidyut_diff,
                           vidyut_analyzer=vidyut_analyzer,
                           with_inline_ana=a.inline_ana,
                           with_ru_annotate=a.ru_annotate,
                           ru_annotator=ru_annotator,
                           with_conllu=a.conllu, dcs_conllu=dcs_conllu)
        reports.append(r)
        if not a.quiet:
            extra = ''
            if a.conllu:
                extra = (' conllu_sent=%d conllu_lines=%d/%d'
                         % (r.get('conllu_sentences', 0),
                            r.get('conllu_lines', 0)
                            - r.get('conllu_lines_unmatched', 0),
                            r.get('conllu_lines', 0)))
            print('%-32s pairs=%-5d mono_ru=%-3d mono_sa=%-3d comm=%-5d empty=%d%s'
                  % (slug, r['pairs'], r['mono_ru'], r['mono_sa'],
                     r['commentary'], r['empty_side'], extra))
    if not a.quiet:
        print('total pairs:', sum(r['pairs'] for r in reports))
    return reports


if __name__ == '__main__':
    main()
