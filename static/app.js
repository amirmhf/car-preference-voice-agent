let dashboardState = null;
let activeCallId = null;
let selectedEvalGroupId = null;
let mediaRecorder = null;
let recordedChunks = [];
let activeStream = null;
let currentInspectedTrace = null;

function esc(val) {
  return String(val ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

async function api(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      msg = data.detail || JSON.stringify(data);
    } catch (_) {}
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("application/json") ? res.json() : res.text();
}

function selectedPromptVersion() {
  return document.getElementById("global-prompt-select").value || undefined;
}

function flagBadge(flag) {
  if (flag === "eligible") return `<span class="badge badge-ok">آماده تماس</span>`;
  if (flag === "answered") return `<span class="badge badge-warn">پاسخ‌داده امروز</span>`;
  return `<span class="badge badge-bad">منع تماس</span>`;
}

function renderTurnAudioHtml(t) {
  if (t.audio_url && t.audio_available !== false) {
    return `<div><audio class="turn-audio" controls preload="metadata" src="${esc(t.audio_url)}" onerror="markAudioBroken(this)"></audio></div>`;
  }
  if (t.audio_url && t.audio_available === false) {
    return `<div class="audio-unavailable audio-missing">فایل صوتی یافت نشد یا از سرور پاک شده است.</div>`;
  }
  return `<div class="audio-unavailable">صوتی برای این نوبت ثبت نشده است (نوبت متنی یا تماس قدیمی).</div>`;
}

window.markAudioBroken = function (audioEl) {
  const wrap = audioEl.parentElement;
  if (!wrap) return;
  audioEl.remove();
  const msg = document.createElement("div");
  msg.className = "audio-unavailable audio-missing";
  msg.textContent = "فایل صوتی قابل پخش نیست یا از سرور پاک شده است.";
  wrap.appendChild(msg);
};

function playAgentAudio(audioUrl, fallbackText) {
  if (audioUrl) {
    const container = document.getElementById("live-transcript");
    const agentAudios = container ? container.querySelectorAll(".bubble.agent audio.turn-audio") : [];
    const latestAudio = agentAudios.length > 0 ? agentAudios[agentAudios.length - 1] : null;

    if (latestAudio) {
      latestAudio.currentTime = 0;
      latestAudio.play().catch((err) => {
        console.warn("Autoplay was blocked by browser policy:", err);
      });
      return;
    }

    try {
      const snd = new Audio(audioUrl);
      snd.play().catch((err) => console.warn("Audio play blocked:", err));
    } catch (_) {}
    return;
  }

  if ("speechSynthesis" in window && fallbackText) {
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(fallbackText);
      utter.lang = /[\u0600-\u06FF]/.test(fallbackText) ? "fa-IR" : "en-US";
      window.speechSynthesis.speak(utter);
    } catch (_) {}
  }
}

async function loadHealth() {
  const pill = document.getElementById("health-pill");
  try {
    const h = await api("/api/health");
    pill.textContent = h.gapgpt_key_configured
      ? `متصل به گپ‌جی‌پی‌تی | ${h.models.llm} · ${h.models.stt} · ${h.models.tts}`
      : "هشدار: کلید API گپ‌جی‌پی‌تی تنظیم نشده است";
  } catch (err) {
    pill.textContent = `خطای اتصال: ${err.message}`;
  }
}

async function refreshDashboard() {
  dashboardState = await api("/api/dashboard");
  renderKPIs();
  renderPromptSelect();
  renderPhones();
  renderSchedulerRuns();
  renderTraces();
  renderPreferences();
  renderChangelog();
  renderEvalRuns();
  if (activeCallId) {
    const found = dashboardState.call_traces.find((t) => t.call_id === activeCallId);
    if (found) renderActiveCall(found);
  }
}

function renderKPIs() {
  const phones = dashboardState.phone_numbers || [];
  document.getElementById("kpi-eligible").textContent = phones.filter((p) => p.flag === "eligible").length;
  document.getElementById("kpi-answered").textContent = phones.filter((p) => p.flag === "answered").length;
  document.getElementById("kpi-optout").textContent = phones.filter((p) => p.flag === "opt-out").length;
  document.getElementById("kpi-prefs").textContent = (dashboardState.car_preferences || []).length;
}

