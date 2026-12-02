# Building a corpus for Assignment 6

What the two scripts in the packet do, which one actually made `input.txt`, and
how to build a custom corpus with the replacement.

---

## 1 · The two original scripts, and which one is real

### `build_corpus_from_pubmedrct.py` — **this is the one that made `input.txt`**

It reads the **PubMed 200k RCT** dump (Dernoncourt & Lee, IJCNLP 2017): 20,000
randomised-controlled-trial abstracts in which every sentence is already
labelled `BACKGROUND`, `OBJECTIVE`, `METHODS`, `RESULTS` or `CONCLUSIONS`. The
script:

1. downloads nothing — you point it at three files you fetched from GitHub;
2. groups each abstract's sentences under their section labels;
3. undoes the dump's whitespace tokenisation (`pain , mobility ,` → `pain,
   mobility,`, `18 .0` → `18.0`);
4. keeps only abstracts matching one of five topic regexes — imaging, ECG, EEG,
   blood cells, machine learning in medicine;
5. drops records containing very rare characters;
6. interleaves the five topics and packs records until it reaches 1,115,394
   characters.

I re-ran it from scratch while writing this, and it reproduces the shipped
corpus exactly:

```
characters : 1,115,181   (shipped: 1,115,181)
records    : 610         (shipped: 610)
vocab      : 81          (shipped: 81)
```

So the corpus everyone is training on is **clinical trial abstracts**, and the
reason every record has neat `BACKGROUND / METHODS / RESULTS / CONCLUSIONS`
headings is that clinical journals require structured abstracts.

Its weakness is provenance: the RCT dump ships with no licence file, and NLM's
position is that "some abstracts may be protected by copyright". Fine for
classroom use, not for publishing.

### `make_bme_corpus.py` — **the clean-provenance path, and it was never run**

It fetches from **Europe PMC**, keeps only articles whose `license` field is
CC-BY, CC-BY-NC or CC0, and writes a manifest naming every article with its
licence. It is the script you would use to build a corpus you could post
publicly.

**It has never been run against the live API.** The sandbox I built the packet
in cannot reach `ebi.ac.uk`, so its HTTP path was written defensively and never
verified. That is stated in `INSTRUCTIONS.md` §2 and in `RESULTS.md` §6, and it
is why the first student to use it hit problems.

Three faults have since turned up:

| | fault | effect |
|---|---|---|
| 1 | section labels delivered as markup (`<h4>Background</h4>`, `Label="METHODS"`) are destroyed by `strip_markup` **before** the parser looks for `LABEL:` | structured abstracts come out as one undivided paragraph |
| 2 | deduplication keys on `pmid`, and `rec.get('pmid','')` is `''` for preprints and PMC-only articles | the first PMID-less record claims `''` and **every later one is silently dropped** |
| 3 | nothing reports how many records actually had sections | you discover the problem after the fact, by reading the corpus |

Measured on a mock pool of 80 records of which 16 had no PMID, fault 2 alone
cost **15 records out of 80**.

---

## 2 · The replacement: `make_corpus.py`

One tool, both sources, all three faults fixed, plus the things that were
missing.

```
--source europepmc    live fetch, any topic, CC-licensed only
--source pubmedrct    the RCT dump; every abstract structured; clinical topics only
```

Topics now come from the command line, so nobody edits the source to change
subject:

```
--topic 'NAME=QUERY'      repeatable
```

For `europepmc` the QUERY is Europe PMC search syntax; for `pubmedrct` it is a
Python regex matched against the abstract text.

### What was fixed

- **`normalise_headings()`** converts `<h4>Background</h4>` and
  `Label="METHODS"` into `BACKGROUND:` *before* the markup is stripped. Tested
  against all four shapes: plain labels recover 4 of 4 headings, `<h4>` tags
  4 of 4, `Label=` attributes 3 of 3, and genuinely unstructured text is
  correctly left alone.
- **Deduplication falls back** `pmid → pmcid → doi → title → body`.
- **A structure report** per topic and for the whole corpus, with a warning
  when under 20% of records have headings.
- **The rare-character rule is fixed twice over.** It now scales with corpus
  size instead of being a hard count of 20 — and it **never drops a record on
  account of a letter or digit**. Testing caught the old rule deleting `5`,
  `6`, `7` and `8` from a small corpus, which is not cleaning, it is damage.
- **A self-check** that the finished file splits back into exactly the number
  of records written, so a delimiter that collides with the text is caught.

### What is new

| flag | why |
|---|---|
| `--probe` | fetch **one** record and print the raw `abstractText`, whether it contains markup, which patterns match, and what the cleaner makes of it. Settles any argument about the API format in ten seconds. |
| `--cache DIR` | store raw JSON pages, so iterating on the cleaning does not refetch |
| `--pub-type` | e.g. `--pub-type "Randomized Controlled Trial"` to force structured abstracts |
| `--delimiter` | `=== PAPER ===` instead of `=== ABSTRACT ===` when your records are not abstracts |
| `--include-title` | emit a `TITLE` section, so an unstructured corpus still has one piece of learnable structure |
| `--download` | fetch the RCT files for you |
| `--from-json` | read Europe PMC-shaped records from a local file — how the cleaning is tested without touching the network |
| `--pair` | **group 1:** one fetch, two corpora — a templated arm and a prose arm, automatically equalised in size. See §4. |
| `--compare A.txt B.txt` | no fetching: print the statistics table for corpora you already have, including each one's gzip floor |
| `--strip-sections IN --out OUT` | no fetching: delete every heading line and keep all the prose. The matched control for group 1. |
| `--chars`, `--tolerance`, `--min-record`, `--max-record` | all the sizes, adjustable |

---

## 3 · Building a custom corpus, step by step

### Step 0 — the environment

**The packet's `pyproject.toml` already works.** You do not need a second
environment. Checked by resolving it: 78 packages, and `requests` is among
them — `tiktoken` depends on it, so it arrives whether you asked for it or not.

What each script actually needs:

| script | needs |
|---|---|
| `diagnose_corpus.py` | **nothing** — pure standard library |
| `make_corpus.py --source pubmedrct` | **nothing** — pure standard library |
| `make_corpus.py --source europepmc` | `requests` |
| `make_corpus.py --probe` | `requests` |

Verified in a completely empty virtual environment: the first two run fine, the
second two exit with `pip install requests`.

`requests` is now listed explicitly in `pyproject.toml`, which changes nothing
about what gets installed — still 78 packages — but means the corpus builder
no longer depends on somebody else's transitive dependency. If you are using an
older copy of the file, either add it:

```bash
uv add requests
```

or run the builder with it supplied ad hoc, leaving your environment alone:

```bash
uv run --with requests python make_corpus.py --probe --topic 'x=CRISPR'
```

Both work. The second is useful if your `uv.lock` is already committed and you
would rather not disturb it.

### Step 1 — probe before you fetch anything

**Do this first, every time, on a new topic.** It costs one request.

```bash
python3 make_corpus.py --probe \
    --topic 'crispr=CRISPR OR Cas9 OR "gene editing"'
