# Fidelity: word order inside a caption is not checked, and unmapped equation labels skip the order check

**Summary.** The order check (CHK-02) compares the body text, the acknowledgements, the equation order and every float caption between the source and the XML, and it fails the paper on a real difference. Two small areas are still outside it: the word order inside one caption, and display equations whose source label cannot be matched to an id in the XML.

## What the tool already checks (for context)

- **Body text.** The source body is read in order. Each figure or table is replaced by a placeholder, and each footnote by a numbered placeholder. The result is compared with the XML body in order. A word that moves out of place counts as a deletion, and the paper fails.
- **Acknowledgements.** These are compared in order as a separate segment.
- **Equations.** The order of the labelled display equations in the source is compared with their order in the XML.
- **Captions.** Each source caption is paired with its XML caption, and the words are compared caption by caption. A word that moves from one caption to another is therefore caught.
- **Table cells.** The order of the cells is checked by CHK-04.
- **Model replies.** The body stage checks the word order of each model reply against its source piece.

The order check is an error, not a report-only note: `integrity_shadow` is `false` in `scripts/config.json`.

## Gap 1: word order inside one caption

### What happens
After a source caption is paired with its XML caption, the two are compared as word counts (how many times each word appears), not as sequences. If the words of one caption are all there but in a different order, the check passes.

### When it happens
Only when a caption's words are reordered inside the same caption, for example when a model reply that rewrites a caption swaps two phrases.

### Example
```text
Source caption: "Training loss (left) and validation accuracy (right)."
XML caption:    "Validation accuracy (left) and training loss (right)."
Same words, same counts: the caption comparison passes.
```

## Gap 2: display equations whose label is not matched

### What happens
For the equation order check, each `\label` inside a display equation in the source is matched to an equation id in the XML. A label that finds no match is counted under `main_unmapped_labels`, but it is left out of the order comparison and does not fail the paper.

### When it happens
When a labelled display equation has no matching XML id, for example an equation that is not numbered in the XML or whose id is built in a different way.

### Example
In the current outputs, 1409 and 2610.35037 each report `main_unmapped_labels: 1`. That equation's position is not checked.

## Effect on the output

The output itself is not changed. The gap is in verification only: a caption with reordered words, or a misplaced equation whose label was not matched, would still be ACCEPTED.

## Sample papers affected

No known wrong output in the 6 sample papers. In all six, CHK-02 reports `order_deletions=0`. 1409 and 2610.35037 each have one unmapped equation label.

## Found

2026-11-09 (deferred list, first written as a whole-paper word-bag gap). Corrected on 2026-11-23 after the code was re-read: the order check already covers most of what the first version described.

## Possible direction

Captions could also be compared as sequences, the same way the body text is. Unmapped equation labels could be matched in another way (for example by the equation text) or reported as a warning.
