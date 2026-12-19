import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_NAME = "MiniMaxH3RefBoard";
const LIMITS = { images: 9, videos: 3, audios: 3 };
const HIDDEN_WIDGETS = ["prompt", "width", "height", "length", "ref_image_size", "media_state"];

function loadCss() {
  const id = "h3-ref-board-css";
  if (document.getElementById(id)) return;
  const link = document.createElement("link");
  link.id = id;
  link.rel = "stylesheet";
  link.href = new URL("./h3_ref_board.css", import.meta.url).href;
  document.head.appendChild(link);
}

function widget(node, name) {
  return node.widgets?.find((item) => item.name === name);
}

function hideWidget(node, name) {
  const item = widget(node, name);
  if (!item) return;
  item.hidden = true;
  item.computeSize = () => [0, -4];
  if (item.element) item.element.style.display = "none";
}

function emptyState() {
  return { images: [], videos: [], audios: [] };
}

function readState(node) {
  const raw = widget(node, "media_state")?.value;
  if (!raw) return emptyState();
  try {
    const parsed = typeof raw === "string" ? JSON.parse(raw) : raw;
    return {
      images: Array.isArray(parsed.images) ? parsed.images : [],
      videos: Array.isArray(parsed.videos) ? parsed.videos : [],
      audios: Array.isArray(parsed.audios) ? parsed.audios : [],
    };
  } catch {
    return emptyState();
  }
}

function writeState(node, state) {
  const item = widget(node, "media_state");
  if (!item) return;
  item.value = JSON.stringify(state);
  item.callback?.(item.value);
  node.setDirtyCanvas(true, true);
}

function previewUrl(item) {
  const params = new URLSearchParams({
    filename: item.file,
    type: item.type || "input",
    subfolder: item.subfolder || "",
  });
  return api.apiURL(`/view?${params.toString()}`);
}

function assignLabels(state) {
  const images = state.images.map((item, index) => ({
    ...item,
    mention: `@图${index + 1}`,
    tag: `<Picture ${index + 1}>`,
  }));

  let audioNumber = 0;
  const videos = state.videos.map((item, index) => {
    let audioMention = null;
    if (item.use_audio !== false && item.has_audio) {
      audioNumber += 1;
      audioMention = `@音频${audioNumber}`;
    }
    return {
      ...item,
      mention: `@视频${index + 1}`,
      tag: `<Video ${index + 1}>`,
      audioMention,
    };
  });

  const audios = state.audios.map((item, index) => {
    audioNumber += 1;
    return {
      ...item,
      mention: `@音频${audioNumber}`,
      standaloneMention: `@独立音频${index + 1}`,
      tag: `<Audio ${audioNumber}>`,
    };
  });

  return { images, videos, audios };
}

function mentionChoices(state) {
  const labels = assignLabels(state);
  const choices = [];
  for (const item of labels.images) {
    choices.push({ mention: item.mention, detail: item.file, aliases: [item.mention, item.tag] });
  }
  for (const item of labels.videos) {
    choices.push({ mention: item.mention, detail: item.file, aliases: [item.mention, item.tag] });
    if (item.audioMention) {
      choices.push({
        mention: item.audioMention,
        detail: `${item.file} 原声`,
        aliases: [item.audioMention],
      });
    }
  }
  for (const item of labels.audios) {
    choices.push({
      mention: item.mention,
      detail: item.file,
      aliases: [item.mention, item.standaloneMention, item.tag],
    });
  }
  return choices;
}

async function uploadFile(file) {
  const body = new FormData();
  body.append("image", file);
  body.append("type", "input");
  body.append("overwrite", "false");
  const response = await api.fetchApi("/upload/image", { method: "POST", body });
  if (!response.ok) {
    throw new Error(`上传失败：${response.status} ${response.statusText}`);
  }
  const data = await response.json();
  return {
    file: data.name,
    subfolder: data.subfolder || "",
    type: data.type || "input",
  };
}

async function probeVideo(item) {
  const response = await api.fetchApi("/h3_ref_board/media_info", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(item),
  });
  if (!response.ok) return false;
  const data = await response.json();
  return Boolean(data.has_audio);
}

function stopNodeGestures(element) {
  for (const eventName of ["pointerdown", "mousedown", "dblclick", "wheel", "keydown", "keyup"]) {
    element.addEventListener(eventName, (event) => event.stopPropagation());
  }
}