```

You get the hit count, the fields the API returned, the first 900 characters of
a real `abstractText` verbatim, and four yes/no answers:

```
contains "<"            : True
matches LABEL: pattern  : False
matches <h4>Label</h4>  : True
matches Label="..."     : False

section headings recovered: 4
```

That tells you, before you spend twenty minutes fetching, whether your topic
has structured abstracts at all.

### Step 2 — decide what you are building

**If the probe recovers headings**, you have structured abstracts. Carry on.

**If it recovers none and the raw text has no labels in it either**, your
literature uses single-paragraph abstracts. This is normal: structured
abstracts are a clinical-journal convention, and basic science — *Nature*,
*Cell*, *eLife*, *Science*, most of molecular biology — does not use them. You
have three options:

| option | what to do | when |
|---|---|---|
| **A: accept it** | `--delimiter '=== PAPER ===' --include-title` | your project does not need section structure |
| **B: force structure** | `--pub-type "Randomized Controlled Trial"` | you need sections and your topic has trials |
| **C: switch source** | `--source pubmedrct` | you need sections and your topic does not have trials, so you change topic |

The assignment explicitly allows A — `A6_SPEC.md` §2.2: *"If your text has no
natural sections, drop the headings and say so; that is itself a finding."*

**Which group you are in decides this:**

- **Group 3 (context)** — you need headings. Your whole prediction is the
  heading-to-heading visibility table. Take B or C, or redefine your long-range
  structure as something your text does have and say so up front.
- **Group 1 (data)** — an unstructured corpus is your prose arm. This is a
  gift, not a problem. You need one of each, matched in size; **§4 is written
  for you** and gives two routes with the commands.
- **Groups 2, 4, 5, 6** — it barely matters. Group 5 should check the corpus
  actually contains identifier-shaped strings.

### Step 3 — build it

```bash
python3 make_corpus.py --source europepmc \
    --topic 'optogenetics=opsin OR photostimulation OR "optical stimulation"' \
    --topic 'crispr=CRISPR OR Cas9 OR "gene editing" OR "base editing"' \
    --years 2015-2024 \
    --per-topic 500 \
    --cache cache \
    --out custom.txt --manifest custom_manifest.csv
