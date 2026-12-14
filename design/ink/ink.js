const find = selector => document.querySelector(selector);
const dialog = find("dialog");
const query = find("#query");
const order = find("#order");
const filterNames = { topic: "全部章节", type: "全部题型", level: "全部难度", source: "全部来源" };
const courses = [
  {
    name: "高中数学", symbol: "ƒx", questions: mathExamples,
    selected: [1282, 1283, 1285, 1278, 1280],
    folders: [
      { name: "期末复习", ids: [1286, 1283, 1281, 1275] },
      { name: "易错题", ids: [1284, 1278] },
      { name: "课堂例题", ids: [1282, 1276, 1279] }
    ]
  },
  {
    name: "高中物理", symbol: "φ", questions: physicsExamples,
    selected: [], folders: [{ name: "课堂例题", ids: [304] }]
  }
];
for (const subject of courses) {
  subject.records = [];
  subject.title = `${subject.name} · 专项练习`;
}
let course = courses[0];
let view = "bank";
let folderIndex = -1;
let filters = {};
let compact = false;
let timer;
const expanded = new Set();
const question = id => course.questions.find(item => item.id === id);
const total = items => items.reduce((sum, item) => sum + item.score, 0);
const escapeText = value => String(value).replaceAll("&", "&amp;").replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;").replaceAll('"', "&quot;");

function math(text) {
  return text.split("$").map((part, index) => index % 2
    ? katex.renderToString(part, { throwOnError: false, maxSize: 12, trust: false })
    : escapeText(part).replaceAll("\n", "<br>")).join("");
}

function button(action, label, image, style = "", id = "") {
  return `<button type="button" class="${style}" data-action="${action}" data-id="${id}">${image ? icon(image) : ""}${label}</button>`;
}

function tool(action, image, title, id = "", style = "") {
  return `<button class="tool ${style}" title="${title}" aria-label="${title}" data-action="${action}" data-id="${id}">${icon(image)}</button>`;
}

function notify(text) {
  const message = find("#message");
  message.textContent = text;
  message.classList.add("visible");
  clearTimeout(timer);
  timer = setTimeout(() => message.classList.remove("visible"), 2100);
}

function closePanels() {
  dialog.close();
  find(".shade").hidden = true;
  document.body.classList.remove("menuOpen", "basketOpen");
}

function modal(title, html) {
  closePanels();
  find("#modalTitle").textContent = title;
  find("#modalContent").innerHTML = html;
  dialog.showModal();
}

function navigation() {
  find("#course").textContent = course.name;
  find("#symbol").textContent = course.symbol;
  find("#folders").innerHTML = course.folders.map((folder, index) =>
    button("collection", `<span>${escapeText(folder.name)}</span><small>${folder.ids.length}</small>`, "folder",
      view === "bank" && folderIndex === index ? "active" : "", index)).join("");
  for (const name of ["bank", "paper", "history"]) {
    find(`nav [data-action="${name}"]`).classList.toggle("active", view === name && (name !== "bank" || folderIndex < 0));
  }
}

function filterBar() {
  find("#filters").innerHTML = Object.entries(filterNames).map(([key, title]) => {
    const values = new Set(course.questions.map(item => item[key]));
    return `<label class="filter ${filters[key] ? "chosen" : ""}">
      <span>${escapeText(filters[key] || title)}</span>${icon("down")}
      <select aria-label="${title}" data-key="${key}"><option value="">${title}</option>
        ${[...values].map(value => `<option ${value === filters[key] ? "selected" : ""}>${escapeText(value)}</option>`).join("")}
      </select></label>`;
  }).join("") + (Object.values(filters).some(Boolean) ? button("reset", "重置", null, "link") : "");
}

function matches() {
  const selectedFolder = course.folders[folderIndex];
  const term = query.value.trim().toLowerCase();
  const items = course.questions.filter(item => {
    if (selectedFolder && !selectedFolder.ids.includes(item.id)) return false;
    if (Object.entries(filters).some(([key, value]) => value && item[key] !== value)) return false;
    if (term.startsWith("#")) return term === `#${item.id}`;
    return [item.id, item.topic, item.tag, item.source, item.stem, item.answer, ...(item.choices || [])]
      .join(" ").toLowerCase().includes(term);
  });
  const sort = order.selectedIndex;
  if (sort === 3) items.sort((first, second) => second.score - first.score);
  else if (sort) items.sort((first, second) =>
    (levels.indexOf(first.level) - levels.indexOf(second.level)) * (sort === 1 ? 1 : -1));
  return items;
}

