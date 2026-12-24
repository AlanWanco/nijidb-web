import { VALID_STAFF_TABS, isStaffDrawerChange, staffDrawerKeys, staffTabPath } from "./tabs";

export function mountStaffApp({
  appEl,
  drawerBackdropEl,
  drawerEyebrowEl,
  drawerTitleEl,
  drawerBodyEl,
  drawerCloseEl,
  router,
  route,
  onMissingCount,
}) {
    const VALID_TABS = VALID_STAFF_TABS;
    const state = {
      tab: "overview",
      overview: null,
      canEdit: false,
      peopleQuery: "",
      peopleScope: "all",
      peopleSeries: "",
      peopleRole: "",
      peopleAffiliation: "",
      peopleSort: "default",
      peoplePage: 1,
      peoplePlanningOnly: false,
      peopleFacets: null,
      personDetail: null,
      personFilter: { db: "all", series: "", role: "", sort: "asc", groupByYear: true, showAllRoles: false },
      drawer: null,
      historySeries: 'nijigasaki',
      matrixSeries: "",
      coreSeries: "",
      coreScope: "all",
      coreTier: "0",
      coreStatus: "",
      coreSort: "score",
      corePage: 1,
      animeSeries: "",
      animeType: "",
      animeQ: "",
      liveView: "releases",
      liveSort: "event",
      liveSeries: "",
      liveStatus: "",
      liveQ: "",
      cdSeries: "",
      cdYear: "",
      cdQ: "",
      cdPage: 1,
      missingDb: "all",
      missingSeries: "",
      missingStatus: "",
      missingQ: "",
    };
    let isApplyingHash = false;
    let isUnmounted = false;

    const elMap = {
      app: appEl,
      drawerBackdrop: drawerBackdropEl,
      drawerEyebrow: drawerEyebrowEl,
      drawerTitle: drawerTitleEl,
      drawerBody: drawerBodyEl,
      drawerClose: drawerCloseEl,
    };
    const $ = (id) => {
      if (id in elMap) return elMap[id];
      const escaped = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(id) : id;
      return appEl.querySelector(`#${escaped}`) || drawerBodyEl.querySelector(`#${escaped}`) || document.getElementById(id);
    };
    const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
    function fmtEventRange(start, end) {
      if (!start) return "—";
      if (!end || end === start) return start;
      if (start.slice(0, 4) === end.slice(0, 4)) return `${start} ~ ${end.slice(5)}`;
      return `${start} ~ ${end}`;
    }

    function seriesOptionsHtml(selected, includeRef = false) {
      const cat = state.overview?.series_catalog || [];
      let html = `<option value="">全部企划 / 系列</option>`;
      html += cat.map(s => `<option value="${esc(s.key)}" ${selected === s.key ? "selected" : ""}>${esc(s.label)}</option>`).join("");
      if (includeRef) {
        html += `<option value="参考作品（サンライズ）" ${selected === "参考作品（サンライズ）" ? "selected" : ""}>参考作品（サンライズ）</option>`;
      }
      return html;
    }

    function seriesMeta(part) {
      const p = String(part || "").trim();
      if (!p) return null;
      if (p === "ラブライブ！" || p === "muse") return { key: "muse", label: "μ's", full: p };
      if (p.includes("サンシャイン") || p === "aqours") return { key: "aqours", label: "Aqours", full: p };
      if (p.includes("虹ヶ咲") || p === "nijigasaki") return { key: "nijigasaki", label: "虹ヶ咲", full: p };
      if (p.includes("スーパースター") || p.includes("Liella") || p === "liella") return { key: "liella", label: "Liella!", full: p };
      if (p.includes("蓮ノ空") || p === "hasunosora") return { key: "hasunosora", label: "蓮ノ空", full: p };
      if (p.includes("イキヅライブ") || p.includes("BLUEBIRD") || p === "bluebird") return { key: "bluebird", label: "BLUEBIRD", full: p };
      if (p.includes("ヨハネ") || p === "yohane") return { key: "yohane", label: "幻日のヨハネ", full: p };
      if (p.includes("ミュージカル") || p === "musical") return { key: "musical", label: "ミュージカル", full: p };
      if (p.includes("LoveLive! Series") || p === "series_all") return { key: "series_all", label: "LoveLive! Series", full: p };
      if (p.includes("参考作品")) return { key: "ref", label: "参考作品", full: p };
      return { key: "ref", label: p, full: p };
    }

    function seriesBadgesHtml(rawSeries) {
      const raw = String(rawSeries || "").trim();
      if (!raw) return `<span class="mono">—</span>`;
      const parts = raw.split(/\s*\/\s*/).map(seriesMeta).filter(Boolean);
      if (!parts.length) return `<span class="mono">—</span>`;
      return `<span class="series-pills">${parts.map(m =>
        `<span class="s-pill s-${m.key}" title="${esc(m.full)}">${esc(m.label)}</span>`
      ).join("")}</span>`;
    }

    window.copyCode = (text, btn) => {
      const done = () => {
        if (!btn) return;
        const orig = btn.dataset.origLabel || btn.textContent;
        btn.dataset.origLabel = orig;
        btn.textContent = "已复制";
        clearTimeout(btn._copyTimer);
        btn._copyTimer = setTimeout(() => { btn.textContent = orig; }, 1200);
      };
      const fallbackCopy = () => {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        done();
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done).catch(fallbackCopy);
      } else {
        fallbackCopy();
      }
    };

    function panUrlWithPwd(l) {
      const base = String(l.url || "").trim();
      const pwd = String(l.pwd || "").trim();
      if (!base || !pwd || /[?&]pwd=/i.test(base)) return base;
      const sep = base.includes("?") ? "&" : "?";
      return `${base}${sep}pwd=${encodeURIComponent(pwd)}`;
    }

    function panLinksHtml(links) {
      if (!links || !links.length) return `<span class="mono">—</span>`;
      return links.map(l => {
        const fullUrl = panUrlWithPwd(l);
        return `
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:2px 0">
            <button type="button" class="pill" style="padding:3px 9px;font-size:11px" title="点击复制：${esc(fullUrl)}" onclick="event.stopPropagation(); copyCode('${esc(fullUrl)}', this)">复制 ${esc(l.label || "网盘")}${l.pwd ? ` (${esc(l.pwd)})` : ""}</button>
            <span class="badge ${l.flags.includes("BD") ? "b-ok" : "b-muted"}" style="font-size:10px">${esc(l.flags)}</span>
          </div>
        `;
      }).join("");
    }

    async function api(url) {
      const target = url.startsWith("/api/") && !url.startsWith("/api/staff/")
        ? `/api/staff${url.slice(4)}`
        : url;
      const r = await fetch(target, { credentials: "same-origin" });
      if (!r.ok) {
        const errBody = await r.json().catch(() => ({}));
        throw new Error(errBody.detail || errBody.error || `HTTP ${r.status}`);
      }
      return r.json();
    }

    function buildRouteLocation() {
      const query = {};
      if (state.tab === "people") {
        if (state.peopleQuery) query.q = state.peopleQuery;
        if (state.peopleScope && state.peopleScope !== "all") query.scope = state.peopleScope;
        if (state.peopleSeries) query.series = state.peopleSeries;
        if (state.peopleRole) query.role = state.peopleRole;
        if (state.peopleAffiliation) query.aff = state.peopleAffiliation;
        if (state.peopleSort && state.peopleSort !== "default") query.sort = state.peopleSort;
        if (state.peoplePlanningOnly) query.planning = "1";
        if (state.peoplePage > 1) query.page = String(state.peoplePage);
      } else if (state.tab === "leadership") {
        if (state.historySeries && state.historySeries !== "nijigasaki") query.series = state.historySeries;
      } else if (state.tab === "matrix" && state.matrixSeries) {
        query.series = state.matrixSeries;
      } else if (state.tab === "core") {
        if (state.coreSeries) query.series = state.coreSeries;
        if (state.coreScope && state.coreScope !== "all") query.scope = state.coreScope;
        if (state.coreTier && state.coreTier !== "0") query.tier = state.coreTier;
        if (state.coreStatus) query.status = state.coreStatus;
        if (state.coreSort && state.coreSort !== "score") query.sort = state.coreSort;
        if (state.corePage > 1) query.page = String(state.corePage);
      } else if (state.tab === "anime" && state.animeSeries) {
        query.series = state.animeSeries;
      } else if (state.tab === "live" && state.liveSeries) {
        query.series = state.liveSeries;
      } else if (state.tab === "cd") {
        if (state.cdSeries) query.series = state.cdSeries;
        if (state.cdPage > 1) query.page = String(state.cdPage);
      } else if (state.tab === "missing" && state.missingSeries) {
        query.series = state.missingSeries;
      }
      if (state.drawer && state.drawer.type && state.drawer.id !== undefined && state.drawer.id !== "") {
        query[state.drawer.type] = String(state.drawer.id);
      }
      return { path: staffTabPath(state.tab), query };
    }

    function syncHash(replace = false) {
      if (isApplyingHash || isUnmounted) return;
      const next = buildRouteLocation();
      const resolved = router.resolve(next);
      if (resolved.fullPath === router.currentRoute.value.fullPath) return;
      if (replace) {
        router.replace(next).catch(() => {});
      } else {
        router.push(next).catch(() => {});
      }
    }

    function syncDrawer() {
      const { path, query } = router.currentRoute.value;
      const next = { ...query };
      for (const key of staffDrawerKeys) delete next[key];
      if (state.drawer) next[state.drawer.type] = String(state.drawer.id);
      router.push({ path, query: next });
    }

    function applyDrawer(query) {
      const type = staffDrawerKeys.find(key => query[key]);
      if (!type) return closeDrawer(false);
      const raw = query[type];
      const id = Array.isArray(raw) ? raw[0] : raw;
      if (state.drawer?.type === type && String(state.drawer.id) === id) return;
      const open = { person: openPerson, anime: openAnime, live: openLive, cd: openCD };
      return open[type](type === "person" ? id : Number(id), { fromHash: true });
    }

    async function applyRoute(currentRoute) {
      if (isUnmounted) return;
      isApplyingHash = true;
      try {
        const rawTab = String(currentRoute?.params?.tab || "overview");
        const tab = VALID_TABS.has(rawTab) ? rawTab : "overview";
        const q = currentRoute?.query || {};
        const getParam = (k) => {
          const v = q[k];
          return Array.isArray(v) ? (v[0] || "") : (v == null ? "" : String(v));
        };
        const hasParam = (k) => Object.prototype.hasOwnProperty.call(q, k);
        state.tab = tab;
        if (tab === "people") {
          state.peopleQuery = getParam("q");
          state.peopleScope = getParam("scope") || "all";
          state.peopleSeries = getParam("series");
          state.peopleRole = getParam("role");
          state.peopleAffiliation = getParam("aff");
          state.peopleSort = getParam("sort") || "default";
          state.peoplePlanningOnly = getParam("planning") === "1";
          state.peoplePage = Math.max(1, parseInt(getParam("page") || "1", 10) || 1);
        } else if (tab === "leadership") {
          state.historySeries = getParam("series") || "nijigasaki";
        } else if (tab === "matrix") {
          state.matrixSeries = hasParam("series") ? getParam("series") : "";
        } else if (tab === "core") {
          state.coreSeries = getParam("series");
          state.coreScope = getParam("scope") || "all";
          state.coreTier = getParam("tier") || "0";
          state.coreStatus = getParam("status");
          state.coreSort = getParam("sort") || "score";
          state.corePage = Math.max(1, parseInt(getParam("page") || "1", 10) || 1);
        } else if (tab === "anime") {
          state.animeSeries = hasParam("series") ? getParam("series") : "";
        } else if (tab === "live") {
          state.liveSeries = hasParam("series") ? getParam("series") : "";
        } else if (tab === "cd") {
          state.cdSeries = hasParam("series") ? getParam("series") : "";
          state.cdPage = hasParam("page") ? Math.max(1, parseInt(getParam("page") || "1", 10) || 1) : 1;
        } else if (tab === "missing") {
          state.missingSeries = hasParam("series") ? getParam("series") : "";
        }

        await render();
        if (isUnmounted) return;

        applyDrawer(q);
      } finally {
        isApplyingHash = false;
      }
    }

    window.switchTab = (tab, opts = {}) => {
      state.tab = tab;
      if (!opts.keepDrawer) {
        state.drawer = null;
        $("drawerBackdrop").classList.remove("open");
        document.body.style.overflow = "";
      }
      syncHash(Boolean(opts.replace));
      render();
    };

    function openDrawer(eyebrow, title, html) {
      $("drawerEyebrow").textContent = eyebrow;
      $("drawerTitle").textContent = title;
      $("drawerBody").innerHTML = html;
      $("drawerBackdrop").classList.add("open");
      document.body.style.overflow = "hidden";
    }
    function closeDrawer(shouldSync = true) {
      $("drawerBackdrop").classList.remove("open");
      document.body.style.overflow = "";
      if (state.drawer) {
        state.drawer = null;
        if (shouldSync) syncDrawer();
      }
    }
    $("drawerClose").onclick = () => closeDrawer(true);
    $("drawerBackdrop").onclick = (e) => { if (e.target === $("drawerBackdrop")) closeDrawer(true); };
    const handleEscKeydown = (e) => {
      if (e.key === "Escape") {
        if (document.activeElement && document.activeElement.closest(".note-editor")) return;
        closeDrawer(true);
      }
    };
    document.addEventListener("keydown", handleEscKeydown);

    function labelButton(value) {
      if (!state.canEdit) {
        return value ? `<span class="person-label-badge">${esc(value)}</span>` : "";
      }
      return `<button type="button" data-label class="${value ? '' : 'is-empty'}" title="编辑出身／定位" onclick="startNoteEdit(this.parentElement)">${esc(value || '+ 出身／定位')}</button>`;
    }

    function personLabelHtml(p) {
      const value = p.label || '';
      if (!state.canEdit && !value) return "";
      return `<div class="person-label" data-target="person_label" data-mode="label" data-id="${esc(p.key)}" data-note="${esc(value)}" onclick="event.stopPropagation()">${labelButton(value)}</div>`;
    }

    function editableNoteHtml(target, id, note, mode = "cell") {
      const val = String(note || "");
      const empty = !val.trim();
      if (!state.canEdit) {
        if (empty) return mode === "drawer" ? "" : `<span class="mono">—</span>`;
        if (mode === "drawer") {
          return `
            <div class="note-drawer-box">
              <div class="note-drawer-label"><span>备注</span></div>
              <div class="note-display readonly">${esc(val)}</div>
            </div>
          `;
        }
        return `<div class="note-cell"><div class="note-display readonly">${esc(val)}</div></div>`;
      }
      const text = empty ? (mode === "drawer" ? "暂无备注，点击添加…" : "点击添加备注…") : val;
      if (mode === "drawer") {
        return `
          <div class="note-drawer-box" data-note-host="1" data-target="${esc(target)}" data-id="${esc(id)}" data-mode="drawer" data-note="${esc(val)}">
            <div class="note-drawer-label"><span>备注</span><span class="note-hint">点击编辑</span></div>
            <div class="note-display ${empty ? "is-empty" : ""}" onclick="startNoteEdit(this.parentElement)">${esc(text)}</div>
          </div>
        `;
      }
      return `
        <div class="note-cell" data-note-host="1" data-target="${esc(target)}" data-id="${esc(id)}" data-mode="cell" data-note="${esc(val)}" onclick="event.stopPropagation()">
          <div class="note-display ${empty ? "is-empty" : ""}" title="点击编辑备注" onclick="startNoteEdit(this.parentElement)">${esc(text)}</div>
        </div>
      `;
    }

    function renderNoteReadView(host, val, savedFlash = false) {
      const mode = host.dataset.mode || "cell";
      const empty = !val.trim();
      const text = empty ? (mode === "drawer" ? "暂无备注，点击添加…" : "点击添加备注…") : val;
      host.dataset.note = val;
      if (mode === "label") {
        host.innerHTML = labelButton(val);
        return;
      }
      if (mode === "drawer") {
        host.innerHTML = `
          <div class="note-drawer-label"><span>备注</span>${savedFlash ? `<span class="note-saved">已保存</span>` : `<span class="note-hint">点击编辑</span>`}</div>
          <div class="note-display ${empty ? "is-empty" : ""}" onclick="startNoteEdit(this.parentElement)">${esc(text)}</div>
        `;
      } else {
        host.innerHTML = `
          <div class="note-display ${empty ? "is-empty" : ""}" title="点击编辑备注" onclick="startNoteEdit(this.parentElement)">${esc(text)}</div>
          ${savedFlash ? `<div class="note-saved" style="margin-top:2px">已保存</div>` : ""}
        `;
      }
      if (savedFlash) {
        clearTimeout(host._savedTimer);
        host._savedTimer = setTimeout(() => {
          if (!host.querySelector(".note-editor")) renderNoteReadView(host, host.dataset.note || "", false);
        }, 1600);
      }
    }

    window.startNoteEdit = (host) => {
      if (!state.canEdit || !host || host.querySelector(".note-editor")) return;
      const cur = host.dataset.note || "";
      const mode = host.dataset.mode || "cell";
      host.innerHTML = `
        ${mode === "drawer" ? `<div class="note-drawer-label"><span>备注</span><span class="note-hint">Enter 保存 · Shift+Enter 换行 · Esc 取消</span></div>` : ""}
        <div class="note-editor" onclick="event.stopPropagation()">
          ${mode === 'label' ? `
            <input class="input-box" aria-label="出身／定位" maxlength="32" placeholder="选择或输入出身／定位" autocomplete="off">
            <div class="label-options" role="group" aria-label="常用定位">
              ${['声优事务所', 'BNML', 'BNFW', '角川', '武士道'].map(label => `<button type="button" class="note-btn">${label}</button>`).join('')}
            </div>` : `<textarea class="note-textarea" rows="${mode === "drawer" ? 3 : 2}" placeholder="输入备注..."></textarea>`}
          <div class="note-actions">
            <button type="button" class="note-btn primary" data-act="save">保存</button>
            <button type="button" class="note-btn" data-act="cancel">取消</button>
            <span class="note-err" data-role="err"></span>
          </div>
        </div>
      `;
      const ta = host.querySelector("textarea, input");
      const saveBtn = host.querySelector('[data-act="save"]');
      const cancelBtn = host.querySelector('[data-act="cancel"]');
      const errEl = host.querySelector('[data-role="err"]');
      ta.value = cur;
      if (mode === 'label') {
        const options = host.querySelectorAll('.label-options button');
        const syncOptions = () => {
          for (const option of options) option.setAttribute('aria-pressed', String(option.textContent === ta.value.trim()));
        };
        for (const option of options) {
          option.onclick = () => {
            ta.value = option.textContent;
            syncOptions();
            save();
          };
        }
        ta.addEventListener('input', syncOptions);
        syncOptions();
      }
      ta.focus();
      ta.setSelectionRange(ta.value.length, ta.value.length);

      const cancel = () => renderNoteReadView(host, cur, false);
      const save = async () => {
        const nextVal = ta.value.trim();
        if (nextVal === cur.trim()) {
          renderNoteReadView(host, nextVal, false);
          return;
        }
        const controls = host.querySelectorAll('input, textarea, button');
        for (const control of controls) control.disabled = true;
        errEl.textContent = "";
        try {
          const r = await fetch("/api/staff/note", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target: host.dataset.target, id: host.dataset.id, note: nextVal }),
          });
          const data = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
          if (mode === 'label') {
            const key = host.dataset.id;
            const person = state.personDetail?.person;
            if (person?.key === key) person.label = data.note;
            for (const el of document.querySelectorAll('.person-label')) {
              if (el !== host && el.dataset.id === key) renderNoteReadView(el, data.note);
            }
          }
          renderNoteReadView(host, data.note ?? nextVal, true);
        } catch (err) {
          for (const control of controls) control.disabled = false;
          errEl.textContent = `保存失败: ${err.message}`;
        }
      };

      saveBtn.onclick = save;
      cancelBtn.onclick = cancel;
      host.querySelector('.note-editor').addEventListener("keydown", (e) => {
        if (e.isComposing) return;
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          cancel();
        } else if (e.target === ta && e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          save();
        }
      });
    };

    async function render() {
      tableLayout.disconnect();
      const app = $("app");
      if (!state.overview) {
        app.innerHTML = `<div class="empty">正在加载三库索引...</div>`;
        try {
          state.overview = await api("/api/overview");
        } catch (err) {
          app.innerHTML = `<div class="empty">Staff 数据库加载失败：${esc(err.message)}</div>`;
          return;
        }
        if (state.overview.missing && typeof onMissingCount === "function") {
          onMissingCount(state.overview.missing.total);
        }
      }
      if (state.tab === "overview") return renderOverview();
      if (state.tab === "people") return renderPeople();
      if (state.tab === 'leadership') return renderLeadership();
      if (state.tab === "matrix") return renderMatrix();
      if (state.tab === "core") return renderCoreHeatmap();
      if (state.tab === "anime") return renderAnime();
      if (state.tab === "live") return renderLive();
      if (state.tab === "cd") return renderCD();
      if (state.tab === "missing") return renderMissing();
    }

    function pct(part, total) {
      if (!total) return 0;
      return Math.round((Number(part || 0) / Number(total)) * 100);
    }

    window.jumpSeries = (tab, seriesKey) => {
      if (tab === "anime") state.animeSeries = seriesKey;
      else if (tab === "live") { state.liveSeries = seriesKey; state.liveView = "releases"; }
      else if (tab === "cd") { state.cdSeries = seriesKey; state.cdPage = 1; }
      else if (tab === "people") { state.peopleSeries = seriesKey; state.peoplePage = 1; }
      else if (tab === "missing") { state.missingSeries = seriesKey; state.missingDb = "all"; }
      else if (tab === "matrix") state.matrixSeries = seriesKey;
      else if (tab === "core") { state.coreSeries = seriesKey; state.coreStatus = ""; state.corePage = 1; }
      switchTab(tab);
    };

    function renderOverview() {
      const o = state.overview;
      const cov = o.live.coverage || {};
      const animePct = pct(o.anime.covered_works ?? o.anime.works, o.anime.works);
      const livePct = pct(o.live.covered_total ?? (cov.complete || 0), o.live.effective_total || o.live.llfans_total);
      const cdPct = pct(o.cd.released_std_covered ?? 0, o.cd.released_std_total || o.cd.llfans_cds);
      const rec = o.recent || { live: [], anime: [], cd: [] };

      $("app").innerHTML = `
        <section class="hero staff-hero" id="staffHero">
          <div class="staff-hero-grid" aria-hidden="true"></div>
          <div class="hero-topline staff-hero-fade">
            <p class="eyebrow"><span class="eyebrow-dot"></span>LOVE LIVE! STAFF ARCHIVE / 3-DB INDEX</p>
            <span class="hero-stamp">ANIME · LIVE · CD<br><strong>UNIFIED INDEX</strong></span>
          </div>
          <div class="staff-hero-content staff-hero-fade">
            <h1>Staff 档案<span class="title-mark" aria-hidden="true"></span></h1>
            <p class="hero-description">企划层 · 动画 · Live BD · CD 三库联合索引。<br><span>对齐 LL-Fans、KeyFrame Staff List、seesaawiki 与 VGMdb，已建立跨库异体字统一人物索引（共 ${o.unified_people.toLocaleString()} 人）。</span></p>
            <form class="search" onsubmit="event.preventDefault(); state.peopleQuery = this.q.value.trim(); state.peoplePage = 1; switchTab('people');">
              <svg class="search-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.5"></circle><path d="m16 16 4.5 4.5"></path></svg>
              <input name="q" placeholder="搜索人名（如 鈴木瑞樹、若林悠紀、槙本裕紀…）" aria-label="搜索人名" value="${esc(state.peopleQuery)}" />
              <button type="submit"><span>跨库搜索</span><span aria-hidden="true">↗</span></button>
            </form>
          </div>
          <div class="staff-hero-art" aria-hidden="true">
            <span class="staff-hero-art-code">NO. 05<br><b>${o.unified_people.toLocaleString()} PEOPLE</b></span>
            <span class="staff-hero-ring staff-hero-ring-outer"></span>
            <span class="staff-hero-ring staff-hero-ring-middle"></span>
            <span class="staff-hero-ring staff-hero-ring-inner"></span>
            <span class="staff-hero-axis staff-hero-axis-h"></span>
            <span class="staff-hero-axis staff-hero-axis-v"></span>
            <span class="staff-hero-block staff-hero-block-main"></span>
            <span class="staff-hero-block staff-hero-block-small"></span>
            <span class="staff-hero-dot staff-hero-dot-main"></span>
            <span class="staff-hero-dot staff-hero-dot-small"></span>
            <span class="staff-hero-focus"></span>
            <span class="staff-hero-scan"></span>
          </div>
          <div class="staff-hero-scroll staff-hero-fade">
            <span aria-hidden="true">SCROLL / INDEX</span><i aria-hidden="true"></i>
          </div>
        </section>

        <section class="stat-grid">
          <div class="card stat-card" onclick="switchTab('anime')">
            <div class="stat-label"><span>ll-anime-staff.db</span><span class="badge b-anime">动画</span></div>
            <div class="stat-num">${o.anime.works} 部</div>
            <div class="stat-meta">企划层 ${o.anime.credits.toLocaleString()} 条 · KSL 逐集 ${(o.anime.ksl_staff || 0).toLocaleString()} 条（${o.anime.ksl_menus || 0} 分集）</div>
            <div class="stat-progress" title="企划层 + KSL 双覆盖率">
              <div class="stat-progress-track"><div class="stat-progress-fill" style="width:${animePct}%"></div></div>
              <span class="stat-progress-pct">${animePct}%</span>
            </div>
          </div>
          <div class="card stat-card" onclick="switchTab('live')">
            <div class="stat-label"><span>ll-live-staff.db</span><span class="badge b-live">Live BD</span></div>
            <div class="stat-num">${o.live.releases} 场</div>
            <div class="stat-meta">${o.live.credits.toLocaleString()} 条企划层 · 完整 ${cov.complete || 0} · 复制占位 ${cov.copied || 0} · 待补 ${o.missing.live}</div>
            <div class="stat-progress" title="有效场次覆盖率（完整+复制占位 / 含蓝鸟WEB）">
              <div class="stat-progress-track"><div class="stat-progress-fill is-live" style="width:${livePct}%"></div></div>
              <span class="stat-progress-pct">${livePct}%</span>
            </div>
          </div>
          <div class="card stat-card" onclick="switchTab('cd')">
            <div class="stat-label"><span>ll-cd-staff.db</span><span class="badge b-cd">CD / VGMdb</span></div>
            <div class="stat-num">${o.cd.llfans_cds} 张</div>
            <div class="stat-meta">VGMdb ${o.cd.albums} 张 · 规范化 Staff ${o.cd.credits.toLocaleString()} 条 · 已发售常规 CD 缺 ${o.missing.cd}</div>
            <div class="stat-progress" title="已发售常规 CD 演职员覆盖率">
              <div class="stat-progress-track"><div class="stat-progress-fill is-cd" style="width:${cdPct}%"></div></div>
              <span class="stat-progress-pct">${cdPct}%</span>
            </div>
          </div>
          <div class="card stat-card" onclick="switchTab('missing')">
            <div class="stat-label"><span>三库待补清单</span><span class="badge b-warn">待补缺口</span></div>
            <div class="stat-num">${o.missing.total} 条</div>
            <div class="stat-meta">Live BD 缺口 ${o.missing.live} 场（附网盘）· CD 缺口 ${o.missing.cd} 张 · 动画缺 KSL ${o.missing.anime} 部</div>
          </div>
        </section>

        <section style="margin-bottom:20px">
          <div class="section-title" style="margin-top:0">
            <span>各企划三库覆盖</span>
            <span class="mono">点击数字直达对应筛选</span>
          </div>
          <div class="table-wrap">
            <table class="series-table">
              <thead>
                <tr>
                  <th>企划</th>
                  <th class="num">动画</th>
                  <th class="num">Live BD</th>
                  <th class="num">CD</th>
                  <th class="num">人物</th>
                  <th class="num">待补缺口</th>
                </tr>
              </thead>
              <tbody>
                ${(o.series_progress || []).map(s => {
                  const totalMiss = (s.live_missing || 0) + (s.cd_missing || 0) + (s.anime_missing || 0);
                  return `
                    <tr>
                      <td>
                        <span class="series-name s-${esc(s.key)}">
                          <span class="series-dot"></span>
                          <span>${esc(s.label)}</span>
                        </span>
                      </td>
                      <td class="num"><button class="cell-link${s.anime_works ? "" : " is-zero"}" onclick="jumpSeries('anime','${esc(s.key)}')">${s.anime_works}</button></td>
                      <td class="num"><button class="cell-link${s.live_covered ? "" : " is-zero"}" onclick="jumpSeries('live','${esc(s.key)}')">${s.live_covered} / ${s.live_total}</button></td>
                      <td class="num"><button class="cell-link${s.cd_total ? "" : " is-zero"}" onclick="jumpSeries('cd','${esc(s.key)}')">${s.cd_total}</button></td>
                      <td class="num"><button class="cell-link${s.people_count ? "" : " is-zero"}" onclick="jumpSeries('people','${esc(s.key)}')">${s.people_count}</button></td>
                      <td class="num">${totalMiss > 0
                        ? `<button class="cell-link is-warn" onclick="jumpSeries('missing','${esc(s.key)}')">${totalMiss}</button>`
                        : `<span class="cell-dim">—</span>`}</td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
          </div>
        </section>

        <section class="recent-grid">
          <div class="card">
            <div class="section-title" style="margin-top:0">
              <span>最新完整 Live BD</span>
              <button class="pill" onclick="switchTab('live')">全部 →</button>
            </div>
            <div class="recent-list">
              ${rec.live.map(r => `
                <div class="recent-row" onclick="openLive(${r.id})">
                  <span class="recent-title" title="${esc(r.title)}">${esc(r.title)}</span>
                  <span class="mono">${esc(r.release_date || r.event_date_start || "—")} · ${r.credit_count}条</span>
                </div>
              `).join("")}
            </div>
          </div>
          <div class="card">
            <div class="section-title" style="margin-top:0">
              <span>最新动画作品</span>
              <button class="pill" onclick="switchTab('anime')">全部 →</button>
            </div>
            <div class="recent-list">
              ${rec.anime.map(w => `
                <div class="recent-row" onclick="openAnime(${w.id})">
                  <span class="recent-title" title="${esc(w.title)}">${esc(w.title)}</span>
                  <span class="mono">${esc(w.release_date || "—")} · ${w.credit_count}条</span>
                </div>
              `).join("")}
            </div>
          </div>
          <div class="card">
            <div class="section-title" style="margin-top:0">
              <span>最新已入库 CD</span>
              <button class="pill" onclick="switchTab('cd')">全部 →</button>
            </div>
            <div class="recent-list">
              ${rec.cd.map(c => `
                <div class="recent-row" onclick="openCD(${c.album_id})">
                  <span class="recent-title" title="${esc(c.title)}">${esc(c.title)}</span>
                  <span class="mono">${esc(c.release_date || "—")} · ${c.credit_count}条</span>
                </div>
              `).join("")}
            </div>
          </div>
        </section>

        <section class="card">
          <div class="section-title" style="margin-top:0">
            <span>跨库核心企划人物（动画 × Live BD 双栖）</span>
            <button class="pill" onclick="state.peopleScope='cross'; state.peoplePlanningOnly=true; state.peoplePage=1; switchTab('people')">查看全部跨库人物 →</button>
          </div>
          <div class="people-grid">
            ${o.featured_people.map(p => personCardHtml(p)).join("")}
          </div>
        </section>

        <footer class="footer-note">
          <span>数据源：Obsidian 笔记 / seesaawiki / KeyFrame Staff List (keyframe-staff-list.com) / LL-Fans (ll-fans.jp) / VGMdb</span>
          <span>Love Live! Staff Archive</span>
        </footer>
      `;
      bindStaffHeroInteractions();
    }

    let heroScrollFrame = 0;
    function updateStaffHeroScroll() {
      heroScrollFrame = 0;
      const hero = appEl.querySelector(".staff-hero");
      if (!hero) return;
      const fadeDistance = Math.max(hero.offsetHeight * 0.72, window.innerHeight * 0.65);
      const progress = Math.min(1, Math.max(0, window.scrollY / fadeDistance));
      hero.style.setProperty("--staff-hero-copy-opacity", String(1 - progress));
      hero.style.setProperty("--staff-hero-art-opacity", String(1 - progress * 0.82));
      hero.style.setProperty("--staff-hero-grid-opacity", String(0.56 - progress * 0.45));
      hero.style.setProperty("--staff-hero-copy-shift", `${progress * -28}px`);
      hero.style.setProperty("--staff-hero-art-shift", `${progress * 18}px`);
    }
    function scheduleStaffHeroScroll() {
      if (heroScrollFrame) return;
      heroScrollFrame = requestAnimationFrame(updateStaffHeroScroll);
    }
    function bindStaffHeroInteractions() {
      const hero = appEl.querySelector(".staff-hero");
      if (!hero) return;
      hero.addEventListener("pointermove", (event) => {
        if (event.pointerType && event.pointerType !== "mouse") return;
        const bounds = hero.getBoundingClientRect();
        const x = (event.clientX - bounds.left) / bounds.width - 0.5;
        const y = (event.clientY - bounds.top) / bounds.height - 0.5;
        const intensity = Math.min(1, Math.hypot(x, y) * 1.4);
        hero.style.setProperty("--staff-hero-pointer-x", `${x * 24}px`);
        hero.style.setProperty("--staff-hero-pointer-y", `${y * 18}px`);
        hero.style.setProperty("--staff-hero-focus-x", `${x * 46}px`);
        hero.style.setProperty("--staff-hero-focus-y", `${y * 34}px`);
        hero.style.setProperty("--staff-hero-focus-scale", String(1 + intensity * 0.1));
      });
      hero.addEventListener("pointerleave", () => {
        hero.style.setProperty("--staff-hero-pointer-x", "0px");
        hero.style.setProperty("--staff-hero-pointer-y", "0px");
        hero.style.setProperty("--staff-hero-focus-x", "0px");
        hero.style.setProperty("--staff-hero-focus-y", "0px");
        hero.style.setProperty("--staff-hero-focus-scale", "1");
      });
      updateStaffHeroScroll();
    }
    window.addEventListener("scroll", scheduleStaffHeroScroll, { passive: true });

    function freqLevel(count) {
      const n = Number(count) || 0;
      if (n >= 100) return 5;
      if (n >= 40) return 4;
      if (n >= 15) return 3;
      if (n >= 5) return 2;
      if (n >= 2) return 1;
      return 0;
    }

    function personChipHtml(key, name, count, extraHtml = "") {
      const n = Number(count) || 0;
      const lvl = freqLevel(n);
      const title = n > 0 ? `跨库出现 ${n} 部作品 · 点击查看履历` : "点击查看履历";
      return `<span class="person-chip freq-${lvl}" title="${esc(title)}" onclick="openPerson('${esc(key)}')">${esc(name)}${extraHtml}</span>`;
    }

    function personCardHtml(p) {
      const lvl = freqLevel(p.total_works);
      return `
        <div class="person-card" onclick="openPerson('${esc(p.key)}')">
          <div class="person-name freq-${lvl}" title="跨库出现 ${p.total_works} 部作品">${esc(p.name)}</div>
          ${personLabelHtml(p)}
          <div class="person-aliases">${p.aliases.length ? esc(p.aliases.slice(0, 3).join(" / ")) : (p.first_date ? `${p.first_date} ~ ${p.last_date}` : "")}</div>
          <div class="person-counts">
            ${p.anime_works ? `<span class="badge b-anime">动画 ${p.anime_works}</span>` : ""}
            ${p.live_releases ? `<span class="badge b-live">Live ${p.live_releases}</span>` : ""}
            ${p.cd_albums ? `<span class="badge b-cd">CD ${p.cd_albums}</span>` : ""}
            ${p.first_date ? `<span class="badge b-muted">${p.first_date.slice(0,4)}–${(p.last_date||"").slice(0,4)}</span>` : ""}
            ${(p.affiliations || []).slice(0, 2).map(a => `<span class="badge b-muted" title="所属">${esc(a)}</span>`).join("")}
          </div>
          <div class="person-roles">${esc(p.top_roles.slice(0, 4).join(" · "))}</div>
        </div>
      `;
    }

    function peopleFiltersActive() {
      return Boolean(
        state.peopleQuery || state.peopleScope !== "all" || state.peopleSeries ||
        state.peopleRole || state.peopleAffiliation || state.peoplePlanningOnly ||
        state.peopleSort !== "default"
      );
    }

    window.resetPeopleFilters = () => {
      state.peopleQuery = "";
      state.peopleScope = "all";
      state.peopleSeries = "";
      state.peopleRole = "";
      state.peopleAffiliation = "";
      state.peopleSort = "default";
      state.peoplePlanningOnly = false;
      state.peoplePage = 1;
      syncHash(false);
      renderPeople(false);
    };

    async function fetchPeopleData() {
      const qs = new URLSearchParams({
        q: state.peopleQuery,
        scope: state.peopleScope,
        series: state.peopleSeries,
        role: state.peopleRole,
        affiliation: state.peopleAffiliation,
        sort: state.peopleSort,
        planning_only: state.peoplePlanningOnly ? "1" : "0",
        page: String(state.peoplePage),
        per_page: "48",
      });
      const data = await api(`/api/people?${qs}`);
      if (data.facets) state.peopleFacets = data.facets;
      state.peoplePage = data.page;
      return data;
    }

    function renderPeopleResultsHtml(data) {
      const pagerHtml = data.total_pages > 1 ? `
        <div class="pager">
          <button ${data.page <= 1 ? "disabled" : ""} onclick="state.peoplePage=${data.page - 1}; syncHash(false); renderPeople(true); window.scrollTo({top:0,behavior:'smooth'})">上一页</button>
          <span class="mono">第 ${data.page} / ${data.total_pages} 页 · 共 ${data.total.toLocaleString()} 人</span>
          <button ${data.page >= data.total_pages ? "disabled" : ""} onclick="state.peoplePage=${data.page + 1}; syncHash(false); renderPeople(true); window.scrollTo({top:0,behavior:'smooth'})">下一页</button>
        </div>
      ` : "";
      return `
        <div class="people-grid">
          ${data.items.length ? data.items.map(personCardHtml).join("") : `<div class="empty" style="grid-column:1/-1">没有匹配的人物</div>`}
        </div>
        ${pagerHtml}
      `;
    }

    async function renderPeople(resultsOnly = false) {
      const data = await fetchPeopleData();
      const countText = `共 ${data.total.toLocaleString()} 人${data.total_pages > 1 ? ` · 第 ${data.page}/${data.total_pages} 页` : ""}`;
      if (resultsOnly && $("peopleResults")) {
        $("peopleResults").innerHTML = renderPeopleResultsHtml(data);
        if ($("peopleCountLabel")) $("peopleCountLabel").textContent = countText;
        return;
      }
      const rolesFacet = (state.peopleFacets?.roles || []);
      const affsFacet = (state.peopleFacets?.affiliations || []);
      const sortOpts = [
        ["default", "排序：综合权重"],
        ["works", "排序：总作品数"],
        ["span", "排序：跨库数"],
        ["recent", "排序：最近活跃"],
        ["earliest", "排序：最早出道"],
        ["anime", "排序：动画数"],
        ["live", "排序：Live 数"],
        ["cd", "排序：CD 数"],
      ];
      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row">
            <input id="peopleSearchInput" class="input-box" style="width:220px" placeholder="搜索人名（简/繁/异体/罗马音）..." value="${esc(state.peopleQuery)}"
              oninput="state.peopleQuery=this.value; state.peoplePage=1; debouncedRenderPeople()" />
            <select class="select-box" onchange="state.peopleSeries=this.value; state.peoplePage=1; syncHash(false); renderPeople(false)">
              ${seriesOptionsHtml(state.peopleSeries)}
            </select>
            <select class="select-box" onchange="state.peopleRole=this.value; state.peoplePage=1; syncHash(false); renderPeople(false)">
              <option value="">全部职位</option>
              ${state.peopleRole && !rolesFacet.some(r => r.name === state.peopleRole) ? `<option value="${esc(state.peopleRole)}" selected>${esc(state.peopleRole)}</option>` : ""}
              ${rolesFacet.map(r => `<option value="${esc(r.name)}" ${state.peopleRole===r.name?"selected":""}>${esc(r.name)} (${r.count})</option>`).join("")}
            </select>
            <select class="select-box" onchange="state.peopleAffiliation=this.value; state.peoplePage=1; syncHash(false); renderPeople(false)">
              <option value="">全部所属</option>
              ${state.peopleAffiliation && !affsFacet.some(a => a.name === state.peopleAffiliation) ? `<option value="${esc(state.peopleAffiliation)}" selected>${esc(state.peopleAffiliation)}</option>` : ""}
              ${affsFacet.map(a => `<option value="${esc(a.name)}" ${state.peopleAffiliation===a.name?"selected":""}>${esc(a.name)} (${a.count})</option>`).join("")}
            </select>
            <select class="select-box" onchange="state.peopleSort=this.value; state.peoplePage=1; syncHash(false); renderPeople(true)">
              ${sortOpts.map(([k,l]) => `<option value="${k}" ${state.peopleSort===k?"selected":""}>${l}</option>`).join("")}
            </select>
          </div>
          <span class="mono" id="peopleCountLabel">${countText}</span>
        </div>
        <div class="filter-row" style="margin-bottom:14px">
          ${[["all","全部"],["cross","跨库人物"],["anime","动画"],["live","Live BD"],["cd","CD"]].map(([k,l]) =>
            `<button class="pill ${state.peopleScope===k?"active":""}" onclick="state.peopleScope='${k}'; state.peoplePage=1; syncHash(false); renderPeople(false)">${l}</button>`
          ).join("")}
          <button class="pill ${state.peoplePlanningOnly?"active":""}" onclick="state.peoplePlanningOnly=!state.peoplePlanningOnly; state.peoplePage=1; syncHash(false); renderPeople(false)">仅企划层</button>
          ${peopleFiltersActive() ? `<button class="pill" onclick="resetPeopleFilters()">重置筛选</button>` : ""}
        </div>
        <div id="peopleResults">${renderPeopleResultsHtml(data)}</div>
      `;
    }

    let pTimer = 0;
    window.debouncedRenderPeople = () => {
      clearTimeout(pTimer);
      pTimer = setTimeout(() => { syncHash(true); renderPeople(true); }, 180);
    };

    async function renderLeadership() {
      const series = state.historySeries;
      const data = await api(`/api/leadership?${new URLSearchParams({series})}`);
      if (state.tab !== 'leadership' || series !== state.historySeries) return;
      const { sections = [], names = {}, span = [] } = data;
      const seriesList = state.overview.series_catalog || [];
      const curSeries = seriesList.find(s => s.key === series);
      const seriesLabel = curSeries ? curSeries.label : series;
      const mediaInfo = {
        anime: { label: '动画', badge: 'b-anime' },
        live: { label: 'Live', badge: 'b-live' },
        cd: { label: 'CD', badge: 'b-cd' },
      };
      const nameText = keys => keys.map(k => esc(names[k] || k)).join('、');
      const renderPeriod = (medium, p, i, total) => {
        const isLatest = i === total - 1;
        const addedSet = new Set(i > 0 ? p.added : []);
        const dateLabel = p.start === p.end ? esc(p.start) : `${esc(p.start)} → ${esc(p.end)}`;
        const rosterHtml = p.keys.map(k =>
          `<button class="history-person${addedSet.has(k) ? ' is-added' : ''}" data-person="${esc(k)}">${esc(names[k] || k)}</button>`
        ).join('');
        const absentHtml = i > 0 && p.absent.length
          ? `<div class="history-absent"><span>未再列</span>${p.absent.map(k =>
              `<button class="history-absent-person" data-person="${esc(k)}">− ${esc(names[k] || k)}</button>`
            ).join('')}</div>`
          : '';
        const worksHtml = p.works.length === 1
          ? `<button class="history-single-work" data-medium="${medium}" data-work="${p.works[0].id}"><span>${esc(p.works[0].title)}</span></button>`
          : `<details class="history-works"><summary>展开 ${p.works.length} 部作品 · ${esc(p.works[0].title)}</summary>
              <div class="history-work-list">${p.works.map(w =>
                `<button class="history-work-btn" data-medium="${medium}" data-work="${w.id}"><small>${esc(w.date)} · ${nameText(w.keys)}</small><span>${esc(w.title)}</span></button>`
              ).join('')}</div>
            </details>`;
        return `<li class="history-node${isLatest ? ' is-latest' : ''}">
          <div class="history-node-top">
            <time class="history-date">${dateLabel}</time>
            <span class="history-node-badges">
              <span class="history-count-tag">${p.works.length} 部</span>
              ${isLatest ? '<span class="history-latest-tag">最新</span>' : ''}
            </span>
          </div>
          <div class="history-names">${rosterHtml}</div>
          ${absentHtml}
          ${worksHtml}
        </li>`;
      };
      const renderRoleSection = (sec, idx) => {
        const activeMedia = Object.entries(sec.timelines).filter(([, periods]) => periods.length > 0);
        const isSingle = activeMedia.length === 1;
        const metaParts = activeMedia.map(([m, periods]) => {
          const cnt = periods.reduce((n, p) => n + p.works.length, 0);
          return `${mediaInfo[m].label} ${cnt}`;
        });
        return `<section class="history-role" id="lead-role-${idx}">
          <div class="history-role-head">
            <div class="history-role-title">
              <h3>${esc(sec.label)}</h3>
              ${sec.role !== sec.label ? `<span class="history-role-jp">${esc(sec.role)}</span>` : ''}
            </div>
            <div class="history-role-meta">${metaParts.join(' · ')}</div>
          </div>
          <div class="history-tracks">
            ${activeMedia.map(([medium, periods]) => {
              const count = periods.reduce((n, p) => n + p.works.length, 0);
              const changes = Math.max(0, periods.length - 1);
              return `<div class="history-track${isSingle ? ' single-track' : ''}">
                <div class="history-track-head">
                  <span class="badge ${mediaInfo[medium].badge}">${mediaInfo[medium].label}</span>
                  <small>${count} 部作品 · ${changes ? `${changes} 次变化` : '未变化'}</small>
                </div>
                <ol class="history-list">${periods.map((p, i) => renderPeriod(medium, p, i, periods.length)).join('')}</ol>
              </div>`;
            }).join('')}
          </div>
        </section>`;
      };

      const seriesPills = seriesList.map(s =>
        `<button class="pill series-btn s-${esc(s.key)} ${s.key === series ? 'active' : ''}" data-series="${esc(s.key)}">${esc(s.label)}</button>`
      ).join('');
      const jumpPills = sections.map((sec, idx) =>
        `<button data-jump="lead-role-${idx}">${esc(sec.label)}<small>${sec.total_works}</small></button>`
      ).join('');
      const spanText = span.length === 2 ? `${span[0].slice(0, 4)} – ${span[1].slice(0, 4)}` : '';

      $('app').innerHTML = `<section class="history-view s-${esc(series)}">
        <div class="filter-row">${seriesPills}</div>
        <div class="history-head">
          <div class="history-head-top">
            <div class="history-title-group">
              <span class="history-series-dot"></span>
              <h2>${esc(seriesLabel)} · 企划沿革</h2>
            </div>
            <span class="history-span">${spanText ? `${spanText} · ` : ''}${sections.length} 个职位</span>
          </div>
          <div class="history-legend">
            <span class="history-legend-item"><span class="history-legend-dot"></span>最新收录名单</span>
            <span class="history-legend-item"><strong style="color:var(--ok)">+</strong> 相对上期新增</span>
            <span class="history-legend-item"><s>−</s> 相对上期未列（不代表入职或离职）</span>
            <span class="history-legend-item">连续相同署名自动合并，动画按首播/发行日、Live 按公演首日、CD 按发售日</span>
          </div>
          ${sections.length > 1 ? `<div class="history-jump">${jumpPills}</div>` : ''}
        </div>
        ${sections.length
          ? sections.map(renderRoleSection).join('')
          : '<div class="empty">该子企划暂无负责人署名记录。</div>'}
      </section>`;

      const view = document.querySelector('.history-view');
      view.onclick = e => {
        const button = e.target.closest('button');
        if (!button) return;
        const { series: nextSeries, jump, person, medium, work } = button.dataset;
        if (nextSeries) {
          if (nextSeries !== state.historySeries) {
            state.historySeries = nextSeries;
            syncHash();
            renderLeadership();
          }
          return;
        }
        if (jump) {
          const el = document.getElementById(jump);
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
          return;
        }
        if (person) openPerson(person);
        else if (medium && work) ({anime: openAnime, live: openLive, cd: openCD})[medium](Number(work));
      };
    }

    async function renderMatrix() {
      const qs = state.matrixSeries ? `?series=${encodeURIComponent(state.matrixSeries)}` : "";
      const data = await api(`/api/anime/matrix${qs}`);
      const seriesList = state.overview.series_catalog || [];
      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row">
            <button class="pill ${!state.matrixSeries?"active":""}" onclick="state.matrixSeries=''; renderMatrix()">全部系列</button>
            ${seriesList.map(s => `<button class="pill series-btn s-${esc(s.key)} ${state.matrixSeries===s.key?"active":""}" onclick="state.matrixSeries='${esc(s.key)}'; renderMatrix()">${esc(s.label)}</button>`).join("")}
          </div>
          <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
            <span class="freq-legend">频次：<span class="person-chip freq-0">1</span><span class="person-chip freq-1">2+</span><span class="person-chip freq-2">5+</span><span class="person-chip freq-3">15+</span><span class="person-chip freq-4">40+</span><span class="person-chip freq-5">100+</span></span>
            <span class="mono">${data.rows.length} 部作品 · 点击人名查看履历</span>
          </div>
        </div>
        <div class="table-wrap">
          <table class="matrix-table">
            <thead>
              <tr>
                <th>作品 / 日期</th>
                ${data.columns.map(c => `<th>${esc(c)}</th>`).join("")}
              </tr>
            </thead>
            <tbody>
              ${data.rows.map(r => {
                const sm = String(r.series || "").split(/\s*\/\s*/).map(seriesMeta).find(Boolean);
                const sClass = sm ? ` s-${sm.key}` : "";
                return `
                <tr>
                  <td>
                    <div class="matrix-work-title${sClass}" onclick="openAnime(${r.id})">${esc(r.title)}</div>
                    <div class="mono" style="margin-top:3px">${esc(r.release_date)} · ${esc(r.work_type)}</div>
                  </td>
                  ${data.columns.map(col => `
                    <td>${(r.cells[col] || []).map(p => personChipHtml(p.key, p.name, p.count)).join("") || `<span class="mono">—</span>`}</td>
                  `).join("")}
                </tr>
              `;
              }).join("")}
            </tbody>
          </table>
        </div>
      `;
      observeStickyTable();
    }

    window.setCoreFilter = (patch) => {
      Object.assign(state, patch);
      if (!Object.prototype.hasOwnProperty.call(patch, "corePage")) {
        state.corePage = 1;
      }
      syncHash(true);
      renderCoreHeatmap();
    };

    window.setCorePage = (page) => {
      state.corePage = Math.max(1, page);
      syncHash(false);
      renderCoreHeatmap();
      window.scrollTo({ top: 0, behavior: "smooth" });
    };

    const siteHeader = document.querySelector('.site-header');
    const tableLayout = new ResizeObserver(() => {
      const table = appEl.querySelector('.core-table, .matrix-table');
      if (!table) return;
      const wrap = table.parentElement;
      const height = siteHeader && getComputedStyle(siteHeader).position === 'sticky' ? siteHeader.offsetHeight : 0;
      wrap.style.setProperty('--nav-height', `${height}px`);
      wrap.classList.toggle('table-scroll', table.offsetWidth > wrap.clientWidth);
    });

    function observeStickyTable() {
      tableLayout.disconnect();
      const table = appEl.querySelector('.core-table, .matrix-table');
      if (!table || isUnmounted) return;
      if (siteHeader) tableLayout.observe(siteHeader);
      tableLayout.observe(table);
      tableLayout.observe(table.parentElement);
    }

    async function renderCoreHeatmap() {
      const qs = new URLSearchParams({
        series: state.coreSeries,
        scope: state.coreScope,
        min_tier: state.coreTier,
        status: state.coreStatus,
        sort: state.coreSort,
        limit: "60",
        page: String(state.corePage),
      });
      const data = await api(`/api/core-heatmap?${qs}`);
      const page = data.page || 1;
      const totalPages = data.total_pages || 1;
      const rowOffset = data.offset ?? ((page - 1) * (data.per_page || 60));
      state.corePage = page;
      const corePagerHtml = totalPages > 1 ? `
        <div class="pager">
          <button ${page <= 1 ? "disabled" : ""} onclick="setCorePage(${page - 1})">上一页</button>
          <span class="mono">第 ${page} / ${totalPages} 页 · 共 ${data.total_people} 人</span>
          <button ${page >= totalPages ? "disabled" : ""} onclick="setCorePage(${page + 1})">下一页</button>
        </div>
      ` : "";
      const seriesList = state.overview.series_catalog || [];
      const seriesBtns = `
        <button class="pill ${!state.coreSeries ? "active" : ""}" onclick="setCoreFilter({coreSeries:'', coreStatus:''})">跨企划对比</button>
        ${seriesList.map(s => `<button class="pill series-btn s-${esc(s.key)} ${state.coreSeries === s.key ? "active" : ""}" onclick="setCoreFilter({coreSeries:'${esc(s.key)}', coreStatus:''})">${esc(s.label)}</button>`).join("")}
      `;

      const scopeSelect = `
        <select class="select-box" onchange="setCoreFilter({coreScope:this.value})">
          <option value="all" ${state.coreScope === "all" ? "selected" : ""}>三库综合</option>
          <option value="anime" ${state.coreScope === "anime" ? "selected" : ""}>仅动画</option>
          <option value="live" ${state.coreScope === "live" ? "selected" : ""}>仅 Live BD</option>
          <option value="cd" ${state.coreScope === "cd" ? "selected" : ""}>仅 CD</option>
        </select>
      `;

      const tierSelect = `
        <select class="select-box" onchange="setCoreFilter({coreTier:this.value})">
          <option value="0" ${state.coreTier === "0" ? "selected" : ""}>全部核心层 (企划/P/A&amp;R/制作/宣发)</option>
          <option value="3.5" ${state.coreTier === "3.5" ? "selected" : ""}>仅制作人及以上 (P / 音楽P / CP / EP)</option>
          <option value="4.5" ${state.coreTier === "4.5" ? "selected" : ""}>仅最高决策层 (EP / GP / CP / 企画)</option>
        </select>
      `;

      const sortSelect = `
        <select class="select-box" onchange="setCoreFilter({coreSort:this.value})">
          <option value="score" ${state.coreSort === "score" ? "selected" : ""}>按综合热度</option>
          <option value="tier" ${state.coreSort === "tier" ? "selected" : ""}>按最高职位</option>
          <option value="works" ${state.coreSort === "works" ? "selected" : ""}>按参与作品数</option>
          ${data.mode === "overview" ? `<option value="span" ${state.coreSort === "span" ? "selected" : ""}>按跨企划数量</option>` : ""}
          <option value="earliest" ${state.coreSort === "earliest" ? "selected" : ""}>按入团最早</option>
          <option value="recent" ${state.coreSort === "recent" ? "selected" : ""}>按最近活跃</option>
        </select>
      `;

      const peakHtml = r => `<div class="core-peak" title="当前范围内热度最高的子企划">
        ${Object.entries(r.peak_series).map(([key, label]) => `<span class="s-${esc(key)}"><i class="series-dot"></i>${esc(label)}</span>`).join("")}
      </div>`;
      const gapText = gap => `最后署名 ${gap.last} 年，参与过的媒介更新至 ${gap.latest} 年，后续未见署名`;
      const legendHtml = `
        <span class="hm-legend" title="热度色阶综合职位层级与参与作品数">
          热度
          <span class="hm-swatch hm-lv-1"></span>
          <span class="hm-swatch hm-lv-2"></span>
          <span class="hm-swatch hm-lv-3"></span>
          <span class="hm-swatch hm-lv-4"></span>
          <span class="hm-swatch hm-gap"></span>后续未署名
          ${data.mode === "series" ? `<span style="margin-left:6px;color:var(--ok);font-weight:700">↑</span><span>当年职位晋升</span>` : ""}
        </span>
      `;

      let bodyHtml = "";
      if (data.mode === "overview") {
        const cols = data.columns || [];
        const rows = data.rows || [];
        bodyHtml = `
          <div class="table-wrap">
            <table class="core-table">
              <thead>
                <tr>
                  <th class="core-sticky-col">最热企划 · 人物 · 最高职位</th>
                  <th style="text-align:right;width:62px">热度</th>
                  <th style="text-align:right;width:58px">跨团</th>
                  <th style="text-align:right;width:64px">作品数</th>
                  ${cols.map(c => `
                    <th class="col-series-click s-${esc(c.key)}" title="点击进入「${esc(c.full_label)}」年度热力与变迁时间线" onclick="setCoreFilter({coreSeries:'${esc(c.key)}', coreStatus:''})">
                      <div>${esc(c.label)}</div>
                      <div class="mono" style="font-size:10px;font-weight:400;margin-top:2px">${esc(c.year_range)}</div>
                    </th>
                  `).join("")}
                </tr>
              </thead>
              <tbody>
                ${rows.length ? rows.map((r, i) => `
                  <tr>
                    <td class="core-sticky-col">
                      ${peakHtml(r)}
                      <div style="display:flex;align-items:center;gap:6px">
                        <span class="mono" style="min-width:24px;text-align:right;font-size:11px">${rowOffset + i + 1}</span>
                        ${personChipHtml(r.key, r.name, r.global_count)}
                      </div>
                      ${personLabelHtml(r)}
                      <div class="core-meta-row" style="padding-left:30px">
                        <span>${esc(r.top_role)}</span>
                        ${r.affiliation ? `<span>· ${esc(r.affiliation)}</span>` : ""}
                      </div>
                    </td>
                    <td class="mono" style="text-align:right;font-weight:700">${r.score.toFixed(0)}</td>
                    <td class="mono" style="text-align:right">${r.series_span}</td>
                    <td class="mono" style="text-align:right">${r.total_works}</td>
                    ${cols.map(c => {
                      const cell = r.cells[c.key];
                      if (!cell) return `<td class="hm-td"><span class="hm-empty">—</span></td>`;
                      const yrSpan = cell.first_year
                        ? (cell.last_year && cell.last_year !== cell.first_year ? `${String(cell.first_year).slice(2)}–${String(cell.last_year).slice(2)}` : String(cell.first_year))
                        : "";
                      const tip = `${r.name} · ${c.full_label}\n最高职位: ${cell.top_role}\n作品数: ${cell.works} · 状态: ${cell.tenure_label}\n活跃: ${cell.first_year || "?"}–${cell.last_year || "?"} · 热度 ${cell.score}`;
                      return `
                        <td class="hm-td">
                          <div class="hm-cell s-${esc(c.key)} ${cell.gap ? 'hm-gap' : `hm-lv-${cell.level}`}" title="${esc(cell.gap ? `${tip}\n${gapText(cell.gap)}` : tip)}" style="cursor:pointer" onclick="openPerson('${esc(r.key)}')">
                            <span class="hm-abbr">${esc(cell.top_abbr)}${cell.gap ? ' · 止于 ' + cell.gap.last : ''}</span>
                            <span class="hm-sub">${cell.works} · ${esc(yrSpan)}</span>
                          </div>
                        </td>
                      `;
                    }).join("")}
                  </tr>
                `).join("") : `<tr><td colspan="${4 + cols.length}" class="empty">当前筛选条件下无核心职员记录</td></tr>`}
              </tbody>
            </table>
          </div>
          ${corePagerHtml}
        `;
      } else {
        const years = data.years || [];
        const rows = data.rows || [];
        const tc = data.tenure_counts || {};
        const tl = data.timeline || [];

        const tenureBar = `
          <div class="filter-row" style="margin-bottom:10px">
            <button class="pill ${!state.coreStatus ? "active" : ""}" onclick="setCoreFilter({coreStatus:''})">全部 ${tc.all || 0}</button>
            <button class="pill ${state.coreStatus === "all_through" ? "active" : ""}" onclick="setCoreFilter({coreStatus:'all_through'})">全程贯穿 ${tc.all_through || 0}</button>
            <button class="pill ${state.coreStatus === "ongoing" ? "active" : ""}" onclick="setCoreFilter({coreStatus:'ongoing'})">近期在任 ${tc.ongoing || 0}</button>
            <button class="pill ${state.coreStatus === "founding" ? "active" : ""}" onclick="setCoreFilter({coreStatus:'founding'})">初期元老 ${tc.founding || 0}</button>
            <button class="pill ${state.coreStatus === "phase" ? "active" : ""}" onclick="setCoreFilter({coreStatus:'phase'})">阶段参与 ${tc.phase || 0}</button>
          </div>
        `;

        const heatmapTable = `
          <div class="table-wrap">
            <table class="core-table s-${esc(data.series)}">
              <thead>
                <tr>
                  <th class="core-sticky-col">最热企划 · 人物 · 最高职位</th>
                  <th style="text-align:center;width:54px">状态</th>
                  <th style="text-align:right;width:56px">热度</th>
                  <th style="text-align:right;width:78px" title="总作品数（动画 / Live / CD）">作品数</th>
                  ${years.map(y => `<th class="col-year">${y}</th>`).join("")}
                </tr>
              </thead>
              <tbody>
                ${rows.length ? rows.map((r, i) => `
                  <tr>
                    <td class="core-sticky-col">
                      ${peakHtml(r)}
                      <div style="display:flex;align-items:center;gap:6px">
                        <span class="mono" style="min-width:24px;text-align:right;font-size:11px">${rowOffset + i + 1}</span>
                        ${personChipHtml(r.key, r.name, r.global_count)}
                      </div>
                      ${personLabelHtml(r)}
                      <div class="core-meta-row" style="padding-left:30px">
                        <span>${esc(r.top_role)}</span>
                        ${r.affiliation ? `<span>· ${esc(r.affiliation)}</span>` : ""}
                      </div>
                    </td>
                    <td style="text-align:center">
                      ${r.gap ? `<span class="tenure-tag hm-gap" title="${gapText(r.gap)}">止于 ${r.gap.last}</span>` :
                        `<span class="tenure-tag tenure-${esc(r.tenure)}" title="活跃年份: ${r.first_year || "?"}–${r.last_year || "?"}（共 ${r.active_years} 年）">${esc(r.tenure_label)}</span>`}
                    </td>
                    <td class="mono" style="text-align:right;font-weight:700">${r.score.toFixed(0)}</td>
                    <td class="mono" style="text-align:right" title="动画 ${r.anime_works} / Live ${r.live_works} / CD ${r.cd_works}">
                      <div>${r.works}</div>
                      <div style="font-size:10px;color:var(--muted)">${r.anime_works}/${r.live_works}/${r.cd_works}</div>
                    </td>
                    ${years.map(y => {
                      const cell = r.cells[String(y)];
                      if (!cell) return `<td class="hm-td"><span class="hm-empty">·</span></td>`;
                      const promoTip = cell.promoted ? `\n职位晋升: ${cell.prev_abbr} → ${cell.top_abbr}` : "";
                      const tip = `${r.name} · ${y}年 (${cell.works} 部作品)${promoTip}\n职位: ${cell.roles.join(" / ")}`;
                      return `
                        <td class="hm-td">
                          <div class="hm-cell hm-lv-${cell.level} ${cell.promoted ? "is-promoted" : ""}" title="${esc(tip)}" style="cursor:pointer" onclick="openPerson('${esc(r.key)}')">
                            <span class="hm-abbr">${esc(cell.top_abbr)}${cell.promoted ? `<span class="hm-prom">↑</span>` : ""}</span>
                            <span class="hm-sub">${cell.works}</span>
                          </div>
                        </td>
                      `;
                    }).join("")}
                  </tr>
                `).join("") : `<tr><td colspan="${4 + years.length}" class="empty">当前筛选条件下无核心职员记录</td></tr>`}
              </tbody>
            </table>
          </div>
        `;

        const timelineSection = tl.length ? `
          <div class="core-section-title">
            <h3>${esc(data.series_label)} · 核心班底年度变迁时间线</h3>
            <span class="mono">追踪核心层新加入、职位晋升与交棒淡出（点击人名看履历）</span>
          </div>
          <div class="table-wrap">
            <table class="tl-change-table">
              <thead>
                <tr>
                  <th>年份</th>
                  <th>核心决策 / 制作人层 (P+)</th>
                  <th>新加入核心</th>
                  <th>职位晋升</th>
                  <th>交棒 / 淡出</th>
                </tr>
              </thead>
              <tbody>
                ${tl.map(row => `
                  <tr>
                    <td>
                      <div>${row.year}</div>
                      <div class="mono" style="font-size:10px;font-weight:400">${row.active_count} 人</div>
                    </td>
                    <td>
                      ${row.leads.length
                        ? row.leads.map(p => `<span style="display:inline-flex;align-items:center;gap:3px;margin:1px 6px 1px 0">${personChipHtml(p.key, p.name, p.count)}<span class="mono" style="font-size:10px">${esc(p.abbr)}</span></span>`).join("")
                        : `<span class="mono">—</span>`}
                    </td>
                    <td>
                      ${row.is_launch
                        ? `<span class="mono">企划启动初始班底</span>`
                        : (row.joined.length
                            ? row.joined.map(p => `<span style="display:inline-flex;align-items:center;gap:3px;margin:1px 6px 1px 0">${personChipHtml(p.key, p.name, p.count)}<span class="mono" style="font-size:10px">${esc(p.abbr)}</span></span>`).join("")
                            : `<span class="mono">—</span>`)}
                    </td>
                    <td>
                      ${row.promoted.length
                        ? row.promoted.map(p => `<span class="tl-promo-item">${personChipHtml(p.key, p.name, p.count)}<span class="tl-promo-arrow">${esc(p.from_abbr)}→${esc(p.to_abbr)}</span></span>`).join("")
                        : `<span class="mono">—</span>`}
                    </td>
                    <td>
                      ${row.departed.length
                        ? row.departed.map(p => `<span style="display:inline-flex;align-items:center;gap:3px;margin:1px 6px 1px 0">${personChipHtml(p.key, p.name, p.count)}<span class="mono" style="font-size:10px">${esc(p.abbr)}</span></span>`).join("")
                        : `<span class="mono">—</span>`}
                    </td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        ` : "";

        bodyHtml = tenureBar + heatmapTable + corePagerHtml + timelineSection;
      }

      const startIdx = data.rows.length ? rowOffset + 1 : 0;
      const endIdx = rowOffset + data.rows.length;
      const rangeSummary = totalPages > 1
        ? `（第 ${startIdx}–${endIdx} 位 · 第 ${page}/${totalPages} 页）`
        : "";

      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row" style="width:100%">
            ${seriesBtns}
          </div>
          <div class="filter-row">
            ${scopeSelect}
            ${tierSelect}
            ${sortSelect}
          </div>
          <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
            ${legendHtml}
            <span class="mono">共 ${data.total_people} 位核心职员${rangeSummary}${data.mode === "overview" ? " · 点击子企划表头查看年度变迁" : ""}</span>
            <span class="note-hint">合同作品单独统计，不计入各团热度和署名年份。</span>
          </div>
        </div>
        ${bodyHtml}
      `;
      observeStickyTable();
    }

    async function renderAnime() {
      const qs = new URLSearchParams({ series: state.animeSeries, type: state.animeType, q: state.animeQ });
      const data = await api(`/api/anime?${qs}`);
      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row">
            <input class="input-box" style="width:240px" placeholder="筛选作品标题..." value="${esc(state.animeQ)}" oninput="state.animeQ=this.value; renderAnime()" />
            <select class="select-box" onchange="state.animeSeries=this.value; renderAnime()">
              ${seriesOptionsHtml(state.animeSeries, true)}
            </select>
            <select class="select-box" onchange="state.animeType=this.value; renderAnime()">
              <option value="">全部类型</option>
              ${["tv","movie","ova","mv","short_tv","short_anime","drama","documentary"].map(t => `<option value="${t}" ${state.animeType===t?"selected":""}>${t}</option>`).join("")}
            </select>
          </div>
          <span class="mono">${data.items.length} 部作品 · 点击行查看企划层与 KSL 逐集名单</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>日期</th><th>标题</th><th>系列</th><th>类型</th><th>企划层</th><th>总条数</th><th>来源标识</th></tr>
            </thead>
            <tbody>
              ${data.items.map(w => `
                <tr class="clickable" onclick="openAnime(${w.id})">
                  <td class="mono">${esc(w.release_date)}</td>
                  <td style="font-weight:700">${esc(w.title)}</td>
                  <td>${seriesBadgesHtml(w.series)}</td>
                  <td><span class="badge b-muted">${esc(w.work_type)}</span></td>
                  <td class="mono">${w.planning_count || 0}</td>
                  <td class="mono">${w.credit_count}</td>
                  <td>
                    ${w.llfans_anime_season_id ? `<span class="badge b-ok">LLF#${w.llfans_anime_season_id}</span> ` : ""}
                    ${w.seesaawiki_url ? `<span class="badge b-anime">Wiki</span> ` : ""}
                    ${w.has_screenshots ? `<span class="badge b-warn">OCR</span> ` : ""}
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      `;
    }

    async function renderLive() {
      const qs = new URLSearchParams({ series: state.liveSeries, status: state.liveStatus, q: state.liveQ, sort: state.liveSort });
      const data = await api(`/api/live?${qs}`);
      const isRel = state.liveView === "releases";
      const statusBadge = (st) => ({
        complete: "b-ok", copied: "b-warn", missing: "b-danger", missing_credits: "b-danger",
        not_in_db: "b-muted", upcoming: "b-cd", duplicate_on_llfans: "b-muted"
      }[st] || "b-muted");

      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row">
            <button class="pill ${isRel?"active":""}" onclick="state.liveView='releases'; state.liveStatus=''; renderLive()">已入库 Live BD (${data.releases.length})</button>
            <button class="pill ${!isRel?"active":""}" onclick="state.liveView='alignment'; state.liveStatus=''; renderLive()">LL-Fans 全量对齐 / 缺口 (${data.alignment.length})</button>
            <input class="input-box" style="width:200px" placeholder="搜索场次..." value="${esc(state.liveQ)}" oninput="state.liveQ=this.value; renderLive()" />
            <select class="select-box" onchange="state.liveSeries=this.value; renderLive()">
              ${seriesOptionsHtml(state.liveSeries)}
            </select>
            ${isRel ? `
              <button class="pill ${state.liveSort==='event'?'active':''}" onclick="state.liveSort='event'; renderLive()">按举办时间</button>
              <button class="pill ${state.liveSort==='release'?'active':''}" onclick="state.liveSort='release'; renderLive()">按 BD 发售时间</button>
            ` : `
              <select class="select-box" onchange="state.liveStatus=this.value; renderLive()">
                <option value="">全部状态</option>
                ${["complete","not_in_db","missing_credits","copied","upcoming","duplicate_on_llfans"].map(s => `<option value="${s}" ${state.liveStatus===s?"selected":""}>${s}</option>`).join("")}
              </select>
            `}
          </div>
        </div>
        <div class="table-wrap">
          ${isRel ? `
            <table>
              <thead><tr><th>Live 举办时间</th><th>BD 发售时间</th><th>标题</th><th>系列</th><th>状态</th><th>Staff 条数</th></tr></thead>
              <tbody>
                ${data.releases.map(r => `
                  <tr class="clickable" onclick="openLive(${r.id})">
                    <td class="mono" style="color:var(--ink);font-weight:600">${esc(fmtEventRange(r.event_date_start, r.event_date_end))}</td>
                    <td class="mono">${esc(r.release_date || "—")}</td>
                    <td style="font-weight:700">${esc(r.title)}</td>
                    <td>${seriesBadgesHtml(r.series)}</td>
                    <td><span class="badge ${statusBadge(r.credit_status)}">${esc(r.credit_status)}</span></td>
                    <td class="mono">${r.credit_count}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          ` : `
            <table>
              <thead><tr><th>LLF ID</th><th>BD 发售时间</th><th>Live 举办时间</th><th>LL-Fans 名称</th><th>系列</th><th>状态</th><th>备注</th></tr></thead>
              <tbody>
                ${data.alignment.map(a => `
                  <tr>
                    <td class="mono">#${a.llfans_id}</td>
                    <td class="mono">${esc(a.released_at || "—")}</td>
                    <td class="mono">${esc(fmtEventRange(a.event_date_start, a.event_date_end))}</td>
                    <td style="font-weight:600">${esc(a.llfans_name)}</td>
                    <td>${seriesBadgesHtml(a.series)}</td>
                    <td><span class="badge ${statusBadge(a.coverage_status)}">${esc(a.coverage_status)}</span></td>
                    <td>${editableNoteHtml("llfans_videogram", a.llfans_id, a.note, "cell")}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          `}
        </div>
      `;
    }

    async function renderCD() {
      const qs = new URLSearchParams({ series: state.cdSeries, year: state.cdYear, q: state.cdQ, page: String(state.cdPage) });
      const data = await api(`/api/cd?${qs}`);
      const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));
      const unlisted = data.unlisted || [];
      const cdTableRow = (c) => `
        <tr class="${c.vgmdb_primary_album_id ? "clickable" : ""}" ${c.vgmdb_primary_album_id ? `onclick="openCD(${c.vgmdb_primary_album_id})"` : ""}>
          <td class="mono">${esc(c.release_date || "—")}</td>
          <td class="mono">${esc(c.catalog_numbers || "—")}</td>
          <td style="font-weight:700">${esc(c.title)}</td>
          <td>${seriesBadgesHtml(c.series)}</td>
          <td><span class="badge b-muted">${esc(c.type || "")}</span></td>
          <td>${c.vgmdb_primary_album_id ? `<span class="badge b-ok">#${c.vgmdb_primary_album_id}</span>` : `<span class="badge b-muted">${esc(c.vgmdb_status || "未收录")}</span>`}</td>
        </tr>
      `;
      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row">
            <input class="input-box" style="width:220px" placeholder="搜索 CD 标题或品番（如 LACM-）..." value="${esc(state.cdQ)}"
              oninput="state.cdQ=this.value; state.cdPage=1; debouncedRenderCD()" />
            <select class="select-box" onchange="state.cdSeries=this.value; state.cdPage=1; renderCD()">
              ${seriesOptionsHtml(state.cdSeries)}
            </select>
            <select class="select-box" onchange="state.cdYear=this.value; state.cdPage=1; renderCD()">
              <option value="">全部年份</option>
              ${state.overview.cd.years.map(y => `<option value="${y}" ${String(state.cdYear)===String(y)?"selected":""}>${y}</option>`).join("")}
            </select>
          </div>
          <span class="mono">常规 CD ${data.total} 张${unlisted.length ? ` · FC/特典无职员表 ${unlisted.length} 张` : ""} · 第 ${data.page} / ${totalPages} 页</span>
        </div>
        <div class="table-wrap">
          ${data.items.length ? `
            <table>
              <thead><tr><th>发售日</th><th>品番</th><th>标题</th><th>系列</th><th>类型</th><th>VGMdb</th></tr></thead>
              <tbody>
                ${data.items.map(cdTableRow).join("")}
              </tbody>
            </table>
          ` : `<div class="empty">当前筛选下无常规发售 CD</div>`}
        </div>
        <div class="pager">
          <button ${state.cdPage <= 1 ? "disabled" : ""} onclick="state.cdPage--; renderCD()">上一页</button>
          <span class="mono">${state.cdPage} / ${totalPages}</span>
          <button ${state.cdPage >= totalPages ? "disabled" : ""} onclick="state.cdPage++; renderCD()">下一页</button>
        </div>
        ${unlisted.length ? `
          <details class="upcoming-fold">
            <summary>
              <span>FC 限定 / 特典碟（VGMdb 未收录或无职员表，${unlisted.length} 张）</span>
              <span class="mono fold-hint">FC限定 / Live BD特典 / 动画特典 / 剧场版特典</span>
            </summary>
            <div class="table-wrap">
              <table>
                <thead><tr><th>发售日</th><th>品番</th><th>标题</th><th>系列</th><th>类型</th><th>VGMdb</th></tr></thead>
                <tbody>
                  ${unlisted.map(cdTableRow).join("")}
                </tbody>
              </table>
            </div>
          </details>
        ` : ""}
      `;
    }

    let cdTimer = 0;
    window.debouncedRenderCD = () => { clearTimeout(cdTimer); cdTimer = setTimeout(renderCD, 180); };

    async function renderMissing() {
      const qs = new URLSearchParams({
        db: state.missingDb,
        series: state.missingSeries,
        status: state.missingStatus,
        q: state.missingQ,
      });
      const data = await api(`/api/missing?${qs}`);
      const c = data.counts;
      const statusBadge = (st) => ({
        not_in_db: "b-danger", missing_credits: "b-danger", copied: "b-warn",
        upcoming: "b-cd", web_only: "b-anime"
      }[st] || "b-muted");
      const statusLabel = (st) => ({
        not_in_db: "未入库", missing_credits: "缺职员表", copied: "复制占位",
        upcoming: "未发售", web_only: "仅WEB/未发BD"
      }[st] || st);

      const liveSection = (state.missingDb === "all" || state.missingDb === "live") ? `
        <div class="section-title">
          <span>Live BD 缺口与未发 BD 场次（${data.live.length} 条）</span>
          <span class="mono">含 AniLive 百度网盘链接与一键复制提取码</span>
        </div>
        <div class="table-wrap">
          ${data.live.length ? `
            <table>
              <thead><tr><th>LLF</th><th>BD 发售日</th><th>场次</th><th>系列</th><th>状态</th><th>AniLive 网盘</th><th>备注</th></tr></thead>
              <tbody>
                ${data.live.map(x => `
                  <tr>
                    <td class="mono">${x.llfans_id ? `<a href="${esc(x.llfans_url)}" target="_blank">#${x.llfans_id}</a>` : "—"}</td>
                    <td class="mono">${esc(x.released_at || "未定")}</td>
                    <td style="font-weight:700">${esc(x.llfans_name)}</td>
                    <td>${seriesBadgesHtml(x.series)}</td>
                    <td><span class="badge ${statusBadge(x.coverage_status)}">${esc(statusLabel(x.coverage_status))}</span></td>
                    <td>${panLinksHtml(x.anilive_links)}</td>
                    <td>${editableNoteHtml(x.llfans_id ? "llfans_videogram" : x.release_id ? "live_release" : "bluebird_web_live", x.llfans_id || x.release_id || x.extra_key, x.note, "cell")}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          ` : `<div class="empty">当前筛选下无 Live BD 缺口</div>`}
        </div>
      ` : "";

      const cdActionable = data.cd.filter(x => !x.is_upcoming && !x.is_unlisted);
      const cdUnlisted = data.cd.filter(x => !x.is_upcoming && x.is_unlisted);
      const cdUpcoming = data.cd.filter(x => x.is_upcoming);
      const cdRowHtml = (x, mode = "actionable") => `
        <tr class="${x.vgmdb_primary_album_id ? "clickable" : ""}" ${x.vgmdb_primary_album_id ? `onclick="openCD(${x.vgmdb_primary_album_id})"` : ""}>
          <td class="mono">${x.llfans_url ? `<a href="${esc(x.llfans_url)}" target="_blank" onclick="event.stopPropagation()">#${x.llfans_id}</a>` : `#${x.llfans_id}`}</td>
          <td class="mono">${esc(x.release_date || "—")}</td>
          <td class="mono">${esc(x.catalog_numbers || "—")}</td>
          <td style="font-weight:700">${esc(x.title)}</td>
          <td>${seriesBadgesHtml(x.series)}</td>
          <td><span class="badge b-muted">${esc(x.type || "")}</span></td>
          <td>${mode === "upcoming" ? `<span class="badge b-cd">未发售</span>` : (mode === "unlisted" ? `<span class="badge b-muted">FC/特典 · ${esc(x.missing_reason)}</span>` : `<span class="badge ${x.vgmdb_primary_album_id ? "b-warn" : "b-danger"}">${esc(x.missing_reason)}</span>`)}</td>
        </tr>
      `;
      const cdSection = (state.missingDb === "all" || state.missingDb === "cd") ? `
        <div class="section-title">
          <span>CD Staff 缺口（待补 ${cdActionable.length} 张${cdUnlisted.length ? ` · FC/特典无职员表 ${cdUnlisted.length} 张` : ""}${cdUpcoming.length ? ` · 未发售 ${cdUpcoming.length} 张` : ""}）</span>
          <span class="mono">常规渠道已发售 CD 缺口（FC/特典无职员表与未发售已折叠）</span>
        </div>
        <div class="table-wrap">
          ${cdActionable.length ? `
            <table>
              <thead><tr><th>LLF</th><th>发售日</th><th>品番</th><th>标题</th><th>系列</th><th>类型</th><th>缺口原因</th></tr></thead>
              <tbody>
                ${cdActionable.map(x => cdRowHtml(x, "actionable")).join("")}
              </tbody>
            </table>
          ` : `<div class="empty">${(cdUnlisted.length || cdUpcoming.length) ? "当前筛选下无待补 CD 缺口" : "当前筛选下无 CD 缺口"}</div>`}
        </div>
        ${cdUnlisted.length ? `
          <details class="upcoming-fold">
            <summary>
              <span>FC 限定 / 特典碟（VGMdb 未收录或无职员表，${cdUnlisted.length} 张）</span>
              <span class="mono fold-hint">FC限定 / Live BD特典 / 动画特典 / 剧场版特典</span>
            </summary>
            <div class="table-wrap">
              <table>
                <thead><tr><th>LLF</th><th>发售日</th><th>品番</th><th>标题</th><th>系列</th><th>类型</th><th>状态</th></tr></thead>
                <tbody>
                  ${cdUnlisted.map(x => cdRowHtml(x, "unlisted")).join("")}
                </tbody>
              </table>
            </div>
          </details>
        ` : ""}
        ${cdUpcoming.length ? `
          <details class="upcoming-fold">
            <summary>
              <span>未发售 CD（${cdUpcoming.length} 张）</span>
              <span class="mono fold-hint">${esc(cdUpcoming[0].release_date || "")}${cdUpcoming.length > 1 ? ` ~ ${esc(cdUpcoming[cdUpcoming.length - 1].release_date || "")}` : ""}</span>
            </summary>
            <div class="table-wrap">
              <table>
                <thead><tr><th>LLF</th><th>发售日</th><th>品番</th><th>标题</th><th>系列</th><th>类型</th><th>状态</th></tr></thead>
                <tbody>
                  ${cdUpcoming.map(x => cdRowHtml(x, "upcoming")).join("")}
                </tbody>
              </table>
            </div>
          </details>
        ` : ""}
      ` : "";

      const animeSection = (state.missingDb === "all" || state.missingDb === "anime") ? `
        <div class="section-title">
          <span>动画 Staff 缺口（${data.anime.length} 部）</span>
          <span class="mono">缺少 KSL 逐集全量名单（均有企划层数据）</span>
        </div>
        <div class="table-wrap">
          ${data.anime.length ? `
            <table>
              <thead><tr><th>日期</th><th>标题</th><th>系列</th><th>类型</th><th>企划层</th><th>KSL 菜单</th><th>说明</th></tr></thead>
              <tbody>
                ${data.anime.map(x => `
                  <tr class="clickable" onclick="openAnime(${x.id})">
                    <td class="mono">${esc(x.release_date || "—")}</td>
                    <td style="font-weight:700">${esc(x.title)}</td>
                    <td>${seriesBadgesHtml(x.series)}</td>
                    <td><span class="badge b-muted">${esc(x.work_type)}</span></td>
                    <td class="mono">${x.plan_count}</td>
                    <td class="mono">${x.ksl_menus}</td>
                    <td><span class="badge b-warn">${esc(x.missing_reason)}</span></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          ` : `<div class="empty">当前筛选下无动画缺口</div>`}
        </div>
      ` : "";

      $("app").innerHTML = `
        <div class="toolbar">
          <div class="filter-row">
            <button class="pill ${state.missingDb==='all'?'active':''}" onclick="state.missingDb='all'; renderMissing()">全部缺口 (${c.total})</button>
            <button class="pill ${state.missingDb==='live'?'active':''}" onclick="state.missingDb='live'; renderMissing()">Live BD (${c.live})</button>
            <button class="pill ${state.missingDb==='cd'?'active':''}" onclick="state.missingDb='cd'; renderMissing()">CD (${c.cd})</button>
            <button class="pill ${state.missingDb==='anime'?'active':''}" onclick="state.missingDb='anime'; renderMissing()">动画 (${c.anime})</button>
            <select class="select-box" onchange="state.missingSeries=this.value; renderMissing()">
              ${seriesOptionsHtml(state.missingSeries, true)}
            </select>
            ${state.missingDb === "all" || state.missingDb === "live" ? `
              <select class="select-box" onchange="state.missingStatus=this.value; renderMissing()">
                <option value="">全部 Live 状态</option>
                <option value="not_in_db" ${state.missingStatus==="not_in_db"?"selected":""}>未入库</option>
                <option value="missing_credits" ${state.missingStatus==="missing_credits"?"selected":""}>缺职员表</option>
                <option value="upcoming" ${state.missingStatus==="upcoming"?"selected":""}>未发售</option>
                <option value="web_only" ${state.missingStatus==="web_only"?"selected":""}>仅WEB/未发BD</option>
              </select>
            ` : ""}
            <input class="input-box" style="width:200px" placeholder="搜索标题 / 品番..." value="${esc(state.missingQ)}"
              oninput="state.missingQ=this.value; debouncedRenderMissing()" />
          </div>
        </div>
        ${liveSection}
        ${cdSection}
        ${animeSection}
      `;
    }

    let missingTimer = 0;
    window.debouncedRenderMissing = () => { clearTimeout(missingTimer); missingTimer = setTimeout(renderMissing, 180); };

    // Detail drawers
    window.setPersonFilter = (patch) => {
      Object.assign(state.personFilter, patch);
      renderPersonDrawer();
    };

    function renderPersonDrawer() {
      const data = state.personDetail;
      if (!data) return;
      const p = data.person;
      const career = data.career || { roles: [], series: [], affiliations: [] };
      const collabs = data.collaborators || [];
      const f = state.personFilter;
      const allItems = data.timeline || [];

      const dbCounts = { all: allItems.length, anime: 0, live: 0, cd: 0 };
      for (const it of allItems) {
        if (it.db in dbCounts) dbCounts[it.db]++;
      }

      let filtered = allItems.filter(t => {
        if (f.db !== "all" && t.db !== f.db) return false;
        if (f.series && !(t.series_keys || []).includes(f.series)) return false;
        if (f.role && !(t.roles_list || []).includes(f.role)) return false;
        return true;
      });
      if (f.sort === "desc") {
        filtered = [...filtered].reverse();
      }

      // Detect role shifts within anime/live when viewing chronologically ascending
      const shiftSet = new Set();
      if (f.sort === "asc") {
        const lastRoleByDb = {};
        filtered.forEach((t, idx) => {
          if (t.db === "anime" || t.db === "live") {
            const prev = lastRoleByDb[t.db];
            if (prev && prev !== t.role) shiftSet.add(idx);
            lastRoleByDb[t.db] = t.role;
          }
        });
      }

      const visibleRoles = f.showAllRoles ? career.roles : career.roles.slice(0, 12);
      const itemHtml = (t, idx) => `
        <div class="tl-item db-${t.db}">
          <div style="display:flex;justify-content:space-between;gap:10px;align-items:center;flex-wrap:wrap">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0">
              <span class="badge ${t.db==='anime'?'b-anime':t.db==='live'?'b-live':'b-cd'}">${t.db.toUpperCase()}</span>
              <strong style="cursor:pointer" onclick="${t.db==='anime'?`openAnime(${t.item_id})`:t.db==='live'?`openLive(${t.item_id})`:`openCD(${t.item_id})`}">${esc(t.title)}</strong>
              ${t.series ? seriesBadgesHtml(t.series) : ""}
            </div>
            <span class="mono">
              ${t.db === 'live'
                ? `BD发售 ${esc(t.release_date || "—")}${t.event_date_start ? ` · 举办 ${esc(fmtEventRange(t.event_date_start, t.event_date_end))}` : ""}`
                : esc(t.date || "—")}
            </span>
          </div>
          <div style="margin-top:6px;font-size:13px">
            <strong${t.role_raw && t.role_raw !== t.role ? ` title="原表記: ${esc(t.role_raw)}"` : ""}>${esc(t.role)}</strong>
            ${shiftSet.has(idx) ? `<span class="tl-role-shift">职位变动</span>` : ""}
            ${t.affiliation ? `<span class="badge b-muted" style="margin-left:6px">${esc(t.affiliation)}</span>` : ""}
            ${t.sub ? `<span class="mono" style="margin-left:6px">${esc(t.sub)}</span>` : ""}
          </div>
          ${t.note ? `<div style="margin-top:4px;font-size:12px;color:var(--muted)">${esc(t.note)}</div>` : ""}
        </div>
      `;

      let timelineHtml = "";
      if (!filtered.length) {
        timelineHtml = `<div class="empty">当前筛选条件下无记录</div>`;
      } else if (f.groupByYear) {
        const groups = [];
        const gIdx = {};
        filtered.forEach((t, idx) => {
          const yr = t.year || "未定";
          if (!(yr in gIdx)) { gIdx[yr] = groups.length; groups.push({ yr, entries: [] }); }
          groups[gIdx[yr]].entries.push({ t, idx });
        });
        timelineHtml = groups.map(g => `
          <div class="tl-year-head"><span>${esc(g.yr === "未定" ? "日期未定" : `${g.yr} 年`)}</span><span class="mono">${g.entries.length} 条</span></div>
          <div class="timeline">${g.entries.map(e => itemHtml(e.t, e.idx)).join("")}</div>
        `).join("");
      } else {
        timelineHtml = `<div class="timeline">${filtered.map((t, idx) => itemHtml(t, idx)).join("")}</div>`;
      }

      const html = `
        <div class="person-counts" style="margin-top:0">
          ${p.anime_works ? `<span class="badge b-anime">动画 ${p.anime_works} 部</span>` : ""}
          ${p.live_releases ? `<span class="badge b-live">Live BD ${p.live_releases} 场</span>` : ""}
          ${p.cd_albums ? `<span class="badge b-cd">CD ${p.cd_albums} 张</span>` : ""}
          ${p.first_date ? `<span class="badge b-muted">${esc(p.first_date)} ~ ${esc(p.last_date || "")}</span>` : ""}
        </div>
        ${personLabelHtml(p)}
        ${p.aliases.length ? `<div style="font-size:12px;color:var(--muted);margin-bottom:12px">别名 / 异体：${esc(p.aliases.join(" · "))}</div>` : ""}

        ${(career.series.length || career.roles.length || career.affiliations.length) ? `
          <div class="career-panel">
            ${career.series.length ? `
              <div class="career-row">
                <span class="career-label">企划分布</span>
                <div class="career-chips">
                  ${career.series.map(s => {
                    const m = s.key === 'series_all' ? s : seriesMeta(s.key) || s;
                    const act = f.series === s.key;
                    return `<span class="s-pill s-${esc(m.key)} is-clickable ${act ? "is-active" : ""}" title="点击按企划筛选时间线" onclick="setPersonFilter({series: state.personFilter.series==='${esc(s.key)}' ? '' : '${esc(s.key)}'})">${esc(m.label)} ${s.count}</span>`;
                  }).join("")}
                </div>
              </div>
            ` : ""}
            ${career.roles.length ? `
              <div class="career-row">
                <span class="career-label">职位汇总</span>
                <div class="career-chips">
                  ${visibleRoles.map(r => {
                    const act = f.role === r.role;
                    return `<button type="button" class="filter-chip ${act ? "active" : ""}" onclick="setPersonFilter({role: state.personFilter.role===${esc(JSON.stringify(r.role))} ? '' : ${esc(JSON.stringify(r.role))}})">${esc(r.role)} <span class="cnt">${r.count}</span></button>`;
                  }).join("")}
                  ${career.roles.length > 12 ? `<button type="button" class="filter-chip" onclick="setPersonFilter({showAllRoles: !state.personFilter.showAllRoles})">${f.showAllRoles ? "收起" : `展开全部 (${career.roles.length})`}</button>` : ""}
                </div>
              </div>
            ` : ""}
            ${career.affiliations.length ? `
              <div class="career-row">
                <span class="career-label">所属变迁</span>
                <div class="career-chips">
                  ${career.affiliations.map(a => {
                    const y1 = (a.first_date || "").slice(0, 4);
                    const y2 = (a.last_date || "").slice(0, 4);
                    const span = y1 ? (y2 && y2 !== y1 ? `${y1}–${y2}` : y1) : "";
                    return `<span class="badge b-muted">${esc(a.affiliation)}${span ? ` · ${span}` : ""} (${a.count})</span>`;
                  }).join("")}
                </div>
              </div>
            ` : ""}
          </div>
        ` : ""}

        ${collabs.length ? `
          <details class="upcoming-fold" style="margin-top:0;margin-bottom:14px" open>
            <summary><span>高频搭档（动画企划层 / Live BD 共事）</span><span class="mono fold-hint">${collabs.length} 人 · 点击跳转</span></summary>
            <div style="padding:10px 12px;display:flex;flex-wrap:wrap;gap:4px">
              ${collabs.map(c => personChipHtml(
                c.key,
                c.name,
                c.total_works,
                ` <small style="opacity:.78">×${c.shared_total}</small>`
              )).join("")}
            </div>
          </details>
        ` : ""}

        <div class="tl-controls">
          <div class="filter-row">
            ${[["all", `全部 ${dbCounts.all}`], ["anime", `动画 ${dbCounts.anime}`], ["live", `Live ${dbCounts.live}`], ["cd", `CD ${dbCounts.cd}`]]
              .filter(([k]) => k === "all" || dbCounts[k] > 0)
              .map(([k, l]) => `<button class="pill ${f.db===k?"active":""}" onclick="setPersonFilter({db:'${k}'})">${l}</button>`).join("")}
            ${(f.series || f.role) ? `<button class="pill" onclick="setPersonFilter({series:'',role:''})">清除筛选</button>` : ""}
          </div>
          <div class="filter-row">
            <button class="pill" onclick="setPersonFilter({sort: state.personFilter.sort==='asc'?'desc':'asc'})">${f.sort === "asc" ? "时间正序 ↑" : "时间倒序 ↓"}</button>
            <button class="pill ${f.groupByYear?"active":""}" onclick="setPersonFilter({groupByYear: !state.personFilter.groupByYear})">按年分组</button>
            <span class="mono">显示 ${filtered.length} 条</span>
          </div>
        </div>
        ${timelineHtml}
      `;
      openDrawer("UNIFIED PERSON TIMELINE", p.name, html);
    }

    window.openPerson = async (key, opts = {}) => {
      const drawer = { type: "person", id: key };
      state.drawer = drawer;
      if (!opts.fromHash) syncDrawer();
      openDrawer("UNIFIED PERSON TIMELINE", "加载中...", `<div class="empty">正在查询三库记录...</div>`);
      const data = await api(`/api/person?key=${encodeURIComponent(key)}`);
      if (isUnmounted || state.drawer !== drawer) return;
      state.personDetail = data;
      state.personFilter = { db: "all", series: "", role: "", sort: "asc", groupByYear: true, showAllRoles: false };
      renderPersonDrawer();
    };

    window.openAnime = async (id, opts = {}) => {
      const drawer = { type: "anime", id };
      state.drawer = drawer;
      if (!opts.fromHash) syncDrawer();
      openDrawer("ANIME STAFF", "加载中...", `<div class="empty">加载作品详情...</div>`);
      const data = await api(`/api/anime/${id}`);
      if (isUnmounted || state.drawer !== drawer) return;
      const w = data.work;
      const byRole = {};
      for (const c of data.credits) {
        (byRole[c.role_norm] ||= []).push(c);
      }
      const planningHtml = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>职位</th><th>人员 / 机构</th></tr></thead>
            <tbody>
              ${Object.entries(byRole).map(([role, list]) => `
                <tr>
                  <td style="font-weight:700;width:190px">${esc(role)}</td>
                  <td>${list.map(c => c.person_key
                    ? personChipHtml(c.person_key, c.name_norm, c.person_count, c.affiliation ? ` <small style="opacity:.75">(${esc(c.affiliation)})</small>` : "")
                    : `<span class="badge b-muted" style="margin:2px">${esc(c.name_norm)}</span>`
                  ).join("")}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      `;
      const menusHtml = data.ksl_menus.length ? `
        <div class="section-title"><span>KeyFrame Staff List 逐集全量演职员表（${data.ksl_menus.length} 个分集/菜单）</span></div>
        <div class="filter-row" style="margin-bottom:12px" id="kslMenuButtons">
          ${data.ksl_menus.map((m, i) => `
            <button class="pill ${i===0?"active":""}" onclick="loadKslMenu(${w.id}, ${m.menu_id}, this)">${esc(m.menu_name)} (${m.staff_count})</button>
          `).join("")}
        </div>
        <div id="kslMenuBody"><div class="empty">点击上方分集加载逐集 Staff...</div></div>
      ` : "";

      const meta = `
        <div class="filter-row" style="margin-bottom:14px">
          ${seriesBadgesHtml(w.series)}
          <span class="badge b-muted">${esc(w.work_type)} · ${esc(w.release_date)}</span>
          ${w.llfans_url ? `<a class="pill" href="${esc(w.llfans_url)}" target="_blank">LL-Fans ↗</a>` : ""}
          ${w.ksl_url ? `<a class="pill" href="${esc(w.ksl_url)}" target="_blank">KSL ↗</a>` : ""}
          ${w.seesaawiki_url ? `<a class="pill" href="${esc(w.seesaawiki_url)}" target="_blank">SeesaaWiki ↗</a>` : ""}
        </div>
        ${editableNoteHtml("anime_work", w.id, w.notes, "drawer")}
        <div class="section-title" style="margin-top:0"><span>企划层演职员表（${data.credits.length} 条）</span></div>
        ${planningHtml}
        ${menusHtml}
      `;
      openDrawer(`ANIME #${w.id}`, w.title, meta);
      if (data.ksl_menus.length) {
        loadKslMenu(w.id, data.ksl_menus[0].menu_id, $("kslMenuButtons").querySelector("button"));
      }
    };

    window.loadKslMenu = async (workId, menuId, btn) => {
      if (btn) {
        btn.parentElement.querySelectorAll("button").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
      }
      const box = $("kslMenuBody");
      box.innerHTML = `<div class="empty">加载分集 Staff...</div>`;
      const data = await api(`/api/anime/${workId}/menu/${menuId}`);
      const grouped = [];
      const idx = {};
      for (const s of data.staff) {
        const k = `${s.credit_section || ""}||${s.role || ""}`;
        if (!(k in idx)) { idx[k] = grouped.length; grouped.push({ section: s.credit_section, role: s.role, items: [] }); }
        grouped[idx[k]].items.push(s);
      }
      box.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>职位</th><th>人员 / 会社（共 ${data.staff.length} 条）</th></tr></thead>
            <tbody>
              ${grouped.map(g => `
                <tr>
                  <td style="font-weight:700;width:190px">
                    ${g.section ? `<div class="mono" style="font-size:10px">${esc(g.section)}</div>` : ""}
                    ${esc(g.role)}
                  </td>
                  <td>${g.items.map(s => s.person_key
                    ? personChipHtml(s.person_key, s.name, s.person_count, s.affiliation ? ` <small style="opacity:.75">(${esc(s.affiliation)})</small>` : "")
                    : `<span class="badge b-muted" style="margin:2px">${esc(s.name)}</span>`
                  ).join("")}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      `;
    };

    window.openLive = async (id, opts = {}) => {
      const drawer = { type: "live", id };
      state.drawer = drawer;
      if (!opts.fromHash) syncDrawer();
      openDrawer("LIVE BD STAFF", "加载中...", `<div class="empty">加载场次详情...</div>`);
      const data = await api(`/api/live/${id}`);
      if (isUnmounted || state.drawer !== drawer) return;
      const r = data.release;
      const bySec = {};
      for (const c of data.credits) (bySec[c.section_id] ||= []).push(c);
      const secHtml = data.sections.map(sec => {
        const list = bySec[sec.id] || [];
        const byRole = {};
        for (const c of list) (byRole[c.role_norm] ||= []).push(c);
        return `
          <div class="section-title"><span>${esc(sec.section_name)}（${list.length} 条）</span><span class="badge b-muted">${esc(sec.credit_status)}</span></div>
          ${list.length ? `
            <div class="table-wrap">
              <table>
                <thead><tr><th>职位</th><th>人员 / 机构</th></tr></thead>
                <tbody>
                  ${Object.entries(byRole).map(([role, arr]) => `
                    <tr>
                      <td style="font-weight:700;width:190px">${esc(role)}</td>
                      <td>${arr.map(c => c.person_key
                        ? personChipHtml(c.person_key, c.name_norm, c.person_count, `${c.affiliation ? ` <small style="opacity:.75">(${esc(c.affiliation)})</small>` : ""}${c.unit_group ? ` <small style="opacity:.85">[${esc(c.unit_group)}]</small>` : ""}`)
                        : `<span class="badge b-muted" style="margin:2px">${esc(c.name_norm)}</span>`
                      ).join("")}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          ` : `<div class="empty">${esc(sec.copied_from ? `复制自：${sec.copied_from}` : "暂无演职员表")}</div>`}
        `;
      }).join("");
      openDrawer(`LIVE BD #${r.id}`, r.title, `
        <div class="filter-row" style="margin-bottom:14px">
          ${seriesBadgesHtml(r.series)}
          <span class="badge b-ok">举办 ${esc(fmtEventRange(r.event_date_start, r.event_date_end))}</span>
          <span class="badge b-muted">BD发售 ${esc(r.release_date || "—")}</span>
          ${r.llfans_url ? `<a class="pill" href="${esc(r.llfans_url)}" target="_blank">LL-Fans ↗</a>` : ""}
        </div>
        ${editableNoteHtml("live_release", r.id, r.notes, "drawer")}
        ${secHtml}
      `);
    };

    window.openCD = async (albumId, opts = {}) => {
      const drawer = { type: "cd", id: albumId };
      state.drawer = drawer;
      if (!opts.fromHash) syncDrawer();
      openDrawer("CD STAFF", "加载中...", `<div class="empty">加载 CD 详情...</div>`);
      const data = await api(`/api/cd/${albumId}`);
      if (isUnmounted || state.drawer !== drawer) return;
      const a = data.album;
      const byRole = {};
      for (const c of data.credits) {
        const role = c.role_ja || c.role_en || "Other";
        (byRole[role] ||= []).push(c);
      }
      openDrawer(`VGMDB #${a.album_id}`, a.title_ja || a.title_en, `
        <div class="filter-row" style="margin-bottom:14px">
          ${data.llfans[0]?.series ? seriesBadgesHtml(data.llfans[0].series) : ""}
          <span class="badge b-cd">${esc(a.catalog_number || "—")}</span>
          <span class="badge b-muted">${esc(a.release_date || "—")} · ${esc(a.label || "")}</span>
          ${a.url ? `<a class="pill" href="${esc(a.url)}" target="_blank">VGMdb ↗</a>` : ""}
          ${data.llfans[0]?.llfans_url ? `<a class="pill" href="${esc(data.llfans[0].llfans_url)}" target="_blank">LL-Fans ↗</a>` : ""}
        </div>
        <div class="section-title" style="margin-top:0"><span>Infobox Credits（${data.credits.length} 条）</span></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>职位</th><th>人员</th></tr></thead>
            <tbody>
              ${Object.entries(byRole).map(([role, arr]) => `
                <tr>
                  <td style="font-weight:700;width:190px">${esc(role)}</td>
                  <td>${arr.map(c => personChipHtml(c.person_key, c.name_ja || c.name_en, c.person_count, c.affiliation_ja || c.affiliation_en ? ` <small style="opacity:.75">(${esc(c.affiliation_ja || c.affiliation_en)})</small>` : "")).join("")}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
        ${data.notes_staff.length ? `
          <div class="section-title"><span>Notes 明细（前 ${data.notes_staff.length} 条）</span></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Track / Section</th><th>职位</th><th>人员</th></tr></thead>
              <tbody>
                ${data.notes_staff.map(n => `<tr><td class="mono">${esc(n.section_or_track || "—")}</td><td>${esc(n.role)}</td><td>${esc(n.name)}</td></tr>`).join("")}
              </tbody>
            </table>
          </div>
        ` : ""}
      `);
    };

    const exposedGlobals = {
      state,
      syncHash,
      renderOverview,
      renderPeople,
      renderLeadership,
      renderMatrix,
      renderCoreHeatmap,
      renderAnime,
      renderLive,
      renderCD,
      renderMissing,
    };
    const prevGlobals = {};
    for (const [k, v] of Object.entries(exposedGlobals)) {
      prevGlobals[k] = Object.prototype.hasOwnProperty.call(window, k) ? window[k] : undefined;
      window[k] = v;
    }

    fetch("/api/auth/session", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((session) => {
        if (isUnmounted) return;
        const nextEdit = session?.authenticated === true && ["admin", "editor"].includes(session.role);
        if (nextEdit !== state.canEdit) {
          state.canEdit = nextEdit;
          if (state.overview) render();
        }
      })
      .catch(() => {});

    applyRoute(route);

    return {
      syncFromRoute(nextRoute, previousRoute) {
        if (isApplyingHash || isUnmounted) return;
        if (isStaffDrawerChange(nextRoute, previousRoute)) return applyDrawer(nextRoute.query);
        applyRoute(nextRoute);
      },
      unmount() {
        isUnmounted = true;
        document.removeEventListener("keydown", handleEscKeydown);
        window.removeEventListener("scroll", scheduleStaffHeroScroll);
        if (heroScrollFrame) cancelAnimationFrame(heroScrollFrame);
        tableLayout.disconnect();
        document.body.style.overflow = "";
        for (const [k, prev] of Object.entries(prevGlobals)) {
          if (prev === undefined) delete window[k];
          else window[k] = prev;
        }
        for (const k of [
          "copyCode",
          "switchTab",
          "startNoteEdit",
          "jumpSeries",
          "resetPeopleFilters",
          "debouncedRenderPeople",
          "setCoreFilter",
          "setCorePage",
          "debouncedRenderCD",
          "debouncedRenderMissing",
          "setPersonFilter",
          "openPerson",
          "openAnime",
          "loadKslMenu",
          "openLive",
          "openCD",
        ]) {
          delete window[k];
        }
      },
    };
}