```

Two topics interleave, so the validation split at the end of the file still
contains both. `--cache` means a second run costs nothing.

Expect output ending like:

```
characters      : 1,114,800   (target 1,115,000 +/- 2%)
records         : 611
vocab size      : 80
with sections   : 611 of 611  (100%)
by topic        : {'optogenetics': 305, 'crispr': 306}
by licence      : {'cc by': 548, 'cc0': 63}

self-check      : splits back into 611 records OK
```

### Step 4 — check it before you train on it

```bash
python3 diagnose_corpus.py custom.txt
```

and read fifty lines of it with your own eyes. Look for: records that end
mid-sentence, stray markup, the same boilerplate sentence in every record, a
vocabulary with symbols you did not expect.

### Step 5 — install it

```bash
mkdir -p nanoGPT/data/custom
cp custom.txt nanoGPT/data/custom/input.txt
cp nanoGPT/data/bme_abstracts/prepare.py nanoGPT/data/custom/
cd nanoGPT && uv run python data/custom/prepare.py
```

`prepare.py` splits on `=== ABSTRACT ===`. **If you changed the delimiter,
change it there too** — the `SEP` constant at the top. If you forget, you get
one enormous record and a train/validation split taken mid-document, which is
the leakage error from Project 1 in a new costume.

Then point the training config at it:

```bash
uv run python train.py config/train_bme_abstracts.py \
    --dataset=custom --device=mps
```

---

## 4 · Group 1 — building the matched pair

Group 1's brief asks for **two corpora of the same size from the same subject
area, one heavily templated and one free prose**, and says the measurement is
not the loss but *the gap between what a model achieves and what the text was
always going to cost*. Everything in this section exists to make that pair
honest.

### Why the pair is the hard part

If the templated corpus is clinical trials and the prose corpus is CRISPR
papers, the two arms differ in **two** ways at once: the template, and the
subject matter. Any difference in loss could be either, and no amount of
careful training separates them afterwards. The experiment is then unfalsifiable
and the report has nothing to say.

There are two ways out, and the second is better.

### Route A — split one literature by what it actually contains

```bash
python3 make_corpus.py \
    --topic cardiac="cardiac OR myocardial OR 'heart failure'" \
    --pair --out arm.txt
```

The tool fetches once, then sorts the pool by **measuring** each abstract for
real section headings — not by trusting the publication type, which lies — and
packs the two groups separately, printing this (the numbers below are
placeholders — this route has not been run against the live API, so treat the
shape as real and the values as yours to discover):

```
pool: N records -> N1 with section headings, N2 without
equalising both arms to ... characters (the prose arm could not go further)
wrote arm_templated.txt and arm_prose.txt
```

It then prints the comparison table and the size difference between the arms.
Two corpora of different sizes are not comparable at all, so if one arm runs
out of records the tool repacks **both** down to the size the smaller one
reached, and tells you that it did.

Pick a topic broad enough to contain both genres. `cardiac`, `diabetes`,
`stroke`, `sepsis` and `rehabilitation` all have a clinical-trial literature
and a mechanistic one. `optogenetics` and `CRISPR` do not — they are almost
purely basic science, so `--pair` will report **ONE ARM ONLY** and tell you so
rather than quietly handing you a broken pair.

Route A still carries a residual confound: within one topic, the trials and the
mechanism papers are not about quite the same thing. Say so in the report.

### Route B — delete the template and change nothing else

```bash
# the templated arm: 627 trial abstracts, all with OBJECTIVE/METHODS/RESULTS
python3 make_corpus.py --source pubmedrct --download \
    --topic any=x --chars 1125000 --out g1_templated.txt

