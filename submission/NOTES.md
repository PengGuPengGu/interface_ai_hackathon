# Design and usage

An offline knowledge system for the supplied institution. Values come from the
snapshots; execution needs Python 3.11, the standard library, and no API keys.

## Structure

| Module | Responsibility |
| --- | --- |
| `solution.py` | Store crawls, select a date, and route questions |
| `rates.py` | Extract qualified rates, select sources, and report financial conflicts |
| `text.py` | Retrieve passages and extract supported prose answers |

## Design choices and tradeoffs

**Keep complete crawls separate.** Each crawl has its own indexes. Historical
questions select the newest crawl at or before the requested date; current
rates and prose use the latest. Fixed fees retain their last publication when
the entire source page disappears, with its original observation date and source.
A newer matching notice or a still-visible source page with a removed fee row
blocks reuse. A retained fee may be old, so its date stays visible rather than
being relabeled as a new observation.

**Preserve rate qualifiers.** Records retain product, metric, term, audience,
supported balance/model-year ranges, effective dates, and provenance. Filtering
these fields prevents mixing tiers or APR/APY. Extraction depends on the supplied
site's table layouts and product names; qualifier coverage varies by product.

**Make source precedence explicit.** Rate answers and conflict reports share one
selection policy: institution-specific source priority, then applicable
effective-date recency. Leading candidates that tie on both and disagree cause
abstention. This is inspectable, but a designated source can itself be stale.

**Use lightweight retrieval.** Financial tables are parsed during ingestion;
prose uses cached lexical tokens and focused handlers for fixed fees, hours,
links, counts, and FAQs. Standard-library execution keeps installation and
results reproducible.
Unfamiliar wording can fail, and the handlers require validation for another site.

**Return evidence and preserve the request.** Answers include source URLs,
snapshot IDs, and supporting excerpts. Checks preserve requested entities and
numeric criteria: Apple Pay evidence cannot substitute for Samsung Pay, and
“best” borrowing requests need clarification. Recognized unsupported requests and
missing evidence produce abstentions. `confident=True` means rule acceptance,
not a calibrated probability.

## Scope

Conflict detection covers overlapping financial scopes within observed crawls;
prose contradictions and cross-crawl corrections are unsupported. Conditional,
footnoted, or individually date-qualified fees, personalized eligibility,
multi-date comparisons, holiday calendars, and inferred product inventories are
also unsupported. General hours are published examples
with a locator for current confirmation.

## Validation

Verified on CPython 3.11.18 with site packages disabled (`-I -S`): **46 regression
tests pass; original public score 96.90%; bundled self-test 100%**, including its
one labeled conflict resolved. The self-test fee answer uses the dated
last-published policy above. The original questions, fixtures, and scorer are
unchanged; this result does not establish that the fee was republished later.

The public set was repeatedly inspected during development; it is not held-out
accuracy evidence and has no conflict gold labels. Two scorer caveats matter:
the certificate-list item receives zero with empty required tokens/sources;
the VTO item credits historical context while the answer abstains for missing
2025 data. Regression tests check selected invariants, not general accuracy.

## Reproduce

Submit the complete `submission/` folder with the supplied kit. From a clone,
restore the five provided ZIPs into `snapshots_zip/`; the harness extracts them.
Website data and generated `results/` are excluded from Git. The root
`.python-version` records the grader's Python version.

```sh
python3.11 -m unittest discover -s tests -v
python3.11 harness/run_eval.py --submission submission \
  --eval eval/public_eval.jsonl --out results/assignment-public
python3.11 harness/run_eval.py --submission submission \
  --snapshots harness/selftest/snapshots --eval harness/selftest/eval.jsonl \
  --conflicts-gold harness/selftest/conflicts_gold.json --out results/assignment-selftest
```