function renderPromptSelect() {
  const sel = document.getElementById("global-prompt-select");
  const prev = sel.value;
  const { versions, active_version, active_text } = dashboardState.prompts;
  sel.innerHTML = versions.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
  sel.value = prev && versions.includes(prev) ? prev : active_version;

  const editor = document.getElementById("prompt-editor");
  if (!editor.dataset.dirty) {
    editor.value = active_text;
  }
}

function renderPhones() {
  const tbody = document.getElementById("phones-tbody");
  tbody.innerHTML = (dashboardState.phone_numbers || [])
    .map(
      (p) => `
      <tr>
        <td>${p.id}</td>
        <td dir="ltr">${esc(p.number)}<br/><span class="muted small">${esc(p.label)}</span></td>
        <td>${flagBadge(p.flag)}</td>
        <td class="small" dir="ltr">${esc(p.last_called_at || "-")}</td>
        <td>
          <button class="btn btn-success btn-sm" onclick="startCallFor('${esc(p.number)}')">تماس</button>
          <button class="btn btn-info btn-sm" onclick="setPhoneFlag(${p.id}, 'eligible')">مجاز</button>
          <button class="btn btn-danger btn-sm" onclick="setPhoneFlag(${p.id}, 'opt-out')">منع تماس</button>
        </td>
      </tr>`
    )
    .join("");
}

// رندر زیبا و ساختاریافته تاریخچه جاب روزانه
function renderSchedulerRuns() {
  const el = document.getElementById("scheduler-runs-list");
  const runs = dashboardState.scheduler_runs || [];
  if (!runs.length) {
    el.innerHTML = `<div class="job-run-card muted">هنوز جاب روزانه اجرا نشده است. برای تست روی دکمه «اجرای جاب روزانه» کلیک کنید.</div>`;
    return;
  }

  el.innerHTML = runs
    .map((r) => {
      const trigBadge =
        r.trigger_type === "cron"
          ? `<span class="badge badge-ok">زمان‌بندی خودکار</span>`
          : `<span class="badge badge-warn">اجرای دستی اپراتور</span>`;

      const calledTags = (r.called_numbers || [])
        .map((c) => {
          const stFa = c.status === "completed" ? "تکمیل‌شده" : c.status === "active" ? "در جریان" : c.status;
          return `<span class="called-tag" onclick="inspectTrace('${esc(c.call_id)}'); document.querySelector('[data-tab=tab-traces]').click();" title="مشاهده جزئیات تماس"><span dir="ltr">${esc(c.number)}</span> · ${esc(stFa)}</span>`;
        })
        .join("");

      const skippedTags = (r.skipped_rows || [])
        .map((s) => {
          const isOptOut = s.flag === "opt-out" || s.reason.includes("opt-out");
          const cls = isOptOut ? "skipped-optout" : "skipped-answered";
          const reasonFa = isOptOut
            ? "منع تماس"
            : s.reason.includes("answered") || s.reason.includes("already called")
            ? "پاسخ‌داده قبلی"
            : s.reason;
          return `<span class="skipped-tag ${cls}"><span dir="ltr">${esc(s.number)}</span> · ${esc(reasonFa)}</span>`;
        })
        .join("");

      return `
        <div class="job-run-card">
          <div class="job-run-head">
            <div>
              ${trigBadge}
              <span class="small" dir="ltr" style="margin-right:8px;color:#94a3b8;">${esc(r.ran_at)}</span>
            </div>
            <div>
              <span class="badge badge-ok">آغازشده: ${r.calls_started}</span>
              <span class="badge badge-muted">واجد شرایط: ${r.eligible_found}</span>
            </div>
          </div>
          ${
            calledTags
              ? `<div class="small" style="color:#6ee7b7;">شماره‌های تماس‌گرفته‌شده:</div>
                 <div class="job-tag-group">${calledTags}</div>`
              : `<div class="small muted">در این اجرا هیچ شماره واجد شرایطی برای تماس وجود نداشت.</div>`
          }
          ${
            skippedTags
              ? `<div class="small muted mt" style="margin-top:8px;">شماره‌های ردشده (دروازه ایمنی):</div>
                 <div class="job-tag-group">${skippedTags}</div>`
              : ""
          }
        </div>`;
    })
    .join("");
}