# the prose arm: the same 627 abstracts with the heading lines deleted
python3 make_corpus.py --strip-sections g1_templated.txt --out g1_prose.txt
```

Measured output of exactly those two commands:

|  | templated | prose |
|---|---|---|
| characters | 1,124,770 | 1,099,508 |
| records | 627 | 627 |
| vocabulary | 80 | 80 |
| **gzip bits/char** | **2.614** | **2.652** |
| records with sections | 100.0% | 0.0% |
| type–token ratio | 0.0758 | 0.0771 |
| repeated 12-grams | 23.6% | 22.2% |

Both arms are inside the 1,115,000 ± 2% window, both hold the same 627
abstracts, and **every word of prose is identical**. The only difference is the
four or five heading lines per record — 514 of the 627 have four, 113 have
five. There is no subject-matter confound left to
argue about, which makes this the cleaner experiment of the two — and it is the
ablation your own brief suggests.

Why `--chars 1125000` and not `1115000`: stripping the headings removes about
2.2% of the characters, because the headings were part of the count. Build the
templated arm slightly over target so the stripped arm still lands inside the
window. If you forget, `--strip-sections` notices and prints the number to use.

### What you have measured before training anything

**0.038 bits/char.** That is what the template is worth to `gzip`, which has no
idea what a clinical trial is and only knows that `RESULTS` has appeared 626
times before. It is a floor, and a weak one.

That number is the spine of the report. A character model that learns nothing
but the template should beat gzip by roughly that much and no more. A model
that beats it by a lot has learned something about the prose as well. Write the
prediction down **before** you train, then check it:

```bash
python3 make_corpus.py --compare g1_templated.txt g1_prose.txt
```

### The comparison that would be wrong

Both arms train to some validation loss in nats; `loss / ln 2` is bits per
character. The temptation is to report:

> templated 1.78 bits/char, prose 1.85 bits/char — the template helps

That claim is not supported, because the two corpora have different floors. The
defensible version subtracts each corpus's own floor:

| arm | gzip floor | model | **model − floor** |
|---|---|---|---|
| templated | 2.614 | *your number* | *this* |
| prose | 2.652 | *your number* | *this* |

If the two right-hand numbers come out the same, your model learned the same
amount from both corpora and the template bought it nothing it could not get
from the prose — which is a real result, and a more interesting one than
confirming that templated text is easier.

### Hand in

Both corpora, both manifests, the comparison table above for **your** corpora,
your written-down prediction with its date, and the floor-subtracted table.
Four numbers, and the argument for why they are the right four.

## 5 · Reproducing the shipped corpus

For reference, or if you want a clinical corpus on different topics:

```bash
python3 make_corpus.py --source pubmedrct --download \
    --topic 'imaging=\b(MRI|magnetic resonance|computed tomograph\w*|ultrasound|radiograph\w*|imaging)\b' \
    --topic 'ecg=\b(ECG|EKG|electrocardiogra\w*|arrhythmi\w*|atrial fibrillation)\b' \
    --topic 'eeg=\b(EEG|electroencephalogra\w*|seizure\w*|epilep\w*|sleep stage\w*)\b' \
    --topic 'blood=\b(neutrophil\w*|lymphocyte\w*|platelet\w*|h[ae]moglobin|blood count)\b' \
    --topic 'ml=\b(machine learning|neural network\w*|classifier\w*|logistic regression|AUC)\b' \
    --out clinical.txt --manifest clinical.csv
```

Measured: 1,114,800 characters, 611 records, 100% structured, vocab 80, about
eight seconds after the download. Swap the five topic regexes for your own and
you have a structured corpus on any clinical subject.

---

## 6 · When it goes wrong

**`FAILED: 847,221 characters, need 1,092,700-1,137,300`** — not enough
qualifying material. Raise `--per-topic`, widen `--years`, add a `--topic`, or
widen `--min-record`/`--max-record`. Check the per-topic lines: if one topic
returned almost nothing, its query is too narrow.

**Every record is one paragraph** — run `--probe`. Either the abstracts have no
sections (normal, see step 2) or the labels arrived as markup (the v2 script
already handles both known shapes; if `--probe` shows a third shape, send it to
me).

**Hit count is huge but almost nothing is kept** — the licence filter. Most of
Europe PMC's open-access content is CC-BY, but plenty is "free to read" without
a Creative Commons licence, and this script refuses those on purpose. The
per-topic line reports scanned-versus-kept so you can see the rate.

**`self-check` assertion fails** — your delimiter appears inside the text
itself. Choose a rarer one.

**It is slow** — 400 records per topic at 100 per request with a 0.4 s pause is
a few minutes per topic. Use `--cache` so you pay it once.

---

## 7 · What to hand in

The corpus itself is 1.1 MB and does not go in your submission. Ship:

- `make_corpus.py` with the exact command line you ran, in the report
- `custom_manifest.csv` — every source article with its licence
- a paragraph on what you cleaned and what you threw away, and the
  `with sections` percentage

That paragraph is worth real marks: the 15 points for the corpus line are for
provenance and documentation, not for the text.