function setupBoard(node) {
  if (node._h3Board) return;
  loadCss();
  for (const name of HIDDEN_WIDGETS) hideWidget(node, name);

  const root = document.createElement("div");
  root.className = "h3-board";
  stopNodeGestures(root);

  const error = document.createElement("div");
  error.className = "h3-error";

  const sections = {};
  const prompt = document.createElement("textarea");
  prompt.className = "h3-prompt";
  prompt.placeholder = "例如：@图1 的人物按照 @视频1 的动作走进 @图2 的场景，声音参考 @音频1";
  prompt.spellcheck = false;

  const menu = document.createElement("div");
  menu.className = "h3-menu";

  const promptWrap = document.createElement("div");
  promptWrap.className = "h3-prompt-wrap";
  promptWrap.append(menu, prompt);

  const params = document.createElement("div");
  params.className = "h3-params";

  const hint = document.createElement("div");
  hint.className = "h3-hint";
  hint.textContent = "缩略图顺序就是编号。输入 @ 会列出可引用的参考。@1 等同于 @图1。视频原声会先占用音频编号，再排独立音频。";

  root.append(
    makeSection("images", "参考图", "image/*", true),
    makeSection("videos", "参考视频", "video/*", true),
    makeSection("audios", "参考音频", "audio/*", true),
    promptWrap,
    params,
    hint,
    error,
  );

  const boardWidget = node.addDOMWidget("h3_board", "H3_REF_BOARD", root, {
    serialize: false,
    hideOnZoom: false,
    getMinHeight: () => 560,
  });
  boardWidget.serialize = false;

  const board = {
    root,
    prompt,
    menu,
    error,
    sections,
    activeIndex: 0,
    choices: [],
    syncFromWidgets() {
      syncParams();
      prompt.value = widget(node, "prompt")?.value || "";
      renderAll();
      probeMissingVideoAudio();
    },
  };
  node._h3Board = board;

  function setError(message) {
    error.textContent = message || "";
  }

  function makeSection(kind, title, accept, multiple) {
    const section = document.createElement("div");
    section.className = "h3-board-section";
    const head = document.createElement("div");
    head.className = "h3-board-head";
    const label = document.createElement("strong");
    label.textContent = title;
    const actions = document.createElement("div");
    actions.className = "h3-board-actions";
    const upload = document.createElement("button");
    upload.type = "button";
    upload.textContent = "上传";
    const input = document.createElement("input");
    input.type = "file";
    input.accept = accept;
    input.multiple = multiple;
    input.hidden = true;
    upload.onclick = () => input.click();
    input.onchange = async () => {
      const files = Array.from(input.files || []);
      input.value = "";
      await addFiles(kind, files);
    };
    actions.append(upload, input);
    head.append(label, actions);
    const grid = document.createElement("div");
    grid.className = "h3-board-grid";
    section.append(head, grid);
    section.addEventListener("dragover", (event) => {
      event.preventDefault();
      event.stopPropagation();
    });
    section.addEventListener("drop", async (event) => {
      event.preventDefault();
      event.stopPropagation();
      const files = Array.from(event.dataTransfer?.files || []);
      await addFiles(kind, files);
    });
    sections[kind] = { section, grid, label, title };
    return section;
  }

  function syncParams() {
    params.replaceChildren();
    for (const name of ["width", "height", "length"]) {
      const item = widget(node, name);
      const label = document.createElement("label");
      label.textContent = name === "width" ? "宽度" : name === "height" ? "高度" : "长度";
      const input = document.createElement("input");
      input.type = "number";
      input.min = item?.options?.min ?? 1;
      input.max = item?.options?.max ?? 16384;
      input.step = item?.options?.step ?? 1;
      input.value = item?.value ?? "";
      input.onchange = () => {
        if (!item) return;
        item.value = Number(input.value);
        item.callback?.(item.value);
        node.setDirtyCanvas(true, true);
      };
      label.append(input);
      params.append(label);
    }
    const sizeWidget = widget(node, "ref_image_size");
    const sizeLabel = document.createElement("label");
    sizeLabel.textContent = "参考图尺寸";
    const select = document.createElement("select");
    for (const option of ["match", "max"]) {
      const element = document.createElement("option");
      element.value = option;
      element.textContent = option;
      select.append(element);
    }
    select.value = sizeWidget?.value || "match";
    select.onchange = () => {
      if (!sizeWidget) return;
      sizeWidget.value = select.value;
      sizeWidget.callback?.(select.value);
      node.setDirtyCanvas(true, true);
    };
    sizeLabel.append(select);
    params.append(sizeLabel);
  }

  async function addFiles(kind, files) {
    if (!files.length) return;
    setError("");
    const state = readState(node);
    const room = LIMITS[kind] - state[kind].length;
    if (room <= 0) {
      setError(`${sections[kind].title}已经达到上限 ${LIMITS[kind]}`);
      return;
    }
    const accepted = files.slice(0, room);
    if (files.length > room) {
      setError(`${sections[kind].title}最多 ${LIMITS[kind]} 个，多出的文件没有加入`);
    }
    try {
      for (const file of accepted) {
        const uploaded = await uploadFile(file);
        if (kind === "videos") {
          uploaded.use_audio = true;
          uploaded.has_audio = await probeVideo(uploaded);
        }
        state[kind].push(uploaded);
      }
      writeState(node, state);
      renderAll();
    } catch (err) {
      setError(err.message || String(err));
    }
  }

  async function probeMissingVideoAudio() {
    const state = readState(node);
    let changed = false;
    for (const item of state.videos) {
      if (typeof item.has_audio === "boolean") continue;
      item.has_audio = await probeVideo(item);
      if (item.use_audio === undefined) item.use_audio = true;
      changed = true;
    }
    if (changed) {
      writeState(node, state);
      renderAll();
    }
  }

  function renderAll() {
    const state = readState(node);
    const labels = assignLabels(state);
    renderKind("images", labels.images, state);
    renderKind("videos", labels.videos, state);
    renderKind("audios", labels.audios, state);
    sections.images.label.textContent = `参考图 ${state.images.length}/${LIMITS.images}`;
    sections.videos.label.textContent = `参考视频 ${state.videos.length}/${LIMITS.videos}`;
    sections.audios.label.textContent = `参考音频 ${state.audios.length}/${LIMITS.audios}`;
  }

  function renderKind(kind, items, state) {
    const grid = sections[kind].grid;
    grid.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "h3-empty";
      empty.textContent = "还没有上传，可多选或拖到这里";
      grid.append(empty);
      return;
    }
    items.forEach((item, index) => {
      grid.append(renderCard(kind, item, index, state));
    });
  }

  function renderCard(kind, item, index, state) {
    const card = document.createElement("div");
    card.className = "h3-card";
    card.draggable = true;
    card.title = "拖动可调整顺序，点击把引用插入提示词";

    if (kind === "images") {
      const image = document.createElement("img");
      image.src = previewUrl(item);
      image.alt = item.file;
      card.append(image);
    } else if (kind === "videos") {
      const video = document.createElement("video");
      video.src = previewUrl(item);
      video.muted = true;
      video.preload = "metadata";
      card.append(video);
    } else {
      const audio = document.createElement("div");
      audio.className = "h3-card-audio";
      audio.textContent = "音频";
      card.append(audio);
    }

    const label = document.createElement("div");
    label.className = "h3-card-label";
    label.textContent = item.mention;
    const detail = document.createElement("small");
    detail.textContent = item.audioMention ? `${item.audioMention} · ${item.file}` : item.file;
    label.append(detail);
    card.append(label);

    if (kind === "videos") {
      const toggle = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = item.use_audio !== false && Boolean(item.has_audio);
      checkbox.disabled = item.has_audio === false;
      checkbox.onchange = () => {
        const next = readState(node);
        next.videos[index].use_audio = checkbox.checked;
        writeState(node, next);
        renderAll();
      };
      toggle.append(checkbox, document.createTextNode(item.has_audio ? "使用原声" : "无原声"));
      card.append(toggle);
    }

    const tools = document.createElement("div");
    tools.className = "h3-card-tools";
    const insert = document.createElement("button");
    insert.type = "button";
    insert.textContent = "引用";
    insert.onclick = (event) => {
      event.stopPropagation();
      insertMention(item.mention);
    };
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "删除";
    remove.onclick = (event) => {
      event.stopPropagation();
      const next = readState(node);
      next[kind].splice(index, 1);
      writeState(node, next);
      renderAll();
    };
    tools.append(insert, remove);
    card.append(tools);

    card.onclick = () => insertMention(item.mention);
    card.addEventListener("dragstart", (event) => {
      card.classList.add("dragging");
      event.dataTransfer.setData("text/plain", JSON.stringify({ kind, index }));
    });
    card.addEventListener("dragend", () => card.classList.remove("dragging"));
    card.addEventListener("dragover", (event) => event.preventDefault());
    card.addEventListener("drop", (event) => {
      event.preventDefault();
      event.stopPropagation();
      let payload;
      try {
        payload = JSON.parse(event.dataTransfer.getData("text/plain") || "");
      } catch {
        return;
      }
      if (!payload || payload.kind !== kind || payload.index === index) return;
      const next = readState(node);
      const [moved] = next[kind].splice(payload.index, 1);
      next[kind].splice(index, 0, moved);
      writeState(node, next);
      renderAll();
    });
    return card;
  }

  function insertMention(mention) {
    const start = prompt.selectionStart ?? prompt.value.length;
    const end = prompt.selectionEnd ?? prompt.value.length;
    const before = prompt.value.slice(0, start);
    const after = prompt.value.slice(end);
    const spacer = before && !/\s$/.test(before) ? " " : "";
    prompt.value = `${before}${spacer}${mention} ${after}`;
    const cursor = (before + spacer + mention + " ").length;
    prompt.setSelectionRange(cursor, cursor);
    commitPrompt();
    prompt.focus();
  }

  function commitPrompt() {
    const item = widget(node, "prompt");
    if (!item) return;
    item.value = prompt.value;
    item.callback?.(prompt.value);
    node.setDirtyCanvas(true, true);
  }

  function currentQuery() {
    const cursor = prompt.selectionStart ?? prompt.value.length;
    const before = prompt.value.slice(0, cursor);
    const match = before.match(/[@＠][^\s@＠]*$/);
    if (!match) return null;
    return { start: cursor - match[0].length, query: match[0].slice(1).toLowerCase() };
  }

  function renderMenu() {
    const query = currentQuery();
    const choices = mentionChoices(readState(node)).filter((choice) => {
      if (!query) return false;
      const haystack = `${choice.mention} ${choice.detail} ${choice.aliases.join(" ")}`.toLowerCase();
      return haystack.includes(query.query);
    });
    board.choices = choices;
    board.activeIndex = 0;
    menu.replaceChildren();
    if (!query || !choices.length) {
      menu.classList.remove("open");
      return;
    }
    choices.forEach((choice, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = index === 0 ? "active" : "";
      const mention = document.createElement("span");
      mention.textContent = choice.mention;
      const detail = document.createElement("span");
      detail.textContent = choice.detail;
      button.append(mention, detail);
      button.onmousedown = (event) => {
        event.preventDefault();
        applyChoice(index);
      };
      menu.append(button);
    });
    menu.classList.add("open");
  }

  function applyChoice(index) {
    const choice = board.choices[index];
    const query = currentQuery();
    if (!choice || !query) return;
    const cursor = prompt.selectionStart ?? prompt.value.length;
    prompt.value = `${prompt.value.slice(0, query.start)}${choice.mention} ${prompt.value.slice(cursor)}`;
    const next = query.start + choice.mention.length + 1;
    prompt.setSelectionRange(next, next);
    menu.classList.remove("open");
    commitPrompt();
    prompt.focus();
  }

  prompt.addEventListener("input", () => {
    commitPrompt();
    renderMenu();
  });
  prompt.addEventListener("click", renderMenu);
  prompt.addEventListener("keyup", (event) => {
    if (["ArrowDown", "ArrowUp", "Enter", "Escape"].includes(event.key)) return;
    renderMenu();
  });
  prompt.addEventListener("keydown", (event) => {
    if (!menu.classList.contains("open")) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const delta = event.key === "ArrowDown" ? 1 : -1;
      board.activeIndex = (board.activeIndex + delta + board.choices.length) % board.choices.length;
      [...menu.children].forEach((child, index) => {
        child.classList.toggle("active", index === board.activeIndex);
      });
    } else if (event.key === "Enter") {
      event.preventDefault();
      applyChoice(board.activeIndex);
    } else if (event.key === "Escape") {
      menu.classList.remove("open");
    }
  });
  prompt.addEventListener("blur", () => {
    setTimeout(() => menu.classList.remove("open"), 120);
  });

  node.setSize([460, Math.max(node.size?.[1] || 0, 760)]);
  board.syncFromWidgets();
}

app.registerExtension({
  name: "AIagent.MiniMaxH3RefBoard",
  async beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== NODE_NAME) return;

    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      setupBoard(this);
      return result;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const result = onConfigure?.apply(this, arguments);
      this._h3Board?.syncFromWidgets();
      return result;
    };
  },
});
