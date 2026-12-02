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
  micButton: document.getElementById("mic-button"),
  stopSpeaking: document.getElementById("stop-speaking"),
  speakToggle: document.getElementById("speak-toggle"),
  speakField: document.getElementById("speak-field"),
  speechNote: document.getElementById("speech-note"),
  authScreen: document.getElementById("auth-screen"),
  loginForm: document.getElementById("auth-form-login"),
  signupForm: document.getElementById("auth-form-signup"),
  recoverForm: document.getElementById("auth-form-recover"),
  loginUsername: document.getElementById("login-username"),
  loginPassword: document.getElementById("login-password"),
  signupUsername: document.getElementById("signup-username"),
  signupPassword: document.getElementById("signup-password"),
  signupTerms: document.getElementById("signup-terms"),
  recoverUsername: document.getElementById("recover-username"),
  recoverCode: document.getElementById("recover-code"),
  recoverPassword: document.getElementById("recover-password"),
  authError: document.getElementById("auth-error"),
  showSignup: document.getElementById("show-signup"),
  showLogin: document.getElementById("show-login"),
  showRecover: document.getElementById("show-recover"),
  backToLogin: document.getElementById("back-to-login"),
  recoveryModal: document.getElementById("recovery-modal"),
  recoveryCode: document.getElementById("recovery-code"),
  copyRecovery: document.getElementById("copy-recovery"),
  recoveryDone: document.getElementById("recovery-done"),
  conversationsToggle: document.getElementById("conversations-toggle"),
  sidebar: document.getElementById("sidebar"),
  sidebarBackdrop: document.getElementById("sidebar-backdrop"),
  sidebarClose: document.getElementById("sidebar-close"),
  sidebarNewChat: document.getElementById("sidebar-new-chat"),
  conversationList: document.getElementById("conversation-list"),
  accountUsername: document.getElementById("account-username"),
  logoutButton: document.getElementById("logout-button"),
  deleteAccountButton: document.getElementById("delete-account-button"),
};

const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const state = {
  messages: [],
  location: null,
  busy: false,
  speechSupported: Boolean(SpeechRecognition),
  listening: false,
  speaking: false,
  speechTranscript: "",
  speechHandled: false,
  recognition: null,
  authenticated: false,
  username: "",
  conversationId: null,
  conversations: [],
};
let speechNoteTimer = null;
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
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    if (response.status === 401 && !path.startsWith("/api/auth/")) {
      state.authenticated = false;
      showAuth("login", "انتهت الجلسة؛ سجّل الدخول مجدداً.");
    }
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

function wantsSources(text) {
  return /المصادر|مصادر|رابط|روابط|أعطني\s+المصدر|اعطني\s+المصدر|\bsources?\b|\blinks?\b/i.test(
    String(text || "")
  );
}

