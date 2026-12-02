"use strict";

/* Веб-пульт настроек Telegram-агента.
   Работает без бэкенда: браузер обращается напрямую к GitHub API (CORS разрешён)
   и читает/пишет файл состояния (JSON) в секретном гисте. */

const API_BASE = "https://api.github.com";
const LS_GIST_ID = "tg_agent_gist_id";
const LS_TOKEN = "tg_agent_token";

const TIMEZONES = [
  "Europe/Minsk", "Europe/Moscow", "Europe/Kaliningrad", "Europe/Kyiv",
  "Europe/Riga", "Europe/Vilnius", "Europe/Tallinn", "Europe/Warsaw",
  "Europe/Berlin", "Europe/Prague", "Europe/Vienna", "Europe/Istanbul",
  "Asia/Tbilisi", "Asia/Yerevan", "Asia/Baku", "Asia/Almaty", "Asia/Tashkent",
  "UTC",
];

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

let state = null;      // содержимое файла состояния из гиста
let fileName = null;   // имя json-файла в гисте
let gistId = "";
let token = "";
let selectedUid = null;
let stateFileRaw = null; // исходное содержимое agent-state.json (для бэкапа при починке)

function setStatus(text, isError) {
  const el = $("#status");
  el.textContent = text || "";
  el.classList.toggle("error", Boolean(isError));
}

function authHeaders() {
  return {
    Authorization: "Bearer " + token,
    Accept: "application/vnd.github+json",
  };
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = String(text == null ? "" : text);
  return div.innerHTML;
}

function fillTimezones() {
  $("#timezone").innerHTML = TIMEZONES.map(
    (tz) => '<option value="' + tz + '">' + tz + "</option>"
  ).join("");
}

function currentUsers() {
  return Object.keys((state && state.users) || {});
}

function userInfo(uid) {
  const u = (state.users && state.users[uid]) || {};
  return {
    name: u.name || "пользователь",
    id: uid,
    history: u.history || [],
    notes: u.notes || [],
    reminders: u.reminders || [],
  };
}

/* ------------------------------ отрисовка ------------------------------ */

function renderUsers() {
  const sel = $("#user-select");
  const uids = currentUsers();
  if (!uids.includes(selectedUid)) selectedUid = uids[0] || null;
  sel.innerHTML =
    uids
      .map((uid) => {
        const u = userInfo(uid);
        return (
          '<option value="' + uid + '"' + (uid === selectedUid ? " selected" : "") + ">" +
          escapeHtml(u.name) + " (ID " + uid + ")</option>"
        );
      })
      .join("") || "<option>нет пользователей</option>";
  sel.classList.toggle("hidden", uids.length === 0);
}

function renderSettings() {
  const s = (state && state.settings) || {};
  $("#bot-name").value = s.bot_name || "";
  $("#persona").value = s.persona || "";
  $("#memory-limit").value = s.memory_limit || 60;
  const sel = $("#timezone");
  if (s.timezone && !TIMEZONES.includes(s.timezone)) {
    const opt = document.createElement("option");
    opt.value = s.timezone;
    opt.textContent = s.timezone;
    sel.appendChild(opt);
  }
  sel.value = s.timezone || "Europe/Minsk";
}

function renderNotes() {
  const list = $("#notes-list");
  const u = selectedUid ? userInfo(selectedUid) : null;
  if (!u || u.notes.length === 0) {
    list.innerHTML = '<li class="meta">Заметок нет.</li>';
    return;
  }
  list.innerHTML = u.notes
    .map(
      (n) =>
        '<li><span class="content">№' + n.id + " — " + escapeHtml(n.text) + "</span>" +
        '<button class="del" data-note="' + n.id + '">Удалить</button></li>'
    )
    .join("");
}

