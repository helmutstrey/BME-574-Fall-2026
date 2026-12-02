#!/usr/bin/env python3
"""
BME 574 Assignment 6 - build a training corpus.

Replaces make_bme_corpus.py and build_corpus_from_pubmedrct.py. One tool, two
sources, because the choice between them is a real decision about your project:

  --source europepmc   live fetch, any topic you like, CC-licensed only.
                       Most of the literature outside clinical trials has
                       UNSTRUCTURED abstracts - one paragraph, no
                       BACKGROUND/METHODS/RESULTS headings. You will get a
                       corpus with no section structure, and the script says so.

  --source pubmedrct   randomised-controlled-trial abstracts from the PubMed
                       200k RCT dump. Every abstract is structured, because
                       clinical journals require it. This is how the shipped
                       input.txt was built. Only clinical topics are available.

Both write the same record format and the same manifest, so everything
downstream is unchanged.

QUICK START
-----------
    # see what one Europe PMC record actually looks like (settles arguments)
    python3 make_corpus.py --probe --topic 'crispr=CRISPR OR Cas9'

    # a corpus on your own topics
    python3 make_corpus.py --source europepmc \\
        --topic 'optogenetics=opsin OR photostimulation OR "optical stimulation"' \\
        --topic 'crispr=CRISPR OR Cas9 OR "gene editing"' \\
        --out custom.txt --manifest custom_manifest.csv

    # a structured corpus on clinical topics, like the shipped one
    python3 make_corpus.py --source pubmedrct --download \\
        --topic 'cardiac=\\b(ECG|arrhythmi\\w*|atrial fibrillation)\\b' \\
        --topic 'imaging=\\b(MRI|ultrasound|tomograph\\w*)\\b' \\
        --out clinical.txt --manifest clinical_manifest.csv

Needs the standard library, plus `requests` for --source europepmc.
"""
import argparse
import csv
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from urllib.parse import urlencode

EPMC = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
RCT_BASE = ('https://raw.githubusercontent.com/Franck-Dernoncourt/'
            'pubmed-rct/master/PubMed_20k_RCT')

TARGET_CHARS = 1_115_000        # the assignment's target
TOLERANCE = 0.02                # +/- 2%
PAGE_SIZE = 100
SLEEP = 0.4

OK_LICENCES = ('cc by', 'cc-by', 'cc by-nc', 'cc-by-nc', 'cc by-nc-nd',
               'cc by-sa', 'cc0', 'cc 0')

SECTION_WORDS = ('BACKGROUND', 'OBJECTIVE', 'OBJECTIVES', 'AIM', 'AIMS',
                 'INTRODUCTION', 'PURPOSE', 'METHODS', 'METHOD',
                 'MATERIALS AND METHODS', 'RESULTS', 'FINDINGS', 'DISCUSSION',
                 'CONCLUSION', 'CONCLUSIONS', 'SIGNIFICANCE')
_ALT = '|'.join(sorted(SECTION_WORDS, key=len, reverse=True))

# 'BACKGROUND:' in plain text - what the old script handled, and all it handled.
SECTION_RE = re.compile(r'(?:^|\s)(' + _ALT + r')\s*:\s*', re.I)

# The two ways a section label can arrive wrapped in markup. Both must be
# converted to the 'LABEL:' form BEFORE the tags are stripped, or the label is
# flattened into the prose (<h4>) or deleted outright (Label="...").
LABEL_ATTR_RE = re.compile(
    r'<\w+[^>]*\blabel\s*=\s*["\']\s*(' + _ALT + r')[^"\']*["\'][^>]*>', re.I)
HEAD_TAG_RE = re.compile(
    r'<(h[1-6]|title|b|strong)\b[^>]*>\s*(' + _ALT + r')\s*:?\s*</\1>', re.I)

GREEK = {'α': 'alpha', 'β': 'beta', 'γ': 'gamma',
         'δ': 'delta', 'κ': 'kappa', 'λ': 'lambda',
         'σ': 'sigma', 'χ': 'chi', 'ω': 'omega',
         'τ': 'tau', 'θ': 'theta'}


