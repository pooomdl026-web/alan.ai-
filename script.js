const year = document.getElementById("year");
if (year) year.textContent = new Date().getFullYear();

document.querySelectorAll('a[href^="#"]').forEach((link) => {
  link.addEventListener("click", (event) => {
    const target = document.querySelector(link.getAttribute("href"));
    if (target) {
      event.preventDefault();
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  });
});

const elements = {
  status: document.getElementById("chat-status"),
  modelSelect: document.getElementById("model-select"),
  modeSelect: document.getElementById("mode-select"),
  locationInput: document.getElementById("location-input"),
  locationLabel: document.getElementById("location-label"),
  messages: document.getElementById("chat-messages"),
  input: document.getElementById("chat-input"),
  form: document.getElementById("chat-form"),
  sendButton: document.getElementById("send-button"),
  newChat: document.getElementById("new-chat"),
  applyLocation: document.getElementById("apply-location"),
  browserLocation: document.getElementById("browser-location"),
  settingsToggle: document.getElementById("settings-toggle"),
  settingsPanel: document.getElementById("settings-panel"),
  settingsBackdrop: document.getElementById("settings-backdrop"),
  settingsClose: document.getElementById("settings-close"),
};

const state = { messages: [], location: null, busy: false };
let baseStatus = "ALAN.ai · جارٍ التحميل...";

const SUGGESTIONS = [
  {
    label: "أحدث الأخبار اليوم",
    hint: "اعرف ما يجري الآن",
    prompt: "ما أحدث الأخبار اليوم؟",
    icon: '<rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="M7 8h10M7 12h10M7 16h6"></path>',
  },
  {
    label: "ابحث في الويب",
    hint: "اسأل عن أي موضوع",
    prompt: "ابحث في الويب عن أحدث التطورات في الذكاء الاصطناعي",
    icon: '<circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path>',
  },
  {
    label: "ولّد صورة",
    hint: "صفها وسنرسمها",
    prompt: "ارسم لي قطة في حديقة جميلة",
    icon: '<rect x="3" y="4" width="18" height="16" rx="2"></rect><circle cx="8.5" cy="9.5" r="1.5"></circle><path d="m4 17 5-5 4 4 3-3 4 4"></path>',
  },
  {
    label: "طقس مكاني",
    hint: "حالة الجو قربك",
    prompt: "كيف حالة الطقس عندي الآن؟",
    icon: '<circle cx="12" cy="9" r="4"></circle><path d="M12 3v1.5M4.5 9H6M18 9h1.5M6.7 3.7l1 1M17.3 3.7l-1 1"></path><path d="M7 15h10a3.5 3.5 0 0 1 0 7H7a3.5 3.5 0 0 1 0-7Z"></path>',
  },
];

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || `HTTP ${response.status}`);
  }
  return response.json();
}

function fillSelect(select, values, selected) {
  select.replaceChildren();
  values.forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    if (value === selected) option.selected = true;
    select.appendChild(option);
  });
}

