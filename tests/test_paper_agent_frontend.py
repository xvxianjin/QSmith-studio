"""Executable chat-to-paper UI contracts without a live library."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "static/js/paper.js").read_text(encoding="utf-8")
RESET_START = SOURCE.index("    function clearPaperAiMetadata() {")
RESET_END = SOURCE.index("    function getQuestionFigAlign(", RESET_START)
START = SOURCE.index("    let paperAgentRequestInFlight = false;")
END = SOURCE.index("    window.clearAiAnalysis =", START)
AGENT_SOURCE = SOURCE[RESET_START:RESET_END] + "\n" + SOURCE[START:END]


def run_ui(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the executable frontend regression")
    harness = r"""
const assert = require('assert');
const PAPER_AGENT_HISTORY_LIMIT = 30;
const PAPER_AGENT_MESSAGE_LIMIT = 80;
const storage = new Map();
global.localStorage = {
  getItem:key=>storage.has(key)?storage.get(key):null,
  setItem:(key,value)=>storage.set(key,String(value)),
  removeItem:key=>storage.delete(key)
};
function element(value='') {
  const listeners = {};
  const node = {
    value, disabled:false, hidden:false, textContent:'', innerHTML:undefined,
    className:'', scrollTop:0, scrollHeight:120, clientHeight:60,
    children:[], attributes:{}, parentNode:null, replaceChildrenCalls:0,
    classList:{add(){},remove(){}},
    replaceChildren(){
      this.replaceChildrenCalls += 1;
      this.children.forEach(child=>{child.parentNode=null;});
      this.children=[];
    },
    appendChild(child){child.parentNode=this;this.children.push(child);return child;},
    remove(){
      if(!this.parentNode)return;
      this.parentNode.children=this.parentNode.children.filter(child=>child!==this);
      this.parentNode=null;
    },
    contains(){return false;},
    setAttribute(key,value){this.attributes[key]=value;},
    addEventListener(key,fn){(listeners[key]||(listeners[key]=[])).push(fn);},
    click(){(listeners.click||[]).forEach(fn=>fn({}));},
    focus(){},
  };
  return node;
}
const nodes = Object.fromEntries([
  'paperAgentMessages','paperAiSelectBtn','paperAiPromptInput','paperAiDetails'
].map(id=>[id,element()]));
nodes.paperAiPromptInput.value='';
nodes.paperAiDetails.hidden=false;
const document = {
  body:{dataset:{courseId:'cn_hs_physics',workspace:'paper'}},
  activeElement:null,
  getElementById:id=>nodes[id]||null,
  createElement:()=>element()
};
const window = {
  QSmithCourse:{
    active:{courseId:'cn_hs_physics',curriculumId:'cn_physics_renjiao_2019',subject:'physics'},
    bodyData:data=>({course_id:'cn_hs_physics',curriculum_id:'cn_physics_renjiao_2019',...data})
  },
  activeCurriculumVersion:'cn_physics_renjiao_2019',
  PaperStore:{
    cart:[], meta:{title:'原卷',subtitle:'',paper_type:'exam',section_order:[],custom_sections:[]},
    filters:{compulsory:'',chapter:'',knowledge:'',sub_knowledge:[],sub_knowledge_mode:'any',
      question_type:'',difficulty:'',exam_type:'',topic:'',keyword:'',tab:'all'},
    keywordRules:[], questionsMap:{}, activeWorkspace:'paper',
    aiSelectionLimit:10, aiSelectionPrompt:'', aiReferenceMode:'none', aiReferenceKey:'',
    aiSelectionBusy:false, agentMessages:[], agentScopeKey:'', agentBusy:false
  },
  showToast(){}, renderPaperCanvas(){}, renderPaperAgentConversation:null,
  syncPaperConfiguration(kind,open){
    if(kind==='ai'){this.isAiExpanded=open;nodes.paperAiDetails.hidden=!open;}
  }
};
const KnowledgePointState={current:{knowledge_point_codes:[],knowledge_point_mode:'any',
  knowledge_point_role:'main',knowledge_point_status:'all',knowledge_point_unlabeled:false},
  filter(){return this.current;},
  setFilter(_scope,value){this.current=value;}};
