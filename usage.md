The engine now takes a system record JSON and a borrower record JSON and returns a result JSON. The JSON route gives exactly the same results as the Excel/CSV route on both samples, and all 66 tests pass in a fresh install.

How to run it:

bash
pip install -e ".[test]"
python -m recon_engine resolve-json \
  --system samples/minimal/system_record.json \
  --borrower samples/minimal/borrower_record.json \
  --out result.json

From Python, e.g. in an ADK tool or a FastAPI route:

python
from recon_engine.json_io import resolve_records
result = resolve_records(system_record, borrower_record)  # dict, dict -> dict

The three JSON files:

system_record.json: the bank's lines exactly as LOB keyed them. Each line needs key, label and budget; paid_to_date and category are recommended.
borrower_record.json: the latest draw, with the same line fields plus this_draw. It can also carry the file's totals, which the lines must add up to.
result.json: has a status of COMPLETE, NEEDS_REVIEW or REJECTED, plus a list of decisions.
Each decision covers one matched group, so 3 borrower lines that add up to 1 system line is a single decision.
Each decision gives the rule, confidence, a plain-English reason, how each label was read, the next action, and the budget, paid-to-date and category checks with differences.
It also lists unmatched system lines, category totals and a fingerprint.

Rejected input: bad input is never guessed at. It comes back REJECTED, with the reason in input_checks: a missing budget, a non-numeric amount, lines that don't add up to the totals, or different loan IDs in the two records.

Demo run: the 9-line demo shows each kind of variance:

"Land Acq." resolved to Land Acquisition (abbreviation).
"Site Work - per CO #2" resolved to Sitework (note removed).
"Elecrtical" resolved to Electrical (typo).
"Drs & Windows" resolved to Doors & Windows (abbreviation).
"A&E + Survey" resolved to Architect + Engineering + Survey (summation).
Permits & Impact Fees matched, with the system budget flagged as a typo ($42,850 keyed for $48,250).
Solar PV System came back as NEW.

The result was identical across 20 runs with the lines shuffled into random order.

Also added:

JSON Schemas for all three files, in schemas/.
A to-json command that turns today's Excel/CSV files into the two input records.
A "Running it with JSON" section in the README and at the end of the doc.



Before any line is matched, the whole file is checked:
- **Original + adjustment = revised** on every line.
- **Revised − previous − this draw = balance** on every line.
- **The lines add up to the grand totals:** $3,095,750 budget, $2,434,250 previous, $134,750 this draw.

All of these pass. Row 10, "CO #4 – Architect", is then folded into Architect. That's why the workbook shows 9 lines, not 10.

**Line 1: Land Acquisition → RESOLVED**
- **Borrower:** budget $1,500,000, paid $1,500,000. **System S1:** "Land Acq.", $1,500,000 / $1,500,000.
- **Label:** "acq" expands to "acquisition", so both read "land acquisition".
- **Rule M02:** same reading, and budget and paid-to-date are equal.
- **Checks:** budget, paid-to-date and category all AGREE, so no action.

**Line 2: Sitework → RESOLVED**
- **Borrower:** $420,000 / $380,000. **System S2:** "Site Work – per CO #2", $420,000 / $380,000.
- **Label:** the note "per CO #2" is removed. "Site work" and "sitework" read differently, but both map to cost code HC-0100.
- **Not an adjustment row:** the CO is in the middle of the label, not at the start.
- **Rule M02:** same cost code, and the amounts are equal.
- **Checks:** all AGREE.

**Line 3: Electrical → RESOLVED, budget ADJUSTED**
- **Borrower:** original $610,000, adjustment +$25,000, revised $635,000; paid $305,000. **System S3:** "Elecrtical", $610,000 / $305,000.
- **Label:** the typo is fixed, because "electrical" is the only known word one letter-swap away.
- **Matching:**
  - M02 fails because the budgets differ ($635k vs $610k).
  - The amount-only rules (M03–M05) find nothing.
  - M06 matches: same reading, amounts allowed to differ.
- **Budget check:** the $25,000 difference is exactly the borrower's own adjustment, so it's **ADJUSTED**, not an error. Paid-to-date AGREE.

**Line 4: Hard Cost Contingency → RESOLVED, budget ADJUSTED**
- **Borrower:** $150,000 − $25,000 = $125,000; paid $0. **System S4:** "Hard Contg", $150,000 / $0.
- **Label:** "contg" expands to "contingency", and the filler word "cost" is dropped, so both read "hard contingency".
- **Rule M06:** match. The −$25,000 is the borrower's adjustment, so **ADJUSTED**.
- **Note:** with Line 3 this nets to zero, so it's a reallocation, not new money.

**Line 5: Solar PV System → NEW**
- **Borrower:** original $0, adjustment +$60,000, revised $60,000; this draw $15,000.
- **Matching:**
  - No system line reads like "solar", so the label rules find nothing.
  - No system amounts equal $60,000, so the amount rules find nothing.
  - The second pass on the old budget has nothing to match either, because the old budget was $0.
- **Result:** **NEW**. A person confirms it's a new budget line and where the $60,000 comes from.

**Lines 6–8: Architect, Engineering, Survey → RESOLVED as one group**
- **Borrower:**
  - Architect: $180,000 + $20,000 (the CO #4 row) = $200,000; paid $150,000.
  - Engineering: $95,000; paid $38,500.
  - Survey: $12,500; paid $12,500.
- **System S5:** "A&E + Survey", $287,500 / $201,000. The labels are too different to match on words: "architecture engineering survey" vs "architect" scores 0.45, below the 0.80 bar.
- **Pass 1 (revised budget):** $200,000 + $95,000 + $12,500 = $307,500, which is not $287,500, so it fails.
- **Pass 2 (budget before adjustments):**
  - Budget: $180,000 + $95,000 + $12,500 = $287,500 ✓
  - Paid: $150,000 + $38,500 + $12,500 = $201,000 ✓
  - No other combination of lines ties.
- **Rule M05:** confidence 0.97, above the 0.95 auto-accept bar.
- **Checks:** budget **ADJUSTED** by +$20,000 (the CO). Lines 7 and 8 show "see 6 (same group)" because the check is done once for the group.

**Line 9: Permits & Impact Fees → RESOLVED, SYSTEM_TYPO**
- **Borrower:** $48,250 / $48,250. **System S6:** "Permits & Impact", $42,850 / $48,250.
- **Label:** "fees" is dropped, so both read "permits impact" (cost code SC-0200).
- **Rule M06:** match. M02 fails only because the budget differs.
- **Budget check:** 4**82**50 vs 4**28**50 has two neighbouring digits swapped, so it's **SYSTEM_TYPO (transposed)**. Paid-to-date agrees at $48,250, which supports the typo reading.
- **Action:** correct the SOR budget to $48,250.

**Result**
- **6 decisions resolved automatically.** 3 of them are ADJUSTED, which is explained, so they need no action.
- **1 SOR keying error to fix:** Permits.
- **1 NEW line for a person:** Solar PV.
- **Total-budget increase of $80,000** that needs a funding source.

This example produced no CONFIRM or AMBIGUOUS lines. CONFIRM appears when the evidence is weaker, such as amounts-only matches or generic labels like "Misc 1". AMBIGUOUS appears when two groupings tie equally.