function updateLocationLabel() {
  const location = state.location;
  if (!location || location.uncertain) {
    elements.locationLabel.textContent = "الموقع غير مؤكد حالياً";
    return;
  }
  const parts = [location.city, location.country].filter(Boolean);
  elements.locationLabel.textContent = parts.length
    ? `الموقع: ${parts.join("، ")}`
    : "الموقع غير مؤكد حالياً";
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function inlineFormat(value) {
  const snippets = [];
  const keep = (html) => {
    const token = `\u0001${snippets.length}\u0001`;
    snippets.push(html);
    return token;
  };
  let result = escapeHtml(value).replace(/`([^`\n]+)`/g, (_, code) =>
    keep(`<code>${code}</code>`)
  );
  result = result.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (match, label, href) => {
    const url = href.replace(/&amp;/g, "&");
    if (!/^https?:\/\//i.test(url)) return match;
    return keep(
      `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`
    );
  });
  result = result
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  return result.replace(/\u0001(\d+)\u0001/g, (_, index) => snippets[Number(index)] || "");
}

function renderMarkdown(source) {
  const text = String(source ?? "").replace(/\r\n?/g, "\n");
  const codeBlocks = [];
  const work = text.replace(/```([\s\S]*?)```/g, (_, code) => {
    const token = `\u0000${codeBlocks.length}\u0000`;
    codeBlocks.push(`<pre><code>${escapeHtml(code.replace(/^\n|\n$/g, ""))}</code></pre>`);
    return token;
  });

  const html = [];
  const paragraph = [];
  let listType = null;

  const flushParagraph = () => {
    if (paragraph.length) {
      html.push(`<p>${paragraph.map(inlineFormat).join("<br>")}</p>`);
      paragraph.length = 0;
    }
  };
  const closeList = () => {
    if (listType) {
      html.push(`</${listType}>`);
      listType = null;
    }
  };

  for (const line of work.split("\n")) {
    const trimmed = line.trim();
    const block = trimmed.match(/^\u0000(\d+)\u0000$/);
    if (block) {
      flushParagraph();
      closeList();
      html.push(codeBlocks[Number(block[1])] || "");
      continue;
    }
    if (!trimmed) {
      flushParagraph();
      closeList();
      continue;
    }
    const bullet = trimmed.match(/^[-*•]\s+(.*)$/);
    const numbered = trimmed.match(/^\d+[.)]\s+(.*)$/);
    if (bullet || numbered) {
      flushParagraph();
      const wanted = bullet ? "ul" : "ol";
      if (listType !== wanted) {
        closeList();
        html.push(`<${wanted}>`);
        listType = wanted;
      }
      html.push(`<li>${inlineFormat((bullet || numbered)[1])}</li>`);
      continue;
    }
    closeList();
    paragraph.push(trimmed);
  }

  flushParagraph();
  closeList();
  return html.join("").replace(/\u0000(\d+)\u0000/g, (_, index) => codeBlocks[Number(index)] || "");
}

function createEmptyState() {
  const empty = document.createElement("div");
  empty.className = "chat-empty";

  const greeting = document.createElement("div");
  greeting.className = "empty-greeting";
  greeting.innerHTML =
    "<h3>مرحباً بك في ALAN.ai</h3>" +
    "<p>كيف يمكنني مساعدتك اليوم؟ اختر اقتراحاً أو اكتب رسالتك أدناه.</p>";
  empty.appendChild(greeting);

  const grid = document.createElement("div");
  grid.className = "suggestion-grid";
  SUGGESTIONS.forEach((item) => {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "suggestion-card";
    card.dataset.prompt = item.prompt;
    card.innerHTML =
      `<span class="suggestion-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${item.icon}</svg></span>` +
      `<span class="suggestion-text"><strong>${item.label}</strong><small>${item.hint}</small></span>`;
    grid.appendChild(card);
  });
  empty.appendChild(grid);
  return empty;
}

function createTypingIndicator() {
  const indicator = document.createElement("div");
  indicator.className = "typing-indicator";
  indicator.setAttribute("role", "status");
  indicator.setAttribute("aria-label", "ALAN.ai يكتب");
  indicator.innerHTML =
    '<span class="typing-dot"></span><span class="typing-dot"></span><span class="typing-dot"></span>';
  return indicator;
}

async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(String(text ?? ""));
      return true;
    }
  } catch (error) {}
  try {
    const area = document.createElement("textarea");
    area.value = String(text ?? "");
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    return copied;
  } catch (error) {
    return false;
  }
}

function createCopyButton(content) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "copy-button";
  button.setAttribute("aria-label", "نسخ الرد");
  button.innerHTML =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"></rect><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"></path></svg><span>نسخ</span>';
  const label = button.querySelector("span");
  button.addEventListener("click", async () => {
    const copied = await copyText(content);
    label.textContent = copied ? "تم النسخ" : "تعذّر النسخ";
    window.setTimeout(() => {
      label.textContent = "نسخ";
    }, 1800);
  });
  return button;
}

function renderMessages() {
  elements.messages.replaceChildren();
  if (!state.messages.length) {
    elements.messages.appendChild(createEmptyState());
    return;
  }
  state.messages.forEach((message) => {
    const wrapper = document.createElement("article");
    wrapper.className = `message message-${message.role === "user" ? "user" : "assistant"}`;
    const label = document.createElement("span");
    label.className = "message-label";
    label.textContent = message.role === "assistant" ? "ALAN.ai" : "أنت";
    const body = document.createElement("div");
    body.className = "message-body";
    if (message.role === "assistant") body.innerHTML = renderMarkdown(message.content);
    else body.textContent = message.content;
    wrapper.append(label, body);
    if (message.image && message.image.data_url) {
      const image = document.createElement("img");
      image.src = message.image.data_url;
      image.alt = message.image.prompt || "صورة مولّدة من ALAN.ai";
      const download = document.createElement("a");
      download.className = "image-download";
      download.href = message.image.data_url;
      download.download = `alan-image-${Date.now()}.png`;
      download.textContent = "تحميل الصورة";
      wrapper.append(image, download);
    }
    if (message.role === "assistant") {
      const actions = document.createElement("div");
      actions.className = "message-actions";
      actions.appendChild(createCopyButton(message.content));
      wrapper.appendChild(actions);
    }
    elements.messages.appendChild(wrapper);
  });
  if (state.busy) elements.messages.appendChild(createTypingIndicator());
  elements.messages.scrollTop = elements.messages.scrollHeight;
}

function resizeInput() {
  elements.input.style.height = "auto";
  elements.input.style.height = `${Math.min(elements.input.scrollHeight, 140)}px`;
}