# ==========================================================================
# text cleaning
# ==========================================================================
def normalise_headings(s):
    """Rescue section labels that arrive inside markup. Runs before stripping."""
    s = LABEL_ATTR_RE.sub(lambda m: ' %s: ' % m.group(1).upper(), s)
    s = HEAD_TAG_RE.sub(lambda m: ' %s: ' % m.group(2).upper(), s)
    return s


def strip_markup(s):
    s = re.sub(r'<[^>]{1,80}>', ' ', s)
    s = s.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
    return re.sub(r'&[a-zA-Z]{2,10};', ' ', s)


def asciify(s):
    """Collapse to a small, predictable character set.

    A character-level model spends one embedding row per distinct symbol, so
    every stray en-dash is a row it must learn from a handful of examples.
    """
    for g, name in GREEK.items():
        s = s.replace(g, name)
    s = (s.replace('‘', "'").replace('’', "'").replace('`', "'")
          .replace('“', '"').replace('”', '"')
          .replace('–', '-').replace('—', '-').replace('−', '-')
          .replace('±', '+/-').replace('≥', '>=').replace('≤', '<=')
          .replace('µ', 'u').replace('μ', 'u')
          .replace('°', ' deg ').replace(' ', ' '))
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(c for c in s if 32 <= ord(c) < 127 or c == '\n')
    return re.sub(r'[ \t]{2,}', ' ', s).strip()


def format_abstract(abstract):
    """Promote each section heading to its own line. Returns '' if empty."""
    text = asciify(strip_markup(normalise_headings(abstract)))
    if not text:
        return ''
    parts, last = [], 0
    for m in SECTION_RE.finditer(text):
        if m.start() > last:
            parts.append((None, text[last:m.start()]))
        parts.append((m.group(1).upper(), None))
        last = m.end()
    parts.append((None, text[last:]))

    out, heading = [], None
    for head, body in parts:
        if head is not None:
            heading = head
            continue
        body = (body or '').strip()
        if not body:
            continue
        out.append((heading + '\n' + body) if heading else body)
        heading = None
    return '\n\n'.join(out)


def has_sections(body):
    return any(ln.strip() in SECTION_WORDS for ln in body.split('\n'))



# ==========================================================================
# corpus statistics - group 1's day-one measurement, no model required
# ==========================================================================
def corpus_stats(text, delimiter='=== ABSTRACT ==='):
    """Everything you can learn about a corpus without training anything."""
    import gzip as _gz
    recs = [r.strip() for r in text.split(delimiter) if r.strip()]
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    comp = len(_gz.compress(text.encode('utf-8'), 9))
    grams = [text[i:i + 12] for i in range(0, max(0, len(text) - 12), 3)]
    seen, repeated = set(), 0
    for g in grams:
        if g in seen:
            repeated += 1
        else:
            seen.add(g)
    return {
        'characters': len(text),
        'records': len(recs),
        'mean_record': len(text) / max(1, len(recs)),
        'vocab': len(set(text)),
        'gzip_bits_per_char': 8 * comp / max(1, len(text)),
        'with_sections': sum(1 for r in recs if has_sections(r)) / max(1, len(recs)),
        'type_token_ratio': len(set(w.lower() for w in words)) / max(1, len(words)),
        'repeated_12grams': repeated / max(1, len(grams)),
    }


def print_stats_table(named):
    """named: list of (label, stats dict)."""
    rows = [
        ('characters',            'characters',         '{:,.0f}'),
        ('records',               'records',            '{:,.0f}'),
        ('mean record (chars)',   'mean_record',        '{:,.0f}'),
        ('vocabulary size',       'vocab',              '{:,.0f}'),
        ('gzip bits/char',        'gzip_bits_per_char', '{:.3f}'),
        ('records with sections', 'with_sections',      '{:.1%}'),
        ('type-token ratio',      'type_token_ratio',   '{:.4f}'),
        ('repeated 12-grams',     'repeated_12grams',   '{:.1%}'),
    ]
    w = max(22, max(len(lbl) for lbl, _, _ in rows) + 1)
    print('\n%-*s %s' % (w, '', '  '.join('%>14s'.replace('%>', '%') % n[:14]
                                           for n, _ in named)))
    print('-' * (w + 16 * len(named)))
    for lbl, key, fmt in rows:
        cells = '  '.join(('%14s' % fmt.format(s[key])) for _, s in named)
        print('%-*s %s' % (w, lbl, cells))
    if len(named) == 2:
        a, b = named[0][1], named[1][1]
        print()
        print('gzip gap        : %+.3f bits/char  (%s is the more repetitive text)'
              % (b['gzip_bits_per_char'] - a['gzip_bits_per_char'],
                 named[0][0] if a['gzip_bits_per_char'] < b['gzip_bits_per_char']
                 else named[1][0]))
        print('A model that reaches 1.9 bits/char on the left corpus and 1.9 on')
        print('the right has NOT done equally well - compare each against its own')
        print('gzip floor. That gap is your measurement, not the loss.')