function renderReminders() {
  const list = $("#reminders-list");
  const u = selectedUid ? userInfo(selectedUid) : null;
  if (!u || u.reminders.length === 0) {
    list.innerHTML = '<li class="meta">Активных напоминаний нет.</li>';
    return;
  }
  list.innerHTML = u.reminders
    .map((r) => {
      const when = new Date(r.when).toLocaleString("ru-RU", {
        day: "2-digit", month: "2-digit", year: "numeric",
        hour: "2-digit", minute: "2-digit",
      });
      return (
        '<li><span class="content">№' + r.id + " — " + escapeHtml(when) + " — " +
        escapeHtml(r.text) + "</span>" +
        '<button class="del" data-rem="' + r.id + '">Удалить</button></li>'
      );
    })
    .join("");
}

function renderHistory() {
  const list = $("#history-list");
  const u = selectedUid ? userInfo(selectedUid) : null;
  if (!u || u.history.length === 0) {
    list.innerHTML = '<li class="meta">История пуста.</li>';
    return;
  }
  const recent = u.history.slice(-30);
  list.innerHTML = recent
    .map((m) => {
      const who = m.role === "user" ? "Вы" : "Бот";
      return '<li class="meta"><span class="content"><b>' + who + ":</b> " +
        escapeHtml(m.content) + "</span></li>";
    })
    .join("");
}

function renderAll() {
  renderUsers();
  renderSettings();
  renderNotes();
  renderReminders();
  renderHistory();
}

/* ------------------------------ сеть ------------------------------ */

/* Понимает и голый ID, и всю ссылку на гист: ID — последний сегмент пути. */
function parseGistId(raw) {
  let s = (raw || "").trim();
  if (!s) return "";
  if (s.indexOf("/") !== -1) {
    s = s.split("?")[0].split("#")[0];
    const parts = s.split("/").filter(Boolean);
    if (parts.length) s = parts[parts.length - 1];
  }
  return s.trim();
}

/* Добавляет к сообщению статуса кликабельную ссылку. */
function appendStatusLink(href) {
  const el = $("#status");
  const a = document.createElement("a");
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener";
  a.textContent = href;
  el.appendChild(document.createElement("br"));
  el.appendChild(a);
}

