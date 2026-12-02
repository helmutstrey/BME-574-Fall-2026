# Why the corpus came out as one undivided paragraph per record

Three things are going on in that script. Only one of them is certainly the
cause, and it is not a bug.

Run **`diagnose_corpus.py`** on the file he already produced to find out which:

```bash
python3 diagnose_corpus.py custom_bme.txt
```

It needs no network and no API call, and it prints a verdict.

---

## 1 · The likely cause: those abstracts never had sections

`format_abstract()` only ever emits a heading when this matches:

```python
SECTION_RE = re.compile(r'(?:^|\s)(' + '|'.join(SECTION_WORDS) + r')\s*:\s*', re.I)
```

A heading word, then optional whitespace, then a **colon**. No colon, no
heading, and the whole abstract comes back as one block. That is the function
behaving correctly.

**Structured abstracts — `BACKGROUND:` / `METHODS:` / `RESULTS:` /
`CONCLUSIONS:` — are a clinical-journal convention.** Randomised trials,
cohort studies and systematic reviews are required to use them. The
basic-science literature is not: *Nature*, *Cell*, *eLife*, *Science*, *PNAS*
and almost every molecular-biology venue print a single unbroken paragraph.

The two chosen topics are **optogenetics** and **CRISPR**. Both are about as
purely basic-science as biomedical literature gets. There were almost certainly
no section labels in the fetched text to find.

The shipped BME corpus has headings in all 610 records because it was built
from **PubMed 200k RCT** — a dataset of randomised controlled trial abstracts,
which are structured by mandate.

So: nothing is broken, and the corpus is not wrong. But it is a different kind
of text from the reference corpus, and that has consequences — see §4.

---

## 2 · A real bug, if Europe PMC returns the labels as markup

I could not check the live API from here, so treat this as "test it, then fix
it if it applies". `diagnose_corpus.py` answers it from the existing file.

If Europe PMC delivers structured abstracts with the labels inside tags —
`<h4>Background</h4>`, or `<AbstractText Label="METHODS">` — then this line
destroys them before the regex ever runs:

```python
text = asciify(strip_markup(abstract))      # strip_markup runs FIRST
```

`strip_markup` replaces every tag with a space. `<h4>Background</h4>` becomes
` Background ` — the colon the regex needs was never there, so the word is left
stranded in the prose. `<AbstractText Label="METHODS">` is worse: the label
lives in an attribute, so it is deleted outright.

Measured on synthetic examples of each shape:

| what the API returns | headings recovered |
|---|---|
| `BACKGROUND: ...` plain text | **4 of 4** |
| `<h4>Background</h4>...` | **0** — words left orphaned in the prose |
| `<AbstractText Label="BACKGROUND">` | **0** — labels deleted entirely |
| genuinely unstructured | 0, correctly |

**This is how to tell the two causes apart, and it is what the diagnostic
does:** if the abstracts *had* sections and the parser lost them, the words
`Background`, `Methods`, `Results` are still sitting in the corpus, glued into
the middle of sentences. If the abstracts never had sections, those words are
simply absent.

### The fix

Normalise the tagged forms into the `LABEL:` form *before* the markup is
stripped. Add this above `format_abstract`:

```python
_ALT = '|'.join(sorted(SECTION_WORDS, key=len, reverse=True))

LABEL_ATTR_RE = re.compile(
    r'<\w+[^>]*\blabel\s*=\s*["\']\s*(' + _ALT + r')[^"\']*["\'][^>]*>', re.I)
HEAD_TAG_RE = re.compile(
    r'<(h[1-6]|title|b|strong)\b[^>]*>\s*(' + _ALT + r')\s*:?\s*</\1>', re.I)

def normalise_headings(s):
    """Turn <h4>Background</h4> and Label="METHODS" into 'BACKGROUND:' so the
    main regex can see them. Must run before strip_markup()."""
    s = LABEL_ATTR_RE.sub(lambda m: ' %s: ' % m.group(1).upper(), s)
    s = HEAD_TAG_RE.sub(lambda m: ' %s: ' % m.group(2).upper(), s)
    return s
```

and change one line inside `format_abstract`:

```python
-    text = asciify(strip_markup(abstract))
+    text = asciify(strip_markup(normalise_headings(abstract)))
```

With that patch the same synthetic cases give 4, 4, 3 and 0 headings — all four
shapes handled, and unstructured text still correctly left alone.

---

## 3 · A separate bug that is silently throwing records away

This one is in the original builder I wrote, so it is inherited rather than
his. The interleaving step deduplicates on PMID:

