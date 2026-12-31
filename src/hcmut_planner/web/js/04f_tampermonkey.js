  const TM_MIN_COMPAT_VERSION = "1.2.0";
  const TM_EXPECTED_VERSION = "1.2.8";

  function compareSemver(a, b) {
    const pa = String(a || "")
      .trim()
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const pb = String(b || "")
      .trim()
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const len = Math.max(pa.length, pb.length, 3);
    for (let i = 0; i < len; i += 1) {
      const da = pa[i] || 0;
      const db = pb[i] || 0;
      if (da !== db) return da > db ? 1 : -1;
    }
    return 0;
  }

  function detectTampermonkeyStoreTarget(ua) {
    const s = String(ua || "");
    if (/Edg\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Edge",
        url: "https://microsoftedge.microsoft.com/addons/detail/tampermonkey/iikmkjmpaadaobahmlepeloendndfphd",
      };
    }
    if (/Firefox\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Firefox",
        url: "https://addons.mozilla.org/firefox/addon/tampermonkey/",
      };
    }
    if (/Chrome\//i.test(s)) {
      return {
        label: "Tampermonkey ↗",
        title: "Cài tiện ích mở rộng Tampermonkey cho trình duyệt Chrome",
        url: "https://chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo",
      };
    }
    return {
      label: "Tampermonkey ↗",
      title: "Cài tiện ích mở rộng Tampermonkey trên trình duyệt",
      url: "https://www.tampermonkey.net/",
    };
  }

  function detectBrowserExtensionsTarget(ua) {
    const s = String(ua || "");
    if (/Edg\//i.test(s)) {
      return {
        url: "edge://extensions",
        label: "edge://extensions",
        needsAllowUserScripts: true,
        browser: "Edge",
      };
    }
    if (/Firefox\//i.test(s)) {
      return {
        url: "about:addons",
        label: "about:addons",
        needsAllowUserScripts: false,
        browser: "Firefox",
      };
    }
    return {
      url: "chrome://extensions",
      label: "chrome://extensions",
      needsAllowUserScripts: true,
      browser: "Chrome",
    };
  }

  function detectInstalledTampermonkeyVersion() {
    return String(document.documentElement?.dataset?.bkplanTmVersion || "").trim();
  }

  function syncTampermonkeyInstallBadge() {
    const badge = $("tmInstallState");
    const extBtn = $("btnInstallTmExtension");
    const installBtn = $("btnInstallTampermonkey");
    const moreUpdateBtn = $("btnTmMoreUpdate");
    const installedVer = detectInstalledTampermonkeyVersion();
    const isBreaking =
      Boolean(installedVer) && compareSemver(installedVer, TM_MIN_COMPAT_VERSION) < 0;
    const hasMinorUpdate =
      Boolean(installedVer) &&
      !isBreaking &&
      compareSemver(installedVer, TM_EXPECTED_VERSION) < 0;
    const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
    const storeTarget = detectTampermonkeyStoreTarget(ua);
    const extTarget = detectBrowserExtensionsTarget(ua);

    const syncSetupStrip = (stripEl, allowStepEl, codeEl, copyBtnEl) => {
      if (stripEl) {
        stripEl.hidden = Boolean(installedVer);
      }
      if (codeEl) {
        codeEl.textContent = extTarget.label;
      }
      if (allowStepEl && typeof allowStepEl.querySelectorAll === "function") {
        allowStepEl.querySelectorAll("[data-tm-allow-chromium]").forEach((el) => {
          el.hidden = !extTarget.needsAllowUserScripts;
        });
        allowStepEl.querySelectorAll("[data-tm-allow-firefox]").forEach((el) => {
          el.hidden = Boolean(extTarget.needsAllowUserScripts);
        });
      }
      if (copyBtnEl) {
        copyBtnEl.hidden = !extTarget.needsAllowUserScripts;
        copyBtnEl.title = `Copy ${extTarget.url} để dán lên thanh địa chỉ trình duyệt`;
      }
    };

    const applyBadgeState = (el) => {
      if (!el) return;
      el.classList.remove("is-ready", "is-outdated", "is-missing");
      if (!installedVer) {
        el.classList.add("is-missing");
        el.textContent = "Chưa cài trợ lý";
      } else if (isBreaking) {
        el.classList.add("is-outdated");
        el.textContent = "Cần cập nhật";
      } else {
        el.classList.add("is-ready");
        el.textContent = "Đã sẵn sàng";
      }
    };

    if (extBtn) {
      extBtn.href = storeTarget.url;
      extBtn.textContent = storeTarget.label;
      extBtn.title = storeTarget.title;
      extBtn.hidden = Boolean(installedVer);
    }
    applyBadgeState(badge);
    syncSetupStrip(
      $("tmSetupStrip"),
      $("tmSetupAllowStep"),
      $("tmExtUrlCode"),
      $("btnCopyExtUrl")
    );
    const isReady = Boolean(installedVer && !isBreaking);
    if ($("tmHelperBar")) {
      $("tmHelperBar").classList.toggle("tm-is-ready", isReady);
    }
    const launchBtn = $("btnLaunchMybkHighlight");
    if (launchBtn) {
      launchBtn.classList.toggle("is-tm-ready", isReady);
      launchBtn.classList.toggle("is-tm-missing", !installedVer);
      launchBtn.title = isReady
        ? "Trợ lý Tampermonkey đã sẵn sàng — mở MyBK ĐKMH và tự động tô sáng từng môn"
        : "Mở MyBK ĐKMH kèm dữ liệu phương án (cài thêm Trợ lý ở bên dưới để tự tô sáng)";
    }
    if (installBtn) {
      if (!installedVer) {
        installBtn.hidden = false;
        installBtn.textContent = "Cài trợ lý";
        installBtn.classList.add("btn-primary");
        installBtn.classList.remove("btn-secondary");
      } else if (isBreaking) {
        installBtn.hidden = false;
        installBtn.textContent = "Cập nhật trợ lý";
        installBtn.classList.add("btn-primary");
        installBtn.classList.remove("btn-secondary");
      } else {
        installBtn.hidden = true;
      }
    }
    if (moreUpdateBtn) {
      if (installedVer && !isBreaking) {
        moreUpdateBtn.hidden = false;
        moreUpdateBtn.textContent = hasMinorUpdate ? "Cập nhật trợ lý" : "Cài lại trợ lý";
      } else {
        moreUpdateBtn.hidden = true;
      }
    }

    // Keep no-login Share -> Tampermonkey card synced live with userscript status
    const shareBadge = $("shareTmInstallState");
    const shareCard = $("shareTmCard");
    const shareLinks = $("shareTmInstallLinks");
    const shareExtBtn = $("btnShareInstallTmExt");
    const shareScriptBtn = $("btnShareInstallTmScript");
    applyBadgeState(shareBadge);
    syncSetupStrip(
      $("shareTmSetupStrip"),
      $("shareTmSetupAllowStep"),
      $("shareTmExtUrlCode"),
      $("btnShareCopyExtUrl")
    );
    if (shareCard) {
      shareCard.classList.toggle("tm-is-ready", isReady);
    }
    if (shareExtBtn) {
      shareExtBtn.href = storeTarget.url;
      shareExtBtn.textContent = storeTarget.label;
      shareExtBtn.title = storeTarget.title;
      shareExtBtn.hidden = Boolean(installedVer);
    }
    if (shareScriptBtn) {
      if (!installedVer) {
        shareScriptBtn.hidden = false;
        shareScriptBtn.textContent = "Cài trợ lý";
      } else if (isBreaking) {
        shareScriptBtn.hidden = false;
        shareScriptBtn.textContent = "Cập nhật trợ lý";
      } else {
        shareScriptBtn.hidden = true;
      }
    }
    if (shareLinks) {
      shareLinks.hidden = isReady;
    }
  }

  function encodePayloadToBase64Url(payload) {
    try {
      const jsonStr = JSON.stringify(payload);
      const bytes = new TextEncoder().encode(jsonStr);
      let binary = "";
      for (let i = 0; i < bytes.length; i += 1) {
        binary += String.fromCharCode(bytes[i]);
      }
      return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    } catch {
      return "";
    }
  }

  function pushPayloadToTampermonkey(payload) {
    if (!payload || typeof window === "undefined") return false;
    try {
      window.postMessage(
        { type: "bkplan-tm-push", payload },
        window.location.origin
      );
      return true;
    } catch {
      return false;
    }
  }

  function mapStepToTampermonkeyAction(rawAction) {
    const act = String(rawAction || "").trim().toUpperCase();
    if (act === "ĐĂNG KÝ MỚI Đ2") return "new";
    if (act === "ĐỔI NHÓM Đ1") return "swap_d1";
    if (act === "HỦY MÔN Đ1") return "drop_d1";
    return "keep_d1";
  }

  function computeStepHotness(step, result) {
    const code = String(step?.code || "").trim().toUpperCase();
    const targetGrp = normalizeGroupKey(step?.to_group || step?.group || "");
    const secs = Array.isArray(result?.course_sections?.[code]) ? result.course_sections[code] : [];

    const secRem = (sec) => {
      if (!sec) return null;
      if (sec.remaining != null && Number.isFinite(Number(sec.remaining))) return Number(sec.remaining);
      if (sec.capacity != null && sec.registered != null) {
        return Math.max(0, Number(sec.capacity) - Number(sec.registered));
      }
      return null;
    };

    const openGroupsCount = secs.filter((s) => {
      const r = secRem(s);
      return r == null ? !s.is_full : r > 0;
    }).length;

    let matchedSec = targetGrp
      ? secs.find((s) => sectionMatchesGroup(s, targetGrp)) || null
      : null;
    if (!matchedSec && secs.length === 1) matchedSec = secs[0];

    let remaining = secRem(matchedSec);
    let capacity =
      matchedSec?.capacity != null && Number.isFinite(Number(matchedSec.capacity))
        ? Number(matchedSec.capacity)
        : null;

    if (remaining == null && step?.seats) {
      const m = String(step.seats).match(/(\d+)\s*\/\s*(\d+)/);
      if (m) {
        const reg = Number(m[1]);
        const cap = Number(m[2]);
        if (Number.isFinite(reg) && Number.isFinite(cap) && cap > 0) {
          capacity = cap;
          remaining = Math.max(0, cap - reg);
        }
      }
    }

    const cand = (result?.candidates || []).find(
      (c) => String(c?.code || "").trim().toUpperCase() === code
    );
    const d1Info = (result?.d1_courses || []).find(
      (d) => String(d?.code || "").trim().toUpperCase() === code
    );
    const unlocksCnt = Number(
      cand?.transitive_unlocks_tq_count ??
        d1Info?.transitive_unlocks_tq_count ??
        cand?.unlocks_tq_codes?.length ??
        0
    );
    const isMandatory = Boolean(cand?.tier === 1 || cand?.is_failed_retake);

    const ratio = capacity && capacity > 0 && remaining != null ? remaining / capacity : 1;
    let level = "calm";
    if (
      (remaining != null && remaining <= 5) ||
      (capacity && capacity > 0 && remaining != null && ratio <= 0.15) ||
      (openGroupsCount === 1 && remaining != null && remaining <= 12)
    ) {
      level = "hot";
    } else if (
      (remaining != null && remaining <= 15) ||
      Boolean(step?.tight) ||
      openGroupsCount === 1
    ) {
      level = "tight";
    }

    const remLabel = remaining != null ? `còn ${remaining}` : String(step?.seats || "—");
    const label =
      level === "hot"
        ? `🔥 Rất nóng · ${remLabel}`
        : level === "tight"
          ? `⚡ Chặt · ${remLabel}`
          : `✓ Thoáng · ${remLabel}`;

    let score = level === "hot" ? 300 : level === "tight" ? 180 : 60;
    if (remaining != null) score += Math.max(0, 60 - Math.min(60, remaining * 2));
    if (openGroupsCount === 1) score += 35;
    if (isMandatory) score += 25;
    score += Math.min(30, unlocksCnt * 6);

    return {
      level,
      label,
      remaining,
      capacity,
      openGroupsCount,
      singleGroup: openGroupsCount === 1,
      score,
    };
  }

