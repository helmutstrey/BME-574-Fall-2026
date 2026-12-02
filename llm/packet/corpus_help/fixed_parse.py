#!/usr/bin/env python3
"""Patched format_abstract: recovers sections whether Europe PMC delivers them
as 'LABEL:' text, as <h4>Label</h4> tags, or as Label="..." attributes."""
import re, unicodedata

SECTION_WORDS = ('BACKGROUND','OBJECTIVE','OBJECTIVES','AIM','AIMS','INTRODUCTION',
 'PURPOSE','METHODS','METHOD','MATERIALS AND METHODS','RESULTS','FINDINGS',
 'DISCUSSION','CONCLUSION','CONCLUSIONS','SIGNIFICANCE')
_ALT = '|'.join(sorted(SECTION_WORDS, key=len, reverse=True))
SECTION_RE = re.compile(r'(?:^|\s)(' + _ALT + r')\s*:\s*', re.I)

# NEW: before any markup is stripped, turn tagged section labels into the
# 'LABEL:' form the main regex already understands.
LABEL_ATTR_RE = re.compile(r'<\w+[^>]*\blabel\s*=\s*["\']\s*(' + _ALT + r')[^"\']*["\'][^>]*>', re.I)
HEAD_TAG_RE   = re.compile(r'<(h[1-6]|title|b|strong)\b[^>]*>\s*(' + _ALT + r')\s*:?\s*</\1>', re.I)

def normalise_headings(s):
    s = LABEL_ATTR_RE.sub(lambda m: ' %s: ' % m.group(1).upper(), s)
    s = HEAD_TAG_RE.sub(lambda m: ' %s: ' % m.group(2).upper(), s)
    return s

def asciify(s):
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(c for c in s if 32 <= ord(c) < 127 or c == '\n')
    return re.sub(r'[ \t]{2,}', ' ', s).strip()

def strip_markup(s):
    s = re.sub(r'<[^>]{1,80}>', ' ', s)
    return re.sub(r'&[a-zA-Z]{2,10};', ' ', s.replace('&amp;','&'))

def format_abstract(abstract):
    text = asciify(strip_markup(normalise_headings(abstract)))   # <- one added call
    if not text: return ''
    parts, last = [], 0
    for m in SECTION_RE.finditer(text):
        if m.start() > last: parts.append((None, text[last:m.start()]))
        parts.append((m.group(1).upper(), None)); last = m.end()
    parts.append((None, text[last:]))
    out, heading = [], None
    for head, body in parts:
        if head is not None: heading = head; continue
        body = (body or '').strip()
        if not body: continue
        out.append((heading + '\n' + body) if heading else body); heading = None
    return '\n\n'.join(out)

if __name__ == '__main__':
    CASES = {
     'A plain LABEL: text':
       'BACKGROUND: Atrial fibrillation is common. METHODS: We enrolled 120 patients. '
       'RESULTS: Accuracy was 92.4%. CONCLUSIONS: It works.',
     'B <h4>Label</h4> tags':
       '<h4>Background</h4>Atrial fibrillation is common.<h4>Methods</h4>We enrolled 120 patients.'
       '<h4>Results</h4>Accuracy was 92.4%.<h4>Conclusions</h4>It works.',
     'C AbstractText Label= attrs':
       '<AbstractText Label="BACKGROUND">Atrial fibrillation is common.</AbstractText>'
       '<AbstractText Label="METHODS">We enrolled 120 patients.</AbstractText>'
       '<AbstractText Label="RESULTS">Accuracy was 92.4%.</AbstractText>',
     'D genuinely unstructured':
       'Cas9 nucleases have transformed genome engineering. Here we show that guide RNA '
       'design governs specificity, and we characterise off-target activity across 40 loci.',
     'E mixed: tag then colon':
       '<h4>Background</h4>It is common. METHODS: We enrolled 120. <b>Results</b> Good.',
    }
    for name, raw in CASES.items():
        got = format_abstract(raw)
        n = sum(1 for ln in got.split('\n') if ln.strip() in SECTION_WORDS)
        flag = 'OK' if (n > 0 or name.startswith('D')) else 'FAIL'
        print('%-30s %s  %d headings' % (name, flag, n))
        print('    ' + got.replace('\n','\n    ')[:200]); print()