function content(item) {
  const options = item.choices?.map((choice, index) =>
    `<span>${"ABCD"[index]}. ${math(`$${choice}$`)}</span>`).join("");
  return `<div class="problem"><div class="statement">${math(item.stem)}
    ${options ? `<div class="options">${options}</div>` : ""}</div>${item.figure || ""}</div>`;
}

function card(item) {
  const saved = course.folders.some(folder => folder.ids.includes(item.id));
  const added = course.selected.includes(item.id);
  const opened = expanded.has(item.id);
  return `<article class="card ${opened ? "open" : ""}" id="item${item.id}">
    <div class="meta">
      <span class="type type${types.indexOf(item.type)}">${item.type}</span>
      <span class="difficulty level${levels.indexOf(item.level)}"><i></i><i></i><i></i>${item.level}</span>
      <span class="source">${escapeText(item.source)}</span><span class="number">#${item.id}</span>
      ${tool("star", "star", "管理收藏", item.id, saved ? "saved" : "")}
    </div>
    ${content(item)}
    ${opened ? `<div class="answer"><b>参考解析</b>${math(item.answer || "暂无解析")}</div>` : ""}
    <div class="cardFoot">
      <span class="tags">${icon("tag")}<button data-action="topic" data-id="${item.id}">${escapeText(item.topic)}</button>
      <span>${escapeText(item.tag)}</span></span>
      ${button("answer", opened ? "收起解析" : "查看解析", opened ? "up" : "eye", "reveal", item.id)}
      ${button("toggle", added ? "已选入" : "加入选题篮", added ? "check" : "plus", added ? "added" : "add", item.id)}
    </div></article>`;
}

function list() {
  const items = matches();
  find("#questions").classList.toggle("compact", compact);
  find("#questions").innerHTML = items.map(card).join("") || `<div class="empty">当前没有符合条件的试题
    ${button("all", "查看全部试题", "back", "link")}</div>`;
  find("#count").innerHTML = `共 <b>${items.length}</b> 道试题`;
  find("#orderLabel").textContent = order.value;
  for (const action of ["cards", "compact"]) {
    find(`[data-action="${action}"]`).setAttribute("aria-pressed", (action === "compact") === compact);
  }
}

function basket() {
  const items = course.selected.map(question);
  const counts = levels.map(level => items.filter(item => item.level === level).length);
  const isPaper = view === "paper";
  const rows = items.map((item, index) => `<div class="row">
    <span class="index">${String(index + 1).padStart(2, "0")}</span>
    <button class="topic" data-action="detail" data-id="${item.id}">${escapeText(item.topic)}</button>
    <span>${item.score} 分</span>
    ${isPaper ? tool("earlier", "up", "上移", index) + tool("later", "down", "下移", index) : ""}
    ${tool("toggle", "close", "移出选题篮", item.id)}</div>`).join("");
  find("#basket").innerHTML = `<div class="basketTop">
    <h2>${icon("basket")}选题篮</h2>
    <div class="stats"><strong>${items.length}</strong> 题 <i></i> <strong>${total(items)}</strong> 分</div>
    ${tool("close", "close", "关闭选题篮", "", "mobileClose")}</div>
    <div class="distribution"><h3>难度分布</h3>
      <div class="bar">${counts.map((count, index) => count ? `<span class="level${index}" style="flex:${count}"></span>` : "").join("")}</div>
      <div class="legend">${levels.map((level, index) => `<span class="level${index}">${level} <b>${counts[index]}</b></span>`).join("")}</div>
    </div>
    <div class="rowTitle"><h3>${isPaper ? "调整题序" : "已选试题"}</h3>
      ${items.length ? button("clear", "清空") : ""}</div>
    <div class="rows">${rows || `<p>点击题卡上的「加入选题篮」开始选题</p>`}</div>
    <div class="basketFoot">${isPaper || !items.length
      ? button("continue", "继续选题", "back", "primary")
      : button("paper", `进入组卷台 ${icon("arrow")}`, null, "primary")}</div>`;
  find(".floating").innerHTML = `${icon("basket")} 选题篮　${items.length} 题 · ${total(items)} 分 ${icon("up")}`;
}