def strip_sections(text, delimiter):
    """Remove every section heading line, keeping the prose. The ablation
    group 1's brief asks for: same content, template removed."""
    out = []
    for r in text.split(delimiter):
        if not r.strip():
            continue
        body = [ln for ln in r.split('\n') if ln.strip() not in SECTION_WORDS]
        body = re.sub(r'\n{3,}', '\n\n', '\n'.join(body)).strip()
        out.append(delimiter + '\n' + body + '\n\n')
    return ''.join(out)


# ==========================================================================
# source: Europe PMC
# ==========================================================================
def epmc_get(session, query, cursor, cache_dir=None):
    params = {'query': query, 'format': 'json', 'resultType': 'core',
              'pageSize': PAGE_SIZE, 'cursorMark': cursor}
    url = EPMC + '?' + urlencode(params)
    if cache_dir:
        key = re.sub(r'\W+', '_', query)[:60] + '_' + re.sub(r'\W+', '', cursor)[:24]
        path = os.path.join(cache_dir, key + '.json')
        if os.path.exists(path):
            return json.load(open(path, encoding='utf-8'))
    for attempt in range(4):
        try:
            r = session.get(url, timeout=60)
            if r.status_code == 200:
                data = r.json()
                if cache_dir:
                    os.makedirs(cache_dir, exist_ok=True)
                    json.dump(data, open(path, 'w', encoding='utf-8'))
                return data
            print('    HTTP %s (attempt %d)' % (r.status_code, attempt + 1))
        except Exception as exc:                            # noqa: BLE001
            print('    %s (attempt %d)' % (exc, attempt + 1))
        time.sleep(2 * (attempt + 1))
    raise SystemExit('Europe PMC did not answer. The script is safe to re-run; '
                     'use --cache so a retry does not refetch what you have.')


def epmc_query(topic_query, years, pub_types):
    q = ('%s AND OPEN_ACCESS:y AND HAS_ABSTRACT:y AND '
         'FIRST_PDATE:[%d-01-01 TO %d-12-31]' % (topic_query, years[0], years[1]))
    if pub_types:
        q += ' AND (' + ' OR '.join('PUB_TYPE:"%s"' % p for p in pub_types) + ')'
    return q


def epmc_record(rec, topic, lo, hi):
    """Europe PMC result dict -> our record dict, or None if it does not qualify."""
    lic = (rec.get('license') or '').strip().lower()
    if lic not in OK_LICENCES:
        return None
    body = format_abstract(rec.get('abstractText') or '')
    if not (lo <= len(body) <= hi):
        return None
    return {
        'topic': topic,
        'pmid': rec.get('pmid', ''),
        'pmcid': rec.get('pmcid', ''),
        'doi': rec.get('doi', ''),
        'year': rec.get('pubYear', ''),
        'journal': ((rec.get('journalInfo') or {}).get('journal') or {}).get('title', ''),
        'licence': lic,
        'title': asciify(strip_markup(rec.get('title', ''))),
        'body': body,
    }


def harvest_epmc(session, topics, want, years, pub_types, lo, hi, cache):
    pool = []
    for topic, tq in topics:
        print('fetching %s ...' % topic)
        full = epmc_query(tq, years, pub_types)
        got, cursor, seen_cursors, scanned = [], '*', set(), 0
        while len(got) < want:
            data = epmc_get(session, full, cursor, cache)
            results = (data.get('resultList') or {}).get('result') or []
            if cursor == '*':
                print('  hitCount %s' % format(data.get('hitCount', 0), ','))
            if not results:
                break
            for raw in results:
                scanned += 1
                r = epmc_record(raw, topic, lo, hi)
                if r:
                    got.append(r)
                if len(got) >= want:
                    break
            cursor = data.get('nextCursorMark')
            if not cursor or cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            time.sleep(SLEEP)
        n_sec = sum(1 for r in got if has_sections(r['body']))
        print('  scanned %d, kept %d CC-licensed; %d of those have section '
              'headings (%.0f%%)'
              % (scanned, len(got), n_sec, 100 * n_sec / max(1, len(got))))
        pool.append(got)
    return pool


