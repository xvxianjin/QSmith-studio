# QSmith Studio - Localized Multi-Subject Question Bank & Exam Layout Workbench

[中文](README.md) | [English](README_EN.md)

## Overview

**QSmith Studio** is a lightweight, semi-automated multi-subject question bank and exam layout workbench that runs entirely on your own computer, built for secondary-school mathematics and physics teachers. It brings question capture, classification, search, AI-assisted solving, A4 paper assembly and PDF/Word/LaTeX export into one local web app. Data is stored in a local SQLite database; no cloud-hosted question bank is required. AI features send the text or images needed for each task to your configured external API and may incur provider charges.

Mathematics is the default, with domestic high-school physics and AP Physics C Mechanics and Electricity & Magnetism available alongside it. All four courses can be switched in the web interface; physics questions can be captured, searched, classified, assembled into papers, backed up and shared. See [Supported Courses and Scope](docs/user/courses.md) for curriculum outlines, province groups and version boundaries.

- **Multi-format import**: Word, PDF, LaTeX and Markdown papers, plus single-question screenshots; handles OMML/MathType formulas, tables, original figures and PDF figure localization.
- **Question bank and knowledge points**: six mathematics curriculum outlines with independent placement, main and auxiliary knowledge points stored separately, combined filters and question-number search.
- **AI assistance**: DeepSeek, SiliconFlow and Alibaba Cloud Bailian for OCR, paper splitting, classification, solving and TikZ geometry drawing.
- **Paper assembly**: an A4 simulation canvas, drag-and-drop ordering, 0–30 cm answer space, one-click A3 answer sheet and the 19-question Gaokao preset.
- **Export and diagnostics**: high-resolution PDF, editable-formula Word and a complete LaTeX source package, with real PDF pagination and missing-glyph diagnostics before delivery.
- **Data and sharing**: full backup and restore, question-bank sharing ZIPs, command-line search and a read-only Agent API.
- **Local first**: the frontend uses plain JavaScript with no build step, offering light and dark workbench themes plus a `Ctrl+K` command palette; AI tasks work through the external APIs you configure.

## Screenshots

These screenshots show the interface with the AP Physics C: Mechanics course selected. The questions and statistics shown are demonstration content; the underlying question bank is not included with the source code.

![QSmith Studio dashboard and course selection](docs/images/screenshot1.png)

![QSmith Studio question bank and question details](docs/images/screenshot2.png)

![QSmith Studio import center and parsed-question review](docs/images/screenshot3.png)

![QSmith Studio paper assembly and preview](docs/images/screenshot4.png)

## Quick Start

QSmith Studio has not published an official portable package in this repository yet. Do not treat an upstream Release or ZIP as a QSmith Studio package. Run the current repository from source:

Python 3.10 or newer is required:

```bash
git clone https://github.com/xvxianjin/QSmith-studio.git
cd QSmith-studio
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload
```

Open `http://127.0.0.1:8000`. Development dependencies, LaTeX/Pandoc, Word import, ports and capacity settings are covered in [Quick Start and Dependencies](docs/user/quickstart.md).

## Documentation

**User guide**

| Topic | Contents |
|---|---|
| [User Guide](docs/user/index.md) | Reading paths, project information, license and user group |
| [Quick Start and Dependencies](docs/user/quickstart.md) | Portable/source setup, LaTeX, Pandoc, ports and capacity |
| [Supported Courses and Scope](docs/user/courses.md) | Six mathematics outlines, AP Physics C, domestic physics groups |
| [Models and API Configuration](docs/user/ai-models.md) | Text/OCR/TikZ models, MinerU, relay risks |
| [OCR and Document Import](docs/user/ocr-import.md) | Single-question OCR, three PDF strategies, Word import and recovery |
| [Classification, Knowledge Points and Search](docs/user/classify-search.md) | Curriculum placement, main/auxiliary points, filters |
| [Paper Assembly and Export](docs/user/papers-export.md) | A4 layout, AI selection, PDF diagnostics, Word/LaTeX export |
| [Upgrade, Backup and Rollback](docs/user/upgrade.md) | Version relationships, Pillow boundary, database rollback |
| [Command-Line Tools](docs/user/cli.md) | Search, Agent access, backup, data cleanup, sharing |
| [Optional External Storage](docs/user/tiered-storage.md) | macOS external volume, cache, disable and rollback |

**Architecture**

| Topic | Contents |
|---|---|
| [Architecture Overview](docs/architecture/index.md) | Current structure and the AGENTS.md split |
| [Modules and Packages](docs/architecture/modules.md) | Current modules, per-package README and contract entry points |
| [Frontend Scripts and Load Order](docs/architecture/frontend.md) | Classic scripts, actual load order and dependency boundaries |
| [Dependency Direction](docs/architecture/dependencies.md) | Allowed direction, forbidden reverse imports, cycle rules |
| [Sources of Truth](docs/architecture/sources-of-truth.md) | Paths, version, curriculum resources, documentation boundary |
| [Release and Privacy](docs/architecture/release-privacy.md) | Git tracking, ignore list, portable package allowlist |
| [Governance Checks](docs/architecture/governance.md) | Commands, exit codes, three checkers, CI |

**Module Specifications**

| Scope | Documents |
|---|---|
| Package root, version, paths | [qsmith/README.md](qsmith/README.md) · [contract](qsmith/contract.md) |
| App, runtime, storage | [app](qsmith/app/README.md) · [runtime](qsmith/runtime/README.md) · [storage](qsmith/storage/README.md) |
| Curriculum, questions, ingestion | [curriculum](qsmith/curriculum/README.md) · [questions](qsmith/questions/README.md) · [ingestion](qsmith/ingestion/README.md) |
| Papers, rendering, exchange, AI | [papers](qsmith/papers/README.md) · [rendering](qsmith/rendering/README.md) · [exchange](qsmith/exchange/README.md) · [ai](qsmith/ai/README.md) |
| Frontend and scripts | [static](static/README.md) · [scripts](scripts/README.md) |
| Repository boundaries and docs | [repo-boundaries](docs/architecture/repo-boundaries.md) · [user docs](docs/user/index.md) |

## Provenance and License

This project is independently maintained from [JudgePeach/math-question-bank](https://github.com/JudgePeach/math-question-bank), which is licensed under AGPLv3. The current maintainer has substantially changed the product identity, code organization, course support, interface and documentation while retaining the original copyright, license and required attribution. This project is not endorsed by the upstream author and does not use upstream Releases as its own distribution.

- [AI Read-Only Question Guide](docs/AI_DATABASE_GUIDE.md)
- [Project provenance and modification notice](NOTICE)
- [License](LICENSE)