```python
for i in range(max(len(p) for p in pool)):
    for p in pool:
        if i < len(p) and p[i]['pmid'] not in seen:
            seen.add(p[i]['pmid'])
            ordered.append(p[i])
```

`rec.get('pmid', '')` returns `''` for any record without a PMID — preprints
and PMC-only articles, which are **common in exactly these two fields**. The
first such record puts `''` into `seen`, and every subsequent record without a
PMID is then silently discarded.

Fix — fall back to the other identifiers:

```python
-        if i < len(p) and p[i]['pmid'] not in seen:
-            seen.add(p[i]['pmid'])
+        key = p[i]['pmid'] or p[i]['pmcid'] or p[i]['doi'] or p[i]['title'][:80]
+        if i < len(p) and key not in seen:
+            seen.add(key)
             ordered.append(p[i])
```

Symptom if it bites: far fewer abstracts than the hit counts suggested, and the
hard size gate at the end aborting with "Corpus has N characters".

---

## 4 · Add a yield report so this is visible next time

The builder prints the hit count and the number kept, but never says how many of
the kept records actually had sections. Add this just before the corpus is
written:

```python
    n_sec = sum(1 for r in kept
                if any(ln.strip() in SECTION_WORDS for ln in r['body'].split('\n')))
    print('records with section headings: %d of %d  (%.0f%%)'
          % (n_sec, len(kept), 100 * n_sec / max(1, len(kept))))
    if n_sec < 0.2 * len(kept):
        print('  NOTE: this corpus is mostly unstructured single-paragraph')
        print('        abstracts. That is normal for basic-science journals.')
        print('        Decide deliberately whether that is what you want.')
```

One line of output would have turned this into a ten-second observation.

---

## 5 · So what should he actually do?

All three are legitimate. Which one is right depends on his group.

### Option A — keep the corpus, own the fact

The assignment explicitly allows this. `A6_SPEC.md` §2.2 says: *"If your text
has no natural sections, drop the headings and say so; that is itself a
finding."*

If he takes this route he should:

- rename the delimiter to something honest — `=== PAPER ===` rather than
  `=== ABSTRACT ===` — and keep it rare and on its own line;
- say in the report that his corpus has no long-range section structure, and
  what that implies for what the model can be scored on.

### Option B — keep the topics, give the records a structure they do have

He already collects the title and never uses it. Emitting it gives each record
one real piece of learnable structure and a natural prompt point:

```python
-        rec = '=== ABSTRACT ===\n' + r['body'] + '\n\n'
+        rec = '=== PAPER ===\nTITLE\n' + r['title'] + '\n\n' + r['body'] + '\n\n'
```

Cheap, honest, and it makes the corpus promptable the way the reference one is.

### Option C — change the literature, not the script

If he genuinely needs structured abstracts, add a publication-type filter:

```python
full = ('%s AND OPEN_ACCESS:y AND HAS_ABSTRACT:y AND '
        '(PUB_TYPE:"Randomized Controlled Trial" OR PUB_TYPE:"Clinical Trial" '
        'OR PUB_TYPE:"Systematic Review") AND '
        'FIRST_PDATE:[%d-01-01 TO %d-12-31]' % (query, years[0], years[1]))
```

**Warning:** clinical trials of CRISPR or optogenetics are rare, so this will
collapse the yield and he will not reach 1.1 MB. In practice Option C means
changing topic, which defeats the point of having chosen one he cares about.

### Which group is he in? This is the part that matters

| group | does an unstructured corpus hurt? |
|---|---|
| **3 — context** | **Yes, badly.** The whole pre-registered prediction is the heading-to-heading visibility table. No headings, no gaps, no prediction. He must either take Option C, or redefine his long-range structure as something his text does have — bracket spans, or a named entity reappearing — and say so up front. |
| **1 — data** | **No — it is a gift.** Templated versus unstructured prose *is* his experiment. A CRISPR corpus is an excellent "prose" arm against a clinical-trial "templated" arm. |
| 2, 4, 5, 6 | Barely. Tokenisation, scale, canaries and the human study all work on any prose. Group 5 should check his text actually contains identifier-shaped strings. |

---

## 6 · One thing worth praising

The hard size gate he added is a genuine improvement on my original:

```python
if not MIN_CHARS <= actual_chars <= MAX_CHARS:
    sys.exit(f'Corpus has {actual_chars:,} characters; required range is ...')
```

My version would silently write a short file. His refuses to produce one that
breaks the spec. That is exactly the right instinct and worth saying so.