function paper() {
  const items = course.selected.map(question);
  find("#page").innerHTML = `<div class="sheet">
    <input class="paperTitle" aria-label="试卷标题" maxlength="45" value="${escapeText(course.title)}">
    <div class="paperDetails">姓名 __________　班级 __________　满分 ${total(items)} 分</div>
    ${items.map((item, index) => `<div class="paperItem"><b>${index + 1}.</b>${content(item)}
      <span>（${item.score} 分）</span></div>`).join("") || `<div class="empty">试卷还没有试题${button("continue", "去选题", "arrow", "link")}</div>`}
  </div>`;
  find(".paperTitle").oninput = event => course.title = event.target.value;
}

function records() {
  find("#page").innerHTML = course.records.map((record, index) =>
    `<div class="record">${icon("paper")}<div><b>${escapeText(record.title)}</b>
      <small>${record.date} · ${record.selected.length} 题 · ${total(record.selected.map(question))} 分</small></div>
      ${button("load", "打开", "arrow", "secondary", index)}</div>`).join("") ||
    `<div class="empty">本次演示中还没有保存过试卷${button("paper", "前往组卷台", "paper", "link")}</div>`;
}

function showPage(next) {
  closePanels();
  view = next;
  navigation();
  find("#title").textContent = { bank: course.folders[folderIndex]?.name || "试题库", paper: "组卷台", history: "试卷记录" }[view];
  find("#bank").hidden = view !== "bank";
  find("#page").hidden = view === "bank";
  document.body.dataset.view = view;
  if (view === "bank") {
    find("#actions").innerHTML = button("import", "导入试题", "upload", "secondary") + button("new", "新建试题", "plus", "primary");
    filterBar();
    list();
  } else if (view === "paper") {
    find("#actions").innerHTML = button("print", "打印", "print", "secondary") + button("save", "保存试卷", "save", "primary");
    paper();
  } else {
    find("#actions").innerHTML = button("paper", "组卷台", "paper", "primary");
    records();
  }
  basket();
  window.scrollTo(0, 0);
  find("main").scrollTop = 0;
}

function browse(index = -1) {
  filters = {};
  query.value = "";
  folderIndex = index;
  showPage("bank");
}

function updateSelection() {
  const scroll = find(".rows").scrollTop;
  basket();
  find(".rows").scrollTop = scroll;
  if (view === "bank") list();
  if (view === "paper") paper();
}

function form(title, fields, submit, apply) {
  modal(title, `<form>${fields}<div class="formFoot">${button("close", "取消", null, "secondary")}
    <button class="primary" type="submit">${submit}</button></div></form>`);
  find("form").onsubmit = event => {
    event.preventDefault();
    const data = new FormData(event.target);
    closePanels();
    apply(data);
  };
}

function editFolders(id) {
  const item = question(id);
  form(item ? "管理收藏" : "新建收藏夹",
    (item ? course.folders.map((folder, index) =>
      `<label class="choice"><input type="checkbox" name="saved" value="${index}" ${folder.ids.includes(id) ? "checked" : ""}>
        ${escapeText(folder.name)}</label>`).join("") : "") +
    `<label>新收藏夹名称<input name="name" maxlength="18" ${item ? "" : 'required pattern=".*\\S.*"'} placeholder="${item ? "选填，创建并收藏本题" : "例如：单元练习"}"></label>`,
    "确定", data => {
      const name = data.get("name").trim();
      if (item) course.folders.forEach((folder, index) => {
        folder.ids = folder.ids.filter(value => value !== id);
        if (data.getAll("saved").includes(String(index))) folder.ids.push(id);
      });
      if (name) course.folders.push({ name, ids: item ? [id] : [] });
      navigation();
      if (view === "bank") list();
    });
}

function addQuestions(batch) {
  const options = values => values.map(value => `<option>${value}</option>`).join("");
  form(batch ? "导入中心" : "新建试题", `<p>${course.name} · 仅本次演示有效，刷新页面后还原</p>
    <label>${batch ? "粘贴题干，每行一道题" : "题干"}<textarea name="stem" required maxlength="4000" rows="5" placeholder="可用 $...$ 输入公式"></textarea></label>
    ${batch ? "" : '<label>参考解析<textarea name="answer" rows="2" maxlength="2000"></textarea></label>'}
    <div class="fields"><label>题型<select name="type">${options(types)}</select></label>
    <label>难度<select name="level">${options(levels)}</select></label>
    <label>章节<input name="topic" maxlength="20" placeholder="未分类"></label></div>`,
    batch ? "导入题库" : "添加试题", data => {
      const stems = (batch ? data.get("stem").split("\n") : [data.get("stem")]).filter(text => text.trim());
      if (!stems.length) return notify("请先填写题干");
      for (const stem of stems.reverse()) {
        course.questions.unshift(example(course.questions[0].id + 1, data.get("topic").trim() || "未分类", "",
          types.indexOf(data.get("type")), levels.indexOf(data.get("level")), batch ? "文本导入" : "手动录入", stem, data.get("answer")));
      }
      order.selectedIndex = 0;
      browse();
      notify(`已添加 ${stems.length} 道试题`);
    });
}

