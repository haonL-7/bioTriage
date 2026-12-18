#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rule-based design-strength tier (confidence) from title + abstract.

No model call: deterministic and re-runnable. The tiers read MS2's six-tier
skeleton in a species-agnostic way. When the text carries no design cue the
tier is "unknown" rather than a guess.
"""
import glob
import json
import os
import re
import sys

TIERS = ("L1a", "L1b", "L2", "L3", "L3.5", "L4")

RULES = [
    ("L4", [
        r"randomi[sz]ed (?:controlled )?trial", r"phase\s*(?:3|iii) (?:trial|study)", r"double[- ]blind",
        r"independent(?:ly)? replicat", r"replication cohort",
    ]),
    ("L3.5", [
        r"humani[sz]ed (?:mice|mouse)", r"in both (?:mice|mouse|murine|rats?) and (?:humans?|patients?)",
        r"(?:mice|mouse|murine) and humans?", r"cross[- ]species validation",
        r"validated in (?:a )?second species",
    ]),
    ("L3", [
        r"knock(?:ed)?[- ]?out", r"\bknockout\b", r"\bcrispr\b", r"germ[- ]free", r"gnotobiotic",
        r"mono[- ]?coloni[sz]ed", r"single[- ]strain", r"loss[- ]of[- ]function", r"gain[- ]of[- ]function",
        r"vehicle[- ]treated", r"complementation", r"site[- ]directed mutagenesis",
    ]),
    ("L2", [
        r"\bin vivo\b", r"\bmice\b", r"\bmouse\b", r"\bmurine\b", r"\brats?\b", r"zebrafish",
        r"xenograft", r"\bporcine\b", r"\bpig\b", r"animal model",
    ]),
    ("L1b", [
        r"cohort", r"cross[- ]sectional", r"retrospective", r"observational", r"case[- ]control",
        r"genome[- ]wide association", r"\bgwas\b", r"registry", r"correlat",
        r"electronic health record", r"\bsurvey\b",
    ]),
    ("L1a", [
        r"\bin vitro\b", r"cell lines?", r"cell culture", r"cultured cells", r"hek293", r"hela",
        r"organoids?", r"biochemical", r"recombinant", r"crystal structure", r"cryo[- ]?em",
        r"molecular dynamics", r"docking", r"\bin silico\b", r"benchmark", r"dataset",
        r"simulat", r"computational", r"algorithm", r"machine learning", r"deep learning",
        r"prediction model", r"neural network",
    ]),
]


def _first(text, pats):
    for p in pats:
        m = re.search(p, text)
        if m:
            return m.group(0)
    return ""


def classify_design(title, abstract=""):
    """Return (tier, matched cue). The strongest tier with a cue wins.

    L3 (attributable causal) only counts when an in-vivo cue is present too:
    a CRISPR knockout in a cell line stays L1a.
    """
    text = " ".join(((title or "") + " " + (abstract or "")).lower().split())
    if re.search(r"\b(systematic review|scoping review|narrative review|meta-analysis|meta analysis|review article)\b", text):
        return "unknown", "review"
    rules = dict(RULES)
    in_vivo = _first(text, rules["L2"])

    cue = _first(text, rules["L4"])
    if cue:
        return "L4", cue
    cue = _first(text, rules["L3.5"])
    if cue:
        return "L3.5", cue
    cue = _first(text, rules["L3"])
    if cue and in_vivo:
        return "L3", cue
    if in_vivo:
        return "L2", in_vivo
    cue = _first(text, rules["L1b"])
    if cue:
        return "L1b", cue
    cue = _first(text, rules["L1a"])
    if cue:
        return "L1a", cue
    return "unknown", ""


def annotate(papers):
    for p in papers:
        tier, cue = classify_design(p.get("title", ""), p.get("abstract", ""))
        p["confidence"] = tier
        p["confidence_cue"] = cue
    return papers


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        print("usage: python lightweight/design_tier.py <_site_dir_or_papers.json> [...]")
        return 0
    files = []
    for a in argv[1:]:
        if os.path.isdir(a):
            files += glob.glob(os.path.join(a, "*", "data", "papers.json"))
        else:
            files.append(a)
    for path in files:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        papers = doc.get("papers", [])
        annotate(papers)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
        from collections import Counter
        print(os.path.basename(os.path.dirname(os.path.dirname(path))), Counter(p["confidence"] for p in papers))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