function stripAutoSources(content, userText) {
  if (wantsSources(userText)) return String(content || "");
  return String(content || "")
    .replace(/\n+\*\*المصادر:\*\*[\s\S]*$/u, "")
    .trimEnd();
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
  state.messages.forEach((message, index) => {
    const wrapper = document.createElement("article");
    wrapper.className = `message message-${message.role === "user" ? "user" : "assistant"}`;
    const label = document.createElement("span");
    label.className = "message-label";
    label.textContent = message.role === "assistant" ? "ALAN.ai" : "أنت";
    const body = document.createElement("div");
    body.className = "message-body";
    let visibleContent = message.content;
    if (message.role === "assistant") {
      const previous = state.messages[index - 1];
      const userText = previous && previous.role === "user" ? previous.content : "";
      visibleContent = stripAutoSources(message.content, userText);
      body.innerHTML = renderMarkdown(visibleContent);
    } else {
      body.textContent = visibleContent;
    }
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
      actions.appendChild(createCopyButton(visibleContent));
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
  elements.micButton.disabled = busy;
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

function showAuth(mode = "login", message = "") {
  elements.authScreen.hidden = false;
  elements.authError.hidden = !message;
  elements.authError.textContent = message;
  elements.loginForm.hidden = mode !== "login";
  elements.signupForm.hidden = mode !== "signup";
  elements.recoverForm.hidden = mode !== "recover";
  if (mode === "login") elements.loginUsername.focus();
  if (mode === "signup") elements.signupUsername.focus();
  if (mode === "recover") elements.recoverUsername.focus();
}

function hideAuth() {
  elements.authScreen.hidden = true;
  elements.authError.hidden = true;
  elements.authError.textContent = "";
}

function showRecoveryCode(code) {
  elements.recoveryCode.textContent = code;
  elements.recoveryModal.hidden = false;
}

async function authSubmit(path, body) {
  elements.authError.hidden = true;
  try {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      elements.authError.textContent = data.detail || "تعذّر إكمال الطلب.";
      elements.authError.hidden = false;
      return null;
    }
    return data;
  } catch (error) {
    elements.authError.textContent = "تعذّر الاتصال بالخادم.";
    elements.authError.hidden = false;
    return null;
  }
}

async function checkAuth() {
  try {
    const data = await api("/api/auth/me");
    if (data.authenticated) {
      state.authenticated = true;
      state.username = data.username || "";
      elements.accountUsername.textContent = state.username;
      hideAuth();
      await Promise.all([loadConfig(), loadLocation(), loadConversations()]);
      return true;
    }
  } catch (error) {}
  showAuth("login");
  return false;
}

function setSidebar(open) {
  elements.sidebar.hidden = !open;
  elements.sidebarBackdrop.hidden = !open;
  elements.conversationsToggle.setAttribute("aria-expanded", String(open));
}

function renderConversations() {
  elements.conversationList.replaceChildren();
  if (!state.conversations.length) {
    const empty = document.createElement("p");
    empty.className = "auth-note";
    empty.textContent = "لا توجد محادثات بعد.";
    elements.conversationList.appendChild(empty);
    return;
  }
  state.conversations.forEach((item) => {
    const row = document.createElement("div");
    row.className = "conversation-item";
    const open = document.createElement("button");
    open.type = "button";
    open.className = "conversation-open";
    open.textContent = item.title;
    open.addEventListener("click", () => openConversation(item.id));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "conversation-delete";
    remove.setAttribute("aria-label", "حذف المحادثة");
    remove.textContent = "×";
    remove.addEventListener("click", async () => {
      if (!window.confirm("حذف هذه المحادثة؟")) return;
      try {
        await api(
          `/api/conversations/${encodeURIComponent(item.id)}`,
          { method: "DELETE" }
        );
        if (state.conversationId === item.id) startNewChat();
        await loadConversations();
      } catch (error) {}
    });
    row.append(open, remove);
    elements.conversationList.appendChild(row);
  });
}

async function loadConversations() {
  try {
    const data = await api("/api/conversations");
    state.conversations = data.items || [];
    renderConversations();
  } catch (error) {}
}

async function openConversation(id) {
  try {
    const data = await api(
      `/api/conversations/${encodeURIComponent(id)}/messages`
    );
    state.conversationId = id;
    state.messages = (data.items || []).map((item) => ({
      role: item.role,
      content: item.content,
    }));
    renderMessages();
    setSidebar(false);
  } catch (error) {}
}

const SPEECH_ERRORS = {
  "not-allowed": "تم رفض إذن الميكروفون. اسمح بالوصول إلى الميكروفون من إعدادات المتصفح ثم حاول مجدداً.",
  "service-not-allowed": "تم رفض إذن الميكروفون. اسمح بالوصول إلى الميكروفون من إعدادات المتصفح ثم حاول مجدداً.",
  "no-speech": "لم يُسمع أي كلام. حاول التحدث مرة أخرى.",
  "audio-capture": "تعذّر الوصول إلى الميكروفون. تأكد من توصيله ومن السماح له بالعمل.",
  network: "تعذّر الاتصال بخدمة التعرف على الصوت. تحقق من اتصال الإنترنت.",
  "language-not-supported": "اللغة العربية غير مدعومة للتعرف الصوتي في هذا المتصفح.",
};

function showSpeechNote(message, sticky = false) {
  elements.speechNote.textContent = message;
  elements.speechNote.hidden = false;
  window.clearTimeout(speechNoteTimer);
  if (!sticky) {
    speechNoteTimer = window.setTimeout(() => {
      elements.speechNote.hidden = true;
    }, 7000);
  }
}

function updateMicButton() {
  elements.micButton.hidden = !state.speechSupported || state.speaking;
  elements.micButton.classList.toggle("is-listening", state.listening);
  elements.micButton.setAttribute("aria-pressed", String(state.listening));
  elements.micButton.setAttribute(
    "aria-label",
    state.listening ? "إيقاف الاستماع" : "إملاء صوتي"
  );
}

function setSpeaking(speaking) {
  state.speaking = speaking;
  elements.stopSpeaking.hidden = !speaking;
  updateMicButton();
}

function stopSpeaking() {
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  setSpeaking(false);
}

function stripMarkdown(text) {
  return String(text || "")
    .replace(/\n+\*\*المصادر:\*\*[\s\S]*$/u, "")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, "")
    .replace(/[*_>#]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function arabicVoice() {
  const voices = ("speechSynthesis" in window)
    ? window.speechSynthesis.getVoices() || []
    : [];
  return (
    voices.find((voice) => /^ar\b/i.test(voice.lang)) ||
    voices.find((voice) => /ar/i.test(voice.lang)) ||
    null
  );
}

function speakReply(text) {
  if (!("speechSynthesis" in window) || !elements.speakToggle.checked) return;
  const spoken = stripMarkdown(text);
  if (!spoken) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(spoken);
  utterance.lang = "ar";
  const voice = arabicVoice();
  if (voice) {
    utterance.voice = voice;
    utterance.lang = voice.lang || "ar";
  }
  utterance.rate = 1;
  utterance.onstart = () => setSpeaking(true);
  utterance.onend = () => setSpeaking(false);
  utterance.onerror = () => setSpeaking(false);
  setSpeaking(true);
  window.speechSynthesis.speak(utterance);
}

function finishListening() {
  state.listening = false;
  elements.status.textContent = baseStatus;
  updateMicButton();
  const transcript = state.speechTranscript.trim();
  state.speechTranscript = "";
  if (!transcript || state.speechHandled) return;
  state.speechHandled = true;
  elements.input.value = transcript;
  resizeInput();
  sendMessage(null, transcript);
}

function startListening() {
  if (!state.speechSupported || !state.recognition || state.listening || state.busy) return;
  if ("speechSynthesis" in window && state.speaking) stopSpeaking();
  state.speechTranscript = "";
  state.speechHandled = false;
  elements.speechNote.hidden = true;
  try {
    state.recognition.start();
  } catch (error) {
    showSpeechNote("تعذّر بدء الاستماع. حاول مرة أخرى.");
  }
}

function setupRecognition() {
  const recognition = new SpeechRecognition();
  recognition.lang = "ar-SA";
  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;
  recognition.onstart = () => {
    state.listening = true;
    updateMicButton();
    elements.status.textContent = "ALAN.ai · جارٍ الاستماع...";
  };
  recognition.onresult = (event) => {
    for (let index = event.resultIndex; index < event.results.length; index += 1) {
      const result = event.results[index];
      if (!result.isFinal) continue;
      const piece = String((result[0] && result[0].transcript) || "").trim();
      if (piece) {
        state.speechTranscript += (state.speechTranscript ? " " : "") + piece;
      }
    }
  };
  recognition.onerror = (event) => {
    const message = SPEECH_ERRORS[event.error] || "تعذّر الاستماع. حاول مرة أخرى.";
    if (message) showSpeechNote(message);
  };
  recognition.onend = finishListening;
  state.recognition = recognition;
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
  if (!state.authenticated) {
    showAuth("login");
    return;
  }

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
        conversation_id: state.conversationId,
      }),
    });
    if (result.conversation_id && result.conversation_id !== state.conversationId) {
      state.conversationId = result.conversation_id;
      loadConversations();
    }
    const reply = {
      role: "assistant",
      content: stripAutoSources(result.reply, text),
    };
    if (result.image && result.image.data_url) reply.image = result.image;
    state.messages.push(reply);
    speakReply(result.reply);
    if (result.search && result.search.error) {
      baseStatus = `تنبيه البحث: ${result.search.error}`;
    }
  } catch (error) {
    const errorText = `تعذّر الحصول على الرد: ${error.message}`;
    state.messages.push({ role: "assistant", content: errorText });
    speakReply(errorText);
  } finally {
    setBusy(false);
    elements.status.textContent = baseStatus;
  }
}