function renderActiveCall(trace) {
  activeCallId = trace.call_id;
  const badge = document.getElementById("active-call-badge");
  const isActive = trace.status === "active";

  badge.className = `badge ${isActive ? "badge-ok" : trace.status === "blocked" ? "badge-bad" : "badge-warn"}`;
  badge.textContent = `${trace.number} | ${isActive ? "تماس فعال" : trace.status === "blocked" ? "مسدود شده" : "پایان یافته"} | ${trace.prompt_version}`;

  document.getElementById("btn-record-mic").disabled = !isActive;
  document.getElementById("audio-file-input").disabled = !isActive;
  document.getElementById("btn-end-call").disabled = !isActive;
  document.getElementById("text-turn-input").disabled = !isActive;
  document.getElementById("btn-send-text").disabled = !isActive;

  const box = document.getElementById("live-transcript");
  const turns = trace.transcript || [];
  if (!turns.length) {
    box.innerHTML = `<div class="bubble agent">تماس با دروازه ایمنی مسدود شد: ${esc(trace.no_write_reason || "Blocked")}</div>`;
    return;
  }

  box.innerHTML = turns
    .map((t) => {
      const stats = [
        t.stt_ms != null ? `STT: ${t.stt_ms}ms` : null,
        t.llm_ms != null ? `LLM: ${t.llm_ms}ms` : null,
        t.tts_ms != null ? `TTS: ${t.tts_ms}ms` : null,
      ]
        .filter(Boolean)
        .join(" · ");
      return `
        <div class="bubble ${esc(t.speaker)}">
          <span class="bubble-meta">${t.speaker === "agent" ? "ایجنت Gemini" : "تماس‌گیرنده"} ${stats ? `(${stats})` : ""}</span>
          <div>${esc(t.text)}</div>
          ${renderTurnAudioHtml(t)}
        </div>`;
    })
    .join("");

  if (!isActive && trace.gate) {
    box.innerHTML += `
      <div class="mini-item mt">
        <strong>وضعیت نهایی مکالمه — Gate: ${esc(trace.gate.action)}</strong>
        ${
          trace.db_row_written
            ? `<div class="small mt" style="color:#6ee7b7;">سطر ترجیح در پایگاه داده SQLite با موفقیت ذخیره شد:</div><pre class="code-box">${esc(JSON.stringify(trace.verified_readback, null, 2))}</pre>`
            : `<div class="small mt" style="color:#fcd34d;">عدم درج در جدول خودرو: ${esc(trace.no_write_reason)}</div>`
        }
      </div>`;
  }
  box.scrollTop = box.scrollHeight;
}

function renderTraces() {
  const tbody = document.getElementById("traces-tbody");
  const activeInspectId = currentInspectedTrace ? currentInspectedTrace.call_id : null;
  tbody.innerHTML = (dashboardState.call_traces || [])
    .map((t) => {
      const isSelected = activeInspectId === t.call_id;
      const badge = `<span class="badge badge-ok" style="margin-right:6px;${isSelected ? "" : "visibility:hidden;"}">در حال نمایش</span>`;
      return `
      <tr class="clickable ${isSelected ? "selected-row" : ""}" onclick="inspectTrace('${esc(t.call_id)}')">
        <td><span dir="ltr" style="unicode-bidi:isolate;">${esc(t.call_id)}</span> ${badge}</td>
        <td><span dir="ltr" style="unicode-bidi:isolate;">${esc(t.number)}</span></td>
        <td>${esc(t.prompt_version)}</td>
        <td>${esc(t.status)}</td>
        <td>${t.db_row_written ? `<span class="badge badge-ok">بله</span>` : `<span class="badge badge-muted">خیر</span>`}</td>
      </tr>`;
    })
    .join("");
}

function renderPreferences() {
  const tbody = document.getElementById("prefs-tbody");
  tbody.innerHTML = (dashboardState.car_preferences || [])
    .map(
      (p) => `
      <tr>
        <td dir="ltr">${esc(p.call_id)}</td>
        <td dir="ltr">${esc(p.number)}</td>
        <td>${esc(p.prompt_version)}</td>
        <td><span class="badge badge-ok">${esc(p.intent)}</span></td>
        <td><strong>${esc(p.make)}</strong></td>
        <td>${esc(p.body_type_or_model)}</td>
        <td>${esc(p.budget || "-")}</td>
        <td>${esc(p.complete)}</td>
      </tr>`
    )
    .join("");
}

