<div align="center">
  <img src="docs/images/logo.svg" width="68" height="68" alt="QSmith Studio">
  <h1>QSmith Studio</h1>
  <p><strong>A local-first question bank and AI exam builder for high school math and physics teachers</strong></p>
  <p>Turn past papers into a reusable teaching library—fast to find, easy to edit, ready to print, all stored locally.</p>

  <p>
    <a href="https://github.com/xvxianjin/QSmith-studio/releases/latest"><img alt="Latest Release" src="https://img.shields.io/github/v/release/xvxianjin/QSmith-studio?label=release&color=087c64"></a>
    <a href="LICENSE"><img alt="License AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-087c64"></a>
    <img alt="Platform Windows and macOS" src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS-1f4f45">
    <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-1f4f45">
    <img alt="Local First" src="https://img.shields.io/badge/data-local--first-2a6b5b">
  </p>

  <p>
    <a href="https://github.com/xvxianjin/QSmith-studio/releases/latest"><strong>Download latest release</strong></a> ·
    <a href="#3-step-quick-start">Quick start</a> ·
    <a href="#why-qsmith-studio">Highlights</a> ·
    <a href="#feature-showcase">Screenshots</a> ·
    <a href="docs/user/index.md">User guide</a> ·
    <a href="README.md">简体中文</a>
  </p>
</div>

<p align="center">
  <img src="docs/images/hero-showcase.png" alt="QSmith Studio A4 exam builder overview" width="100%">
</p>
<p align="center"><sub>Captured from the current UI (application v4.0.2 / Windows desktop host v1.0.0). Demo questions and vector diagrams are original examples; source and downloads never ship with a question bank.</sub></p>

---

## Why QSmith Studio

```mermaid
flowchart LR
    A["Import papers<br/>PDF · Word · TeX · MD"] --> B["Review & fix<br/>Inline math · PDF crop"]
    B --> C["Classify & store<br/>Textbook · Concepts · T1-T4"]
    C --> D["Search & assemble<br/>Basket · AI assistant"]
    D --> E["Export<br/>PDF · Word · LaTeX"]
```

- **Local-first and ready out of the box**: The Windows portable package bundles Python 3.10—unzip and double-click `QSmith Studio.exe`. Your `qsmith.db` database and figures stay on your computer with no online account required. Manual entry, search, layout, and paper building **do not need an API key**.
- **Multi-format import with real review tools**: Split complete **PDF, Word (no Office or MathType required), LaTeX, and Markdown** papers, and attach separate answer documents in a different format. Click equations to edit inline, or crop a region on the original PDF page to re-recognize it.
- **Built for real curriculum workflows**: Ships with high school mathematics (6 textbook series), high school physics, and AP Physics C. Textbook location and tested concepts are stored separately, with structural complexity `T1–T4`, topic alias matching, and a `Ctrl+K` command palette.
- **A4 exam canvas and flexible export**: Inspect questions on the left while previewing the A4 layout on the right. Drag to reorder, set per-question scores and answer space (0–30 cm), refine papers with the conversational AI assistant, and export locally compiled **PDF**, editable **Word**, or a **LaTeX source archive**.

---

## 3-Step Quick Start