function startNewChat() {
  stopSpeaking();
  state.conversationId = null;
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
elements.micButton.addEventListener("click", () => {
  if (state.listening) {
    state.speechHandled = true;
    state.recognition.stop();
    return;
  }
  startListening();
});
elements.stopSpeaking.addEventListener("click", stopSpeaking);
elements.speakToggle.addEventListener("change", () => {
  if (!elements.speakToggle.checked) stopSpeaking();
});

elements.loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = await authSubmit("/api/auth/login", {
    username: elements.loginUsername.value,
    password: elements.loginPassword.value,
  });
  if (data && data.ok) await checkAuth();
});

elements.signupForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = await authSubmit("/api/auth/signup", {
    username: elements.signupUsername.value,
    password: elements.signupPassword.value,
    accept_terms: elements.signupTerms.checked,
  });
  if (data && data.ok) {
    await checkAuth();
    showRecoveryCode(data.recovery_code || "");
  }
});

elements.recoverForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const data = await authSubmit("/api/auth/recover", {
    username: elements.recoverUsername.value,
    recovery_code: elements.recoverCode.value,
    new_password: elements.recoverPassword.value,
  });
  if (data && data.ok) showRecoveryCode(data.recovery_code || "");
});

elements.showSignup.addEventListener("click", () => showAuth("signup"));
elements.showLogin.addEventListener("click", () => showAuth("login"));
elements.showRecover.addEventListener("click", () => showAuth("recover"));
elements.backToLogin.addEventListener("click", () => showAuth("login"));
elements.copyRecovery.addEventListener("click", async () => {
  const copied = await copyText(elements.recoveryCode.textContent);
  elements.copyRecovery.textContent = copied ? "تم النسخ" : "تعذّر النسخ";
});
elements.recoveryDone.addEventListener("click", () => {
  elements.recoveryModal.hidden = true;
  if (!state.authenticated) showAuth("login", "تم تحديث كلمة المرور؛ سجّل الدخول.");
});