let savedMeta=0,savedCart=0,streamRenders=0,canvasRenders=0;
let filterRenders=0,filterReloads=0;
window.renderPaperCanvas=()=>{canvasRenders++;};
let testAgentScopeKey='cn_hs_physics:cn_physics_renjiao_2019';
function paperAgentScopeKey(){return testAgentScopeKey;}
function ensurePaperAgentConversationScope(){}
function savePaperAgentConversation(){}
function saveMetaToStorage(){savedMeta++;}
function saveCartToStorage(){savedCart++;}
function renderPart3QuestionStream(){streamRenders++;}
function renderPart2FilterSection(){filterRenders++;}
function reloadPaperFilterResults(){filterReloads++;}
function getPaperAiSelectionRequest(){return {prompt:nodes.paperAiPromptInput.value,
  expected_version_code:window.activeCurriculumVersion,limit:window.PaperStore.aiSelectionLimit,
  reference_mode:window.PaperStore.aiReferenceMode,reference_key:'',
  exclude_ids:window.PaperStore.cart.map(item=>item.id),paper_type:window.PaperStore.meta.paper_type,
  search_rules:[]};}
function normalizeCustomSections(value){return value;}
function paperAiResponseMessage(data,fallback){return (data&&(data.detail||data.message))||fallback;}
const success=data=>({ok:true,status:200,json:async()=>data});
"""
    result = subprocess.run(
        [node], input=harness + AGENT_SOURCE + "\n" + script,
        cwd=ROOT, encoding="utf-8", text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr


def test_chat_turn_sends_current_paper_and_applies_complete_plan():
    run_ui(r"""
