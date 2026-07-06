# kodiak

*Deutsche Version → [README.de.md](README.de.md)*

[![CI](https://github.com/nexusprojekts/kodiak/actions/workflows/ci.yml/badge.svg)](https://github.com/nexusprojekts/kodiak/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python ≥3.11](https://img.shields.io/badge/python-%E2%89%A53.11-blue.svg)](https://www.python.org/downloads/)
<!-- DOI badge — enable after the first Zenodo release:
[![DOI](https://zenodo.org/badge/DOI/PLACEHOLDER.svg)](https://doi.org/PLACEHOLDER)
-->

**AI-assisted content analysis with reliability control** — code large amounts of text with several AI models at once and measure how well they agree.

![Workflow: your texts → import → coding by several AI models → review → result](docs/assets/workflow.svg)

*The pipeline at a glance: **your texts** (CSV, Word, plain text or Bundestag speeches) → **import** (read in, split into sections, optionally filter) → **coding** (several AI models rate every section, each with a verbatim quote and a short reason) → **review** (you code a random sample yourself, blind) → **result** (agreement score α, colour-coded reports, clean dataset).*

kodiak runs entirely on your own computer, is free and open source. You do not need any programming skills: a web interface guides you through every step. A command-line interface is available for automation.

---

## Table of contents

- [What kodiak does](#what-kodiak-does)
- [What you need](#what-you-need)
- [Installation](#installation)
- [Step by step (the 7-step setup wizard)](#step-by-step-the-7-step-setup-wizard)
- [First result in 10 minutes](#first-result-in-10-minutes)
- [Glossary](#glossary)
- [FAQ & troubleshooting](#faq--troubleshooting)
- [Scientific methodology](#scientific-methodology)
- [How to cite](#how-to-cite)
- [Contributing](#contributing)
- [License](#license)

---

## What kodiak does

1. **Import** — your texts (CSV, Word `.docx`, plain-text files or Bundestag speeches straight from the open-data portal) are read in and split into analysis sections ("segments").
2. **Code** — several AI models of your choice (a university server, DeepSeek, OpenAI, a local [Ollama](https://ollama.com) model …) rate every section against your codebook — each rating comes with a **verbatim quote** from the text and a short reason. Every rating is checked automatically; if the quote is not literally in the text, the rating is marked invalid and never counted.
3. **Review** — you code a random sample yourself, **blind** (without seeing what the models decided). The tool compares all coders.
4. **Analyse** — Krippendorff's Alpha (an agreement score), a confusion matrix and precision/recall/F1 per category, colour-coded full-text reports, an auto-generated methods report, and a clean dataset (CSV **and** Parquet) ready for R, SPSS, Stata or Python.

Everything is optional beyond the basics: you can add a time axis (weekly/monthly/… aggregation plus your own external time series), a two-stage relevance filter for very large corpora (with a mandatory human check of what it discards), a pilot round, a cost estimate before every run, and a diagnostic prompt-stability check.

---

## What you need

- [ ] A computer with **Windows, macOS or Linux**
- [ ] **Python 3.11 or newer** — [download](https://www.python.org/downloads/) (on Windows, tick *"Add Python to PATH"* in the installer)
- [ ] **Git** to download the project — [download](https://git-scm.com/downloads) (or use the green *Code → Download ZIP* button on GitHub instead)
- [ ] Access to **at least one AI**, either
  - an **API key** (for example your university's AI service, or a provider such as DeepSeek/OpenAI), **or**
  - **[Ollama](https://ollama.com)** installed locally for **free** models that run on your own machine and send no data anywhere.

You can start with a single model. Reliability scores need at least two coders (two models, or one model plus your own review sample) — see [First result in 10 minutes](#first-result-in-10-minutes).

---

## Installation

kodiak is installed from source. Copy the block for your operating system into a terminal and run it line by line. (A PyPI package under the name `kodiak-qda` is planned for a later release.)

### Windows (PowerShell)

```powershell
git clone https://github.com/nexusprojekts/kodiak.git
cd kodiak
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
streamlit run app.py
```

> If PowerShell blocks the activation script, run
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` once in the same window, then repeat the activation line.

### macOS / Linux (Terminal)

```bash
git clone https://github.com/nexusprojekts/kodiak.git
cd kodiak
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

A browser window opens automatically — the setup wizard takes you from there. To stop the app, press `Ctrl+C` in the terminal. The next time you want to work, open a terminal in the `kodiak` folder, re-activate the environment (`.\.venv\Scripts\Activate.ps1` on Windows, `source .venv/bin/activate` on macOS/Linux) and run `streamlit run app.py` again.

**Your API keys** go into a file called `.env` in the project folder (never on GitHub — it is ignored by Git). Copy the provided template `.env.example` to `.env` and fill in your keys; the variable names must match the `key_env` entries in your `config.yaml`. The setup wizard writes this file for you when you enter a key in step 5.

---

## Step by step (the 7-step setup wizard)

When the app opens you first create a project (a name and an optional description); kodiak creates the folder structure and database for you. After that, a wizard walks you through seven steps. You can leave and resume at any time, and change every setting later under *Settings*.

### Step 1 — Project

Give the project a name and (optionally) a short description. kodiak creates the folders (`daten/eingang/` for your input files, `ergebnisse/` for the outputs) and the project database.

![Setup wizard step 1: create a project](docs/assets/screenshots/wizard_1.png)

### Step 2 — Data source

Choose an *importer* from the dropdown and enter its parameters:

- **generic_csv** — one row per document; you map which column is the text, the ID, the date and any metadata.
- **txt_folder** / **docx_folder** — one file per document from a folder; the date can come from the file name (a pattern you provide) or from a small metadata CSV next to the files.
- **bundestag_opendata** — downloads plenary-protocol XML from the German Bundestag's open-data portal (one speech = one document).

For file-based importers the interface shows which files belong in `daten/eingang/` and lists the ones it finds. A *Test import (10 documents)* button shows a preview so you can check the mapping before importing everything.

![Setup wizard step 2: choose the data source](docs/assets/screenshots/wizard_2.png)

### Step 3 — Segmentation & filter

Choose how documents are split into segments (whole text, by paragraph, or a custom pattern) and preview the result on an example document. If you work with a very large corpus, you can switch on the optional two-stage **relevance filter** and preview how much it would keep. (If you use the filter, a human check of a sample of the discarded segments becomes mandatory — see [the methodology page](docs/methode.md).)

![Setup wizard step 3: segmentation and optional relevance filter](docs/assets/screenshots/wizard_3.png)

### Step 4 — Codebook

Build your **codebook** — the rating instructions the AI follows. For each variable you define its type (nominal or ordinal) and its categories, each with a definition, a colour and anchor examples. You can use the form editor or upload a YAML file, and a **live preview** shows the exact prompt that will be sent to the models.

![Setup wizard step 4: the codebook editor](docs/assets/screenshots/wizard_4.png)

### Step 5 — Models

Add one or more AI models. For each you enter a name, the API address (`base_url`), the model ID, an API key (written only to `.env`) and the temperature (0 by default). The **Test connection** button runs a tiny request and shows a green or red status. You can enable or disable each model with a checkbox. kodiak warns you if fewer than three coders are active (an agreement score works with two, but is harder to interpret).

![Setup wizard step 5: connect the AI models](docs/assets/screenshots/wizard_5.png)

### Step 6 — Reliability & review

Set how your human review sample is drawn: the sample size (a percentage and an absolute minimum), whether to add the disagreement cases, blind mode, and the number of repeated runs `k` per model (a way to measure how consistent a single model is with itself).

![Setup wizard step 6: reliability and review settings](docs/assets/screenshots/wizard_6.png)

### Step 7 — Analysis

Optionally add a time axis (aggregate results by week/month/quarter/year, pick the date field, and upload your own external time series to merge in) and choose the export formats. A final summary shows the estimated cost per model. Click *Project ready* to finish.

![Setup wizard step 7: analysis and cost summary](docs/assets/screenshots/wizard_7.png)

### After the wizard

From here you work on the **dashboard**, which shows each stage as a card with its status. You run a **pilot** on a small sample first, then the full coding, then the **blind review**, and finally you open the **results**.

| Dashboard | Pilot | Blind review | Results |
|---|---|---|---|
| ![Dashboard](docs/assets/screenshots/dashboard.png) | ![Pilot](docs/assets/screenshots/pilot.png) | ![Blind review](docs/assets/screenshots/review.png) | ![Results](docs/assets/screenshots/results.png) |

The generated reports are plain HTML files you can open in any browser: a colour-coded document report and a reliability report.

| Document report | Reliability report |
|---|---|
| ![Document report](docs/assets/screenshots/report_document.png) | ![Reliability report](docs/assets/screenshots/report_reliability.png) |

An *Advanced* page offers the optional, diagnostic **prompt-stability** module.

---

## First result in 10 minutes

kodiak ships with a tiny example project in the `examples/` folder — 20 short, fictional forum posts about working from home, plus a finished codebook. You can play through the whole workflow **offline** with a *mock* model (a deterministic stand-in that needs no API key and costs nothing).

Open a terminal in the `kodiak` folder, activate the environment (see [Installation](#installation)), and run these commands one by one:

```bash
# 1. Create a project — this also copies the example config and codebook into it
python -m kodiak.cli init demo

# 2. Read the 20 example texts
python -m kodiak.cli import --projekt demo

# 3. Split them into segments (here: one segment per text)
python -m kodiak.cli segment --projekt demo

# 4. Code them with the offline mock model (no API key, no cost)
python -m kodiak.cli code --projekt demo --mock

# 5. Compute the results and write all outputs
python -m kodiak.cli analyze --projekt demo
```

`init demo` creates the project under `projekte/demo/`. After step 5 you will find, in `projekte/demo/ergebnisse/`:

- `datensatz.csv` / `datensatz.parquet` — the long dataset (one row per segment × coder × variable, with quotes and reasons)
- `datensatz_wide.csv` / `datensatz_wide.parquet` — one row per segment
- `reliabilitaet.html` — the reliability report (open it in a browser)
- `reports/…​.html` — one colour-coded report per document
- `methodenbericht.md` — an auto-generated methods report
- `zeitreihe.csv` / `zeitreihe.parquet` — the monthly time series (the example uses a monthly time axis)
- `log/` — the raw model answers and config/codebook snapshots, so every number is traceable

**Want to see an agreement score?** A Krippendorff's Alpha needs at least two coders. The example ships with a single model, so `analyze` reports the alpha as *not available* (one coder only). To see a number, open `projekte/demo/config.yaml`, remove the leading `#` from the second model block (`uni-modell`), then re-run steps 4 and 5. With `--mock` both models become offline stand-ins, so the resulting alpha is meaningless (mock answers are essentially random) — but it demonstrates how the score is computed and reported. On real data, the score you should report is the one comparing **your human review** against the models; agreement **between** AI models is only ever "consistency between models", never proof of correctness. The [methodology page](docs/methode.md) explains why.

When you are ready for a real project, start the interface instead (`streamlit run app.py`) and follow the wizard.

---

## Glossary

| Term | Meaning |
|---|---|
| **Codebook** | Your rating instructions: the variables and their categories, each with a definition and examples, by which every text section is classified. |
| **Segment** | A single section of text that receives one rating (from whole documents down to single paragraphs, depending on your settings). |
| **Coder** | Whoever does the rating — an AI model or a human. |
| **Krippendorff's Alpha** | A number (usually 0–1) that says how strongly several coders agree, correcting for chance. Values ≥ 0.80 are commonly treated as reliable, 0.667–0.80 only for tentative conclusions. See the [methodology page](docs/methode.md) for the important caveats. |
| **Intercoder reliability** | The general idea of measuring how consistently different coders assign the same categories; Krippendorff's Alpha is one way to quantify it. |
| **API key** | Your personal password for an AI service. It goes into the file `.env` and is never uploaded to GitHub. |
| **Prompt** | The instruction kodiak builds from your codebook and sends to the AI (a system part with the role and codebook, and a user part with the segment). |

---

## FAQ & troubleshooting

**The connection test is red.**
Check the API address (`base_url`) and the key. For university services: are you on the university network or connected via VPN? Make sure the key is in `.env` and its variable name matches the `key_env` in `config.yaml`.

**"Ollama model not found" / Ollama errors.**
Is Ollama running? Start it (`ollama serve`) and download the model once (`ollama pull <model>`, e.g. `ollama pull mistral-small`). The model ID in kodiak must match the name you pulled.

**Missing `.env` / "no key".**
Copy `.env.example` to `.env` and fill in your keys, or enter the key in step 5 of the wizard (which writes `.env` for you). Local Ollama models need no key. A missing `.env` produces a friendly hint, not a crash.

**What does it cost?**
The tool itself is free. API providers bill by the amount of text — kodiak shows a **cost estimate before every run** (the `code` command prints it; the wizard shows it in step 7). If a model has no prices configured, the estimate says *unknown*. You can set a hard limit (`codierung.kostenlimit_eur` in `config.yaml`); the run stops cleanly if it would be exceeded (override with `--trotzdem`). **Local Ollama models cost nothing.**

**Which file goes in which folder?**
Put your input data (CSV, `.docx` or `.txt` files) into the project's `daten/eingang/` folder. Your settings live in `config.yaml` and `codebuch.yaml` in the project root; your API keys in `.env`. All outputs are written to `ergebnisse/`. You never need to touch anything outside your project folder.

**Can I work offline / without any API?**
Yes. Use Ollama for real local models, or the `--mock` flag (a deterministic stand-in) to try the workflow without any model at all.

---

## Scientific methodology

How kodiak measures reliability, how to interpret Krippendorff's Alpha, what the tool does and does **not** claim methodologically, the binding blindness rule for the review sample, the mandatory relevance-filter check, the diagnostic prompt-stability module, the known limitations, and a suggested citation are described on the methodology page:

**→ [`docs/methode.md`](docs/methode.md)** (English) · [`docs/methode.de.md`](docs/methode.de.md) (German)

One rule matters throughout: **human × AI agreement on the random review sample is the primary reportable figure. Agreement between AI models is only "consistency between models" and is never evidence of validity or reliability** — AI models make correlated errors, so high agreement between them can simply mean they share the same bias.

---

## How to cite

If you use kodiak in your research, please cite it. The repository includes a [`CITATION.cff`](CITATION.cff) file — on GitHub, use the *"Cite this repository"* button in the sidebar to get a ready-made BibTeX or APA entry. A citable Zenodo DOI will be added after the first archived release.

---

## Contributing

Contributions are welcome. Read the build plan (`docs/PROJEKTPLAN.md`) and the working conventions (`CLAUDE.md`), then see [`CONTRIBUTING.md`](CONTRIBUTING.md) for the development setup and how to add, for example, a new importer. Issues and pull requests are welcome; please also read the [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## License

MIT — see [LICENSE](LICENSE).

Contributors: Noah Schmidt, [Yannick Diehl](https://github.com/YannickDiehl).