function populateFeedbackFields(trace) {
  const sel = document.getElementById("fb-field");
  const baseFields = [
    { value: "intent", label: "intent" },
    { value: "make", label: "make" },
    { value: "body_type_or_model", label: "body_type_or_model" },
    { value: "budget", label: "budget" },
    { value: "complete", label: "complete" },
  ];
  const callerTurns = (trace.transcript || []).filter((x) => x.speaker === "caller");
  callerTurns.forEach((ct, idx) => {
    baseFields.push({
      value: `transcript_turn_${ct.turn_index}`,
      label: `transcript_turn_${ct.turn_index} (نوبت ${idx + 1} تماس‌گیرنده)`,
    });
  });
  sel.innerHTML = baseFields
    .map((f) => `<option value="${esc(f.value)}">${esc(f.label)}</option>`)
    .join("");
}

function updateFeedbackOriginalValue() {
  if (!currentInspectedTrace) return;
  const field = document.getElementById("fb-field").value;
  const origInput = document.getElementById("fb-original");
  const intent = currentInspectedTrace.intent || {};

  if (field.startsWith("transcript_turn_")) {
    const turnIdx = Number(field.replace("transcript_turn_", ""));
    const turn = (currentInspectedTrace.transcript || []).find((t) => t.turn_index === turnIdx);
    origInput.value = turn ? turn.text : "";
  } else {
    origInput.value = intent[field] != null ? String(intent[field]) : "";
  }
}

function inspectTraceObj(t) {
  currentInspectedTrace = t;
  const box = document.getElementById("trace-inspector");
  const turnsHtml = (t.transcript || [])
    .map((x) => {
      const stats = [
        x.stt_ms != null ? `STT:${x.stt_ms}ms` : null,
        x.llm_ms != null ? `LLM:${x.llm_ms}ms` : null,
        x.tts_ms != null ? `TTS:${x.tts_ms}ms` : null,
      ]
        .filter(Boolean)
        .join(" · ");
      const who = x.speaker === "agent" ? "ایجنت Gemini" : "تماس‌گیرنده";
      return `
        <div class="trace-turn-card ${esc(x.speaker)}">
          <span class="bubble-meta">${who} (نوبت ${x.turn_index})${stats ? ` · ${stats}` : ""}</span>
          <div>${esc(x.text)}</div>
          ${renderTurnAudioHtml(x)}
        </div>`;
    })
    .join("");

  const resumeBtn =
    t.status === "active"
      ? `<button class="btn btn-primary btn-sm" onclick="resumeActiveCall('${esc(t.call_id)}')">ادامه این تماس در کنسول</button>`
      : "";

  box.innerHTML = `
    <div class="job-run-head">
      <div>
        <strong>Call ID:</strong> <span dir="ltr">${esc(t.call_id)}</span> |
        <strong>شماره:</strong> <span dir="ltr" style="unicode-bidi:isolate;">${esc(t.number)}</span> |
        <strong>نسخه پرامپت:</strong> ${esc(t.prompt_version)}
      </div>
      ${resumeBtn}
    </div>
    <h4 class="mt">رونوشت کامل مکالمه و صوت‌های ضبط‌شده</h4>
    <div class="trace-turn-list">${turnsHtml || "<div class='muted'>مکالمه‌ای انجام نشده (Pre-call blocked)</div>"}</div>
    <h4>۱. ساختار استخراج‌شده (Intent Extraction)</h4>
    <pre class="code-box">${esc(JSON.stringify(t.intent, null, 2))}</pre>
    <h4>۲. تصمیم دروازه ایمنی (Safety Gate Decision)</h4>
    <pre class="code-box">${esc(JSON.stringify(t.gate, null, 2))}</pre>
    <h4>۳. کوئری SQL و راستی‌آزمایی دیتابیس (Verify)</h4>
    <pre class="code-box">${esc(
      t.db_row_written
        ? `${t.sql_statement}\n\nVERIFIED_READBACK:\n${JSON.stringify(t.verified_readback, null, 2)}`
        : `NO PREFERENCE ROW WRITTEN\nReason: ${t.no_write_reason}\n${t.sql_statement || ""}`
    )}</pre>
  `;

  const fbBox = document.getElementById("feedback-box");
  const fbNote = document.getElementById("fb-db-status-note");
  if (t.status === "blocked") {
    fbBox.style.display = "none";
  } else {
    fbBox.style.display = "block";
    if (t.db_row_written) {
      fbNote.className = "feedback-status-note written";
      fbNote.textContent = "وضعیت دیتابیس: برای این تماس یک ردیف در car_preferences ثبت شده است. اصلاحیه شما فقط در جدول بازخورد ثبت می‌شود.";
    } else {
      fbNote.className = "feedback-status-note not-written";
      fbNote.textContent = "وضعیت دیتابیس: برای این تماس ردیفی در car_preferences ثبت نشده است. اگر مدل اشتباه کرده، می‌توانید اصلاحیه را در دیتاست بازخورد ثبت کنید (جدول اصلی تغییر نمی‌کند).";
    }
    document.getElementById("fb-call-id").value = t.call_id;
    document.getElementById("fb-prompt-version").value = t.prompt_version;
    populateFeedbackFields(t);
    updateFeedbackOriginalValue();
    renderFeedbackList(t.call_id);
  }
  renderTraces();
}