const actions = {
  close: closePanels,
  menu() {
    find(".shade").hidden = false;
    document.body.classList.add("menuOpen");
  },
  basket() {
    find(".shade").hidden = false;
    document.body.classList.add("basketOpen");
  },
  bank: () => browse(),
  all: () => browse(),
  collection: index => browse(index),
  continue: () => showPage("bank"),
  paper: () => showPage("paper"),
  history: () => showPage("history"),
  import: () => addQuestions(true),
  new: () => addQuestions(false),
  folder: () => editFolders(),
  star: editFolders,
  courses() {
    modal("切换课程", courses.map((subject, index) => button("select", subject.name, subject === course ? "check" : "books", "choice", index)).join(""));
  },
  select(index) {
    course = courses[index];
    browse();
  },
  settings() {
    form("显示设置", `<label class="choice"><input name="large" type="checkbox" ${document.body.classList.contains("large") ? "checked" : ""}>增大题干字号</label>
      <label class="choice"><input name="compact" type="checkbox" ${compact ? "checked" : ""}>紧凑题卡</label>
      <p>松墨 · 本地交互原型。所有改动仅保留在当前页面，刷新可恢复示例。</p>`, "应用", data => {
      document.body.classList.toggle("large", data.has("large"));
      compact = data.has("compact");
      if (view === "bank") list();
    });
  },
  topic(id) {
    filters.topic = question(id).topic;
    showPage("bank");
  },
  reset() {
    filters = {};
    filterBar();
    list();
  },
  cards() { compact = false; list(); },
  compact() { compact = true; list(); },
  toggle(id) {
    const index = course.selected.indexOf(id);
    if (index < 0) course.selected.push(id);
    else course.selected.splice(index, 1);
    updateSelection();
  },
  answer(id) {
    if (expanded.has(id)) expanded.delete(id);
    else expanded.add(id);
    find(`#item${id}`).outerHTML = card(question(id));
    find(`#item${id} .reveal`).focus({ preventScroll: true });
  },
  detail(id) {
    const item = question(id);
    modal(`${item.type} · #${id}`, content(item) + `<div class="answer">${math(item.answer || "暂无解析")}</div>`);
  },
  clear() {
    form("清空选题篮？", "<p>题库和已保存的试卷会保留。</p>", "确认清空", () => {
      course.selected = [];
      updateSelection();
    });
  },
  earlier: index => move(index, -1),
  later: index => move(index, 1),
  print: () => window.print(),
  save() {
    if (!course.selected.length || !course.title.trim()) return notify("请先填写标题并选题");
    course.records.unshift({ title: course.title, selected: [...course.selected], date: new Date().toLocaleString("zh-CN") });
    notify("已保存到本次演示的试卷记录");
  },
  load(index) {
    form("打开试卷", "<p>将用这份试卷替换当前的标题和选题篮。</p>", "打开", () => {
      const record = course.records[index];
      course.title = record.title;
      course.selected = [...record.selected];
      showPage("paper");
    });
  }
};

function move(index, delta) {
  const target = index + delta;
  if (target < 0 || target >= course.selected.length) return;
  course.selected.splice(target, 0, course.selected.splice(index, 1)[0]);
  updateSelection();
}

document.addEventListener("click", event => {
  const control = event.target.closest("[data-action]");
  if (!control) return;
  event.preventDefault();
  actions[control.dataset.action](Number(control.dataset.id));
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape") closePanels();
  if (!dialog.open && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (view !== "bank") showPage("bank");
    closePanels();
    query.focus();
    query.select();
  }
});
find("#filters").onchange = event => {
  filters[event.target.dataset.key] = event.target.value;
  filterBar();
  list();
};
query.oninput = list;
order.onchange = list;
for (const width of [850, 1060]) {
  matchMedia(`(max-width: ${width}px)`).addEventListener("change", () => {
    if (!dialog.open) closePanels();
  });
}
showPage("bank");
function icon(name) {
  return studioIcon(name);
}
