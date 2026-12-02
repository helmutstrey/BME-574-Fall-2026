# A worked matched pair for Group 1

Built with, and reproducible by, exactly these two commands:

```bash
python3 ../make_corpus.py --source pubmedrct --download \
    --topic any=x --chars 1125000 --out g1_templated.txt
python3 ../make_corpus.py --strip-sections g1_templated.txt --out g1_prose.txt
```

| file | characters | records | vocab | gzip bits/char | sections |
|---|---|---|---|---|---|
| `g1_templated.txt` | 1,124,770 | 627 | 80 | 2.614 | 100.0% |
| `g1_prose.txt` | 1,099,508 | 627 | 80 | 2.652 | 0.0% |

Both are inside the 1,115,000 ± 2% window. The two files hold **the same 627
abstracts with every word of prose identical**; the only difference is the
four or five heading lines per record (`BACKGROUND`, `OBJECTIVE`, `METHODS`,
`RESULTS`, `CONCLUSIONS` — 514 records have four of them, 113 have five),
present in one file and deleted from the other. So any difference your two training runs show
is caused by the template and by nothing else — no subject matter confound.

`g1_pair_manifest.csv` is the provenance for both arms: the records are the
same in each, so one manifest covers the pair. Its `has_sections` column refers
to the templated arm (it is 1 for every row); the prose arm is that same set
with the headings removed.

**The measurement you already have, before training anything:** deleting the
template raises the gzip floor by **0.038 bits/char**. That is what the
boilerplate is worth to a compressor that knows nothing about medicine. Your
model should beat it; the report is about by how much, on each arm, after
subtracting each arm's own floor.

Re-check any of this yourself:

```bash
python3 ../make_corpus.py --compare g1_templated.txt g1_prose.txt
```

This pair is a **fallback and a worked example**. If you collect your own two
genres — the openFDA, USPTO or ClinicalTrials.gov pairings in your brief — use
those instead and keep this one as the control that shows your pipeline works.
