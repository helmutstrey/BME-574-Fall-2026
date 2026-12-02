#!/usr/bin/env python3
"""
Why did my corpus come out with no section headings?

    python3 diagnose_corpus.py custom_bme.txt

Runs on the corpus file you already built. No network, no API call.

It separates the two very different reasons a record can end up as one
undivided paragraph:

  (1) the abstracts never had sections  - basic-science journals use
      single-paragraph abstracts, so there was nothing to find; or
  (2) the abstracts had sections and the parser lost them - in which case the
      heading words are still sitting in your text as orphans, glued into the
      prose, because the markup around them was stripped before the parser
      looked for 'LABEL:'.
"""
import re
import sys
from collections import Counter

WORDS = ('BACKGROUND', 'OBJECTIVE', 'OBJECTIVES', 'AIM', 'AIMS', 'INTRODUCTION',
         'PURPOSE', 'METHODS', 'METHOD', 'MATERIALS AND METHODS', 'RESULTS',
         'FINDINGS', 'DISCUSSION', 'CONCLUSION', 'CONCLUSIONS', 'SIGNIFICANCE')

path = sys.argv[1] if len(sys.argv) > 1 else 'custom_bme.txt'
text = open(path, encoding='utf-8').read()

delims = re.findall(r'^=== .+ ===$', text, re.M)
sep = delims[0] if delims else '=== ABSTRACT ==='
records = [r.strip() for r in text.split(sep) if r.strip()]

on_own_line = Counter()
for r in records:
    for ln in r.split('\n'):
        if ln.strip().upper() in WORDS:
            on_own_line[ln.strip().upper()] += 1
with_heading = sum(1 for r in records
                   if any(ln.strip().upper() in WORDS for ln in r.split('\n')))

# an orphan: a heading word appearing mid-prose rather than on its own line
orphan = Counter()
for r in records:
    body = ' '.join(ln for ln in r.split('\n') if ln.strip().upper() not in WORDS)
    for w in WORDS:
        orphan[w] += len(re.findall(r'(?<![A-Za-z])%s(?![A-Za-z])' % w, body, re.I))
orphan_records = sum(
    1 for r in records
    if any(re.search(r'(?<![A-Za-z])%s(?![A-Za-z])' % w,
                     ' '.join(ln for ln in r.split('\n')
                              if ln.strip().upper() not in WORDS), re.I)
           for w in WORDS))

print('file            : %s' % path)
print('characters      : %s' % format(len(text), ','))
print('delimiter       : %r' % sep)
print('records         : %d' % len(records))
print('records with a heading on its own line : %d  (%.0f%%)'
      % (with_heading, 100 * with_heading / max(1, len(records))))
print('records with a heading word stranded in the prose: %d  (%.0f%%)'
      % (orphan_records, 100 * orphan_records / max(1, len(records))))
if on_own_line:
    print('headings found  : %s' % dict(on_own_line.most_common()))
if sum(orphan.values()):
    print('orphan words    : %s'
          % dict((k, v) for k, v in orphan.most_common() if v))

print()
if with_heading > 0.5 * len(records):
    print('VERDICT: the parser is working. Most records have real sections.')
elif orphan_records > 0.2 * len(records):
    print('VERDICT: PARSER BUG. The abstracts DID have sections - the heading')
    print('         words are still in your text, stranded in the prose - but')
    print('         the markup around them was stripped before the parser')
    print('         looked for "LABEL:". Apply the normalise_headings() patch')
    print('         and re-run the builder.')
else:
    print('VERDICT: these abstracts genuinely had no sections. Basic-science')
    print('         journals print single-paragraph abstracts; structured')
    print('         BACKGROUND/METHODS/RESULTS labels are a clinical-journal')
    print('         convention. Nothing is broken. See the notes on what to do.')