Download the portable package from [GitHub Releases](https://github.com/xvxianjin/QSmith-studio/releases/latest). Every ZIP ships alongside a matching `.sha256` checksum file.

| Method | Best for | Runtime requirements | How to launch | 4.x updates |
| --- | --- | --- | --- | --- |
| **Windows portable** (recommended) | Classroom teachers on Windows | Bundled Python 3.10; native window uses system WebView2 Runtime | Double-click `QSmith Studio.exe` (or `启动QSmith Studio.bat`) | One-click transactional in-app updates between 4.x releases |
| **macOS portable** | Teachers on macOS | Local Python 3.10+ installed | Double-click `启动QSmith Studio.command` | Unzip the new release into a fresh directory |
| **From source** | Developers / Linux | Python 3.10+ and Git | `python -m uvicorn main:app` | `git pull` and update dependencies |

1. **Download and launch**: Unzip into a **new, empty folder**. On Windows, double-click `QSmith Studio.exe` (first launch creates Desktop and Start menu shortcuts; if WebView2 Runtime is missing, install it as prompted or fall back to `启动QSmith Studio.bat` browser mode). On macOS, double-click `启动QSmith Studio.command` to open the app in your browser.
2. **Create questions & configure AI (optional)**: Click “New question” (`新建题目`) to try editing and live equation preview immediately. For OCR, smart PDF/Word splitting, AI classification, or the paper assistant, open **Settings → AI & Models** (`系统设置 → AI 与模型`) and add your provider API key (saved locally to `.env` only).
3. **Search, assemble, and export**: Import papers and verify cards in **Import center** (`导入中心`), filter and collect questions in the basket inside **Question bank** (`题库管理`), then set titles, scores, and answer space in **Paper builder** (`智能组卷`) and export PDF, Word, or LaTeX.

> **Optional local tools**: External AI APIs are only called when you trigger OCR, splitting, classification, solution drafting, or the paper assistant (provider fees may apply). **PDF export** and TikZ compilation require a local LaTeX setup (TeX Live or MacTeX). **Editable Word export** requires Pandoc (local installations are preferred; optional verified download is offered with confirmation). See [Quick start and dependencies](docs/user/quickstart.md) and [Models and API configuration](docs/user/ai-models.md).

<details>
<summary><strong>Developers: run from source (Python 3.10+)</strong></summary>

```bash
git clone https://github.com/xvxianjin/QSmith-studio.git
cd QSmith-studio
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell
# .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and select a course. Development and test dependencies are listed in [Quick start and dependencies](docs/user/quickstart.md).

</details>

---

## Feature Showcase

### 1. Multi-format paper import and question-by-question review

- Drag in complete **PDF, Word (`.docx` / `.doc`), LaTeX, or Markdown** papers. Word import converts OMML, MathML, MathType, and legacy `EQ` fields without Office or MathType.
- Pair any paper with a **separate answer document** in a different format. Blank answers are filled while conflicts remain untouched for manual verification.
- Review formulas, figures, structural complexity `T1–T4`, training goals, and solution conventionality in one place with `Alt+↑/↓` and `Alt+Enter` shortcuts, or click any equation to edit or re-crop from the source PDF.

![QSmith Studio import review workspace showing a parsed physics question, inline formula audit highlights, and teaching classification controls](docs/images/feature-import.png)

Guide: [OCR and document import](docs/user/ocr-import.md)

### 2. Question bank, curriculum classification, and multi-dimensional search

- **Separate textbook locations from tested concepts**: assign one question to multiple chapters while tracking main learning objectives and supporting methods.
- Combine filters by unit, chapter, question type, complexity, training goals, solution conventionality, topic aliases, and include/exclude keyword rules. Jump directly with `#number`, press `Ctrl+K` for the command palette, or switch between card, compact, and table views.
- The persistent selection basket tracks question count, total points, and complexity distribution across filter changes.

![QSmith Studio question bank and selection basket displaying a physics question card with an original magnetic-field vector diagram, KaTeX equations, and complexity bar](docs/images/feature-bank.png)

Guide: [Classification, concepts, and search](docs/user/classify-search.md)

### 3. A4 layout canvas, AI paper assistant, and multi-format export

- Reorder by dragging, adjust per-question points and answer space (`0–30 cm`), scale and align figures, and use built-in templates including gaokao and AP Physics C 2027 blueprints.
- Use the conversational **AI paper assistant** to draft papers or refine them (“add two basic questions,” “swap the last question for a free-response item”) while preserving untouched questions, scores, and spacing.
- Export locally compiled **PDF** (verify actual pagination and glyphs), **Word** with editable equations, or a **LaTeX source archive**. Web preview simulates layout; the PDF preview determines final pagination.

![QSmith Studio paper builder showing selected physics questions on the left and a live A4 exam preview with PDF, Word, and LaTeX export buttons on the right](docs/images/feature-paper.png)

Guide: [Paper building and export](docs/user/papers-export.md)

### 4. Dark mode, clean local settings, and reliable 4.x updates

- Ships with 6 themes (including Pine Ink) and light/dark modes. Settings uses a calm grouped layout that highlights configured providers, keeps custom gateways collapsible, and stores everything locally in `.env`.
- The Windows desktop host runs single-instance per folder, gracefully stops its service on close, and supports **4.x-to-4.x** in-app updates with SHA-256 verification and transactional rollback.
- Full backups (`qsmith-backup-*.zip`), library sharing packages (`qsmith-library-transfer`), external storage, CLI utilities, and a read-only agent API support long-term library maintenance.

![QSmith Studio settings modal in dark mode showing clean grouped provider API keys and default model selectors](docs/images/feature-settings-dark.png)

Guides: [Models and API configuration](docs/user/ai-models.md) · [External storage](docs/user/tiered-storage.md) · [Command-line tools](docs/user/cli.md)

<details>
<summary><strong>View dual-pane LaTeX editor and live equation preview</strong></summary>

<p align="center">
  <img src="docs/images/feature-editor.png" alt="QSmith Studio dual-pane question editor with live KaTeX formula and diagram preview" width="100%">
</p>

</details>

---

## Supported Scope

| Area | Current support |
| --- | --- |
| Built-in courses | High school mathematics, high school physics, AP Physics C: Mechanics, AP Physics C: Electricity and Magnetism |
| Textbook catalogs | Six math series (PEP A/B, Jiangsu, Shanghai, BNU, Hunan); PEP 2019 physics and provincial exam configurations |
| Import formats | PDF, Word (`.docx` / `.doc`), LaTeX, Markdown, individual screenshots, cross-format separate answer documents |
| Classification & search | Textbook location, concepts, T1–T4 complexity, training goals, solution conventionality, topic aliases, FTS5 full-text & include/exclude keywords |
| Paper building & export | A4 canvas, conversational AI assistant, exam blueprints and scoring, PDF / editable Word / LaTeX source archive |
| Data & operations | Local `qsmith.db`, full backups, sharing packages, external storage, CLI, read-only agent API, 4.x in-app updates |
| Platforms | Official Windows x64 and macOS portable packages; source setup (Python 3.10+) |

---

## Upgrading from 3.x to 4.x

4.0.0 is a breaking naming release: the database is `qsmith.db`, full backups are `qsmith-backup-*.zip`, environment variables use `QSMITH_*`, and browser localStorage uses the `qsmith_v4_*` namespace.

- **No automatic migration**: Old databases, backups, sharing packages, localStorage keys, and environment variables are not read by 4.0.0.
- **3.x to 4.0.0**: Back up the old directory and database offline, then unzip 4.0.0 into a **fresh empty directory**—do not overwrite the old folder. The 4.0.0 updater rejects in-place update requests from 3.x without modifying old files.
- **4.0.0 to later 4.x**: In-app one-click updates are supported on the Windows portable package; source users update via `git pull`.

See [Upgrade, backup, and rollback](docs/user/upgrade.md) and the authoritative [QSmith Studio upgrade instructions](QSmith%20Studio%20覆盖升级说明.txt) (Chinese) for full steps and rollback instructions.

---

## Documentation and Feedback

- **User guides**: [User guide](docs/user/index.md) · [Quick start and dependencies](docs/user/quickstart.md) · [OCR and document import](docs/user/ocr-import.md) · [Classification, concepts, and search](docs/user/classify-search.md) · [Paper building and export](docs/user/papers-export.md) · [Supported courses and scope](docs/user/courses.md)
- **Maintenance & integration**: [Upgrade, backup, and rollback](docs/user/upgrade.md) · [Models and API configuration](docs/user/ai-models.md) · [External storage](docs/user/tiered-storage.md) · [Command-line tools](docs/user/cli.md) · [Read-only question access for agents](docs/user/agent-read-api.md)
- **Development**: [Architecture](docs/architecture/index.md) · [Modules](docs/architecture/modules.md) · [Development checks](docs/architecture/governance.md)

The linked guides are currently written in Chinese.

When reporting an [issue](https://github.com/xvxianjin/QSmith-studio/issues), please include your version, startup method, and reproduction steps, and remove API keys, personal data, and copyrighted exam content.

## Credits and License

QSmith Studio is independently developed from JudgePeach/math-question-bank and licensed under the [GNU AGPLv3](LICENSE). See [NOTICE](NOTICE) for attribution. Sample questions and vector diagrams shown in screenshots are original demonstration assets created for this repository.
