# QSmith Studio

**A local question bank and exam builder for high school mathematics and physics teachers**

Build a teaching library from past papers. Find useful questions, adapt them, and use them again.

[简体中文](README.md) · English · [Quick start](#quick-start) · [User guide](docs/user/index.md) · [Report an issue](https://github.com/xvxianjin/QSmith-studio/issues)

QSmith Studio brings paper import, content review, concept tagging, question selection, and layout into one workflow. Find questions for a lesson, arrange their order, scores, and answer space, then export a PDF, an editable Word document, or a LaTeX source archive. Your questions and saved papers stay on your computer for future lessons.

![A real physics question with a proton therapy diagram, fractional and radical expressions, and a selection basket](docs/images/screenshot2.png)

*Captured from the current interface. The question comes from a Shude High School physics midterm for the cohort entering in 2025, held in the maintainer’s local collection. Original figures and equations are retained. The questions and counts reflect the local library when captured and are not included with the source or downloads.*

## Built around everyday teaching tasks

| What you need to do | How QSmith Studio helps |
| --- | --- |
| Organize collected papers for future lessons | Import PDF, Word, LaTeX, or individual screenshots into editable question cards. Review and save the text, figures, solutions, and sources. |
| Find practice on a particular teaching topic | Search by textbook chapter, concept, or topic, then combine question type, difficulty, source, and required or excluded keywords. |
| Prepare differentiated practice or a unit test | Select questions manually or use AI to assist with your requirements. Track question count, total points, and difficulty distribution in the basket. |
| Arrange figures, long equations, and answer space | Preview the A4 layout, reorder questions, resize and position figures, adjust scores and answer space, then check the compiled PDF. |
| Revise a paper later or share material with colleagues | Resume saved papers, export Word or LaTeX, and exchange questions, figures, and classifications through library sharing packages. |

## Keep illustrated questions and complex equations editable

Import complete papers in **PDF, Word, and LaTeX** formats, with additional support for Markdown and individual screenshots. The PDF image-and-text extraction workflow processes text, equations, and figures, then checks figure assignment. Word import converts OMML and MathType equations while retaining tables and original images, without requiring Office or MathType.

Review the extracted cards before saving them. Click equations to edit and preview them, or select a region on the original PDF page for recognition again. You can also recognize a question stem or its answer choices separately and confirm the result before applying it. Word equations that cannot be converted reliably retain an image preview and a review notice. Markdown splitting still needs particular care.

![A real illustrated question in the editor, with editable source and a live preview of equations and the original figure](docs/images/screenshot3.png)

*The same question in the bank editor. Text, choices, and equations remain editable. Figures support proportional resizing and placement controls.*

Answers and worked solutions have their own editor with live equation rendering. When a solution needs more detail, your configured AI provider can draft a solution and teaching reflection for you to review and revise.

<details>
<summary>View the worked-solution editor and equation preview</summary>

![The proton therapy solution with fractional and radical expressions for centripetal force, projectile motion, and the work-energy theorem](docs/images/solution-preview.png)

*This view uses the solution already saved in the library to demonstrate editing and rendering.*

</details>

[Learn about recognition, paper import, and review](docs/user/ocr-import.md)

## Find questions the way you plan lessons

**Textbook placement and assessed concepts are stored separately.** A question can belong to multiple chapters and carry both primary learning objectives and supporting methods. Mathematics includes six textbook series with independent chapter mappings for the same question.

- **Search familiar teaching topics.** Chinese physics topics include dynamic equilibrium, block-and-plank systems, and conveyor-belt problems, with support for common alternative names.
- **Combine your criteria.** Filter by chapter, type, difficulty, and source, then require or exclude text in questions, solutions, teacher commentary, or tags.
- **Select as you browse.** Card, compact, and table views suit different tasks. Your basket retains selected questions when filters change.
- **Keep your teaching notes with the question.** Save solutions, teacher commentary, and related questions so that later lessons can build on your earlier work.

[Learn about classification, topics, and combined search](docs/user/classify-search.md)

## See the paper take shape as you select questions

The basket and exam builder share your selection. Drag questions into order, set their scores, edit the title and notes, and adjust answer space for written responses. Resize and position figures, while answer choices adapt to the available width.

![Real physics questions in the exam builder, with a proton therapy question on the left and an A4 circuit problem with an I-V graph on the right](docs/images/screenshot4.png)

*Three questions from the local collection form an electric-fields and mechanics worksheet. Review questions on the left and the simulated A4 layout on the right. PDF preview, Word export, and LaTeX packaging are available above the canvas. Check the PDF for final pagination.*

**AI selection can follow your teaching requirements.** Specify textbook coverage, concepts, question types, difficulty progression, and question count. Add assessment goals or choose a reference paper from your library. The selection explanation uses curriculum excerpts shipped with the application and retains entries, page numbers, and question evidence for review. When AI is unavailable or task conditions are insufficient, the application identifies local rule-based fallback selections. Teachers make the final choice.

| Output | Use it for |
| --- | --- |
| **PDF** | Check actual pagination and glyphs after local LaTeX compilation, then print. |
| **Word** | Continue editing and collaborating in a word processor with editable equations. |
| **LaTeX source archive** | Adjust templates or compile in another environment. |

[Learn about paper layout, AI selection, and export](docs/user/papers-export.md)

## Build a library that grows with your teaching

The dashboard brings together course statistics, error-prone questions, recently saved papers, and shortcuts to resume editing. Revise an earlier assignment or reuse questions in your next worksheet.

![The dashboard of a real local library, showing question statistics, error-prone questions, and saved papers ready to edit](docs/images/screenshot1.png)

The four courses cover **Chinese high school mathematics, Chinese high school physics, AP Physics C Mechanics, and AP Physics C Electricity and Magnetism**. Mathematics includes six textbook series from People’s Education Press A and B, Jiangsu, Shanghai, Beijing Normal University, and Hunan. Chinese physics uses the People’s Education Press curriculum and includes configurations for selected province groups. See [course coverage](docs/user/courses.md) for supported curricula and paper constraints.

Questions, figures, and saved papers reside locally. Manual entry, search, and paper assembly work without an API key. Complete backups, library sharing packages, and external storage support long-term maintenance of your teaching materials. See [upgrades and backups](docs/user/upgrade.md), [library sharing](docs/user/cli.md), and [external storage](docs/user/tiered-storage.md).

## Quick start

Download Windows x64 and macOS portable packages from [GitHub Releases](https://github.com/xvxianjin/QSmith-studio/releases/latest). The Windows package bundles Python; after extraction, double-click `QSmith Studio.exe` to open a native window (it uses the system WebView2 Runtime and does not bundle Chromium; if the Runtime is missing, follow the prompt to fall back to `启动QSmith Studio.bat` in a browser). The first launch creates desktop and Start menu shortcuts automatically; in-app one-click updates are supported between 4.x releases (upgrading from 3.x to 4.0.0 requires the new-directory install flow); `启动QSmith Studio.bat` remains the browser, diagnostics, and troubleshooting fallback entry. The steps below apply to running from the current source tree:

Install Git and Python 3.10 or later, then run the following commands.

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

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), choose a course, and start organizing questions.

**Upgrading from earlier versions (4.0.0).** Version 4.0.0 is a breaking naming release. It uses the new `qsmith.db` database, `qsmith-backup-*.zip` backups, and `QSMITH_*` environment variables, and it does not read or automatically migrate old databases, old backups, old sharing packages, old localStorage drafts, or old environment variables. Back up the entire old directory and database offline for rollback, then extract the new version into a new directory instead of overwriting the old one. Questions in the old database are not migrated into the new database, and old environment variables must be re-entered manually as needed. See [upgrades, backups and rollback](docs/user/upgrade.md) and [QSmith Studio 覆盖升级说明.txt](QSmith%20Studio%20覆盖升级说明.txt) (Chinese).

**Windows desktop window and development.** The desktop window uses an isolated profile under `.system_generated/webview2/` and does not automatically inherit localStorage drafts, selection basket entries, or import sessions from your previous system browser or earlier versions; save the work you need before switching. Application version **4.0.0** and desktop host version **1.0.0** are independent; host and IPC versions are recorded in `desktop/build-config.json` and the release manifest. For desktop development on Windows, run `python scripts/build_desktop_host.py --dev` once to build the development host, then run `QSmith Studio.exe --dev-url http://127.0.0.1:8000 --devtools` against an already running backend. Ordinary Python/JS/template changes do not require rebuilding the host; rebuild only after changing C#/host resources/`build-config.json`/WebView2/IPC. See [setup and dependencies](docs/user/quickstart.md) and [upgrades and backups](docs/user/upgrade.md).

1. Select **手动录入题目** (manual entry) to try editing and equation previews, or configure a model and import a few pages through **导入中心** (import center).
2. Search in **题库管理** (question bank) and add questions to the basket.
3. Select **进入组卷台** (open exam builder), adjust the title, scores, and answer space, then save or export the paper.

**Add services and tools as needed.** Recognition, AI paper splitting, classification, selection, and solving send the required text or images to your configured external provider. Provider fees may apply. Local PDF compilation requires LaTeX, and editable Word equation export requires Pandoc. Exporting LaTeX source alone does not require a LaTeX installation. See [setup and dependencies](docs/user/quickstart.md) and [models and API settings](docs/user/ai-models.md).

## Documentation and support

The following guides are in Chinese.

- [User guide](docs/user/index.md) · [Command-line tools](docs/user/cli.md) · [Read-only question access for agents](docs/user/agent-read-api.md)
- [Architecture](docs/architecture/index.md) · [Modules](docs/architecture/modules.md) · [Development checks](docs/architecture/governance.md)

When reporting an issue, include your version, startup method, and steps to reproduce it. Remove API keys, personal information, and exam content you do not have permission to share.

## Credits and license

QSmith Studio is independently developed from JudgePeach/math-question-bank and licensed under the [GNU AGPLv3](LICENSE). See [NOTICE](NOTICE) for attribution and copyright notices.

Questions and figures shown in screenshots remain the property of their respective rights holders. The software license does not cover this teaching content.