(async()=>{
  let request=null;
  global.fetch=async(url,options)=>{
    assert.equal(url,'/api/paper/agent');request=JSON.parse(options.body);
    return success({status:'success',applied:true,action:'rebuild',
      assistant_message:'已组好2道题。',warnings:[],
      data:[{id:11,question_type:'single_choice'},{id:12,question_type:'detailed_answer'}],
      paper_plan:{title:'高二物理综合练习试卷',subtitle:'',replace_current:true,
        questions:[{id:11,score:5},{id:12,score:12}],added_ids:[11,12],removed_ids:[],
        final_count:2,total_score:17},fallback:false,model_used:'测试模型',
      selection_summary:{selected:2},reference_profile:{enabled:false}});
  };
  const originalRender=window.renderPaperAgentConversation;
  window.renderPaperAgentConversation=()=>{};
  nodes.paperAiPromptInput.value='帮我组一份2道高二物理综合练习';
  window.PaperStore.agentScopeKey='cn_hs_physics:cn_physics_renjiao_2019';
  await window.sendPaperAgentMessage();
  assert.equal(request.message,'帮我组一份2道高二物理综合练习');
  assert.deepEqual(request.conversation,[]);
  assert.deepEqual(request.current_paper.questions,[]);
  assert.deepEqual(window.PaperStore.cart,[{id:11,score:5},{id:12,score:12}]);
  assert.equal(window.PaperStore.meta.title,'高二物理综合练习试卷');
  assert.equal(window.PaperStore.questionsMap[12].id,12);
  assert(window.PaperStore.meta.ai_analysis.includes('已组好2道题'));
  assert.equal(window.PaperStore.agentMessages.length,2);
  assert.equal(window.PaperStore.agentMessages[1].plan.finalCount,2);
  assert.equal(nodes.paperAiDetails.hidden,true);
  assert.equal(savedMeta,1);assert.equal(savedCart,1);
  assert.equal(streamRenders,1);assert.equal(canvasRenders,1);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_follow_up_uses_history_and_preserves_untouched_scores():
    run_ui(r"""
(async()=>{
  window.PaperStore.cart=[{id:21,score:7}];
  window.PaperStore.agentMessages=[
    {id:'u1',role:'user',content:'先组一份物理卷',error:false},
    {id:'a1',role:'assistant',content:'已组好。',error:false}
  ];
  let request=null;
  global.fetch=async(url,options)=>{
    request=JSON.parse(options.body);
    return success({status:'success',applied:true,action:'append',
      assistant_message:'已加入1道题。',warnings:[],data:[{id:21},{id:22}],
      paper_plan:{title:'原卷',subtitle:'',replace_current:false,
        questions:[{id:21,score:7},{id:22,score:5}],added_ids:[22],removed_ids:[],
        final_count:2,total_score:12}});
  };
  nodes.paperAiPromptInput.value='再加一道基础题';
  await window.sendPaperAgentMessage();
  assert.equal(request.conversation.length,2);
  assert.equal(request.conversation[0].content,'先组一份物理卷');
  assert.deepEqual(request.current_paper.questions,[{id:21,score:7}]);
  assert.deepEqual(window.PaperStore.cart,[{id:21,score:7},{id:22,score:5}]);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_late_or_invalid_plan_never_mutates_current_paper():
    run_ui(r"""
(async()=>{
  window.PaperStore.cart=[{id:31,score:8}];
  let pendingResolve;
  const pending=new Promise(resolve=>{pendingResolve=resolve;});
  global.fetch=()=>pending;
  nodes.paperAiPromptInput.value='把最后一题换掉';
  const started=window.sendPaperAgentMessage();
  window.PaperStore.cart.push({id:39,score:5});
  pendingResolve(success({status:'success',applied:true,action:'replace',
    assistant_message:'已替换。',data:[{id:32}],
    paper_plan:{title:'原卷',subtitle:'',questions:[{id:32,score:5}],
      added_ids:[32],removed_ids:[31],final_count:1,total_score:5}}));
  await started;
  assert.deepEqual(window.PaperStore.cart,[{id:31,score:8},{id:39,score:5}]);
  assert(window.PaperStore.agentMessages.at(-1).error);
  assert(window.PaperStore.agentMessages.at(-1).content.includes('没有应用'));
  savedMeta=0;savedCart=0;
  global.fetch=async()=>success({status:'success',applied:true,action:'append',
    assistant_message:'已加入。',data:[{id:40}],
    paper_plan:{title:'原卷',subtitle:'',questions:[{id:40,score:5},{id:41,score:5}],
      added_ids:[40,41],removed_ids:[],final_count:2,total_score:10}});
  nodes.paperAiPromptInput.value='再加一题';
  await window.sendPaperAgentMessage();
  assert.deepEqual(window.PaperStore.cart,[{id:31,score:8},{id:39,score:5}]);
  assert.equal(savedMeta,0);assert.equal(savedCart,0);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_zero_score_and_individual_solution_space_survive_agent_edit():
    run_ui(r"""
(async()=>{
  window.PaperStore.cart=[
    {id:51,score:0,solution_space:'3.0'},
    {id:50,score:8,solution_space:'0.0'}
  ];
  let request=null;
  global.fetch=async(url,options)=>{
    request=JSON.parse(options.body);
    return success({status:'success',applied:true,action:'append',
      assistant_message:'已加入一题。',warnings:[],
      data:[{id:51},{id:50},{id:52,question_type:'detailed_answer'}],
      paper_plan:{title:'原卷',subtitle:'',replace_current:false,
        questions:[
          {id:51,score:0},
          {id:50,score:8},
          {id:52,score:12}
        ],
        added_ids:[52],removed_ids:[],final_count:3,total_score:20}});
  };
  nodes.paperAiPromptInput.value='再加一道解答题';
  await window.sendPaperAgentMessage();
  assert.deepEqual(request.current_paper.questions,[
    {id:51,score:0,solution_space:'3.0'},
    {id:50,score:8,solution_space:'0.0'}
  ]);
  assert.deepEqual(window.PaperStore.cart,[
    {id:51,score:0,solution_space:'3.0'},
    {id:50,score:8,solution_space:'0.0'},
    {id:52,score:12}
  ]);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_failed_user_turn_is_not_replayed_as_valid_history():
    run_ui(r"""
(async()=>{
  global.fetch=async()=>({ok:false,status:500,json:async()=>({detail:'模拟失败'})});
  nodes.paperAiPromptInput.value='把最后一题换掉';
  await window.sendPaperAgentMessage();
  assert(window.PaperStore.agentMessages.at(-1).error);
  assert.equal(nodes.paperAiPromptInput.value,'把最后一题换掉');
  assert.equal(window.PaperStore.aiSelectionPrompt,'把最后一题换掉');

  let followUp=null;
  global.fetch=async(url,options)=>{
    followUp=JSON.parse(options.body);
    return success({status:'success',applied:false,action:'reply',
      assistant_message:'请说明要增加什么题。',warnings:[],paper_plan:null});
  };
  nodes.paperAiPromptInput.value='算了，先告诉我怎么加题';
  await window.sendPaperAgentMessage();
  assert.deepEqual(followUp.conversation,[]);
  assert.equal(followUp.message,'算了，先告诉我怎么加题');
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_noop_response_does_not_render_an_applied_result():
    run_ui(r"""
(async()=>{
  window.PaperStore.cart=[{id:61,score:5}];
  let applied=false;
  window.renderPaperAgentConversation=()=>{};
  global.fetch=async()=>success({status:'success',applied:false,action:'noop',
    assistant_message:'原试卷保持不变。',warnings:['题量不足'],
    data:[],paper_plan:{title:'原卷',subtitle:'',replace_current:false,
      questions:[{id:61,score:5}],added_ids:[],removed_ids:[],
      final_count:1,total_score:5}});
  nodes.paperAiPromptInput.value='重新组一份2道题';
  await window.sendPaperAgentMessage();
  const reply=window.PaperStore.agentMessages.at(-1);
  assert.equal(reply.plan,null);
  assert.deepEqual(window.PaperStore.cart,[{id:61,score:5}]);
  assert.equal(reply.warnings[0],'题量不足');
  assert.equal(nodes.paperAiPromptInput.value,'重新组一份2道题');
  assert.equal(window.PaperStore.aiSelectionPrompt,'重新组一份2道题');
  assert.equal(nodes.paperAiDetails.hidden,false);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_reset_cancels_stale_request_and_clears_old_analysis():
    run_ui(r"""
(async()=>{
  window.PaperStore.cart=[{id:71,score:5}];
  window.PaperStore.meta.ai_analysis='旧分析';
  window.PaperStore.meta.ai_model_used='旧模型';
  let pendingResolve;
  global.fetch=()=>new Promise(resolve=>{pendingResolve=resolve;});
  nodes.paperAiPromptInput.value='把最后一题换掉';
  const pending=window.sendPaperAgentMessage();
  resetPaperAgentConversation();
  assert.equal(window.PaperStore.agentBusy,false);
  assert.deepEqual(window.PaperStore.agentMessages,[]);
  assert.equal(window.PaperStore.meta.ai_analysis,undefined);
  pendingResolve(success({status:'success',applied:true,action:'replace',
    assistant_message:'旧响应',warnings:[],data:[{id:72}],
    paper_plan:{title:'原卷',subtitle:'',questions:[{id:72,score:5}],
      added_ids:[72],removed_ids:[71],final_count:1,total_score:5}}));
  await pending;
  assert.deepEqual(window.PaperStore.agentMessages,[]);
  assert.deepEqual(window.PaperStore.cart,[{id:71,score:5}]);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_implicit_scope_change_clears_old_analysis_and_pending_request():
    run_ui(r"""
(async()=>{
  window.PaperStore.agentScopeKey='cn_hs_physics:cn_physics_renjiao_2019';
  window.PaperStore.meta.ai_analysis='旧分析';
  window.PaperStore.meta.ai_model_used='旧模型';
  window.PaperStore.agentMessages=[{id:'old',role:'user',content:'旧要求',error:false}];
  window.PaperStore.agentBusy=true;
  testAgentScopeKey='cn_hs_math:cn_math_renjiao_2019';
  window.QSmithCourse.active={courseId:'cn_hs_math',curriculumId:'cn_math_renjiao_2019',subject:'math'};
  ensurePaperAgentConversationScope();
  assert.deepEqual(window.PaperStore.agentMessages,[]);
  assert.equal(window.PaperStore.agentBusy,false);
  assert.equal(window.PaperStore.meta.ai_analysis,undefined);
  assert.equal(window.PaperStore.meta.ai_model_used,undefined);
  assert.equal(savedMeta,1);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_province_group_change_invalidates_in_flight_plan():
    run_ui(r"""
(async()=>{
  window.PaperStore.meta.province_group_id='province-old';
  window.PaperStore.cart=[{id:81,score:5}];
  window.renderPaperAgentConversation=()=>{};
  let pendingResolve;
  global.fetch=()=>new Promise(resolve=>{pendingResolve=resolve;});
  nodes.paperAiPromptInput.value='把第1题换掉';
  const started=window.sendPaperAgentMessage();
  window.PaperStore.meta.province_group_id='province-new';
  pendingResolve(success({status:'success',applied:true,action:'replace',
    assistant_message:'已替换。',warnings:[],data:[{id:82}],
    paper_plan:{title:'原卷',subtitle:'',questions:[{id:82,score:5}],
      added_ids:[82],removed_ids:[81],final_count:1,total_score:5}}));
  await started;
  assert.deepEqual(window.PaperStore.cart,[{id:81,score:5}]);
  assert(window.PaperStore.agentMessages.at(-1).error);
  assert(window.PaperStore.agentMessages.at(-1).content.includes('没有应用'));
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_explicit_filter_clear_updates_ui_after_plan_is_applied():
    run_ui(r"""
(async()=>{
  window.PaperStore.filters={
    compulsory:'必修第三册',chapter:'静电场',knowledge:'库仑定律',
    sub_knowledge:['附加章节'],sub_knowledge_mode:'any',question_type:'single_choice',
    difficulty:'normal',exam_type:'real_exam',topic:'电场',keyword:'旧关键词',tab:'all'
  };
  window.PaperStore.keywordRules=[{field:'source',operator:'exclude',keyword:'旧卷'}];
  KnowledgePointState.current={knowledge_point_codes:['kp1'],knowledge_point_mode:'any',
    knowledge_point_role:'main',knowledge_point_status:'confirmed',knowledge_point_unlabeled:false};
  window.renderPaperAgentConversation=()=>{};
  global.fetch=async()=>success({status:'success',applied:true,action:'rebuild',
    assistant_message:'已组好。',warnings:[],data:[{id:91,question_type:'single_choice'}],
    paper_plan:{title:'原卷',subtitle:'',replace_current:true,
      questions:[{id:91,score:5}],added_ids:[91],removed_ids:[],final_count:1,total_score:5},
    agent_plan:{clear_filters:['curriculum','sub_knowledge','knowledge_points',
      'question_type','difficulty','exam_type','topic','keyword','search_rules']}});
  nodes.paperAiPromptInput.value='重新组一份，不限范围和全部筛选';
  await window.sendPaperAgentMessage();
  assert.equal(window.PaperStore.filters.compulsory,'');
  assert.equal(window.PaperStore.filters.question_type,'');
  assert.equal(window.PaperStore.filters.difficulty,'');
  assert.deepEqual(window.PaperStore.filters.sub_knowledge,[]);
  assert.equal(window.PaperStore.filters.keyword,'');
  assert.deepEqual(window.PaperStore.keywordRules,[]);
  assert.deepEqual(KnowledgePointState.current.knowledge_point_codes,[]);
  assert.equal(filterRenders,1);assert.equal(filterReloads,1);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_conversation_view_appends_without_rebuilding_or_scrolling_reader_away():
    run_ui(r"""
(async()=>{
  const container=nodes.paperAgentMessages;
  window.PaperStore.agentMessages=[
    {id:'m1',role:'user',content:'先组一份练习',error:false,retryText:'',plan:null,warnings:[]},
    {id:'m2',role:'assistant',content:'已组好。',error:false,retryText:'',plan:null,warnings:[]}
  ];
  window.renderPaperAgentConversation();
  const firstNode=container.children[0];
  container.scrollHeight=500;
  container.scrollTop=100;
  const rebuilds=container.replaceChildrenCalls;
  window.PaperStore.agentMessages.push({
    id:'m3',role:'assistant',content:'题量不足。',error:false,retryText:'',plan:null,warnings:['缺题']
  });
  window.renderPaperAgentConversation();
  assert.equal(container.replaceChildrenCalls,rebuilds);
  assert.equal(container.children[0],firstNode);
  assert.equal(container.children.length,3);
  assert.equal(container.scrollTop,100);
  window.PaperStore.agentMessages.push({
    id:'m4',role:'user',content:'再加一道',error:false,retryText:'',plan:null,warnings:[]
  });
  window.renderPaperAgentConversation();
  assert.equal(container.replaceChildrenCalls,rebuilds);
  assert.equal(container.children.length,4);
  assert.equal(container.scrollTop,container.scrollHeight);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")


def test_empty_state_is_replaced_by_first_pending_and_message_turn():
    run_ui(r"""
(async()=>{
  const container=nodes.paperAgentMessages;
  window.PaperStore.agentMessages=[];
  window.renderPaperAgentConversation();
  const emptyNode=container.children[0];
  assert.equal(container.children.length,1);
  assert.equal(emptyNode.className,'paper-agent-empty');

  window.PaperStore.agentBusy=true;
  window.renderPaperAgentConversation();
  assert.equal(container.children.length,1);
  assert.notEqual(container.children[0],emptyNode);
  assert(container.children[0].className.includes('is-pending'));

  window.PaperStore.agentBusy=false;
  window.PaperStore.agentMessages.push({
    id:'m1',role:'user',content:'帮我组一份物理练习',error:false,retryText:'',plan:null,warnings:[]
  });
  window.renderPaperAgentConversation();
  assert.equal(container.children.length,1);
  assert(container.children[0].className.includes('is-user'));
  assert(!container.children.some(node=>node.className==='paper-agent-empty'));
})().catch(error=>{console.error(error);process.exitCode=1;});
""")