def probe(session, topics, years, pub_types, cache):
    """Fetch ONE record and show exactly what the API returns. No guessing."""
    topic, tq = topics[0]
    data = epmc_get(session, epmc_query(tq, years, pub_types), '*', cache)
    results = (data.get('resultList') or {}).get('result') or []
    print('hitCount: %s' % format(data.get('hitCount', 0), ','))
    if not results:
        sys.exit('no results - widen the query or the year range')
    rec = results[0]
    print('\nfields present: %s' % ', '.join(sorted(rec.keys())))
    for k in ('pmid', 'pmcid', 'doi', 'pubYear', 'license', 'isOpenAccess'):
        print('  %-14s %r' % (k, rec.get(k)))
    raw = rec.get('abstractText') or ''
    print('\n--- raw abstractText, first 900 characters -------------------')
    print(raw[:900])
    print('--------------------------------------------------------------')
    print('contains "<"            : %s' % ('<' in raw))
    print('matches LABEL: pattern  : %s' % bool(SECTION_RE.search(raw)))
    print('matches <h4>Label</h4>  : %s' % bool(HEAD_TAG_RE.search(raw)))
    print('matches Label="..."     : %s' % bool(LABEL_ATTR_RE.search(raw)))
    body = format_abstract(raw)
    print('\n--- after cleaning -------------------------------------------')
    print(body[:900])
    print('--------------------------------------------------------------')
    print('section headings recovered: %d'
          % sum(1 for ln in body.split('\n') if ln.strip() in SECTION_WORDS))


# ==========================================================================
# source: PubMed RCT dump
# ==========================================================================
def download_rct(raw_dir):
    import urllib.request
    os.makedirs(raw_dir, exist_ok=True)
    for split in ('train', 'dev', 'test'):
        path = os.path.join(raw_dir, split + '.txt')
        if os.path.exists(path):
            print('  %s.txt already here' % split)
            continue
        print('  downloading %s.txt ...' % split)
        urllib.request.urlretrieve('%s/%s.txt' % (RCT_BASE, split), path)
        print('    %s bytes' % format(os.path.getsize(path), ','))


def read_rct(path):
    pmid, rows = None, []
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            line = line.rstrip('\n')
            if line.startswith('###'):
                if pmid and rows:
                    yield pmid, rows
                pmid, rows = line[3:].strip(), []
            elif '\t' in line:
                label, sent = line.split('\t', 1)
                if label in SECTION_WORDS:
                    rows.append((label, sent))
    if pmid and rows:
        yield pmid, rows


def detokenize(s):
    """Undo the dump's whitespace tokenisation."""
    s = s.replace(' ', ' ')
    s = re.sub(r'\s+([,;:.!?%])', r'\1', s)
    s = re.sub(r'\(\s+', '(', s)
    s = re.sub(r'\s+\)', ')', s)
    s = re.sub(r'\[\s+', '[', s)
    s = re.sub(r'\s+\]', ']', s)
    s = re.sub(r'(\d)\.(\s+)(\d)', r'\1.\3', s)
    s = re.sub(r"\s+'s\b", "'s", s)
    s = re.sub(r'\s*/\s*', '/', s)
    return re.sub(r'\s{2,}', ' ', s).strip()


def render_rct(rows):
    merged, order = {}, []
    for label, sent in rows:
        if label not in merged:
            merged[label] = []
            order.append(label)
        merged[label].append(detokenize(sent))
    out = []
    for label in order:
        body = asciify(' '.join(merged[label]))
        if body:
            out.append(label + '\n' + body)
    return '\n\n'.join(out)