window.inspectTrace = function (callId) {
  const t = (dashboardState.call_traces || []).find((x) => x.call_id === callId);
  if (t) inspectTraceObj(t);
};

window.resumeActiveCall = function (callId) {
  const t = (dashboardState.call_traces || []).find((x) => x.call_id === callId);
  if (!t) return;
  renderActiveCall(t);
  document.querySelector('[data-tab="tab-voice"]').click();
};

function renderFeedbackList(callId) {
  const el = document.getElementById("feedback-list");
  const items = (dashboardState.feedback_corrections || []).filter((f) => f.call_id === callId);
  if (!items.length) {
    el.innerHTML = `<div class="small muted">هنوز اصلاحیه‌ای برای این تماس ثبت نشده است.</div>`;
    return;
  }
  el.innerHTML = items
    .map(
      (f) => `
      <div class="mini-item">
        <strong>فیلد <code dir="ltr">${esc(f.field_name)}</code></strong> |
        قبلی: <span class="muted">${esc(f.original_value || "(خالی)")}</span> |
        اصلاح‌شده: <strong style="color:#6ee7b7;">${esc(f.corrected_value)}</strong>
        <span class="muted small">(${esc(f.notes || "بدون توضیح")})</span>
      </div>`
    )
    .join("");
}

function renderEvalRuns() {
  const runs = dashboardState.eval_runs || [];
  const tbody = document.getElementById("evals-tbody");
  if (!runs.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">هنوز ارزیابی خودکار اجرا نشده است. روی دکمه «اجرای تست‌های ۴گانه» کلیک کنید.</td></tr>`;
    return;
  }
  const latestGroup = selectedEvalGroupId || runs[0].run_group_id;
  selectedEvalGroupId = latestGroup;
  document.getElementById("btn-export-markdown").disabled = false;

  const groupRows = runs.filter((r) => r.run_group_id === latestGroup).reverse();
  const passedCount = groupRows.filter((r) => r.passed).length;
  const banner = document.getElementById("eval-summary-banner");
  banner.style.display = "block";
  banner.textContent = `گروه ارزیابی: ${latestGroup} | نسخه: ${groupRows[0]?.prompt_version} | تعداد قبولی: ${passedCount} از ${groupRows.length}`;

  tbody.innerHTML = groupRows
    .map(
      (r) => `
      <tr class="clickable" onclick="inspectEvalTrace(${r.id})">
        <td><strong>${esc(r.trace_snapshot.case_title || r.case_id)}</strong></td>
        <td><span class="badge badge-muted">${esc(r.case_kind)}</span></td>
        <td dir="ltr">${esc(r.trace_snapshot.number)}</td>
        <td>${r.passed ? `<span class="badge badge-ok">قبول</span>` : `<span class="badge badge-bad">رد</span>`}</td>
        <td class="small">${esc(r.failure_reason || r.trace_snapshot.gate?.action || "-")}</td>
      </tr>`
    )
    .join("");
}

