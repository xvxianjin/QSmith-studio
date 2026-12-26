"""Math annotations stay temporary, current-source-bound and manual-safe."""

from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "static/js/import.js").read_text(encoding="utf-8")
START = SOURCE.index("        let editorClassificationAnnotation = null;")
END = SOURCE.index("        function captureAIClassifyContext()", START)
HELPERS = SOURCE[START:END]


def run(checks):
    script = r"""
const assert=require('node:assert/strict');
const window={QSmithCourse:{params:()=>({course_id:'cn_hs_math'})},activeCurriculumVersion:'A'};
const values={editContent:'求最小值',editAnswerMarkdown:'利用配方法得到1',editReview:'',};
const document={getElementById:id=>({value:values[id]||''})};
let session={id:1};
const EditorState={snapshot:()=>session,isCurrent:value=>value===session};
""" + HELPERS + "\n(async()=>{\n" + checks + "\n})().catch(e=>{console.error(e);process.exitCode=1;});"
    result = subprocess.run([shutil.which("node") or "node", "-"], input=script,
                            cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr + result.stdout


def test_rubric_and_facets_are_sent_only_for_unchanged_math_source():
    run(r"""
const data={course_id:'cn_hs_math',facets:[{facet_type:'condition',content:'域',
 evidence_source:'content',evidence_quote:'定义域',confidence:null}],
 complexity_rubric_json:{reasoning_depth:1,calc_load:1,synthesis_span:0,condition_opacity:0,basis:'with_answer'},
 complexity_tier:2,complexity_source:'rubric_ai'};
const annotation=captureMathClassificationAnnotation(data,currentEditorMathClassificationSource());
const form=new FormData();appendMathClassificationAnnotation(form,annotation,currentEditorMathClassificationSource(),'unknown');
assert.equal(form.get('facets'),JSON.stringify(data.facets));
assert.equal(form.get('complexity_rubric_json'),JSON.stringify(data.complexity_rubric_json));
assert.equal(form.get('complexity_tier'),'2');assert.equal(form.get('complexity_source'),'rubric_ai');
const changed=new FormData();values.editContent+='后来修改';
appendMathClassificationAnnotation(changed,annotation,currentEditorMathClassificationSource(),'unknown');
assert.equal(changed.has('facets'),false);assert.equal(changed.has('complexity_tier'),false);
""")


def test_manual_complexity_is_never_sent_and_invalid_rubric_cannot_become_ai():
    run(r"""
const valid={facets:[{facet_type:'condition',content:'域'}],
 complexity_rubric_json:{reasoning_depth:1,calc_load:1,synthesis_span:0,condition_opacity:0,basis:'stem_only'},
 complexity_tier:2,complexity_source:'rubric_ai'};
const annotation=captureMathClassificationAnnotation(valid,currentEditorMathClassificationSource());
const manual=new FormData();appendMathClassificationAnnotation(manual,annotation,currentEditorMathClassificationSource(),'manual');
assert.equal(manual.has('facets'),true);assert.equal(manual.has('complexity_rubric_json'),false);
assert.equal(manual.has('complexity_tier'),false);assert.equal(manual.has('complexity_source'),false);
const bad=captureMathClassificationAnnotation({...valid,complexity_rubric_json:{reasoning_depth:8}},
 currentEditorMathClassificationSource());
const invalid=new FormData();appendMathClassificationAnnotation(invalid,bad,currentEditorMathClassificationSource(),'unknown');
assert.equal(invalid.has('facets'),true);assert.equal(invalid.has('complexity_rubric_json'),false);
session={id:2};const stale=new FormData();
editorClassificationAnnotation={...annotation,session:{id:1}};
appendEditorMathClassificationAnnotation(stale);
assert.equal(stale.has('facets'),false);
""")