def harvest_rct(raw_dir, topics, lo, hi):
    rx = [(name, re.compile(pat, re.I)) for name, pat in topics]
    seen, pool = set(), {name: [] for name, _ in topics}
    for split in ('train', 'dev', 'test'):
        path = os.path.join(raw_dir, split + '.txt')
        if not os.path.exists(path):
            sys.exit('missing %s - run with --download' % path)
        for pmid, rows in read_rct(path):
            if pmid in seen:
                continue
            seen.add(pmid)
            labels = {l for l, _ in rows}
            if not {'METHODS', 'RESULTS', 'CONCLUSIONS'} <= labels:
                continue
            body = render_rct(rows)
            if not (lo <= len(body) <= hi):
                continue
            for name, r in rx:
                if r.search(body):
                    pool[name].append({
                        'topic': name, 'pmid': pmid, 'pmcid': '', 'doi': '',
                        'year': '', 'journal': '', 'licence': 'see note',
                        'title': '', 'body': body})
                    break
    for name, _ in topics:
        got = pool[name]
        n_sec = sum(1 for r in got if has_sections(r['body']))
        print('  %-14s %5d abstracts; %d structured (%.0f%%)'
              % (name, len(got), n_sec, 100 * n_sec / max(1, len(got))))
    return [pool[name] for name, _ in topics]


# ==========================================================================
# assembly
# ==========================================================================
def interleave(pool):
    """Round-robin the topics so the tail of the file is not all one subject.

    Deduplicates on the first identifier a record actually has. The old version
    keyed on pmid alone, and since preprints and PMC-only articles come back
    with pmid == '', the first one claimed '' and every later one was dropped.
    """
    ordered, seen = [], set()
    for i in range(max((len(p) for p in pool), default=0)):
        for p in pool:
            if i >= len(p):
                continue
            r = p[i]
            key = r['pmid'] or r['pmcid'] or r['doi'] or r['title'][:80] or r['body'][:80]
            if key in seen:
                continue
            seen.add(key)
            ordered.append(r)
    return ordered


def build_text(ordered, target, delimiter, include_title):
    def one(r):
        head = ('TITLE\n' + r['title'] + '\n\n') if (include_title and r['title']) else ''
        return delimiter + '\n' + head + r['body'] + '\n\n'

    def select(pool):
        chunks, kept, total = [], [], 0
        for r in pool:
            rec = one(r)
            if total + len(rec) > target:
                continue
            chunks.append(rec)
            kept.append(r)
            total += len(rec)
        return ''.join(chunks), kept

    # Re-apply the rare-character rule to the SELECTION, topping the corpus back
    # up each time, until every surviving symbol is common enough to learn.
    #
    # Two guards learned the hard way:
    #   - the threshold scales with corpus size. A fixed count of 20 is one
    #     occurrence per 55k characters at 1.1 MB, but at 60k it throws away
    #     anything seen fewer than 20 times, which on a small corpus is most of
    #     the digits.
    #   - letters and digits are never grounds for dropping a record. A rare
    #     digit is still a digit the model must know; deleting records to
    #     eliminate '5' is not cleaning, it is damage. Only symbols qualify.
    threshold = max(8, int(target / 50_000))
    for _ in range(8):
        text, kept = select(ordered)
        rare = {ch for ch, n in Counter(text).items()
                if n < threshold and not ch.isalnum() and ch not in ' \n'}
        if not rare:
            break
        print('dropping records with rare symbols (seen < %d times): %r'
              % (threshold, ''.join(sorted(rare))))
        ordered = [r for r in ordered if not (set(one(r)) & rare)]
    return text, kept


