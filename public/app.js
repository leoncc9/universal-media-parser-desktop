(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    config: null,
    results: [],
    lightboxImages: [],
    lightboxIndex: 0,
    detectTimer: null,
    clearCookies: new Set(),
  };

  function getDesktopApi() {
    return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
  }

  function enableDesktopFeatures() {
    if (getDesktopApi()) {
      $("btnPickCfgDir").classList.remove("hidden");
    }
  }

  async function writeClipboardText(text) {
    const desk = getDesktopApi();
    if (desk && typeof desk.write_clipboard === "function") {
      return !!(await desk.write_clipboard(text));
    }
    await navigator.clipboard.writeText(text);
    return true;
  }

  async function readClipboardText() {
    const desk = getDesktopApi();
    if (desk && typeof desk.read_clipboard === "function") {
      return String((await desk.read_clipboard()) || "");
    }
    return String((await navigator.clipboard.readText()) || "");
  }
  function toast(msg, kind = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  function fmtBytes(n) {
    const v = Number(n || 0);
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
    if (v < 1024 * 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(2)} MB`;
    return `${(v / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function fmtDuration(sec) {
    const s = Math.round(Number(sec || 0));
    if (!s) return "";
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${String(r).padStart(2, "0")}`;
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (!res.ok && data.ok !== false) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  function switchTab(name) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === name);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${name}`);
    });
    if (name === "history") loadHistory();
    if (name === "settings") loadConfig();
  }

  async function loadHealth() {
    try {
      const h = await api("/api/health");
      const proxyStr = h.proxy ? `代理 ${h.proxy}` : "直连";
      const ffStr = h.ffmpegAvailable ? "FFmpeg 就绪" : "未检测到 FFmpeg";
      const qLabel = { best: "原画最高", "4k": "4K", "1080p60": "1080P60", "1080p": "1080P", "720p": "720P", "480p": "480P" }[h.videoQuality] || (h.videoQuality || "原画最高");
      $("statusLine").textContent = `${h.enabledPlatforms.length} 平台 · 清晰度 ${qLabel} · ${ffStr} · ${proxyStr} · ${h.downloadDir}`;
    } catch (e) {
      $("statusLine").textContent = `连接本地服务失败: ${e.message}`;
    }
  }

  async function loadConfig() {
    const res = await api("/api/config");
    if (!res.ok) return;
    const cfg = res.config;
    state.config = cfg;
    state.clearCookies.clear();

    $("chkAutoSave").checked = !!cfg.local_auto_save;
    $("chkRenderCard").checked = !!cfg.local_render_card;
    $("selQuality").value = cfg.local_video_quality || "best";

    $("cfgDownloadDir").value = cfg.local_download_dir || "";
    $("cfgProxy").value = cfg.proxy || "";
    $("cfgQuality").value = cfg.local_video_quality || "best";
    const biliPlat = (cfg.platforms || []).find((p) => p.key === "bilibili");
    if (biliPlat && Array.isArray(biliPlat.video_codec_list) && biliPlat.video_codec_list.length) {
      $("cfgBiliCodec").value = biliPlat.video_codec_list[0];
    }
    $("cfgMaxSize").value = cfg.source_max_size || 500;
    $("cfgMaxMin").value = cfg.source_max_minute || 120;
    $("cfgTimeout").value = cfg.download_timeout || 300;
    $("cfgAutoSave").checked = !!cfg.local_auto_save;
    $("cfgRenderCard").checked = !!cfg.local_render_card;
    $("cfgSaveMeta").checked = !!cfg.local_save_metadata;
    $("cacheSizeText").textContent = fmtBytes(cfg.cacheBytes || 0);

    if (cfg.detected_windows_proxy) {
      $("sysProxyHint").textContent = `检测到 Windows 当前系统代理：${cfg.detected_windows_proxy}（可点右侧按钮一键填入）`;
    }

    renderPlatformChips(cfg.platforms || []);
    renderPlatformConfigTable(cfg.platforms || []);
    populateHistoryPlatformFilter(cfg.platforms || []);
  }

  function renderPlatformChips(platforms) {
    const bar = $("platformsBar");
    bar.innerHTML = "";
    platforms.filter((p) => p.enable).forEach((p) => {
      const chip = document.createElement("span");
      chip.className = `plat-chip${p.group === "海外" ? " overseas" : ""}`;
      chip.textContent = p.use_proxy ? `${p.label} · 代理` : p.label;
      bar.appendChild(chip);
    });
  }

  function populateHistoryPlatformFilter(platforms) {
    const sel = $("historyPlatform");
    const cur = sel.value;
    sel.innerHTML = "";
    const optAll = document.createElement("option");
    optAll.value = "";
    optAll.textContent = "全部平台";
    sel.appendChild(optAll);
    platforms.forEach((p) => {
      const o = document.createElement("option");
      o.value = p.key;
      o.textContent = p.label;
      sel.appendChild(o);
    });
    sel.value = cur;
  }

  function renderPlatformConfigTable(platforms) {
    const tbody = $("platformConfigRows");
    tbody.innerHTML = "";
    platforms.forEach((p) => {
      const tr = document.createElement("tr");
      tr.dataset.key = p.key;

      const tdName = document.createElement("td");
      const strong = document.createElement("strong");
      strong.textContent = p.label;
      const sub = document.createElement("div");
      sub.className = "hint";
      sub.textContent = `${p.key} · ${p.group}`;
      tdName.appendChild(strong);
      tdName.appendChild(sub);

      const tdEn = document.createElement("td");
      const chkEn = document.createElement("input");
      chkEn.type = "checkbox";
      chkEn.checked = !!p.enable;
      chkEn.className = "plat-en";
      tdEn.appendChild(chkEn);

      const tdProxy = document.createElement("td");
      const chkProxy = document.createElement("input");
      chkProxy.type = "checkbox";
      chkProxy.checked = !!p.use_proxy;
      chkProxy.className = "plat-proxy";
      tdProxy.appendChild(chkProxy);

      const tdExtra = document.createElement("td");
      const wrap = document.createElement("div");
      wrap.className = "cookie-cell";

      if (p.key === "bilibili") {
        const qSel = document.createElement("select");
        qSel.className = "select plat-quality";
        [
          ["_360P", "360P"],
          ["_480P", "480P"],
          ["_720P", "720P"],
          ["_1080P", "1080P"],
          ["_1080P_PLUS", "1080P+"],
          ["_1080P_60", "1080P 60帧"],
          ["_4K", "4K"],
          ["HDR", "HDR"],
          ["DOLBY", "杜比视界"],
          ["_8K", "8K / 原画最高"],
        ].forEach(([val, lbl]) => {
          const opt = document.createElement("option");
          opt.value = val;
          opt.textContent = lbl;
          qSel.appendChild(opt);
        });
        qSel.value = p.video_quality || "_1080P";
        wrap.appendChild(qSel);
      } else if (p.key === "iwara") {
        const qSel = document.createElement("select");
        qSel.className = "select plat-quality";
        [
          ["Source", "原画 Source"],
          ["540", "540P"],
          ["360", "360P"],
          ["preview", "Preview"],
        ].forEach(([val, lbl]) => {
          const opt = document.createElement("option");
          opt.value = val;
          opt.textContent = lbl;
          qSel.appendChild(opt);
        });
        qSel.value = p.video_quality || "Source";
        wrap.appendChild(qSel);
      }

      const ckInput = document.createElement("input");
      ckInput.type = "password";
      ckInput.className = "input plat-cookie";
      ckInput.placeholder = p.hasCookie ? "已保存 Cookie（留空保持不变）" : (p.cookieHint || "可选 Cookie");
      wrap.appendChild(ckInput);

      if (p.hasCookie) {
        const badge = document.createElement("span");
        badge.className = "cookie-ok";
        badge.textContent = `已配置 (${p.cookieLength})`;
        wrap.appendChild(badge);

        const clrBtn = document.createElement("button");
        clrBtn.type = "button";
        clrBtn.className = "btn btn-sm btn-danger-ghost";
        clrBtn.textContent = "清除";
        clrBtn.addEventListener("click", () => {
          state.clearCookies.add(p.key);
          badge.textContent = "保存后清除";
          ckInput.value = "";
        });
        wrap.appendChild(clrBtn);
      }

      tdExtra.appendChild(wrap);
      tr.append(tdName, tdEn, tdProxy, tdExtra);
      tbody.appendChild(tr);
    });
  }

  async function saveConfig() {
    const platforms = [];
    document.querySelectorAll("#platformConfigRows tr").forEach((tr) => {
      const key = tr.dataset.key;
      const item = {
        key,
        enable: tr.querySelector(".plat-en").checked,
        use_proxy: tr.querySelector(".plat-proxy").checked,
      };
      const qSel = tr.querySelector(".plat-quality");
      if (qSel) item.video_quality = qSel.value;
      const ckVal = tr.querySelector(".plat-cookie").value.trim();
      if (ckVal) {
        item.cookies = ckVal;
      } else if (state.clearCookies.has(key)) {
        item.clearCookie = true;
      }
      platforms.push(item);
    });

    const primaryCodec = $("cfgBiliCodec").value || "AVC";
    const codecOrder = [primaryCodec, ...["AVC", "HEV", "AV1"].filter((c) => c !== primaryCodec)];
    const payload = {
      local_download_dir: $("cfgDownloadDir").value.trim(),
      local_video_quality: $("cfgQuality").value || "1080p",
      bilibili_codec_order: codecOrder,
      proxy: $("cfgProxy").value.trim(),
      source_max_size: Number($("cfgMaxSize").value || 500),
      source_max_minute: Number($("cfgMaxMin").value || 120),
      download_timeout: Number($("cfgTimeout").value || 300),
      local_auto_save: $("cfgAutoSave").checked,
      local_render_card: $("cfgRenderCard").checked,
      local_save_metadata: $("cfgSaveMeta").checked,
      platforms,
    };

    const btn = $("btnSaveConfig");
    btn.disabled = true;
    try {
      const res = await api("/api/config", { method: "POST", body: JSON.stringify(payload) });
      if (!res.ok) throw new Error(res.error || "保存失败");
      toast("配置已保存并热重载生效");
      await loadConfig();
      await loadHealth();
    } catch (e) {
      toast(`保存失败: ${e.message}`, "err");
    } finally {
      btn.disabled = false;
    }
  }

  function scheduleDetect() {
    clearTimeout(state.detectTimer);
    const text = $("linkInput").value.trim();
    if (!text) {
      $("detectStrip").innerHTML = "";
      return;
    }
    state.detectTimer = setTimeout(async () => {
      try {
        const res = await api("/api/detect", { method: "POST", body: JSON.stringify({ text }) });
        const strip = $("detectStrip");
        strip.innerHTML = "";
        (res.matches || []).forEach((m) => {
          const pill = document.createElement("span");
          pill.className = "detect-pill";
          pill.textContent = `已识别 [${m.displayName}] ${m.link}`;
          strip.appendChild(pill);
        });
      } catch (_e) {
        // ignore live preview error
      }
    }, 240);
  }

  async function doParse() {
    const text = $("linkInput").value.trim();
    if (!text) {
      toast("请先粘贴链接或分享文案", "err");
      return;
    }
    const btn = $("btnParse");
    btn.disabled = true;
    $("parseSpinner").classList.remove("hidden");
    $("parseBtnText").textContent = "解析下载中...";
    $("errorBanner").classList.add("hidden");

    try {
      const res = await api("/api/parse", {
        method: "POST",
        body: JSON.stringify({
          text,
          autoSave: $("chkAutoSave").checked,
          renderCard: $("chkRenderCard").checked,
          quality: $("selQuality").value,
        }),
      });
      if (res.results && res.results.length > 0) {
        state.results = [...res.results, ...state.results].slice(0, 20);
        renderResults();
        toast(`解析完成：成功 ${res.results.length} 条`);
      }
      const errMsgs = [];
      if (res.error) errMsgs.push(res.error);
      (res.errors || []).forEach((er) => errMsgs.push(`${er.link} -> ${er.error}`));
      if (errMsgs.length > 0) {
        $("errorBanner").textContent = errMsgs.join("\n");
        $("errorBanner").classList.remove("hidden");
        if (!res.results || res.results.length === 0) toast("解析失败，请查看错误提示", "err");
      }
      loadHealth();
    } catch (e) {
      $("errorBanner").textContent = `请求异常: ${e.message}`;
      $("errorBanner").classList.remove("hidden");
      toast(`解析异常: ${e.message}`, "err");
    } finally {
      btn.disabled = false;
      $("parseSpinner").classList.add("hidden");
      $("parseBtnText").textContent = "✨ 立即解析";
    }
  }

  async function openFolder(path = "") {
    try {
      const res = await api("/api/open-folder", { method: "POST", body: JSON.stringify({ path }) });
      if (!res.ok) throw new Error(res.error || "打开失败");
    } catch (e) {
      toast(`打开目录失败: ${e.message}`, "err");
    }
  }

  async function saveRecord(recordId, itemIndex = null, includeCard = true) {
    try {
      const res = await api("/api/save", {
        method: "POST",
        body: JSON.stringify({ recordId, itemIndex, includeCard }),
      });
      if (!res.ok) throw new Error(res.error || "保存失败");
      if (res.record) {
        const idx = state.results.findIndex((r) => r.id === recordId);
        if (idx >= 0) {
          state.results[idx] = res.record;
          renderResults();
        }
      }
      toast(`已保存 ${res.count} 个文件到 ${res.savedDir}`);
    } catch (e) {
      toast(`保存失败: ${e.message}`, "err");
    }
  }

  function openLightbox(images, startIndex) {
    if (!images.length) return;
    state.lightboxImages = images;
    state.lightboxIndex = startIndex;
    updateLightbox();
    $("lightbox").classList.remove("hidden");
  }

  function updateLightbox() {
    const cur = state.lightboxImages[state.lightboxIndex];
    if (!cur) return;
    $("lbImg").src = cur.url;
    $("lbCaption").textContent = `${state.lightboxIndex + 1} / ${state.lightboxImages.length}${cur.caption ? " · " + cur.caption : ""}`;
    $("lbPrev").classList.toggle("hidden", state.lightboxImages.length <= 1);
    $("lbNext").classList.toggle("hidden", state.lightboxImages.length <= 1);
  }

  function closeLightbox() {
    $("lightbox").classList.add("hidden");
    $("lbImg").src = "";
  }

  function buildMediaGrid(record, items, isRepost = false) {
    const grid = document.createElement("div");
    const onlyOneVideo = items.length === 1 && items[0].kind === "video";
    grid.className = `media-grid${onlyOneVideo ? " single-video" : ""}`;

    const imageList = items
      .filter((it) => (it.kind === "image" || it.kind === "graphics") && it.mediaUrl)
      .map((it) => ({ url: it.mediaUrl, caption: it.alt || it.text || it.filename }));

    items.forEach((it) => {
      if (it.kind === "text") {
        const txtBox = document.createElement("div");
        txtBox.className = "result-text";
        txtBox.textContent = it.text || "";
        grid.appendChild(txtBox);
        return;
      }

      const box = document.createElement("div");
      box.className = "media-item";

      const prev = document.createElement("div");
      prev.className = "media-preview";

      if (it.kind === "video" && it.mediaUrl) {
        const video = document.createElement("video");
        video.controls = true;
        video.preload = "metadata";
        video.src = it.mediaUrl;
        if (it.coverUrl) video.poster = it.coverUrl;
        prev.appendChild(video);
      } else if (it.kind === "audio" && it.mediaUrl) {
        const audio = document.createElement("audio");
        audio.controls = true;
        audio.src = it.mediaUrl;
        prev.appendChild(audio);
      } else if ((it.kind === "image" || it.kind === "graphics") && it.mediaUrl) {
        const img = document.createElement("img");
        img.src = it.mediaUrl;
        img.loading = "lazy";
        img.alt = it.alt || it.filename || "图片";
        const lbIdx = imageList.findIndex((x) => x.url === it.mediaUrl);
        img.addEventListener("click", () => openLightbox(imageList, Math.max(0, lbIdx)));
        prev.appendChild(img);
      } else {
        const ph = document.createElement("div");
        ph.style.padding = "28px 14px";
        ph.style.color = "#8ea1be";
        ph.textContent = `📄 ${it.filename || "文件"}`;
        prev.appendChild(ph);
      }
      box.appendChild(prev);

      if (it.text || it.alt) {
        const cap = document.createElement("div");
        cap.className = "media-caption";
        cap.textContent = [it.text, it.alt].filter(Boolean).join("\n");
        box.appendChild(cap);
      }

      const foot = document.createElement("div");
      foot.className = "media-foot";

      const info = document.createElement("div");
      const nameSpan = document.createElement("div");
      nameSpan.className = "media-name";
      nameSpan.title = it.filename || "";
      nameSpan.textContent = it.filename || it.kind;
      const metaSpan = document.createElement("div");
      const dur = fmtDuration(it.duration);
      metaSpan.textContent = [fmtBytes(it.sizeBytes), dur].filter(Boolean).join(" · ");
      info.append(nameSpan, metaSpan);

      const btns = document.createElement("div");
      btns.className = "media-btns";

      if (!isRepost && it.cacheRelPath) {
        const saveBtn = document.createElement("button");
        saveBtn.className = it.savedPath ? "btn btn-sm btn-success" : "btn btn-sm btn-ghost";
        saveBtn.textContent = it.savedPath ? "✓ 打开位置" : "💾 保存";
        saveBtn.addEventListener("click", () => {
          if (it.savedPath) {
            openFolder(it.savedPath);
          } else {
            saveRecord(record.id, it.index, false);
          }
        });
        btns.appendChild(saveBtn);
      }

      if (it.downloadUrl) {
        const dl = document.createElement("a");
        dl.className = "btn btn-sm btn-ghost";
        dl.href = it.downloadUrl;
        dl.textContent = "⬇";
        dl.title = "浏览器下载";
        btns.appendChild(dl);
      }

      foot.append(info, btns);
      box.appendChild(foot);
      grid.appendChild(box);
    });

    return grid;
  }

  function renderResultCard(rec) {
    const card = document.createElement("article");
    card.className = "result-card";

    const head = document.createElement("div");
    head.className = "result-header";

    const meta = document.createElement("div");
    meta.className = "result-meta";
    if (rec.author && rec.author.avatarUrl) {
      const av = document.createElement("img");
      av.className = "avatar";
      av.src = rec.author.avatarUrl;
      av.alt = rec.author.name || "";
      meta.appendChild(av);
    }

    const titleWrap = document.createElement("div");
    titleWrap.className = "result-title-wrap";
    const badges = document.createElement("div");
    badges.className = "badge-row";

    const pBadge = document.createElement("span");
    pBadge.className = "plat-badge";
    pBadge.textContent = rec.platform.displayName || rec.platform.name;
    badges.appendChild(pBadge);

    const subText = [
      rec.author && rec.author.name ? `@${rec.author.name}` : "",
      rec.formattedTime || "",
      rec.elapsedSec ? `${rec.elapsedSec}s` : "",
      `${(rec.items || []).length} 项媒体`,
    ].filter(Boolean).join(" · ");
    const subSpan = document.createElement("span");
    subSpan.className = "meta-sub";
    subSpan.textContent = subText;
    badges.appendChild(subSpan);

    if (rec.url) {
      const origA = document.createElement("a");
      origA.href = rec.url;
      origA.target = "_blank";
      origA.rel = "noopener noreferrer";
      origA.className = "meta-sub";
      origA.style.color = "#38bdf8";
      origA.textContent = "原链接 ↗";
      badges.appendChild(origA);
    }

    const h3 = document.createElement("h3");
    h3.className = "result-title";
    h3.textContent = rec.title || "(无标题内容)";
    titleWrap.append(badges, h3);
    meta.appendChild(titleWrap);

    const actions = document.createElement("div");
    actions.className = "result-actions";

    const btnSaveAll = document.createElement("button");
    btnSaveAll.className = rec.savedDir ? "btn btn-sm btn-success" : "btn btn-sm btn-primary";
    btnSaveAll.textContent = rec.savedDir ? "✅ 已保存（重新归档）" : "💾 全部保存到本地";
    btnSaveAll.addEventListener("click", () => saveRecord(rec.id, null, true));
    actions.appendChild(btnSaveAll);

    if (rec.savedDir) {
      const btnOpen = document.createElement("button");
      btnOpen.className = "btn btn-sm btn-ghost";
      btnOpen.textContent = "📂 打开文件夹";
      btnOpen.addEventListener("click", () => openFolder(rec.savedDir));
      actions.appendChild(btnOpen);
    }

    if (rec.cardImageUrl) {
      const btnCard = document.createElement("button");
      btnCard.className = "btn btn-sm btn-ghost";
      btnCard.textContent = "🖼 查看信息卡片";
      btnCard.addEventListener("click", () => openLightbox([{ url: rec.cardImageUrl, caption: `${rec.platform.displayName} 渲染卡片` }], 0));
      actions.appendChild(btnCard);
    }

    const btnCopy = document.createElement("button");
    btnCopy.className = "btn btn-sm btn-ghost";
    btnCopy.textContent = "📋 复制文案";
    btnCopy.addEventListener("click", async () => {
      const full = [rec.title, rec.text, rec.url].filter(Boolean).join("\n\n");
      try {
        await writeClipboardText(full);
        toast("已复制标题、正文和原链");
      } catch (_e) {
        toast("复制失败，请手动复制", "err");
      }
    });
    actions.appendChild(btnCopy);

    head.append(meta, actions);
    card.appendChild(head);

    if (rec.savedDir) {
      const sb = document.createElement("div");
      sb.className = "saved-banner";
      const left = document.createElement("span");
      left.append("已保存至 ");
      const code = document.createElement("code");
      code.textContent = rec.savedDir;
      left.appendChild(code);
      const openBtn = document.createElement("button");
      openBtn.className = "btn btn-sm btn-success";
      openBtn.textContent = "📂 打开位置";
      openBtn.addEventListener("click", () => openFolder(rec.savedDir));
      sb.append(left, openBtn);
      card.appendChild(sb);
    }

    if (rec.extraInfo) {
      const ex = document.createElement("div");
      ex.className = "extra-info";
      ex.textContent = rec.extraInfo;
      card.appendChild(ex);
    }

    if (rec.text && rec.text !== rec.title) {
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "result-text";
      bodyDiv.textContent = rec.text;
      card.appendChild(bodyDiv);
    }

    if (rec.items && rec.items.length > 0) {
      card.appendChild(buildMediaGrid(rec, rec.items, false));
    }

    if (rec.repost) {
      const rp = document.createElement("div");
      rp.className = "repost-box";
      const lbl = document.createElement("div");
      lbl.className = "repost-label";
      lbl.textContent = `转发原帖 · ${(rec.repost.author && rec.repost.author.name) || rec.repost.platform.displayName}`;
      rp.appendChild(lbl);
      if (rec.repost.title || rec.repost.text) {
        const t = document.createElement("div");
        t.className = "result-text";
        t.textContent = [rec.repost.title, rec.repost.text].filter(Boolean).join("\n");
        rp.appendChild(t);
      }
      if (rec.repost.items && rec.repost.items.length > 0) {
        rp.appendChild(buildMediaGrid(rec, rec.repost.items, true));
      }
      card.appendChild(rp);
    }

    if (rec.warnings && rec.warnings.length > 0) {
      const wb = document.createElement("div");
      wb.className = "banner banner-warn";
      wb.textContent = rec.warnings.join("；");
      card.appendChild(wb);
    }

    return card;
  }

  function renderResults() {
    const box = $("resultsContainer");
    box.innerHTML = "";
    if (!state.results.length) {
      box.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">🎬</div>
          <h3>贴入任意平台链接即可开始</h3>
          <p>支持 B站、抖音、小红书、微博、快手、X/Twitter、YouTube、TikTok、Instagram、小黑盒、知乎、A站、网易云、NGA 等 18 个平台，纯本地解析零 AI 额度消耗。</p>
        </div>`;
      return;
    }
    state.results.forEach((rec) => box.appendChild(renderResultCard(rec)));
  }

  async function loadHistory() {
    const q = encodeURIComponent($("historySearch").value.trim());
    const p = encodeURIComponent($("historyPlatform").value);
    const res = await api(`/api/history?limit=60&q=${q}&platform=${p}`);
    const list = $("historyList");
    list.innerHTML = "";
    const items = res.items || [];
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "暂无解析历史记录";
      list.appendChild(empty);
      return;
    }

    items.forEach((rec) => {
      const card = document.createElement("div");
      card.className = "history-card";

      const top = document.createElement("div");
      top.className = "history-top";
      const badge = document.createElement("span");
      badge.className = "plat-badge";
      badge.textContent = rec.platform.displayName || rec.platform.name;
      const tm = document.createElement("span");
      tm.className = "meta-sub";
      tm.textContent = new Date((rec.createdAt || 0) * 1000).toLocaleString("zh-CN");
      top.append(badge, tm);

      const title = document.createElement("div");
      title.className = "history-title";
      title.textContent = rec.title || rec.text || rec.url || "(无标题)";

      const sub = document.createElement("div");
      sub.className = "meta-sub";
      sub.textContent = `${(rec.author && rec.author.name) || "未知作者"} · ${(rec.items || []).length} 项媒体${rec.savedDir ? " · 已保存" : ""}`;

      const foot = document.createElement("div");
      foot.className = "history-foot";

      const leftBtns = document.createElement("div");
      leftBtns.style.display = "flex";
      leftBtns.style.gap = "6px";

      const btnView = document.createElement("button");
      btnView.className = "btn btn-sm btn-ghost";
      btnView.textContent = "在工作台打开";
      btnView.addEventListener("click", () => {
        state.results = [rec, ...state.results.filter((r) => r.id !== rec.id)].slice(0, 20);
        renderResults();
        switchTab("workspace");
      });
      leftBtns.appendChild(btnView);

      if (rec.savedDir) {
        const btnDir = document.createElement("button");
        btnDir.className = "btn btn-sm btn-success";
        btnDir.textContent = "📂 文件夹";
        btnDir.addEventListener("click", () => openFolder(rec.savedDir));
        leftBtns.appendChild(btnDir);
      }

      const btnDel = document.createElement("button");
      btnDel.className = "btn btn-sm btn-danger-ghost";
      btnDel.textContent = "删除";
      btnDel.addEventListener("click", async () => {
        await api(`/api/history/${encodeURIComponent(rec.id)}`, { method: "DELETE" });
        loadHistory();
      });

      foot.append(leftBtns, btnDel);
      card.append(top, title, sub, foot);
      list.appendChild(card);
    });
  }

  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.addEventListener("click", () => switchTab(b.dataset.tab));
    });

    $("btnOpenRoot").addEventListener("click", () => openFolder(""));
    $("btnOpenCfgDir").addEventListener("click", () => openFolder(""));
    $("btnPickCfgDir").addEventListener("click", async () => {
      const desk = getDesktopApi();
      if (!desk || typeof desk.pick_folder !== "function") return;
      try {
        const picked = await desk.pick_folder($("cfgDownloadDir").value.trim());
        if (picked) {
          $("cfgDownloadDir").value = picked;
          toast("已选择目录，别忘了点击下方保存");
        }
      } catch (e) {
        toast(`选择目录失败: ${e.message}`, "err");
      }
    });
    $("btnParse").addEventListener("click", doParse);
    $("selQuality").addEventListener("change", async () => {
      const q = $("selQuality").value;
      try {
        await api("/api/config", { method: "POST", body: JSON.stringify({ local_video_quality: q }) });
        await loadConfig();
        await loadHealth();
        toast(`已切换清晰度为 ${$("selQuality").selectedOptions[0].textContent}`);
      } catch (e) {
        toast(`切换清晰度失败: ${e.message}`, "err");
      }
    });
    $("cfgQuality").addEventListener("change", () => {
      const mapBili = { best: "_8K", "4k": "_4K", "1080p60": "_1080P_60", "1080p": "_1080P", "720p": "_720P", "480p": "_480P" };
      const mapIwara = { best: "Source", "4k": "Source", "1080p60": "Source", "1080p": "Source", "720p": "540", "480p": "360" };
      const q = $("cfgQuality").value;
      const biliSel = document.querySelector('#platformConfigRows tr[data-key="bilibili"] .plat-quality');
      if (biliSel && mapBili[q]) biliSel.value = mapBili[q];
      const iwaraSel = document.querySelector('#platformConfigRows tr[data-key="iwara"] .plat-quality');
      if (iwaraSel && mapIwara[q]) iwaraSel.value = mapIwara[q];
    });
    $("linkInput").addEventListener("input", scheduleDetect);
    $("linkInput").addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        doParse();
      }
    });

    $("btnClearInput").addEventListener("click", () => {
      $("linkInput").value = "";
      $("detectStrip").innerHTML = "";
      $("linkInput").focus();
    });

    $("btnPasteClip").addEventListener("click", async () => {
      try {
        const clip = await readClipboardText();
        if (!clip.trim()) {
          toast("剪贴板为空", "err");
          return;
        }
        $("linkInput").value = clip.trim();
        scheduleDetect();
        toast("已粘贴剪贴板内容");
      } catch (_e) {
        toast("请直接点输入框按 Ctrl+V 粘贴（浏览器限制自动读取）", "err");
      }
    });

    $("btnRefreshHistory").addEventListener("click", loadHistory);
    $("historySearch").addEventListener("input", () => loadHistory());
    $("historyPlatform").addEventListener("change", () => loadHistory());
    $("btnClearHistory").addEventListener("click", async () => {
      if (!confirm("确定清空所有解析历史记录？（不会删除已保存到下载目录的文件）")) return;
      await api("/api/history/clear", { method: "POST" });
      toast("已清空历史记录");
      loadHistory();
    });

    $("btnUseSysProxy").addEventListener("click", () => {
      if (state.config && state.config.detected_windows_proxy) {
        $("cfgProxy").value = state.config.detected_windows_proxy;
        toast("已填入系统代理，别忘了点击下方保存");
      } else {
        toast("未检测到开启中的 Windows 系统代理", "err");
      }
    });

    $("btnSaveConfig").addEventListener("click", saveConfig);
    $("btnClearCache").addEventListener("click", async () => {
      const res = await api("/api/cache/clear", { method: "POST" });
      toast(`已清理 ${res.deletedFiles} 个缓存文件，释放 ${fmtBytes(res.freedBytes)}`);
      loadConfig();
      loadHealth();
    });

    $("lbClose").addEventListener("click", closeLightbox);
    $("lightbox").addEventListener("click", (e) => {
      if (e.target === $("lightbox")) closeLightbox();
    });
    $("lbPrev").addEventListener("click", () => {
      state.lightboxIndex = (state.lightboxIndex - 1 + state.lightboxImages.length) % state.lightboxImages.length;
      updateLightbox();
    });
    $("lbNext").addEventListener("click", () => {
      state.lightboxIndex = (state.lightboxIndex + 1) % state.lightboxImages.length;
      updateLightbox();
    });
    document.addEventListener("keydown", (e) => {
      if ($("lightbox").classList.contains("hidden")) return;
      if (e.key === "Escape") closeLightbox();
      if (e.key === "ArrowLeft") $("lbPrev").click();
      if (e.key === "ArrowRight") $("lbNext").click();
    });
  }

  async function init() {
    bindEvents();
    enableDesktopFeatures();
    window.addEventListener("pywebviewready", enableDesktopFeatures);
    await Promise.all([loadHealth(), loadConfig()]);
  }

  init();
})();