async function loadState() {
  gistId = parseGistId($("#gist-id").value);
  token = $("#gh-token").value.trim();
  if (!gistId || !token) {
    setStatus("Укажите ссылку на гист (или его ID) и GitHub-токен.", true);
    return;
  }
  $("#gist-id").value = gistId;
  $("#repair-btn").classList.add("hidden");
  stateFileRaw = null;
  setStatus("Загружаю состояние...");
  let response;
  try {
    response = await fetch(API_BASE + "/gists/" + gistId, { headers: authHeaders() });
  } catch (err) {
    setStatus("Сеть недоступна: " + err.message, true);
    return;
  }
  if (response.status === 401) {
    setStatus("Ошибка 401: токен не подходит. Нужен classic-токен с правом gist.", true);
    return;
  }
  if (response.status === 404) {
    setStatus(
      "Ошибка 404: гист с таким ID не найден. Проверьте поле — можно вставить всю ссылку на гист целиком, ID извлечётся сам.",
      true
    );
    return;
  }
  if (!response.ok) {
    setStatus("Ошибка HTTP " + response.status + " при загрузке гиста.", true);
    return;
  }

  const gist = await response.json();
  const names = Object.keys(gist.files || {});
  stateFileRaw = gist.files["agent-state.json"]
    ? gist.files["agent-state.json"].content
    : null;
  fileName =
    names.find((n) => n === "agent-state.json") ||
    names.find((n) => n.endsWith(".json")) ||
    names[0] ||
    null;
  if (!fileName) {
    setStatus(
      "В гисте нет ни одного файла. Нажмите «Починить файл состояния» — панель создаст agent-state.json.",
      true
    );
    appendStatusLink("https://gist.github.com/" + gistId);
    $("#repair-btn").classList.remove("hidden");
    return;
  }

  const raw = (gist.files[fileName] && gist.files[fileName].content) || "";
  let parsed;
  try {
    parsed = JSON.parse(raw || "{}");
  } catch (err) {
    parsed = undefined;
  }

  if (parsed === undefined || !parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    const snippet = raw.trim().slice(0, 60).replace(/\s+/g, " ");
    setStatus(
      (parsed === undefined
        ? "Файл «" + fileName + "» не является корректным JSON" +
          (snippet ? " — начинается с «" + snippet + "»" : "") +
          ". Обычно так бывает, если указан другой гист или содержимое испорчено. "
        : "Файл «" + fileName + "» пуст или имеет неожидаемый формат. ") +
        "Можно нажать «Починить файл состояния»: панель сохранит старое содержимое в файл-бэкап и создаст чистый agent-state.json (бот продолжит с пустой памятью).",
      true
    );
    appendStatusLink("https://gist.github.com/" + gistId);
    $("#repair-btn").classList.remove("hidden");
    return;
  }

  state = parsed;
  if (!state.settings || typeof state.settings !== "object") state.settings = {};
  if (!state.users || typeof state.users !== "object") state.users = {};

  const wrongGist = fileName !== "agent-state.json";
  if (wrongGist) {
    fileName = "agent-state.json"; // сохранения панели создадут правильный файл
    setStatus(
      "Внимание: в этом гисте нет файла agent-state.json — похоже, открыт другой гист (память бота живёт в том, ссылку на который показывала страница-настройщик). Показано содержимое найденного файла; сохранения панели создадут agent-state.json.",
      true
    );
    appendStatusLink("https://gist.github.com/" + gistId);
  }

  if ($("#remember").checked) {
    localStorage.setItem(LS_GIST_ID, gistId);
    localStorage.setItem(LS_TOKEN, token);
  }
  $("#connect-card").classList.add("hidden");
  $("#panel").classList.remove("hidden");
  renderAll();
  if (!wrongGist) {
    setStatus(
      "Загружено: " + fileName + ", пользователей: " + currentUsers().length
    );
  }
}