def report(text, kept, delimiter, args):
    n_sec = sum(1 for r in kept if has_sections(r['body']))
    vocab = sorted(set(text))
    print()
    print('characters      : %s   (target %s +/- %d%%)'
          % (format(len(text), ','), format(args.chars, ','),
             int(args.tolerance * 100)))
    print('records         : %d' % len(kept))
    print('mean record     : %d characters' % (len(text) / max(1, len(kept))))
    print('vocab size      : %d' % len(vocab))
    print('vocab           : %r' % ''.join(vocab))
    print('with sections   : %d of %d  (%.0f%%)'
          % (n_sec, len(kept), 100 * n_sec / max(1, len(kept))))
    print('by topic        : %s' % dict(Counter(r['topic'] for r in kept)))
    print('by licence      : %s' % dict(Counter(r['licence'] for r in kept)))

    if n_sec < 0.2 * len(kept):
        print()
        print('NOTE: this corpus is mostly UNSTRUCTURED - single-paragraph')
        print('      abstracts with no BACKGROUND/METHODS/RESULTS headings.')
        print('      That is normal outside clinical journals and nothing is')
        print('      broken, but decide deliberately whether it is what you')
        print('      want. If your project needs section structure, either use')
        print('      --source pubmedrct or add --pub-type "Randomized')
        print('      Controlled Trial". If it does not, consider')
        print('      --delimiter "=== PAPER ===" --include-title so your records')
        print('      still have one piece of learnable structure.')

    # self-check: the file must split back into exactly the records we counted
    back = [r for r in text.split(delimiter) if r.strip()]
    assert len(back) == len(kept), 'delimiter collides with the text itself'
    print('\nself-check      : splits back into %d records OK' % len(back))