function setBusy(busy) {
  state.busy = busy;
  elements.sendButton.disabled = busy;
  elements.sendButton.setAttribute("aria-label", busy ? "جارٍ الرد..." : "إرسال");
  elements.sendButton.setAttribute("aria-busy", String(busy));
  renderMessages();
}

function setSettingsOpen(open) {
  elements.settingsPanel.hidden = !open;
  elements.settingsBackdrop.hidden = !open;
  elements.settingsToggle.setAttribute("aria-expanded", String(open));
  if (open) elements.modelSelect.focus();
}

async function loadConfig() {
  try {
    const config = await api("/api/config");
    fillSelect(elements.modelSelect, config.models, config.default_model);
    fillSelect(elements.modeSelect, config.modes, config.default_mode);
    baseStatus = `ALAN.ai · ${config.provider}${
      config.models.length ? ` · ${config.models.length} نموذج متاح` : ""
    }`;
    elements.status.textContent = config.model_error
      ? `${baseStatus} — ${config.model_error}`
      : baseStatus;
  } catch (error) {
    baseStatus = `تعذّر الاتصال بخلفية ALAN.ai: ${error.message}`;
    elements.status.textContent = baseStatus;
  }
}

async function loadLocation() {
  try {
    state.location = await api("/api/location");
    updateLocationLabel();
  } catch (error) {
    elements.locationLabel.textContent = `تعذّر تحديد الموقع: ${error.message}`;
  }
}

async function applyManualLocation() {
  const value = elements.locationInput.value.trim();
  if (!value) return;
  try {
    state.location = await api("/api/location/manual", {
      method: "POST",
      body: JSON.stringify({ value }),
    });
    updateLocationLabel();
  } catch (error) {
    elements.locationLabel.textContent = `تعذّر تحديد الموقع: ${error.message}`;
  }
}

function useBrowserLocation() {
  if (!navigator.geolocation) {
    elements.locationLabel.textContent = "المتصفح لا يدعم تحديد الموقع.";
    return;
  }
  elements.locationLabel.textContent = "في انتظار موافقتك على الموقع...";
  navigator.geolocation.getCurrentPosition(
    async (position) => {
      try {
        state.location = await api("/api/location/browser", {
          method: "POST",
          body: JSON.stringify({
            lat: position.coords.latitude,
            lon: position.coords.longitude,
            accuracy: position.coords.accuracy,
          }),
        });
        updateLocationLabel();
      } catch (error) {
        elements.locationLabel.textContent = `تعذّر تحديد الموقع: ${error.message}`;
      }
    },
    (error) => {
      elements.locationLabel.textContent = `لم يُمنح إذن الموقع (${error.code}).`;
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 }
  );
}

async function sendMessage(event, overrideText = "") {
  if (event) event.preventDefault();
  const text = (overrideText || elements.input.value).trim();
  if (!text || state.busy) return;

  const history = state.messages.slice();
  state.messages.push({ role: "user", content: text });
  elements.input.value = "";
  resizeInput();
  setBusy(true);
  elements.status.textContent = "ALAN.ai · جارٍ التفكير...";

  try {
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message: text,
        messages: history,
        model: elements.modelSelect.value || null,
        mode: elements.modeSelect.value || null,
        location: state.location,
      }),
    });
    const reply = { role: "assistant", content: result.reply };
    if (result.image && result.image.data_url) reply.image = result.image;
    state.messages.push(reply);
    if (result.search && result.search.error) {
      baseStatus = `تنبيه البحث: ${result.search.error}`;
    }
  } catch (error) {
    state.messages.push({
      role: "assistant",
      content: `تعذّر الحصول على الرد: ${error.message}`,
    });
  } finally {
    setBusy(false);
    elements.status.textContent = baseStatus;
  }
}

function startNewChat() {
  state.messages = [];
  elements.input.value = "";
  resizeInput();
  renderMessages();
  elements.input.focus();
}

elements.form.addEventListener("submit", sendMessage);
elements.newChat.addEventListener("click", startNewChat);
elements.applyLocation.addEventListener("click", applyManualLocation);
elements.browserLocation.addEventListener("click", useBrowserLocation);
elements.settingsToggle.addEventListener("click", () =>
  setSettingsOpen(elements.settingsPanel.hidden)
);
elements.settingsClose.addEventListener("click", () => setSettingsOpen(false));
elements.settingsBackdrop.addEventListener("click", () => setSettingsOpen(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !elements.settingsPanel.hidden) setSettingsOpen(false);
});
elements.input.addEventListener("input", resizeInput);
elements.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendMessage(event);
  }
});
elements.messages.addEventListener("click", (event) => {
  const card = event.target.closest(".suggestion-card");
  if (card) sendMessage(null, card.dataset.prompt);
});

loadConfig();
loadLocation();
renderMessages();
resizeInput();
