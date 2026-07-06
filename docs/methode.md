# Methodology

*Deutsche Fassung → [methode.de.md](methode.de.md)*

This page explains what kodiak does and does not claim methodologically, how to read its reliability figures, the binding rules that make those figures trustworthy, the known limitations, and how to cite the tool. It is meant to be read once before you report any results.

---

## Binding rules (already in force, independent of how far this page is built out)

- **Blindness rule:** Anyone who has seen the model labels of a segment (in the document reports, the disagreement view, or the exports) no longer codes that segment blind. Such codings do not enter reportable reliability figures. The interface warns you when you switch from a report view to blind coding; across sessions the rule cannot be technically enforced and is the team's responsibility (plan §8.6).
- **Hierarchy of figures:** Human × LLM alpha on the random sample is the primary reportable figure. LLM × LLM agreement is called "consistency between models" and is **not** evidence of validity (LLMs make correlated errors; see `BELASTBARKEITS_REVIEW.md` §3).

These two rules are normative. The rest of this page elaborates on them and on the reporting they imply.

---

## What kodiak does — and does not do — methodologically

**kodiak does:**

- turn a corpus into a documented, reproducible coding: several models code every segment against one codebook, every coding is checked against a verbatim quote, and everything (raw answers, config and codebook snapshots, prompt versions) is archived so that each number is traceable back to an API response;
- estimate **reliability** against a human random sample (Krippendorff's Alpha with a bootstrap confidence interval, per variable and per model), plus a confusion matrix and precision/recall/F1 per category;
- keep the reportable analysis (random sample) strictly separate from diagnostic analyses (disagreement cases, prompt-stability, order effects);
- produce a dataset (long and wide, CSV and Parquet) and an auto-generated methods report you can use as the basis of a methods chapter or appendix.

**kodiak does not:**

- perform any downstream statistical inference (regression, hypothesis tests, effect estimates). That is a deliberate non-goal. LLM labels fed directly into downstream models produce biased estimates even at high accuracy (Egami et al. 2023), so drawing substantive conclusions is left to you, with the correction methods noted under [Limitations](#limitations);
- replace human judgement. It measures how well models reproduce *your* codebook on *your* material; it cannot tell you whether the codebook itself is valid;
- treat agreement between models as a substitute for validation against humans (see below).

---

## Interpreting Krippendorff's Alpha

Alpha is an agreement coefficient corrected for chance: 1 means perfect agreement, 0 means agreement no better than chance, and it can go negative when disagreement is systematic. kodiak computes it at the measurement level implied by the variable type (nominal or ordinal), with a bootstrap 95% confidence interval and percent agreement as a secondary figure.

The customary thresholds (Krippendorff 2019; codified in Marzi, Balzano & Marchiori 2024):

| Alpha | Customary reading |
|---|---|
| ≥ 0.800 | Reliable enough to report and draw conclusions from |
| 0.667 – 0.800 | Only for tentative, clearly hedged conclusions |
| < 0.667 | Not usable as a basis for conclusions |

**Read these thresholds with Krippendorff's own caveats — they are conventions, not laws:**

- Alpha depends on the **marginal distribution**. With skewed categories (a rare category coded almost never), a high alpha can hide the fact that the rare category is coded terribly; conversely, agreement can look poor when there is simply little variance to agree on. Always read alpha **together with** the per-category precision/recall/F1 and the confusion matrix that kodiak reports — a good median accuracy routinely masks categories with precision or recall below 0.5 (Pangakis, Wolken & Fasching 2023).
- Alpha depends on the **number of categories** and on **sample size** (hence the confidence interval — report it, not just the point estimate).
- A single threshold should never be applied mechanically. Report the alpha, its CI, the n, the measurement level, and the per-category metrics, and let the reader judge.
- The reportable alpha is the one on the **random sample only**. The value computed with disagreement cases added is diagnostic and is displayed separately; never report it as the reliability of the data.

---

## Reportable vs. diagnostic

kodiak enforces a separation that matters for honest reporting:

- **Reportable:** reliability figures computed on the **random** (or stratified-random, with known draw probabilities) review sample. Only random samples yield reportable reliability (Krippendorff 2019; Lacy et al. 2015).
- **Diagnostic (never reported as reliability):** the disagreement-case stratum (deliberately non-random — it over-samples hard cases), the prompt-stability module, and the pilot order-effect check. These help you improve the codebook and spot problems; they are not evidence about the quality of the final data.

---

## Human × LLM is primary; LLM × LLM is only "consistency between models"

The most important interpretive rule. It is tempting to treat several LLMs as independent coders and read a high alpha between them as reliability. **Do not.** LLMs make **correlated** errors: trained on overlapping data, they tend to agree even on *what* they get wrong, and this error correlation is *higher* for large, accurate models, even across providers (Kim, Garg, Peng & Garg 2025). Human coders are approximately independent instruments; frontier LLMs are not. A high alpha between three models can simply mean all three share the same bias.

Consequences, applied throughout kodiak's reports and this documentation:

- The **primary reportable figure is human × LLM alpha** on the random sample (overall and per model). The consensus label (mode/median across models) is a derived convenience column, not a validated value — with correlated errors it can amplify shared bias rather than average it out.
- LLM × LLM alpha is always labelled **"consistency between models"**, never "reliability" in the validating sense.
- `analyze` **warns when no human codings are present**: without a human countersample, no claim about validity is possible.
- Model diversity remains useful — as a **robustness check** (divergence between models is a warning sign) and to surface disagreement cases for human review. Only the burden-of-proof rhetoric has to be correct.

The practical upshot: always code a human random sample with the **same codebook**, blind, ideally by at least two domain experts (which also lets you compute a human × human benchmark — the best available yardstick for what is achievable on the material).

---

## Relevance filter: mandatory false-negative estimation

For very large corpora the optional two-stage relevance filter decides which segments are coded at all. That makes it a potential blind spot: an AI would silently decide which passages are never seen. kodiak therefore makes a human check **mandatory** whenever the filter is active:

- a random sample of the **discarded** segments (stratum `gefiltert`) is added to the review list, and human coders judge their relevance **blind** (each check card starts with the relevance question, before any categories);
- from these judgements `analyze` estimates the filter's **false-negative rate** (segment majority vote, with a Wilson 95% confidence interval) and reports it in both the reliability report and the methods report.

If the false-negative estimate is high, the filter is discarding relevant material and its keyword/LLM criteria need loosening. Report this figure alongside the filter's keep rate; the share of relevant segments per time unit ("salience") can itself be a substantive measure.

---

## Prompt-stability module (diagnostic)

With a handful of prompt paraphrases, "virtually anything can be presented as statistically significant" (the "LLM hacking" risk; Baumann et al. 2025). The optional `kodiak stability` module implements Prompt Stability Scoring (Barrie, Palaiologou & Törnberg 2024): it paraphrases the **system-prompt scaffold only** — the codebook definitions, categories, distinction rules and anchor examples stay **verbatim** — codes a random subsample with each paraphrase by every active model, and computes Krippendorff's Alpha *across the paraphrases* (inter-prompt reliability).

This value is **strictly diagnostic**. It tells you how sensitive your results are to incidental wording of the prompt; it is **not** evidence of validity or of the reliability of the coded data, and it is never part of the standard workflow. Low inter-prompt alpha is a warning that your findings may hinge on prompt wording. To guard against selective reporting, the methods report lists **all** prompt versions ever used (with hashes and timestamps), not just the final one — the most effective antidote to the suspicion of prompt-fishing (analogous to p-hacking).

---

## Limitations

State these honestly in any write-up; kodiak's methods report includes a limitations block covering them.

- **Non-determinism even at temperature 0.** Temperature 0 does **not** make proprietary API models deterministic — identical runs can correlate unpredictably (Barrie, Palmer & Spirling 2026). Open models run locally at temperature 0 replicate essentially perfectly. For publication-critical work, prefer open, locally versioned models (Ollama or a university host) and consider a co-validated open-weight backup model. This is also why kodiak supports repeated runs (`k > 1`) as an intra-coder consistency measure.
- **Correlated errors between LLMs** (Kim et al. 2025) — see the section above. High between-model agreement is not validity.
- **Training-data contamination.** Public corpora (for example Bundestag protocols) are almost certainly in the training data of every large model, and possibly published human codings of similar corpora too. Where possible, validate corpus parts from before and after a model's training cutoff separately (Törnberg 2024).
- **Downstream bias.** Using LLM labels directly in regressions introduces substantial bias even at 80–90% accuracy — 95% confidence-interval coverage has been observed to fall to ~40% (Egami et al. 2023). kodiak deliberately does no downstream statistics, but if you run them, use a correction method such as Design-based Supervised Learning (DSL). Helpfully, kodiak's random sample with **known draw probabilities** plus the exported human labels are exactly the inputs DSL needs (a "DSL-ready" export).
- **Model deprecation.** API models are silently updated or retired; a model's behaviour can change markedly within months (Chen, Zaharia & Zou 2023). Record the exact model version and access date (kodiak does), and prefer versioned open models for anything you need to reproduce later.
- **Language and length.** Accuracy tends to drop for longer texts and, slightly, for non-English text (Heseltine & Clemm von Hohenberg 2024). Inspect the segment-length distribution (in the methods report) and consider validating by subgroup (time period, segment length).

**Recommendations.** Prefer open-weight, locally run, exactly versioned models for publication-critical runs; keep a validated backup model. Pre-register the codebook and prompt (for example on OSF) — the pilot workflow already encourages freezing them before the field phase. For personal or sensitive data, do not send text to third-party APIs without a legal basis (GDPR; EDPB 2025 guidance); local models are the privacy-friendly alternative, and the methods report documents which data went to which provider.

---

## How to cite

If you use kodiak, please cite it. The repository ships a machine-readable [`CITATION.cff`](../CITATION.cff); on GitHub the *"Cite this repository"* button generates a BibTeX or APA entry from it. A citable Zenodo DOI will be added after the first archived release. Suggested form:

> Schmidt, N., & Diehl, Y. (2026). *kodiak: LLM-assisted qualitative mass content analysis with reliability control* (Version 0.1.0) [Computer software]. https://github.com/nexusprojekts/kodiak

Please also cite the primary methodological sources on which your specific analysis relies (for example Krippendorff 2019 for alpha; Barrie, Palaiologou & Törnberg 2024 if you report prompt stability).

---

## Sources

Törnberg (2024) *Best Practices for Text Annotation with LLMs*, Sociologica 18(2) / arXiv:2402.05129 · Pangakis, Wolken & Fasching (2023) *Automated Annotation with Generative AI Requires Validation*, arXiv:2306.00176 · Krippendorff (2019) *Content Analysis*, 4th ed. · Lacy, Watson, Riffe & Lovejoy (2015), Journalism & Mass Communication Quarterly 92(4) · Marzi, Balzano & Marchiori (2024) *K-Alpha Calculator*, MethodsX 12 · Kim, Garg, Peng & Garg (2025) *Correlated Errors in LLMs*, ICML / arXiv:2506.07962 · Baumann et al. (2025) *LLM Hacking*, arXiv:2509.08825 · Barrie, Palaiologou & Törnberg (2024) *Prompt Stability Scoring* · Barrie, Palmer & Spirling (2026) *Replication for LLMs* (draft) · Chen, Zaharia & Zou (2023), arXiv:2307.09009 · Egami, Hinck, Stewart & Wei (2023) *Design-based Supervised Learning*, NeurIPS / arXiv:2306.04746 · Heseltine & Clemm von Hohenberg (2024), Research & Politics · EDPB (2025) *AI Privacy Risks & Mitigations – LLMs*.

A fuller review of the research state behind these decisions is in [`BELASTBARKEITS_REVIEW.md`](BELASTBARKEITS_REVIEW.md) (German).