elements.conversationsToggle.addEventListener("click", () =>
  setSidebar(elements.sidebar.hidden)
);
elements.sidebarClose.addEventListener("click", () => setSidebar(false));
elements.sidebarBackdrop.addEventListener("click", () => setSidebar(false));
elements.sidebarNewChat.addEventListener("click", () => {
  startNewChat();
  setSidebar(false);
});
elements.logoutButton.addEventListener("click", async () => {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch (error) {}
  state.authenticated = false;
  state.username = "";
  state.conversationId = null;
  state.messages = [];
  elements.accountUsername.textContent = "";
  renderMessages();
  setSidebar(false);
  showAuth("login");
});
elements.deleteAccountButton.addEventListener("click", async () => {
  if (!window.confirm("سيتم حذف حسابك وجميع بياناتك نهائياً. هل أنت متأكد؟")) return;
  try {
    await api("/api/auth/delete", { method: "DELETE" });
  } catch (error) {}
  state.authenticated = false;
  state.username = "";
  state.conversationId = null;
  state.messages = [];
  elements.accountUsername.textContent = "";
  renderMessages();
  setSidebar(false);
  showAuth("login", "تم حذف الحساب وجميع البيانات.");
});

if (state.speechSupported) {
  setupRecognition();
} else {
  elements.micButton.hidden = true;
  showSpeechNote(
    "التعرف على الصوت غير مدعوم في هذا المتصفح؛ يُنصح باستخدام Chrome أو Edge.",
    true
  );
}
if ("speechSynthesis" in window) {
  window.speechSynthesis.getVoices();
  if (typeof window.speechSynthesis.addEventListener === "function") {
    window.speechSynthesis.addEventListener("voiceschanged", () => {
      window.speechSynthesis.getVoices();
    });
  }
} else {
  elements.speakField.hidden = true;
}
updateMicButton();

checkAuth();
renderMessages();
resizeInput();
