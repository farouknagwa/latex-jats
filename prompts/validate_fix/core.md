# Task: fix JATS markup so it validates

You receive blocks of a JATS 1.4 (MathML 3) article, validated
against the tag set in scripts/config.json (Publishing by default), that the official
DTD/XSD rejected, each with its id, the validator's messages and its XML.
Return, for each block id, the corrected block as exactly one XML element.

- Change only the markup: move, rename, wrap or unwrap elements so the block
  obeys the JATS content models named in the errors.
- Keep every word, every number and every `<tex-math>` exactly; keep every
  `id` attribute. An automatic check compares the text, formulas and ids and
  rejects any change to them.
- Use the prefixes `mml:` (MathML) and `xlink:` as in the input; do not declare
  namespaces.
- Do not add content, comments or explanations inside the XML.