window.inspectEvalTrace = function (evalRowId) {
  const r = (dashboardState.eval_runs || []).find((x) => x.id === evalRowId);
  if (!r) return;
  inspectTraceObj(r.trace_snapshot);
  document.querySelector('[data-tab="tab-traces"]').click();
};

function renderChangelog() {
  const tbody = document.getElementById("changelog-tbody");
  const logs = dashboardState.prompts?.changelog || [];
  tbody.innerHTML = logs
    .map(
      (c) => `
      <tr>
        <td dir="ltr"><strong>${esc(c.version)}</strong></td>
        <td class="small">${esc(c.notes)}</td>
        <td class="small">${(c.fixed || []).map((x) => `<span class="badge badge-ok">${esc(x)}</span>`).join(" ") || "-"}</td>
        <td class="small">${(c.broke || []).map((x) => `<span class="badge badge-bad">${esc(x)}</span>`).join(" ") || "-"}</td>
      </tr>`
    )
    .join("");
}

window.startCallFor = async function (number) {
  try {
    const trace = await api("/api/calls/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        number,
        prompt_version: selectedPromptVersion(),
        trigger_source: "manual",
      }),
    });
    await refreshDashboard();
    renderActiveCall(trace);
    const firstTurn = trace.transcript?.[0];
    if (firstTurn) playAgentAudio(firstTurn.audio_url, firstTurn.text);
  } catch (err) {
    alert(`خطا در شروع تماس: ${err.message}`);
  }
};

window.setPhoneFlag = async function (phoneId, flag) {
  await api(`/api/phones/${phoneId}?clear_called_date=true`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ flag }),
  });
  await refreshDashboard();
};

async function sendAudioBlob(blob, filename) {
  if (!activeCallId) return;
  const fd = new FormData();
  fd.append("audio", blob, filename);
  const trace = await api(`/api/calls/${activeCallId}/audio-turn`, {
    method: "POST",
    body: fd,
  });
  await refreshDashboard();
  renderActiveCall(trace);
  const lastTurn = trace.transcript?.[trace.transcript.length - 1];
  if (lastTurn && lastTurn.speaker === "agent") {
    playAgentAudio(lastTurn.audio_url, lastTurn.text);
  }
}

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(btn.dataset.tab).classList.add("active");
  });
});

document.getElementById("btn-refresh").addEventListener("click", refreshDashboard);

document.getElementById("btn-run-daily").addEventListener("click", async () => {
  const res = await api("/api/scheduler/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt_version: selectedPromptVersion() }),
  });
  await refreshDashboard();
  const firstActive = (res.started_calls || []).find((c) => c.status === "active");
  if (firstActive) {
    renderActiveCall(firstActive);
    const t0 = firstActive.transcript?.[0];
    if (t0) playAgentAudio(t0.audio_url, t0.text);
  } else {
    alert("شماره eligible دیگری برای تماس امروز باقی نمانده است.");
  }
});

document.getElementById("add-phone-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/phones", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        number: document.getElementById("new-phone-number").value,
        label: document.getElementById("new-phone-label").value,
        flag: document.getElementById("new-phone-flag").value,
      }),
    });
    e.target.reset();
    await refreshDashboard();
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById("btn-record-mic").addEventListener("click", async () => {
  const btn = document.getElementById("btn-record-mic");
  if (mediaRecorder && mediaRecorder.state === "recording") {
    mediaRecorder.stop();
    btn.textContent = "در حال پردازش گفتار...";
    btn.disabled = true;
    return;
  }
  try {
    activeStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    recordedChunks = [];
    const mime = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "";
    mediaRecorder = mime ? new MediaRecorder(activeStream, { mimeType: mime }) : new MediaRecorder(activeStream);
    mediaRecorder.ondataavailable = (ev) => {
      if (ev.data.size > 0) recordedChunks.push(ev.data);
    };
    mediaRecorder.onstop = async () => {
      activeStream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(recordedChunks, { type: mediaRecorder.mimeType || "audio/webm" });
      try {
        await sendAudioBlob(blob, "mic_turn.webm");
      } catch (err) {
        alert(`خطای پردازش صوت: ${err.message}`);
      } finally {
        btn.textContent = "🎙️ ضبط صدا با میکروفون (شروع)";
      }
    };
    mediaRecorder.start();
    btn.textContent = "⏹️ توقف ضبط و ارسال نوبت";
  } catch (err) {
    alert(`دسترسی به میکروفون برقرار نشد: ${err.message}`);
  }
});