async function saveState(statusText) {
  const body = {
    files: { [fileName]: { content: JSON.stringify(state, null, 2) } },
  };
  const response = await fetch(API_BASE + "/gists/" + gistId, {
    method: "PATCH",
    headers: Object.assign({ "Content-Type": "application/json" }, authHeaders()),
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    setStatus("Не удалось сохранить (HTTP " + response.status + ").", true);
    throw new Error("save failed");
  }
  setStatus(statusText || "Сохранено.");
}

/* Кнопка «Починить файл состояния»: создаёт agent-state.json заново.
   Если файл существовал и был испорчен — старое содержимое сохраняется
   в agent-state-backup.txt, чтобы ничего не потерять. */
async function repairState() {
  if (!gistId || !token) {
    setStatus("Сначала укажите ссылку на гист и токен.", true);
    return;
  }
  setStatus("Создаю чистый файл состояния...");
  const body = {
    files: {
      "agent-state.json": {
        content: JSON.stringify({ settings: {}, users: {} }, null, 2),
      },
    },
  };
  const backup = stateFileRaw && stateFileRaw.trim();
  if (backup) {
    body.files["agent-state-backup.txt"] = { content: stateFileRaw };
  }
  let response;
  try {
    response = await fetch(API_BASE + "/gists/" + gistId, {
      method: "PATCH",
      headers: Object.assign({ "Content-Type": "application/json" }, authHeaders()),
      body: JSON.stringify(body),
    });
  } catch (err) {
    setStatus("Сеть недоступна: " + err.message, true);
    return;
  }
  if (!response.ok) {
    setStatus(
      "Не удалось исправить файл состояния (HTTP " + response.status + "). Проверьте, что токен имеет право gist.",
      true
    );
    return;
  }
  setStatus(
    backup
      ? "Готово: файл состояния создан заново, старое содержимое сохранено в agent-state-backup.txt. Загружаю..."
      : "Готово: файл состояния создан. Загружаю..."
  );
  $("#repair-btn").classList.add("hidden");
  await loadState();
}

/* ------------------------------ события ------------------------------ */

function bindEvents() {
  $("#load-btn").addEventListener("click", () => {
    loadState().catch((e) => setStatus(String(e), true));
  });

  $("#repair-btn").addEventListener("click", () => {
    repairState().catch((e) => setStatus(String(e), true));
  });

  $("#save-btn").addEventListener("click", () => {
    if (!state) return;
    state.settings.bot_name = $("#bot-name").value.trim() || "Ассистент";
    state.settings.persona = $("#persona").value.trim();
    const limit = parseInt($("#memory-limit").value, 10);
    state.settings.memory_limit =
      isFinite(limit) ? Math.max(4, Math.min(200, limit)) : 60;
    state.settings.timezone = $("#timezone").value;
    saveState(
      "Настройки сохранены — бот подхватит их при следующем запуске (обычно в течение минуты)."
    ).catch((e) => setStatus(String(e), true));
  });

  $("#user-select").addEventListener("change", (e) => {
    selectedUid = e.target.value || null;
    renderNotes();
    renderReminders();
    renderHistory();
  });

  $("#add-note").addEventListener("click", () => {
    if (!state || !selectedUid) return;
    const input = $("#new-note");
    const text = input.value.trim();
    if (!text) return;
    const u = state.users[selectedUid];
    u.notes = u.notes || [];
    const id = u.notes.reduce((m, n) => Math.max(m, n.id), 0) + 1;
    u.notes.push({ id: id, text: text, created: new Date().toISOString() });
    input.value = "";
    renderNotes();
    saveState("Заметка добавлена.").catch((e) => setStatus(String(e), true));
  });

  $("#notes-list").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-note]");
    if (!btn || !selectedUid) return;
    const nid = parseInt(btn.dataset.note, 10);
    const u = state.users[selectedUid];
    u.notes = (u.notes || []).filter((n) => n.id !== nid);
    renderNotes();
    saveState("Заметка удалена.").catch((e) => setStatus(String(e), true));
  });

  $("#reminders-list").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-rem]");
    if (!btn || !selectedUid) return;
    const rid = parseInt(btn.dataset.rem, 10);
    const u = state.users[selectedUid];
    u.reminders = (u.reminders || []).filter((r) => r.id !== rid);
    renderReminders();
    saveState("Напоминание удалено.").catch((e) => setStatus(String(e), true));
  });

  $("#clear-history").addEventListener("click", () => {
    if (!state || !selectedUid) return;
    state.users[selectedUid].history = [];
    renderHistory();
    saveState("История очищена.").catch((e) => setStatus(String(e), true));
  });

  $("#download-btn").addEventListener("click", () => {
    if (!state) return;
    const blob = new Blob([JSON.stringify(state, null, 2)], {
      type: "application/json",
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = fileName || "agent-state.json";
    a.click();
    URL.revokeObjectURL(a.href);
  });

  $("#logout-btn").addEventListener("click", () => {
    localStorage.removeItem(LS_GIST_ID);
    localStorage.removeItem(LS_TOKEN);
    $("#gh-token").value = "";
    $("#panel").classList.add("hidden");
    $("#connect-card").classList.remove("hidden");
    setStatus("Токен забыт в этом браузере.");
  });

  $$(".tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".tabs button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      $$(".tab").forEach((t) => t.classList.add("hidden"));
      $("#tab-" + btn.dataset.tab).classList.remove("hidden");
    });
  });
}

function restoreFromLS() {
  const gid = localStorage.getItem(LS_GIST_ID);
  const tk = localStorage.getItem(LS_TOKEN);
  if (gid) $("#gist-id").value = gid;
  if (tk) $("#gh-token").value = tk;
}

document.addEventListener("DOMContentLoaded", () => {
  fillTimezones();
  restoreFromLS();
  bindEvents();
});