def build_pair(ordered, args):
    """GROUP 1: two corpora from one pool, split on whether the abstract really
    has section headings. Same topics, same size, same everything else - which
    is the only way the comparison means anything."""
    templated = [r for r in ordered if has_sections(r['body'])]
    prose = [r for r in ordered if not has_sections(r['body'])]
    print('\npool: %d records -> %d with section headings, %d without'
          % (len(ordered), len(templated), len(prose)))

    stem = args.out[:-4] if args.out.endswith('.txt') else args.out
    sides = []
    for label, recs in (('templated', templated), ('prose', prose)):
        if not recs:
            print('\n  %s arm is EMPTY.' % label)
            continue
        text, kept = build_text(recs, args.chars, args.delimiter, args.include_title)
        sides.append([label, recs, text, kept])

    # Equalise. Two corpora of different sizes are not comparable, and the
    # smaller arm is always the binding constraint - so repack BOTH to the
    # length the shorter one actually reached.
    if len(sides) == 2:
        target = min(len(sides[0][2]), len(sides[1][2]))
        if abs(len(sides[0][2]) - len(sides[1][2])) > 0.005 * target:
            print('\nequalising both arms to %s characters (the %s arm could not '
                  'go further)' % (format(target, ','),
                                   min(sides, key=lambda x: len(x[2]))[0]))
            for side in sides:
                side[2], side[3] = build_text(side[1], target, args.delimiter,
                                              args.include_title)

    arms, named = [], []
    for label, _recs, text, kept in sides:
        arms.append((label, text, kept, '%s_%s.txt' % (stem, label),
                     '%s_%s_manifest.csv' % (stem, label)))
        named.append((label, corpus_stats(text, args.delimiter)))

    lo_c = int(args.chars * (1 - args.tolerance))
    short = [l for l, t, _, _, _ in arms if len(t) < lo_c]

    for label, text, kept, path, man in arms:
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        with open(man, 'w', encoding='utf-8', newline='') as fh:
            w = csv.writer(fh)
            w.writerow(['pmid', 'pmcid', 'doi', 'year', 'journal', 'licence',
                        'topic', 'chars', 'has_sections', 'title'])
            for r in kept:
                w.writerow([r['pmid'], r['pmcid'], r['doi'], r['year'],
                            r['journal'], r['licence'], r['topic'],
                            len(r['body']), int(has_sections(r['body'])), r['title']])
        print('wrote %s (%s chars) and %s'
              % (path, format(len(text), ','), man))

    if named:
        print_stats_table(named)

    if len(arms) == 2:
        a, b = len(arms[0][1]), len(arms[1][1])
        spread = abs(a - b) / max(1, min(a, b))
        print('size difference between arms: %s characters (%.2f%%)'
              % (format(abs(a - b), ','), 100 * spread))
        if spread > 0.01:
            print('  Over 1%. Records are packed whole, so this is as close as these')
            print('  record lengths allow. Note it in the report, or trim the longer')
            print('  file by hand at a "%s" boundary.' % args.delimiter)

    if len(arms) < 2:
        got = arms[0][0] if arms else 'neither'
        print('\nONE ARM ONLY (%s). Structured headings are a clinical-journal'
              % got)
        print('convention, so a pure basic-science topic yields no templated arm and')
        print('a pure trials query yields no prose arm. This is normal, not a bug.')
        if got == 'templated':
            print('\nBest fix - make the prose arm out of this same text:')
            print('    python3 make_corpus.py --strip-sections %s --out %s'
                  % (arms[0][3], '%s_prose.txt' % stem))
            print('That deletes the heading lines and keeps every word of the prose,')
            print('so the two arms differ in the template and in NOTHING ELSE. It is')
            print('a cleaner experiment than two different literatures, because there')
            print('is no subject matter confound left to argue about.')
        elif got == 'prose':
            print('\nTo get a templated arm, either add a clinical topic')
            print('(--topic trials="..." --pub-type "Randomized Controlled Trial"),')
            print('or build it from the trials dataset:')
            print('    python3 make_corpus.py --source pubmedrct --download \\')
            print('        --topic any=x --out %s_templated.txt' % stem)
            print('and declare that the arms then differ in subject as well as genre.')
    elif short:
        print('\nBOTH ARMS SHORT of the %s characters the spec asks for.'
              % format(lo_c, ','))
        print('Matched arms at a smaller size are still a valid comparison - but')
        print('say in the report that you ran at %s characters and why. To fix it,'
              % format(min(len(t) for _, t, _, _, _ in arms), ','))
        print('widen the topics: raise --per-topic, widen --years, or add another')
        print('--topic. The binding arm is whichever kind of abstract your topics')
        print('produce less of - %d templated vs %d prose records in the pool.'
              % (len(templated), len(prose)))
    else:
        print('\nBoth arms at target. Before you train anything, note the gzip')
        print('bits/char above: that is the floor each model has to beat, and the')
        print('gap between model and floor - not the loss - is your result.')


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--source', choices=('europepmc', 'pubmedrct'),
                    default='europepmc')
    ap.add_argument('--topic', action='append', default=[], metavar='NAME=QUERY',
                    help='repeatable. For europepmc, QUERY is Europe PMC search '
                         'syntax; for pubmedrct it is a Python regex.')
    ap.add_argument('--out', default='corpus.txt')
    ap.add_argument('--manifest', default='corpus_manifest.csv')
    ap.add_argument('--chars', type=int, default=TARGET_CHARS)
    ap.add_argument('--tolerance', type=float, default=TOLERANCE)
    ap.add_argument('--delimiter', default='=== ABSTRACT ===')
    ap.add_argument('--include-title', action='store_true',
                    help='emit a TITLE section in every record')
    ap.add_argument('--min-record', type=int, default=600)
    ap.add_argument('--max-record', type=int, default=2600)
    ap.add_argument('--per-topic', type=int, default=400)
    ap.add_argument('--years', default='2015-2024')
    ap.add_argument('--pub-type', action='append', default=[],
                    help='europepmc only, repeatable, e.g. --pub-type '
                         '"Randomized Controlled Trial"')
    ap.add_argument('--cache', default=None, help='europepmc only: cache raw JSON here')
    ap.add_argument('--raw', default='raw_pubmedrct', help='pubmedrct only')
    ap.add_argument('--download', action='store_true', help='pubmedrct only')
    ap.add_argument('--from-json', default=None,
                    help='offline: a JSON list of Europe PMC-shaped records')
    ap.add_argument('--probe', action='store_true',
                    help='fetch one record, show the raw abstractText, exit')
    ap.add_argument('--no-size-gate', action='store_true')
    ap.add_argument('--pair', action='store_true',
                    help='GROUP 1: build two corpora from one fetch - a templated '
                         'arm (abstracts that really have section headings) and a '
                         'prose arm (those that do not), same topics, same size. '
                         'Writes <out stem>_templated.txt and _prose.txt.')
    ap.add_argument('--compare', nargs='+', default=None, metavar='FILE',
                    help='no fetching: print the statistics table for existing '
                         'corpus files and exit')
    ap.add_argument('--strip-sections', default=None, metavar='FILE',
                    help='no fetching: write --out as FILE with every section '
                         'heading line removed. The ablation group 1 wants: same '
                         'content, template deleted.')
    args = ap.parse_args()

    # ---- the two offline modes, before anything needs topics or a network ----
    if args.compare:
        named = []
        for f in args.compare:
            txt = open(f, encoding='utf-8').read()
            d = re.findall(r'^=== .+ ===$', txt, re.M)
            named.append((os.path.basename(f).replace('.txt', ''),
                          corpus_stats(txt, d[0] if d else args.delimiter)))
        print_stats_table(named)
        return

    if args.strip_sections:
        txt = open(args.strip_sections, encoding='utf-8').read()
        d = re.findall(r'^=== .+ ===$', txt, re.M)
        sep = d[0] if d else args.delimiter
        out = strip_sections(txt, sep)
        with open(args.out, 'w', encoding='utf-8') as fh:
            fh.write(out)
        print('wrote %s' % args.out)
        print_stats_table([('with sections', corpus_stats(txt, sep)),
                           ('stripped', corpus_stats(out, sep))])
        lo_c = int(args.chars * (1 - args.tolerance))
        if len(out) < lo_c:
            scaled = int(args.chars * len(txt) / max(1, len(out)))
            print('\nThe stripped file is %s characters - below the %s the spec'
                  % (format(len(out), ','), format(lo_c, ',')))
            print('allows, because the headings you deleted WERE part of the count.')
            print('Rebuild the templated arm slightly larger and strip that instead:')
            print('    python3 make_corpus.py ... --chars %d --out big.txt' % scaled)
            print('    python3 make_corpus.py --strip-sections big.txt --out prose.txt')
            print('Then trim the templated arm to match, so both arms are equal size.')
        return

    topics = []
    for t in args.topic:
        if '=' not in t:
            sys.exit('--topic needs NAME=QUERY, got %r' % t)
        name, q = t.split('=', 1)
        topics.append((name.strip(), q.strip()))
    if not topics:
        sys.exit('give at least one --topic NAME=QUERY')

    y0, y1 = (int(v) for v in args.years.split('-'))
    lo, hi = args.min_record, args.max_record

    if args.from_json:
        raw = json.load(open(args.from_json, encoding='utf-8'))
        pool = [[r for r in (epmc_record(x, topics[0][0], lo, hi) for x in raw) if r]]
        print('loaded %d records from %s, %d qualify'
              % (len(raw), args.from_json, len(pool[0])))
    elif args.source == 'europepmc':
        try:
            import requests
        except ImportError:
            sys.exit('pip install requests')
        session = requests.Session()
        session.headers['User-Agent'] = 'BME574-corpus-builder/2.0 (teaching)'
        if args.probe:
            probe(session, topics, (y0, y1), args.pub_type, args.cache)
            return
        pool = harvest_epmc(session, topics, args.per_topic, (y0, y1),
                            args.pub_type, lo, hi, args.cache)
    else:
        if args.download:
            download_rct(args.raw)
        print('reading %s ...' % args.raw)
        pool = harvest_rct(args.raw, topics, lo, hi)

    if not any(pool):
        sys.exit('Nothing qualified. Widen the query, the year range or '
                 '--min-record/--max-record, and check --probe output.')

    ordered = interleave(pool)

    if args.pair:
        build_pair(ordered, args)
        return

    text, kept = build_text(ordered, args.chars, args.delimiter, args.include_title)
    report(text, kept, args.delimiter, args)

    lo_c = int(args.chars * (1 - args.tolerance))
    hi_c = int(args.chars * (1 + args.tolerance))
    if not args.no_size_gate and not lo_c <= len(text) <= hi_c:
        sys.exit('\nFAILED: %s characters, need %s-%s. Collect more (raise '
                 '--per-topic, widen --years, add a --topic) or pass '
                 '--no-size-gate to write it anyway.'
                 % (format(len(text), ','), format(lo_c, ','), format(hi_c, ',')))

    with open(args.out, 'w', encoding='utf-8') as fh:
        fh.write(text)
    with open(args.manifest, 'w', encoding='utf-8', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['pmid', 'pmcid', 'doi', 'year', 'journal', 'licence',
                    'topic', 'chars', 'has_sections', 'title'])
        for r in kept:
            w.writerow([r['pmid'], r['pmcid'], r['doi'], r['year'], r['journal'],
                        r['licence'], r['topic'], len(r['body']),
                        int(has_sections(r['body'])), r['title']])
    print('\nwrote %s and %s' % (args.out, args.manifest))


if __name__ == '__main__':
    main()