document.getElementById("audio-file-input").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  try {
    await sendAudioBlob(file, file.name);
  } catch (err) {
    alert(`خطای فایل صوتی: ${err.message}`);
  } finally {
    e.target.value = "";
  }
});

document.getElementById("text-turn-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!activeCallId) return;
  const input = document.getElementById("text-turn-input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  const trace = await api(`/api/calls/${activeCallId}/text-turn`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  await refreshDashboard();
  renderActiveCall(trace);
  const last = trace.transcript?.[trace.transcript.length - 1];
  if (last && last.speaker === "agent") playAgentAudio(last.audio_url, last.text);
});

document.getElementById("btn-end-call").addEventListener("click", async () => {
  if (!activeCallId) return;
  const trace = await api(`/api/calls/${activeCallId}/end`, { method: "POST" });
  await refreshDashboard();
  renderActiveCall(trace);
});

document.getElementById("btn-run-evals").addEventListener("click", async () => {
  const btn = document.getElementById("btn-run-evals");
  btn.disabled = true;
  btn.textContent = "⏳ در حال اجرای خودکار ۴ کیس ارزیابی...";
  try {
    const report = await api("/api/evals/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt_version: selectedPromptVersion(),
        synthesize_agent_replies: false,
      }),
    });
    selectedEvalGroupId = report.run_group_id;
    await refreshDashboard();
  } catch (err) {
    alert(`خطا در اجرای Eval: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "▶ اجرای تست‌های ۴گانه";
  }
});

document.getElementById("btn-export-markdown").addEventListener("click", async () => {
  if (!selectedEvalGroupId) return;
  const md = await api(`/api/evals/export/${selectedEvalGroupId}`);
  const box = document.getElementById("markdown-export-box");
  box.style.display = "block";
  box.textContent = md;
});

document.getElementById("global-prompt-select").addEventListener("change", async (e) => {
  const data = await api(`/api/prompts/${e.target.value}`);
  const editor = document.getElementById("prompt-editor");
  editor.value = data.content;
  delete editor.dataset.dirty;
});

document.getElementById("prompt-editor").addEventListener("input", (e) => {
  e.target.dataset.dirty = "1";
});

document.getElementById("prompt-save-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const res = await api("/api/prompts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        version: document.getElementById("prompt-new-version").value.trim(),
        notes: document.getElementById("prompt-notes").value.trim(),
        content: document.getElementById("prompt-editor").value,
        run_evals: document.getElementById("prompt-auto-eval").checked,
      }),
    });
    delete document.getElementById("prompt-editor").dataset.dirty;
    if (res.eval_report) selectedEvalGroupId = res.eval_report.run_group_id;
    await refreshDashboard();
    alert(`نسخه ${res.changelog_entry.version} ذخیره شد.`);
  } catch (err) {
    alert(`خطا در ذخیره پرامپت: ${err.message}`);
  }
});

document.getElementById("fb-field").addEventListener("change", updateFeedbackOriginalValue);

document.getElementById("feedback-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const callId = document.getElementById("fb-call-id").value;
  try {
    await api("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      call_id: callId,
      prompt_version: document.getElementById("fb-prompt-version").value,
      field_name: document.getElementById("fb-field").value,
      original_value: document.getElementById("fb-original").value,
      corrected_value: document.getElementById("fb-corrected").value,
      notes: document.getElementById("fb-notes").value,
    }),
  });
    document.getElementById("fb-corrected").value = "";
    document.getElementById("fb-notes").value = "";
    await refreshDashboard();
    renderFeedbackList(callId);
  } catch (err) {
    alert(`خطا در ثبت بازخورد: ${err.message}`);
  }
});


function setupPersianValidation() {
  document.querySelectorAll("input[required], textarea[required], select[required]").forEach((el) => {
    el.addEventListener("invalid", () => {
      el.setCustomValidity("لطفاً این بخش را تکمیل کنید.");
    });
    el.addEventListener("input", () => {
      el.setCustomValidity("");
    });
  });
}
setupPersianValidation();

loadHealth();
refreshDashboard();
