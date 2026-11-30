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
};

const state = { messages: [], location: null, busy: false };
let baseStatus = "ALAN.ai · جارٍ التحميل...";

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

function renderMessages() {
  elements.messages.replaceChildren();
  if (!state.messages.length) {
    const empty = document.createElement("p");
    empty.className = "chat-empty";
    empty.textContent = "اكتب رسالتك لتبدأ المحادثة مع ALAN.ai.";
    elements.messages.appendChild(empty);
    return;
  }
  state.messages.forEach((message) => {
    const wrapper = document.createElement("article");
    wrapper.className = `message message-${message.role}`;
    const label = document.createElement("span");
    label.className = "message-label";
    label.textContent = message.role === "assistant" ? "ALAN.ai" : "أنت";
    const body = document.createElement("div");
    body.className = "message-body";
    body.textContent = message.content;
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
    elements.messages.appendChild(wrapper);
  });
  elements.messages.scrollTop = elements.messages.scrollHeight;
}

function setBusy(busy) {
  state.busy = busy;
  elements.input.disabled = busy;
  elements.sendButton.disabled = busy;
  elements.sendButton.textContent = busy ? "جارٍ الرد..." : "إرسال";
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

async function sendMessage(event) {
  event.preventDefault();
  const text = elements.input.value.trim();
  if (!text || state.busy) return;

  const history = state.messages.slice();
  state.messages.push({ role: "user", content: text });
  elements.input.value = "";
  renderMessages();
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
    renderMessages();
  }
}

function startNewChat() {
  state.messages = [];
  renderMessages();
  elements.input.focus();
}

elements.form.addEventListener("submit", sendMessage);
elements.newChat.addEventListener("click", startNewChat);
elements.applyLocation.addEventListener("click", applyManualLocation);
elements.browserLocation.addEventListener("click", useBrowserLocation);

loadConfig();
loadLocation();
renderMessages();
