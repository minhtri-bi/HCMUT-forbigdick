// ==UserScript==
// @name         BK Plan — Trợ lý tô sáng MyBK DKMH (Chỉ đọc 100%)
// @namespace    https://github.com/minhtri-bi/HCMUT-forbigdick
// @version      1.2.8
// @updateURL    https://bk-app.up.railway.app/static/bkplan-dkmh-highlighter.user.js
// @downloadURL  https://bk-app.up.railway.app/static/bkplan-dkmh-highlighter.user.js
// @description  Trợ lý 3 màn hình MyBK DKMH theo phương án BK Plan: tự mở đúng Đợt ĐKMH & nút Đăng ký/Hiệu chỉnh (chỉ đọc), tô sáng & cuộn mượt khi hủy/đổi môn Đ1, tự đối chiếu Đ1 khi mở từ mã chia sẻ, tự điền & tìm từng môn rồi dừng chờ bạn tự bấm Chọn/Hủy. Tuyệt đối không tự đăng ký, không tự hủy, không gửi yêu cầu mạng.
// @match        https://mybk.hcmut.edu.vn/dkmh/*
// @match        https://bk-app.up.railway.app/*
// @match        http://127.0.0.1:*/*
// @match        http://localhost:*/*
// @grant        GM_setValue
// @grant        GM_getValue
// @grant        GM_addValueChangeListener
// @run-at       document-idle
// ==/UserScript==

(() => {
  "use strict";

  /* ==== tm/01_readonly_guard.js ==== */
  const APP_ID = "bk-plan-dkmh-highlighter";
  const SCRIPT_VERSION = "1.2.8";
  const STORAGE_KEY = "bkplan_dkmh_targets_v1";
  const CUSTOM_HOSTS_STORAGE_KEY = "bkplan_allowed_hosts_v1";
  const HUD_ID = "bkplan-tm-hud";
  const STYLE_ID = "bkplan-tm-style";
  const SEARCH_GUIDE_ID = "bkplan-tm-search-guide";
  const SCREEN2_CALLOUT_ID = "bkplan-tm-screen2-callout";
  const DEBOUNCE_MS = 120;
  const ADVANCE_SETTLE_MS = 400;
  const MAX_HASH_PAYLOAD_CHARS = 32768;
  const MAX_TARGETS = 60;
  const MAX_FUTURE_TS_SKEW_MS = 60000;
  const USER_SCROLL_COOLDOWN_MS = 5000;
  const ALLOWED_BKPLAN_HOSTS = new Set(["bk-app.up.railway.app", "127.0.0.1", "localhost"]);

  // Shared course/dot/screen patterns used across read-only guards, parsers, and DOM scanners
  const COURSE_CODE_EXACT_RE = /^[A-Z]{2}\d{3}[0-9A-Z]$/;
  const COURSE_CODE_FIND_RE = /\b([A-Z]{2}\d{3}[0-9A-Z])\b/;
  const DOT_CODE_FIND_RE =
    /(?<![A-Za-z0-9_Đđ])((?:HK|DT)\d{3}_[A-ZĐ0-9]+(?:_[A-ZĐ0-9]+)*)(?![A-Za-z0-9_Đđ])/giu;
  const DOT_CODE_TEST_RE =
    /(?<![A-Za-z0-9_Đđ])(?:HK|DT)\d{3}_[A-ZĐ0-9]+(?:_[A-ZĐ0-9]+)*(?![A-Za-z0-9_Đđ])/iu;
  const SCREEN1_DOT_ONCLICK_RE =
    /(?:getLichDangKyByDotDKId|getDanhSachDotDK|ketQuaDangKyView)\s*\(/i;
  const SCREEN2_CTA_EXACT_RE = /^(?:đăng\s*ký\s*\/\s*hiệu\s*chỉnh|hiệu\s*chỉnh\s*đăng\s*ký)$/i;
  const SCREEN2_CTA_ONCLICK_RE = /getDanhSachMonHocDangKy\s*\(/i;

  /* ---- Single Audited Read-Only Interaction Gatekeeper ---- */

  function isElementVisible(node) {
    if (!node || node.nodeType !== 1) return false;
    let cur = node;
    while (cur && cur.nodeType === 1) {
      if (cur.hidden) return false;
      try {
        const cs = window.getComputedStyle(cur);
        if (cs.display === "none" || cs.visibility === "hidden" || cs.opacity === "0") {
          return false;
        }
      } catch {
        // Ignore style read errors.
      }
      cur = cur.parentElement;
    }
    try {
      if (typeof node.getClientRects === "function" && node.getClientRects().length === 0) {
        return false;
      }
      if (typeof node.getBoundingClientRect === "function") {
        const rect = node.getBoundingClientRect();
        if (!(rect.width > 0 && rect.height > 0)) return false;
      }
    } catch {
      // Ignore layout measurement errors in synthetic environments.
    }
    return true;
  }

  function isElementInViewport(node) {
    if (!node || typeof node.getBoundingClientRect !== "function") return false;
    try {
      const rect = node.getBoundingClientRect();
      const vh = window.innerHeight || document.documentElement.clientHeight || 0;
      if (vh <= 0) return true;
      return rect.top >= 0 && rect.bottom <= vh;
    } catch {
      return false;
    }
  }

  // Single Source of Truth (SSOT) write-action guards shared by all read-only scanners and safeReadOnlyInteract()
  const TM_WRITE_FN_RE =
    /(huyKetQua|xoaKetQua|luuKetQua|ketQuaDangKy(?!View\s*\()|dangKyNhom|chonNhom|chuyenNhom|huyMon|xoaMon|doiNhom)/i;
  const TM_KET_QUA_DANG_KY_RE = /ketQuaDangKy/i;
  const TM_NAV_MUTATION_KEYWORDS_RE =
    /(?:^|[^\p{L}\p{N}_])(chon|chọn|huy|hủy|doi|đổi|chuyen\s*nhom|chuyển\s*nhóm|chuyennhom|xoa|xóa|luu|lưu)(?=$|[^\p{L}\p{N}_])/iu;
  const TM_ENROLL_WORD_RE =
    /(?:^|[^\p{L}\p{N}_])(dangky|đăng\s*ký|hieuchinh|hiệu\s*chỉnh)(?=$|[^\p{L}\p{N}_])/iu;
  const TM_WRITE_KEYWORDS_RE =
    /(?:^|[^\p{L}\p{N}_])(chon|chọn|dangky|đăng\s*ký|huy|hủy|doi|đổi|chuyen\s*nhom|chuyển\s*nhóm|chuyennhom|xoa|xóa|luu|lưu|hieuchinh|hiệu\s*chỉnh)(?=$|[^\p{L}\p{N}_])/iu;
  const TM_ROW_MUTATION_KEYWORDS_RE =
    /(?:^|[^\p{L}\p{N}_])(chon|chọn|huy|hủy|doi\s*nhom|đổi\s*nhóm|chuyen\s*nhom|chuyển\s*nhóm|chuyennhom|xoa|xóa)(?=$|[^\p{L}\p{N}_])/iu;

  function isUnsafeSearchSubmitElement(el) {
    if (!el) return true;
    const btnLabelTxt = [el.textContent || "", el.value || ""].join(" ");
    const btnOnclickTxt = String(el.getAttribute("onclick") || "");
    const searchBtnBlob = [
      btnLabelTxt,
      el.id || "",
      el.getAttribute("name") || "",
      btnOnclickTxt,
      el.getAttribute("href") || "",
    ].join(" ");
    const hasSearchCue =
      /(?:^|[^\p{L}\p{N}_])(tim|tìm|search|tra\s*c[uứ]u)(?=$|[^\p{L}\p{N}_])/iu.test(btnLabelTxt) ||
      /searchMonHoc|timKiem|search/i.test(
        btnOnclickTxt + " " + (el.id || "") + " " + (el.getAttribute("name") || "")
      );
    return (
      TM_WRITE_FN_RE.test(searchBtnBlob) ||
      TM_KET_QUA_DANG_KY_RE.test(searchBtnBlob) ||
      TM_NAV_MUTATION_KEYWORDS_RE.test(searchBtnBlob) ||
      (TM_ENROLL_WORD_RE.test(searchBtnBlob) && !hasSearchCue)
    );
  }

  function safeReadOnlyInteract(el, purpose) {
    if (
      purpose !== "search_submit" &&
      purpose !== "expand_course_row" &&
      purpose !== "open_screen1_dot_nav" &&
      purpose !== "open_screen3_nav"
    ) {
      return false;
    }
    if (
      !el ||
      el.nodeType !== 1 ||
      el.disabled ||
      el.getAttribute("aria-disabled") === "true" ||
      !isElementVisible(el)
    ) {
      return false;
    }
    if (el.closest("#" + HUD_ID) || el.closest("#" + SEARCH_GUIDE_ID)) {
      return false;
    }
    // Hard-reject any element inside open modals/dialogs (e.g. "Đổi nhóm lớp" swap modal)
    if (el.closest(".modal") || el.closest('[role="dialog"]')) {
      return false;
    }
    // Hard-reject any element inside section tables (.gridTable) or action column (td:last-child)
    if (el.closest("table.gridTable") || el.closest(".gridTable")) {
      return false;
    }
    if (el.closest("td:last-child")) {
      return false;
    }
    // Hard-reject any element inside registered-course .panel (never allow clicks inside registered panels)
    const searchCtx = findScreen3SearchControls();
    const enclosingPanel = el.closest("div.panel, .panel");
    if (enclosingPanel) {
      const panelTitleEl = enclosingPanel.querySelector(".panel-title, .panel-heading");
      const panelTitleTxt = String(panelTitleEl ? panelTitleEl.textContent : "").trim();
      const isRegisteredCoursePanel =
        COURSE_CODE_FIND_RE.test(panelTitleTxt.toUpperCase()) ||
        /danh\s*sách\s*đã\s*đăng\s*ký/i.test(panelTitleTxt) ||
        (purpose !== "open_screen3_nav" && /đã\s*đăng\s*ký/i.test(panelTitleTxt));
      const isSearchPanel = Boolean(searchCtx && enclosingPanel.contains(searchCtx.input));
      const isNavPurpose = purpose === "open_screen1_dot_nav" || purpose === "open_screen3_nav";
      if (isRegisteredCoursePanel) {
        return false;
      }
      if (!isNavPurpose && !isSearchPanel) {
        return false;
      }
    }

    // Hard-reject any element whose text/value/id/name/onclick/href matches SSOT write-action guards
    // (blocks dangky, huy, chon, hieuchinh, chuyennhom and all mutation handlers).
    const attrBlob = [
      el.id || "",
      el.getAttribute("name") || "",
      el.getAttribute("onclick") || "",
      el.getAttribute("href") || "",
      el.getAttribute("title") || "",
      el.getAttribute("aria-label") || "",
    ].join(" ");
    const metaBlob = [el.textContent || "", el.value || "", attrBlob].join(" ");
    if (TM_WRITE_FN_RE.test(metaBlob)) {
      return false;
    }

    if (purpose === "open_screen1_dot_nav") {
      if (searchCtx) {
        return false;
      }
      if (el.closest('tr[onclick*="getThongTinNhomLopMonHoc"]')) {
        return false;
      }
      const dotRow = el.tagName === "TR" ? el : el.closest("tr");
      if (!dotRow || dotRow.closest("table.gridTable") || dotRow.closest(".gridTable")) {
        return false;
      }
      const rowJoinedText = getRowJoinedText(dotRow);
      const rowOnclickTxt = String(dotRow.getAttribute("onclick") || "");
      const elOnclickTxt = String(el.getAttribute("onclick") || "");
      if (
        TM_WRITE_FN_RE.test(rowOnclickTxt) ||
        TM_NAV_MUTATION_KEYWORDS_RE.test(attrBlob) ||
        TM_ROW_MUTATION_KEYWORDS_RE.test(rowJoinedText)
      ) {
        return false;
      }
      if (!SCREEN1_DOT_ONCLICK_RE.test(elOnclickTxt)) {
        return false;
      }
      if (getScreen1DotLockInfo(el, dotRow).closed) {
        return false;
      }
      if (!DOT_CODE_TEST_RE.test(rowJoinedText)) {
        return false;
      }
    } else if (purpose === "open_screen3_nav") {
      if (el.closest('tr[onclick*="getThongTinNhomLopMonHoc"]')) {
        return false;
      }
      const rawLabel = String(
        el.tagName === "INPUT" ? el.value || "" : el.textContent || ""
      ).trim();
      const onclickTxt = String(el.getAttribute("onclick") || "");
      if (TM_KET_QUA_DANG_KY_RE.test(metaBlob) || TM_NAV_MUTATION_KEYWORDS_RE.test(metaBlob)) {
        return false;
      }
      const hasReadOnlyNavOnclick = SCREEN2_CTA_ONCLICK_RE.test(onclickTxt);
      const hasExactNavLabel = SCREEN2_CTA_EXACT_RE.test(rawLabel);
      if (!hasReadOnlyNavOnclick && !hasExactNavLabel) {
        return false;
      }
    } else if (purpose === "search_submit") {
      if (isUnsafeSearchSubmitElement(el)) {
        return false;
      }
      if (!searchCtx || el !== searchCtx.button || !searchCtx.group.contains(el)) {
        return false;
      }
    } else if (purpose === "expand_course_row") {
      if (el.tagName !== "TR") return false;
      const rowOnclick = String(el.getAttribute("onclick") || "");
      if (!/getThongTinNhomLopMonHoc\s*\(/i.test(rowOnclick)) {
        return false;
      }
      // Run TM_WRITE_KEYWORDS_RE against attributes only (not course title textContent such as
      // "Cơ học lưu chất" or "Chuyển đổi số"), while preserving TR + onclick + panel + TM_WRITE_FN_RE guards.
      if (TM_KET_QUA_DANG_KY_RE.test(attrBlob) || TM_WRITE_KEYWORDS_RE.test(attrBlob)) {
        return false;
      }
    }

    // Single audited read-only interaction point in the entire userscript
    el.click();
    return true;
  }

  /* ==== tm/02_schedule_and_codes.js ==== */
  const GROUP_CODE_RE = /^[A-Za-z][A-Za-z0-9_/-]{1,19}$/;
  const NON_GROUP_TOKEN_RE = /^(?:CN|T[2-8]|CS[12]|HK\d*|LT|BT|TN|TH)$/i;
  const ROOM_OR_PERIOD_TOKEN_RE = /^(?:[A-Z]\d{1,2}[-.]\d{2,4}[A-Z]?|P\d{1,2}(?:-\d{1,2})?)$/i;

  function isValidGroupCode(raw) {
    const s = String(raw || "").trim();
    if (!GROUP_CODE_RE.test(s)) return false;
    if (NON_GROUP_TOKEN_RE.test(s) || ROOM_OR_PERIOD_TOKEN_RE.test(s)) return false;
    return /\d/.test(s);
  }
  const SEATS_RE = /^(\d+)\s*\/\s*(\d+)$/;
  const MAIN_DOT_RE =
    /^(?:HK|DT)(\d{3})_((?:[DĐ]\d+(?:_(?:BS|HC|DC|NC)\d*)?|(?:HC|DC|BS|NC)\d*))$/i;

  function normalizeCode(raw) {
    const clean = String(raw || "").trim().toUpperCase();
    return COURSE_CODE_EXACT_RE.test(clean) ? clean : "";
  }

  function normalizeGroup(raw) {
    return String(raw || "")
      .trim()
      .toUpperCase()
      .replace(/[\s/_-]+/g, "_")
      .replace(/^_+|_+$/g, "");
  }

  function groupsMatch(targetGrp, domGrp) {
    const a = normalizeGroup(targetGrp);
    const b = normalizeGroup(domGrp);
    if (!a || !b) return false;
    if (a === b) return true;
    const aParts = a.split("_").filter(Boolean);
    const bParts = b.split("_").filter(Boolean);
    if (
      aParts.length === 1 &&
      bParts.length === 2 &&
      bParts[0] === bParts[1] &&
      aParts[0] === bParts[0]
    ) {
      return true;
    }
    if (
      bParts.length === 1 &&
      aParts.length === 2 &&
      aParts[0] === aParts[1] &&
      bParts[0] === aParts[0]
    ) {
      return true;
    }
    return false;
  }

  function targetCoreKey(t) {
    if (!t) return "";
    return [
      String(t.action || ""),
      normalizeGroup(t.from_group),
      normalizeGroup(t.to_group),
    ].join("|");
  }


  function parseDayToken(raw) {
    const s = String(raw || "").trim().toLowerCase();
    if (!s) return 0;
    if (s === "cn" || s === "8" || s === "t8" || /chủ\s*nhật|chu\s*nhat/.test(s)) return 8;
    const m = /^(?:thứ\s*|thu\s*|t)?([2-8])$/i.exec(s);
    return m ? Number(m[1]) : 0;
  }

  function parseExplicitDayCell(raw) {
    const s = String(raw || "").trim().toLowerCase();
    if (!s) return 0;
    if (s === "cn" || /^chủ\s*nhật$|^chu\s*nhat$/.test(s)) return 8;
    const m = /^(?:thứ|thu|t)\s*([2-8])$/i.exec(s);
    return m ? Number(m[1]) : 0;
  }

  function parsePeriodsRange(raw) {
    const s = String(raw || "").trim();
    if (!s || /[/:]/.test(s)) return null;
    if (/[a-zA-Z]/.test(s.replace(/tiết|tiet/gi, ""))) return null;
    const nums = [];
    const re = /\d+/g;
    let m;
    while ((m = re.exec(s)) !== null) {
      const n = Number(m[0]);
      if (n >= 1 && n <= 16) nums.push(n);
      else return null;
    }
    if (nums.length === 0) return null;
    let minP = nums[0];
    let maxP = nums[0];
    for (let i = 1; i < nums.length; i++) {
      if (nums[i] < minP) minP = nums[i];
      if (nums[i] > maxP) maxP = nums[i];
    }
    return { start: minP, end: maxP };
  }

  function matchesPositionalWeekMask(s) {
    if (s.length < 3 || s.length > 53) return false;
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (ch !== "-" && ch !== String((i + 1) % 10)) return false;
    }
    return true;
  }

  function parseWeeksCell(raw) {
    const s = String(raw || "").trim();
    if (!s) return [];
    const weeks = [];
    const seen = new Set();
    const pushW = (n) => {
      if (Number.isInteger(n) && n >= 1 && n <= 53 && !seen.has(n)) {
        seen.add(n);
        weeks.push(n);
      }
    };
    if (s.includes("|")) {
      const parts = s.split("|");
      for (let i = 0; i < parts.length; i++) {
        const tok = parts[i].trim();
        if (!tok || tok === "-" || tok === "--" || tok === "0" || tok === "00") continue;
        if (/^\d{1,2}$/.test(tok)) pushW(Number(tok));
      }
      return weeks;
    }
    const rangeMatch = /^(\d{1,2})\s*[-–—]\s*(\d{1,2})$/.exec(s);
    if (rangeMatch && !s.includes("--")) {
      const a = Number(rangeMatch[1]);
      const b = Number(rangeMatch[2]);
      if (a >= 1 && a <= 53 && b >= 1 && b <= 53) {
        if (a <= b) {
          for (let w = a; w <= b; w++) pushW(w);
        } else if (a >= 30 && b <= 15) {
          const yearEnd = a >= 53 ? 53 : 52;
          for (let w = a; w <= yearEnd; w++) pushW(w);
          for (let w = 1; w <= b; w++) pushW(w);
        }
        return weeks;
      }
    }
    if (matchesPositionalWeekMask(s)) {
      for (let i = 0; i < s.length && i < 53; i++) {
        if (s[i] !== "-") pushW(i + 1);
      }
      return weeks;
    }
    if (/^[0-9-]+$/.test(s) && s.includes("-")) {
      const tokens = s.split(/-+/).filter(Boolean);
      const validNums =
        tokens.length >= 2 &&
        tokens.every((tok) => tok.length >= 1 && tok.length <= 2) &&
        tokens.every((tok) => {
          const n = Number(tok);
          return Number.isInteger(n) && n >= 1 && n <= 53;
        });
      if (validNums) {
        const nums = tokens.map((tok) => Number(tok));
        const uniqueNums = new Set(nums);
        if (
          uniqueNums.size === nums.length &&
          (nums.length >= 3 || nums.some((n) => n >= 10))
        ) {
          for (let i = 0; i < nums.length; i++) pushW(nums[i]);
          return weeks;
        }
      }
      if (s.length >= 8 && (s.includes("--") || (s.match(/-/g) || []).length >= 2)) {
        for (let i = 0; i < s.length && i < 53; i++) {
          if (s[i] !== "-") pushW(i + 1);
        }
        return weeks;
      }
    }
    const segs = s.split(/[,;\s]+/).filter(Boolean);
    for (let i = 0; i < segs.length; i++) {
      const rm = /^(\d{1,2})[-–—](\d{1,2})$/.exec(segs[i]);
      if (rm) {
        const a = Number(rm[1]);
        const b = Number(rm[2]);
        if (a >= 1 && a <= 53 && b >= 1 && b <= 53) {
          if (a <= b) {
            for (let w = a; w <= b; w++) pushW(w);
          } else if (a >= 30 && b <= 15) {
            const yearEnd = a >= 53 ? 53 : 52;
            for (let w = a; w <= yearEnd; w++) pushW(w);
            for (let w = 1; w <= b; w++) pushW(w);
          }
        }
      } else if (/^\d{1,2}$/.test(segs[i])) {
        pushW(Number(segs[i]));
      }
    }
    return weeks;
  }

  function slotsShareWeek(a, b) {
    const wa = Array.isArray(a && a.weeks) ? a.weeks : [];
    const wb = Array.isArray(b && b.weeks) ? b.weeks : [];
    if (wa.length === 0 || wb.length === 0) return true;
    const setB = new Set(wb);
    for (let i = 0; i < wa.length; i++) {
      if (setB.has(wa[i])) return true;
    }
    return false;
  }

  function parseScheduleString(scheduleText) {
    const out = [];
    const s = String(scheduleText || "");
    if (!s) return out;
    const re =
      /(?:^|[^\p{L}\p{N}_])(?:(CN|Chủ\s*nhật|Chu\s*nhat)|(?:Thứ|Thu|T)\s*([2-8]))(?=$|[^\p{L}\p{N}_])\s*(?:\(\s*([^)]+)\s*\)|[:\s]+(?:tiết\s*|tiet\s*|p\s*)?(\d{1,2}(?:\s*[-–—]\s*\d{1,2})?)(?=$|[^\p{L}\p{N}_/:]))/giu;
    let m;
    while ((m = re.exec(s)) !== null) {
      const day = m[1] ? 8 : Number(m[2]);
      if (!(day >= 2 && day <= 8)) continue;
      const pr = parsePeriodsRange(m[3] || m[4] || "");
      if (pr) {
        out.push({ day, start: pr.start, end: pr.end, weeks: [] });
      }
    }
    return out;
  }

  function formatDayShort(day) {
    return day === 8 ? "CN" : `T${day}`;
  }

  function formatSlotOverlap(day, start, end) {
    return `${formatDayShort(day)} (${start}–${end})`;
  }

  function extractScheduleSlotsFromPanel(panel) {
    const slots = [];
    if (!panel || typeof panel.querySelectorAll !== "function") return slots;
    const seenKeys = new Set();
    function pushSlot(day, start, end, weeks) {
      if (!(day >= 2 && day <= 8 && start >= 1 && end <= 16 && start <= end)) return;
      const cleanWeeks = Array.isArray(weeks)
        ? weeks.filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
        : [];
      const key = `${day}:${start}:${end}:${cleanWeeks.join(",")}`;
      if (seenKeys.has(key)) return;
      seenKeys.add(key);
      slots.push({ day, start, end, weeks: cleanWeeks });
    }

    const tables = panel.querySelectorAll("table");
    for (let t = 0; t < tables.length; t++) {
      const tbl = tables[t];
      if (tbl.classList && tbl.classList.contains("gridTable")) continue;
      if (typeof tbl.closest === "function") {
        if (tbl.closest("table.gridTable")) continue;
        const tblPanel = tbl.closest(".panel");
        if (tblPanel && tblPanel !== panel) continue;
      }
      let dayColIdx = -1;
      let periodColIdx = -1;
      let weekColIdx = -1;
      const trs = tbl.querySelectorAll("tr");
      for (let r = 0; r < trs.length; r++) {
        const tr = trs[r];
        if (typeof tr.closest === "function") {
          if (tr.closest("table") !== tbl) continue;
          const trPanel = tr.closest(".panel");
          if (trPanel && trPanel !== panel) continue;
        }
        const ths = [];
        const kids = tr.children || [];
        for (let k = 0; k < kids.length; k++) {
          if (kids[k].tagName === "TH") ths.push(kids[k]);
        }
        if (ths.length >= 2) {
          for (let c = 0; c < ths.length; c++) {
            const hTxt = String(ths[c].textContent || "").trim().toLowerCase();
            if (dayColIdx === -1 && /^thứ$|^thu$/.test(hTxt)) dayColIdx = c;
            if (periodColIdx === -1 && /^tiết|^tiet/.test(hTxt)) periodColIdx = c;
            if (weekColIdx === -1 && /^tuần|^tuan|^week/.test(hTxt)) weekColIdx = c;
          }
          continue;
        }

        const tds = getDirectCells(tr);
        if (tds.length === 0) continue;

        const hasNestedTable = (td) =>
          Boolean(td && typeof td.querySelector === "function" && td.querySelector("table"));

        const rowWeeks =
          weekColIdx >= 0 && tds.length > weekColIdx && !hasNestedTable(tds[weekColIdx])
            ? parseWeeksCell(getCellOwnText(tds[weekColIdx]))
            : [];

        if (
          dayColIdx >= 0 &&
          periodColIdx >= 0 &&
          tds.length > Math.max(dayColIdx, periodColIdx) &&
          !hasNestedTable(tds[dayColIdx]) &&
          !hasNestedTable(tds[periodColIdx])
        ) {
          const d = parseDayToken(getCellOwnText(tds[dayColIdx]));
          const pr = parsePeriodsRange(getCellOwnText(tds[periodColIdx]));
          if (d && pr) {
            pushSlot(d, pr.start, pr.end, rowWeeks);
            continue;
          }
        }

        let foundPair = false;
        for (let c = 0; c + 1 < tds.length; c++) {
          if (hasNestedTable(tds[c]) || hasNestedTable(tds[c + 1])) continue;
          const d = parseExplicitDayCell(getCellOwnText(tds[c]));
          if (!d) continue;
          const pr = parsePeriodsRange(getCellOwnText(tds[c + 1]));
          if (pr) {
            pushSlot(d, pr.start, pr.end, rowWeeks);
            foundPair = true;
          }
        }
        if (foundPair) continue;

        for (let c = 0; c < tds.length; c++) {
          if (hasNestedTable(tds[c])) continue;
          const cellSlots = parseScheduleString(getCellOwnText(tds[c]));
          for (let s = 0; s < cellSlots.length; s++) {
            pushSlot(cellSlots[s].day, cellSlots[s].start, cellSlots[s].end, rowWeeks);
          }
        }
      }
    }
    return slots;
  }

  function reconcileTargetWithLiveDom(target, regMap, isShareSource) {
    if (!target) return target;
    const canReconcile =
      Boolean(isShareSource) || (target.action === "new" && !target.from_group);
    if (!canReconcile || target.action === "drop_d1" || !target.to_group) {
      return target;
    }
    const regGroups = regMap ? regMap.get(target.code) : null;
    if (!regGroups || regGroups.size === 0) {
      return target;
    }
    let matchedGrp = "";
    let firstOtherGrp = "";
    for (const domGrp of regGroups) {
      if (groupsMatch(target.to_group, domGrp)) {
        matchedGrp = domGrp;
        break;
      }
      if (!firstOtherGrp) {
        firstOtherGrp = domGrp;
      }
    }
    if (matchedGrp) {
      return Object.assign({}, target, {
        action: "keep_d1",
        from_group: matchedGrp,
        _reconciled: true,
        _reconciledKind: "matched",
      });
    }
    if (firstOtherGrp) {
      return Object.assign({}, target, {
        action: "swap_d1",
        from_group: firstOtherGrp,
        to_group: target.to_group,
        _reconciled: true,
        _reconciledKind: "upgraded_swap",
      });
    }
    return target;
  }

  function resolveEffectiveTargets(rawTargets, regMap, isShareSource) {
    const list = Array.isArray(rawTargets) ? rawTargets : [];
    const resolved = [];
    for (let i = 0; i < list.length; i++) {
      resolved.push(reconcileTargetWithLiveDom(list[i], regMap, isShareSource));
    }
    return resolved;
  }

  function detectExtraRegisteredConflicts(targetMap, regMap, regSchedules) {
    const conflicts = [];
    if (!regMap || regMap.size === 0 || !targetMap || targetMap.size === 0) {
      return conflicts;
    }

    const targetSlotsList = [];
    targetMap.forEach((target) => {
      if (!target || target.action === "drop_d1") return;
      const slots =
        Array.isArray(target.slots) && target.slots.length > 0
          ? target.slots
          : parseScheduleString(target.schedule);
      if (slots.length > 0) {
        targetSlotsList.push({ target, slots });
      }
    });

    regMap.forEach((groups, code) => {
      if (targetMap.has(code)) return;
      const groupList = groups && groups.size > 0 ? Array.from(groups) : [];
      const regSlots = (regSchedules && regSchedules.get(code)) || [];
      const clashesWith = [];
      const seenClash = new Set();

      for (let i = 0; i < regSlots.length; i++) {
        const rs = regSlots[i];
        for (let j = 0; j < targetSlotsList.length; j++) {
          const { target, slots } = targetSlotsList[j];
          for (let k = 0; k < slots.length; k++) {
            const ts = slots[k];
            if (rs.day !== ts.day) continue;
            if (!slotsShareWeek(rs, ts)) continue;
            const ovStart = Math.max(rs.start, ts.start);
            const ovEnd = Math.min(rs.end, ts.end);
            if (ovStart <= ovEnd) {
              const key = `${target.code}:${rs.day}:${ovStart}:${ovEnd}`;
              if (!seenClash.has(key)) {
                seenClash.add(key);
                clashesWith.push({
                  code: target.code,
                  to_group: target.to_group || "",
                  day: rs.day,
                  start: ovStart,
                  end: ovEnd,
                  overlap: formatSlotOverlap(rs.day, ovStart, ovEnd),
                });
              }
            }
          }
        }
      }

      conflicts.push({
        code,
        group: groupList[0] || "",
        groups: groupList,
        slots: regSlots,
        clashesWith,
      });
    });

    conflicts.sort((a, b) => {
      const ac = a.clashesWith.length > 0 ? 0 : 1;
      const bc = b.clashesWith.length > 0 ? 0 : 1;
      return ac - bc;
    });
    return conflicts;
  }

  function formatExtraConflictsWarning(conflicts, isShareSource) {
    const list = Array.isArray(conflicts) ? conflicts : [];
    const relevant = isShareSource
      ? list
      : list.filter((c) => c.clashesWith && c.clashesWith.length > 0);
    if (relevant.length === 0) return "";

    const clashing = relevant.filter((c) => c.clashesWith && c.clashesWith.length > 0);
    const others = relevant.filter((c) => !c.clashesWith || c.clashesWith.length === 0);
    const parts = [];

    if (clashing.length > 0) {
      const items = clashing.slice(0, 3).map((c) => {
        const first = c.clashesWith[0];
        const grpPart = c.group ? ` (${c.group})` : "";
        return `${c.code}${grpPart} trùng ${first.overlap} với ${first.code}`;
      });
      const more = clashing.length > 3 ? ` (+${clashing.length - 3} môn)` : "";
      parts.push(
        `⚠ Môn Đ1 ngoài lịch trùng giờ: ${items.join("; ")}${more} — kiểm tra tự hủy trước khi bấm Chọn.`
      );
    }
    if (others.length > 0) {
      const names = others
        .slice(0, 4)
        .map((c) => (c.group ? `${c.code} (${c.group})` : c.code));
      const more = others.length > 4 ? ` (+${others.length - 4})` : "";
      parts.push(
        clashing.length > 0
          ? `Đ1 còn thêm: ${names.join(", ")}${more}.`
          : `⚠ Đ1 hiện có thêm ${others.length} môn ngoài lịch chia sẻ: ${names.join(", ")}${more} — kiểm tra trùng giờ/tín chỉ trước khi bấm Chọn.`
      );
    }
    return parts.join(" ");
  }

  function normalizeDotCode(raw) {
    const clean = String(raw || "")
      .trim()
      .toUpperCase()
      .replace(/Đ/g, "D")
      .replace(/\s+/g, "_");
    return clean.slice(0, 40);
  }

  function normalizeAction(raw, hasFromGroup) {
    const s = String(raw || "").trim().toLowerCase();
    if (s === "drop_d1" || s.includes("hủy") || s.includes("huy") || s === "drop") {
      return "drop_d1";
    }
    if (s === "swap_d1" || s.includes("đổi") || s.includes("doi") || s === "swap") {
      return "swap_d1";
    }
    if (s === "keep_d1" || s.includes("giữ") || s.includes("giu") || s === "keep") {
      return "keep_d1";
    }
    if (s === "new" || s.includes("mới") || s.includes("moi") || s === "add") {
      return "new";
    }
    return hasFromGroup ? "swap_d1" : "new";
  }

  /* ==== tm/03_state_and_bridge.js ==== */
  const ROW_CLASSES = [
    "bkplan-tm-row-new",
    "bkplan-tm-row-swap",
    "bkplan-tm-row-keep",
    "bkplan-tm-row-drop",
    "bkplan-tm-row-dim",
    "bkplan-tm-dot-target",
    "bkplan-tm-sec-target",
    "bkplan-tm-sec-swap-old",
    "bkplan-tm-sec-pair-top",
    "bkplan-tm-sec-pair-bot",
    "bkplan-tm-d1-swap",
    "bkplan-tm-d1-keep",
    "bkplan-tm-d1-drop",
  ];

  const DEFAULT_PREFS = {
    dimUnrelated: true,
    autoScroll: true,
    autoStepSearch: true,
    collapsed: false,
  };

  let state = createEmptyState();
  let seenCodes = new Set();
  let seenRegisteredCodes = new Set();
  let liveRegisteredMap = new Map();
  let liveRegisteredSchedules = new Map();
  let liveEffectiveTargets = [];
  let liveExtraConflicts = [];
  let debounceTimer = null;
  let isApplying = false;
  let statusTimer = null;
  let mutationObserver = null;
  let lastUserScrollAt = 0;
  let userScrollListenersAttached = false;
  let hasEnteredScreen3 = false;
  let duplicateLegacyScriptDetected = false;
  let lastChecklistSig = "";
  let hasScreen1DotHighlights = false;
  let hasScreen2CtaHighlight = false;
  let lastActiveScreen = "";

  let autoClickedScreen1Keys = new Set();
  let autoClickedScreen2Keys = new Set();
  let autoScrolledDotKeys = new Set();
  let autoScrolledScreen2Keys = new Set();
  let autoScrolledGridKeys = new Set();
  let autoScrolledDropKeys = new Set();
  let autoScrolledSwapKeys = new Set();
  let autoScrolledSwapModalKeys = new Set();
  let autoScrolledSearchKeys = new Set();
  let lastScreen1NavClickAt = 0;
  let lastScreen2NavClickAt = 0;
  let screen2MissingHintShown = false;

  // Screen 3 sequential guided search state machine (non-spam, hard-stops at manual "Chọn")
  const stepMachine = {
    code: "",
    phase: "idle", // "idle" | "searched" | "expanded" | "awaiting_user" | "blocked_full_or_missing" | "done_all"
    statusText: "",
    statusTone: "info", // "info" | "ok" | "warn"
    advanceTimer: null,
    waitingAdvanceFrom: "",
    pendingScrollToSearch: false,
    lastStepUsedBottomPanel: false,
    expandFailedCode: "",
    searchFailedCode: "",
  };

  // HUD & Guide element refs
  let hudEl = null;
  let hudSubtitleEl = null;
  let hudBodyEl = null;
  let hudCollapseBtn = null;
  let hudDupWarnEl = null;
  let textareaEl = null;
  let statusEl = null;
  let hudWarnEl = null;
  let listEl = null;
  let dimCheckboxEl = null;
  let scrollCheckboxEl = null;
  let autoStepCheckboxEl = null;

  /* ---- Safe GM_* Storage Wrappers ---- */

  function safeGmGetValue(key, fallbackVal) {
    try {
      if (typeof GM_getValue === "function") {
        return GM_getValue(key, fallbackVal);
      }
    } catch {
      // Fallback cleanly when GM storage is unavailable.
    }
    return fallbackVal;
  }

  function safeGmSetValue(key, value) {
    try {
      if (typeof GM_setValue === "function") {
        GM_setValue(key, value);
        return true;
      }
    } catch {
      // Ignore storage errors outside userscript managers.
    }
    return false;
  }

  function safeGmAddValueChangeListener(key, listener) {
    try {
      if (typeof GM_addValueChangeListener === "function") {
        GM_addValueChangeListener(key, listener);
        return true;
      }
    } catch {
      // Ignore when GM change listener is unavailable.
    }
    return false;
  }


  /* ---- Utilities ---- */

  function compareSemver(a, b) {
    const pa = String(a || "")
      .trim()
      .replace(/^v/i, "")
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const pb = String(b || "")
      .trim()
      .replace(/^v/i, "")
      .split(".")
      .map((n) => parseInt(n, 10) || 0);
    const len = Math.max(3, pa.length, pb.length);
    for (let i = 0; i < len; i++) {
      const va = pa[i] || 0;
      const vb = pb[i] || 0;
      if (va !== vb) return va > vb ? 1 : -1;
    }
    return 0;
  }

  function getPlanSessionKey() {
    const dot = normalizeDotCode(state.dotCode || "");
    const ts = Number(state.updatedAt) || 0;
    const targetsSig = Array.isArray(state.targets)
      ? state.targets.map((t) => `${t.code}:${targetCoreKey(t)}`).join(",")
      : "";
    return `${dot}|${ts}|${targetsSig}`;
  }

  function resetAutoSessionGuards() {
    autoClickedScreen1Keys = new Set();
    autoClickedScreen2Keys = new Set();
    autoScrolledDotKeys = new Set();
    autoScrolledScreen2Keys = new Set();
    autoScrolledGridKeys = new Set();
    autoScrolledDropKeys = new Set();
    autoScrolledSwapKeys = new Set();
    autoScrolledSwapModalKeys = new Set();
    autoScrolledSearchKeys = new Set();
    seenCodes = new Set();
    seenRegisteredCodes = new Set();
    liveRegisteredMap = new Map();
    liveRegisteredSchedules = new Map();
    liveEffectiveTargets = [];
    liveExtraConflicts = [];
    lastChecklistSig = "";
    lastUserScrollAt = 0;
    lastScreen1NavClickAt = 0;
    lastScreen2NavClickAt = 0;
    screen2MissingHintShown = false;
    hasEnteredScreen3 = false;
  }

  function markUserScroll() {
    lastUserScrollAt = Date.now();
  }

  function attachUserScrollListeners() {
    if (userScrollListenersAttached) return;
    userScrollListenersAttached = true;
    const passiveOpts = { passive: true };
    try {
      window.addEventListener("wheel", markUserScroll, passiveOpts);
      window.addEventListener("touchstart", markUserScroll, passiveOpts);
      window.addEventListener("touchmove", markUserScroll, passiveOpts);
      window.addEventListener(
        "keydown",
        (ev) => {
          if (!ev) return;
          const target = ev.target;
          const tag = target && target.tagName ? String(target.tagName).toUpperCase() : "";
          if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
          if (target && target.isContentEditable) return;
          const key = ev.key || "";
          if (
            key === "ArrowUp" ||
            key === "ArrowDown" ||
            key === "PageUp" ||
            key === "PageDown" ||
            key === "Home" ||
            key === "End" ||
            key === " " ||
            key === "Spacebar"
          ) {
            markUserScroll();
          }
        },
        passiveOpts
      );
    } catch {
      // Ignore listener errors in restricted environments.
    }
  }

  function canAutoScrollNow() {
    if (!state.prefs.autoScroll) return false;
    if (!lastUserScrollAt) return true;
    return Date.now() - lastUserScrollAt >= USER_SCROLL_COOLDOWN_MS;
  }

  function createEmptyState() {
    return {
      source: "plan",
      planLabel: "",
      dotCode: "",
      dotLabel: "",
      rawInput: "",
      updatedAt: 0,
      targets: [],
      prefs: Object.assign({}, DEFAULT_PREFS),
      doneCodes: {},
    };
  }

  function normalizeSource(raw) {
    return String(raw || "").trim().toLowerCase() === "share" ? "share" : "plan";
  }

  function clampUpdatedAt(rawVal, fallbackToNow) {
    const now = Date.now();
    const rawTs = Number(rawVal);
    if (Number.isFinite(rawTs) && rawTs > 0) {
      return Math.min(Math.floor(rawTs), now + MAX_FUTURE_TS_SKEW_MS);
    }
    return fallbackToNow ? now : 0;
  }


  function reconcileDoneCodes(prevDotCode, prevTargets, nextDotCode, nextTargets, currentDone) {
    if (normalizeDotCode(prevDotCode) !== normalizeDotCode(nextDotCode)) {
      return {};
    }
    const prevByCode = new Map();
    if (Array.isArray(prevTargets)) {
      for (let i = 0; i < prevTargets.length; i++) {
        if (prevTargets[i] && prevTargets[i].code) {
          prevByCode.set(prevTargets[i].code, targetCoreKey(prevTargets[i]));
        }
      }
    }
    const nextByCode = new Map();
    if (Array.isArray(nextTargets)) {
      for (let i = 0; i < nextTargets.length; i++) {
        if (nextTargets[i] && nextTargets[i].code) {
          nextByCode.set(nextTargets[i].code, targetCoreKey(nextTargets[i]));
        }
      }
    }
    const out = {};
    const src = currentDone && typeof currentDone === "object" ? currentDone : {};
    const keys = Object.keys(src);
    for (let i = 0; i < keys.length; i++) {
      const code = keys[i];
      if (!src[code]) continue;
      if (!prevByCode.has(code) || !nextByCode.has(code)) continue;
      if (prevByCode.get(code) === nextByCode.get(code)) {
        out[code] = true;
      }
    }
    return out;
  }

  function hasSamePlanTargets(existingState, incomingNorm) {
    if (!existingState || !incomingNorm) return false;
    if (normalizeDotCode(existingState.dotCode) !== normalizeDotCode(incomingNorm.dot_code)) {
      return false;
    }
    const a = Array.isArray(existingState.targets) ? existingState.targets : [];
    const b = Array.isArray(incomingNorm.targets) ? incomingNorm.targets : [];
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (
        normalizeCode(a[i] && a[i].code) !== normalizeCode(b[i] && b[i].code) ||
        targetCoreKey(a[i]) !== targetCoreKey(b[i])
      ) {
        return false;
      }
    }
    return true;
  }


  function prefersReducedMotion() {
    try {
      return Boolean(
        typeof window !== "undefined" &&
          typeof window.matchMedia === "function" &&
          window.matchMedia("(prefers-reduced-motion: reduce)").matches
      );
    } catch {
      return false;
    }
  }

  function createNode(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function getDirectCells(tr) {
    const cells = [];
    const children = tr ? tr.children : [];
    for (let i = 0; i < children.length; i++) {
      if (children[i].tagName === "TD") cells.push(children[i]);
    }
    return cells;
  }

  function getCellOwnText(td) {
    if (!td) return "";
    let out = "";
    const nodes = td.childNodes;
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      if (n.nodeType === 3) {
        out += n.nodeValue || "";
      } else if (n.nodeType === 1 && !n.classList.contains("bkplan-tm-badge")) {
        out += n.textContent || "";
      }
    }
    return out.trim();
  }

  function copyTextToClipboard(text, onDone) {
    const str = String(text || "");
    if (!str) return;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard
        .writeText(str)
        .then(() => onDone(true))
        .catch(() => onDone(fallbackCopyText(str)));
      return;
    }
    onDone(fallbackCopyText(str));
  }

  function fallbackCopyText(text) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "readonly");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      ta.style.pointerEvents = "none";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = Boolean(document.execCommand && document.execCommand("copy"));
      ta.remove();
      return ok;
    } catch {
      return false;
    }
  }

  function decodeBase64UrlToUtf8(encoded) {
    if (!encoded || encoded.length > MAX_HASH_PAYLOAD_CHARS) return "";
    if (!/^[A-Za-z0-9_-]+$/.test(encoded)) return "";
    let b64 = encoded.replace(/-/g, "+").replace(/_/g, "/");
    const pad = b64.length % 4;
    if (pad === 2) b64 += "==";
    else if (pad === 3) b64 += "=";
    else if (pad === 1) return "";
    try {
      const bin = atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) {
        bytes[i] = bin.charCodeAt(i);
      }
      if (typeof TextDecoder === "function") {
        return new TextDecoder("utf-8").decode(bytes);
      }
      let pct = "";
      for (let i = 0; i < bytes.length; i++) {
        pct += "%" + ("00" + bytes[i].toString(16)).slice(-2);
      }
      return decodeURIComponent(pct);
    } catch {
      return "";
    }
  }

  /* ---- Payload Sanitization & Persistence ---- */

  function sanitizeTarget(raw) {
    if (!raw || typeof raw !== "object") return null;
    const code = normalizeCode(raw.code);
    if (!code) return null;
    const rawFrom = String(raw.from_group || raw.from || "").trim();
    const fromGroup = rawFrom && !rawFrom.startsWith("(") ? rawFrom : "";
    const rawTo = String(raw.to_group || raw.to || raw.group || "").trim();
    const toGroup = rawTo && !rawTo.startsWith("(") ? rawTo : "";
    const hasSwapDiff = Boolean(fromGroup && toGroup && !groupsMatch(fromGroup, toGroup));
    const action = normalizeAction(raw.action, hasSwapDiff);
    const rawSlots = Array.isArray(raw.slots) ? raw.slots.slice(0, 16) : [];
    const cleanSlots = [];
    for (let i = 0; i < rawSlots.length; i++) {
      const s = rawSlots[i];
      if (!s || typeof s !== "object") continue;
      const d = Number(s.day);
      const stP = Number(s.start);
      const enP = Number(s.end);
      if (
        Number.isInteger(d) &&
        d >= 2 &&
        d <= 8 &&
        Number.isInteger(stP) &&
        Number.isInteger(enP) &&
        stP >= 1 &&
        enP <= 16 &&
        stP <= enP
      ) {
        const wks = Array.isArray(s.weeks)
          ? s.weeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
          : [];
        cleanSlots.push({ day: d, start: stP, end: enP, weeks: wks });
      }
    }
    return {
      step: String(raw.step || "").trim().slice(0, 40),
      action,
      code,
      name: String(raw.name || "").trim().slice(0, 140),
      from_group: fromGroup.slice(0, 32),
      to_group: action === "drop_d1" ? "" : toGroup.slice(0, 32),
      tight: Boolean(raw.tight),
      schedule: String(raw.schedule || "").trim().slice(0, 180),
      slots: action === "drop_d1" ? [] : cleanSlots,
    };
  }

  function dedupeTargets(list) {
    const priority = { drop_d1: 4, swap_d1: 3, new: 2, keep_d1: 1 };
    const byCode = new Map();
    const order = [];
    const cap = Math.min(Array.isArray(list) ? list.length : 0, MAX_TARGETS * 2);
    for (let i = 0; i < cap; i++) {
      const item = sanitizeTarget(list[i]);
      if (!item) continue;
      if (!byCode.has(item.code)) {
        if (order.length >= MAX_TARGETS) continue;
        byCode.set(item.code, item);
        order.push(item.code);
      } else {
        const prev = byCode.get(item.code);
        if ((priority[item.action] || 0) >= (priority[prev.action] || 0)) {
          byCode.set(item.code, item);
        }
      }
    }
    return order.map((c) => byCode.get(c));
  }

  function normalizeV1Payload(raw) {
    if (!raw) return null;
    let obj = raw;
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (!trimmed || trimmed.length > MAX_HASH_PAYLOAD_CHARS * 2) return null;
      try {
        obj = JSON.parse(trimmed);
      } catch {
        return null;
      }
    }
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null;
    if (obj.app && obj.app !== APP_ID) return null;
    if (!Array.isArray(obj.targets)) return null;
    const targets = dedupeTargets(obj.targets);
    const updatedAt = clampUpdatedAt(
      obj.updated_at !== undefined ? obj.updated_at : obj.updatedAt,
      true
    );
    const source = normalizeSource(obj.source);
    const label = String(obj.plan_label || obj.planLabel || "Phương án BK Plan")
      .trim()
      .slice(0, 200);
    const dotCode = normalizeDotCode(obj.dot_code || obj.dotCode || "");
    const dotLabel = String(obj.dot_label || obj.dotLabel || dotCode || "")
      .trim()
      .slice(0, 120);
    return {
      app: APP_ID,
      version: 1,
      source,
      plan_label: label,
      dot_code: dotCode,
      dot_label: dotLabel,
      updated_at: updatedAt,
      targets,
    };
  }

  function buildCanonicalPayloadFromState() {
    return {
      app: APP_ID,
      version: 1,
      source: state.source || "plan",
      plan_label: state.planLabel || "Phương án BK Plan",
      dot_code: state.dotCode || "",
      dot_label: state.dotLabel || state.dotCode || "",
      updated_at: state.updatedAt || Date.now(),
      targets: state.targets,
    };
  }

  function loadState() {
    const fallback = createEmptyState();
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return fallback;
      if (parsed.app && parsed.app !== APP_ID) return fallback;

      const prefs = parsed.prefs && typeof parsed.prefs === "object" ? parsed.prefs : {};
      const doneCodes =
        parsed.doneCodes && typeof parsed.doneCodes === "object" ? parsed.doneCodes : {};
      const targets = Array.isArray(parsed.targets) ? dedupeTargets(parsed.targets) : [];
      const source = normalizeSource(parsed.source);
      const planLabel = String(parsed.planLabel || parsed.plan_label || "").trim().slice(0, 200);
      const dotCode = normalizeDotCode(parsed.dotCode || parsed.dot_code || "");
      const dotLabel = String(parsed.dotLabel || parsed.dot_label || dotCode || "")
        .trim()
        .slice(0, 120);
      const updatedAt = clampUpdatedAt(
        parsed.updated_at !== undefined ? parsed.updated_at : parsed.updatedAt,
        false
      );

      let rawInput = typeof parsed.rawInput === "string" ? parsed.rawInput : "";
      if (!rawInput && targets.length > 0) {
        rawInput = JSON.stringify(
          {
            app: APP_ID,
            version: 1,
            source,
            plan_label: planLabel || "Phương án BK Plan",
            dot_code: dotCode,
            dot_label: dotLabel,
            updated_at: updatedAt || Date.now(),
            targets,
          },
          null,
          2
        );
      }

      return {
        source,
        planLabel,
        dotCode,
        dotLabel,
        rawInput,
        updatedAt,
        targets,
        prefs: {
          dimUnrelated: prefs.dimUnrelated !== false,
          autoScroll: prefs.autoScroll !== false,
          autoStepSearch: prefs.autoStepSearch !== false,
          collapsed: Boolean(prefs.collapsed),
        },
        doneCodes: Object.assign({}, doneCodes),
      };
    } catch {
      return fallback;
    }
  }

  function saveState() {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          app: APP_ID,
          version: 1,
          source: state.source || "plan",
          planLabel: state.planLabel,
          plan_label: state.planLabel,
          dotCode: state.dotCode,
          dot_code: state.dotCode,
          dotLabel: state.dotLabel,
          dot_label: state.dotLabel,
          updated_at: state.updatedAt,
          rawInput: state.rawInput,
          targets: state.targets,
          prefs: state.prefs,
          doneCodes: state.doneCodes,
        })
      );
    } catch {
      // Ignore storage errors (private browsing / quota).
    }
  }

  function resetStepMachine(nextCode, opts) {
    if (stepMachine.advanceTimer) {
      clearTimeout(stepMachine.advanceTimer);
      stepMachine.advanceTimer = null;
    }
    stepMachine.code = nextCode || "";
    stepMachine.phase = "idle";
    stepMachine.statusText = "";
    stepMachine.statusTone = "info";
    stepMachine.waitingAdvanceFrom = "";
    stepMachine.pendingScrollToSearch = Boolean(opts && opts.scrollToSearch);
    stepMachine.lastStepUsedBottomPanel = false;
    stepMachine.expandFailedCode = "";
    stepMachine.searchFailedCode = "";
  }

  function adoptIncomingPayload(norm, options) {
    const opts = options || {};
    const prevDotCode = state.dotCode;
    const prevTargets = state.targets;
    const isDifferentPlan =
      !hasSamePlanTargets(state, norm) ||
      (Number(norm.updated_at) || 0) > (Number(state.updatedAt) || 0);
    state.doneCodes = reconcileDoneCodes(
      prevDotCode,
      prevTargets,
      norm.dot_code || "",
      norm.targets,
      state.doneCodes
    );
    state.source = normalizeSource(norm.source);
    state.planLabel = norm.plan_label;
    state.dotCode = norm.dot_code || "";
    state.dotLabel = norm.dot_label || norm.dot_code || "";
    state.updatedAt = norm.updated_at;
    state.targets = norm.targets;
    state.rawInput = JSON.stringify(norm, null, 2);
    if (isDifferentPlan) {
      resetAutoSessionGuards();
      resetStepMachine("");
    }
    if (textareaEl) {
      textareaEl.value = state.rawInput;
    }
    saveState();
    if (opts.persistGm) {
      safeGmSetValue(STORAGE_KEY, JSON.stringify(norm));
    }
    if (hudEl) {
      applyHighlights();
    }
  }

  function readHashPayload() {
    const hash = String(window.location.hash || "");
    if (!hash || hash.indexOf("bkplan=") === -1) return null;
    const m = /(?:^#|&)bkplan=([A-Za-z0-9_-]+)/.exec(hash);
    if (!m || !m[1] || m[1].length > MAX_HASH_PAYLOAD_CHARS) return null;
    const decoded = decodeBase64UrlToUtf8(m[1]);
    if (!decoded) return null;
    const norm = normalizeV1Payload(decoded);
    if (norm) {
      norm.updated_at = Math.min(norm.updated_at, Date.now());
    }
    return norm;
  }

  function stripBkplanHash() {
    try {
      if (window.history && typeof window.history.replaceState === "function") {
        window.history.replaceState(
          null,
          "",
          window.location.pathname + window.location.search
        );
      }
    } catch {
      // Ignore history API restrictions.
    }
  }

  /* ---- Manual Input Parser (BK Plan v1 JSON + Plain Text) ---- */

  function parseUserInput(rawText) {
    const text = String(rawText || "").trim();
    if (!text) {
      return {
        ok: true,
        source: "plan",
        planLabel: "",
        dotCode: "",
        dotLabel: "",
        targets: [],
        format: "empty",
      };
    }

    if (text.startsWith("{") || text.startsWith("[")) {
      try {
        const obj = JSON.parse(text);
        if (Array.isArray(obj)) {
          const targets = dedupeTargets(obj);
          if (targets.length > 0) {
            return {
              ok: true,
              source: "plan",
              planLabel: "Danh sách JSON",
              dotCode: "",
              dotLabel: "",
              targets,
              format: "json",
            };
          }
          return { ok: false, error: "JSON không chứa mã môn hợp lệ (vd: SP1033)." };
        }
        if (obj && typeof obj === "object") {
          if (obj.app && obj.app !== APP_ID) {
            return {
              ok: false,
              error: `JSON không đúng định dạng ${APP_ID}.`,
            };
          }
          const rawTargets = Array.isArray(obj.targets) ? obj.targets : [];
          const targets = dedupeTargets(rawTargets);
          if (targets.length === 0) {
            return { ok: false, error: "Cấu hình BK Plan chưa có môn nào để tô sáng." };
          }
          const dotCode = normalizeDotCode(obj.dot_code || obj.dotCode || "");
          const dotLabel = String(obj.dot_label || obj.dotLabel || dotCode || "")
            .trim()
            .slice(0, 120);
          return {
            ok: true,
            source: normalizeSource(obj.source),
            planLabel: String(obj.plan_label || obj.planLabel || "Phương án BK Plan").trim(),
            dotCode,
            dotLabel,
            targets,
            format: "json",
          };
        }
      } catch {
        return {
          ok: false,
          error: "JSON chưa hợp lệ — hãy bấm 'Copy cấu hình' lại từ BK Plan.",
        };
      }
    }

    const lines = text.split(/\r?\n/);
    const parsedTargets = [];
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line || line.startsWith("#") || line.startsWith("//")) continue;

      const swapMatch =
        /^([A-Za-z]{2}\d{3}[0-9A-Za-z])\s*[:\s]\s*([A-Za-z0-9_/-]+)\s*(?:->|→)\s*([A-Za-z0-9_/-]+)/.exec(
          line
        );
      if (swapMatch) {
        parsedTargets.push({
          step: "",
          action: "swap_d1",
          code: swapMatch[1].toUpperCase(),
          name: "",
          from_group: swapMatch[2].toUpperCase(),
          to_group: swapMatch[3].toUpperCase(),
          tight: false,
          schedule: "",
        });
        continue;
      }

      const singleMatch = /^([A-Za-z]{2}\d{3}[0-9A-Za-z])\s*[:\s]\s*([A-Za-z0-9_/-]+)/.exec(line);
      if (singleMatch) {
        parsedTargets.push({
          step: "",
          action: "new",
          code: singleMatch[1].toUpperCase(),
          name: "",
          from_group: "",
          to_group: singleMatch[2].toUpperCase(),
          tight: false,
          schedule: "",
        });
        continue;
      }

      const codeOnly = /^([A-Za-z]{2}\d{3}[0-9A-Za-z])$/.exec(line);
      if (codeOnly) {
        parsedTargets.push({
          step: "",
          action: "new",
          code: codeOnly[1].toUpperCase(),
          name: "",
          from_group: "",
          to_group: "",
          tight: false,
          schedule: "",
        });
      }
    }

    const targets = dedupeTargets(parsedTargets);
    if (targets.length === 0) {
      return {
        ok: false,
        error: "Không đọc được môn nào. Dán JSON từ BK Plan hoặc gõ mỗi dòng dạng SP1033:A01.",
      };
    }
    return {
      ok: true,
      source: "plan",
      planLabel: "Danh sách thủ công",
      dotCode: state.dotCode || "",
      dotLabel: state.dotLabel || "",
      targets,
      format: "text",
    };
  }

  /* ---- BK Plan Origin Bridge (Never Mounts HUD on BK Plan) ---- */

  const CUSTOM_BKPLAN_HOST_RE = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

  function parseCustomBkPlanHosts(raw) {
    const hosts = [];
    if (!raw) return hosts;
    let items = [];
    if (Array.isArray(raw)) {
      items = raw;
    } else if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (!trimmed) return hosts;
      if (trimmed.startsWith("[")) {
        try {
          const parsed = JSON.parse(trimmed);
          if (Array.isArray(parsed)) items = parsed;
        } catch {
          items = [];
        }
      } else {
        items = trimmed.split(/[\s,;]+/);
      }
    }
    for (let i = 0; i < items.length && hosts.length < 16; i++) {
      const h = String(items[i] || "")
        .trim()
        .toLowerCase();
      if (!h || h.length > 253) continue;
      if (
        h.includes("*") ||
        h.includes("/") ||
        h.includes(":") ||
        h === "onrender.com" ||
        h.endsWith(".onrender.com") ||
        h === "hcmut.edu.vn" ||
        h.endsWith(".hcmut.edu.vn")
      ) {
        continue;
      }
      if (CUSTOM_BKPLAN_HOST_RE.test(h) || h === "localhost" || h === "127.0.0.1") {
        hosts.push(h);
      }
    }
    return hosts;
  }

  function getAllowedBkPlanHosts() {
    const hosts = new Set(ALLOWED_BKPLAN_HOSTS);
    const extras = parseCustomBkPlanHosts(safeGmGetValue(CUSTOM_HOSTS_STORAGE_KEY, ""));
    for (let i = 0; i < extras.length; i++) {
      hosts.add(extras[i]);
    }
    return hosts;
  }

  function isBkPlanOrigin() {
    const host = String((window.location && window.location.hostname) || "").toLowerCase();
    if (!getAllowedBkPlanHosts().has(host)) return false;
    return Boolean(
      document.getElementById("tmHelperBar") ||
        document.getElementById("viewSteps") ||
        document.getElementById("shareTmCard")
    );
  }

  function bootBkPlanBridge() {
    try {
      document.documentElement.dataset.bkplanTmVersion = SCRIPT_VERSION;
    } catch {
      // Ignore dataset write errors.
    }

    window.addEventListener("message", (ev) => {
      if (!ev || ev.source !== window || ev.origin !== window.location.origin) return;
      if (!ev.data || typeof ev.data !== "object" || ev.data.type !== "bkplan-tm-push") return;
      const normalized = normalizeV1Payload(ev.data.payload);
      if (!normalized) return;
      safeGmSetValue(STORAGE_KEY, JSON.stringify(normalized));
      try {
        window.postMessage(
          {
            type: "bkplan-tm-ack",
            version: SCRIPT_VERSION,
            count: normalized.targets.length,
            updated_at: normalized.updated_at,
          },
          window.location.origin
        );
      } catch {
        // Ignore postMessage errors.
      }
    });
  }

  /* ==== tm/04a_dom_surfaces.js ==== */
  const SCREEN1_DOT_LOCK_RE =
    /getLichDangKyByDotDKId\s*\(\s*[^,]+,\s*[^,]+,\s*[^,]+,\s*([^,)]+)(?:,\s*(?:'([^']*)'|"([^"]*)"))?/i;
  const SCREEN1_NAV_COOLDOWN_MS = 4000;
  const SCREEN2_NAV_COOLDOWN_MS = 4000;
  const SEARCH_INPUT_SELECTOR =
    'input[name="msmh"], input#msmh, input[id*="msmh" i], input[placeholder*="Mã môn học" i], input[placeholder*="môn học" i], input[placeholder*="MSMH" i]';

  function isLeafCoursePanel(panel) {
    if (!panel || panel.nodeType !== 1) return false;
    if (hudEl && hudEl.contains(panel)) return false;
    if (
      typeof panel.closest === "function" &&
      (panel.closest(".modal") || panel.closest('[role="dialog"]'))
    ) {
      return false;
    }
    if (typeof panel.querySelector === "function" && panel.querySelector(".panel")) {
      return false;
    }
    return true;
  }


  /* ---- Shared MyBK Surface Detection & Registered Panel Parsing ---- */

  function isMybkDkmhSurface() {
    const host = String((window.location && window.location.hostname) || "").toLowerCase();
    const path = String((window.location && window.location.pathname) || "");
    return host === "mybk.hcmut.edu.vn" && path.toLowerCase().startsWith("/dkmh/");
  }

  function clearRowHighlight(tr) {
    if (!tr || !tr.classList) return;
    for (let i = 0; i < ROW_CLASSES.length; i++) {
      tr.classList.remove(ROW_CLASSES[i]);
    }
    const badges = tr.querySelectorAll(".bkplan-tm-badge");
    for (let i = 0; i < badges.length; i++) {
      if (badges[i].closest("tr") === tr) {
        badges[i].remove();
      }
    }
  }

  function appendBadge(container, text, variantClass) {
    if (!container) return;
    const badge = createNode("span", "bkplan-tm-badge " + (variantClass || ""), text);
    container.appendChild(badge);
  }

  function extractCourseCodeFromRow(tr) {
    const tds = getDirectCells(tr);
    for (let i = 0; i < tds.length; i++) {
      const txt = getCellOwnText(tds[i]).toUpperCase();
      if (COURSE_CODE_EXACT_RE.test(txt)) {
        return { code: txt, codeCell: tds[i], tds };
      }
    }
    return null;
  }

  function collectRegisteredCourseMeta() {
    const groupsByCode = new Map();
    const schedulesByCode = new Map();
    const panels = document.querySelectorAll("div.panel, .panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (!isLeafCoursePanel(panel) || !isElementVisible(panel)) continue;
      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;
      if (typeof titleEl.closest === "function" && titleEl.closest(".panel") !== panel) continue;
      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      if (!m) continue;
      const code = m[1];
      const rows = panel.querySelectorAll("table tr");
      for (let r = 0; r < rows.length; r++) {
        const row = rows[r];
        if (typeof row.closest === "function") {
          if (row.closest("table.gridTable")) continue;
          if (row.closest(".panel") !== panel) continue;
        }
        const tds = getDirectCells(row);
        if (tds.length === 0) continue;
        const firstTxt = getCellOwnText(tds[0]);
        if (!isValidGroupCode(firstTxt)) continue;
        const normGrp = normalizeGroup(firstTxt);
        if (!normGrp) continue;
        if (!groupsByCode.has(code)) groupsByCode.set(code, new Set());
        groupsByCode.get(code).add(normGrp);
        seenRegisteredCodes.add(code);
      }
      const slots = extractScheduleSlotsFromPanel(panel);
      if (slots.length > 0) {
        if (!schedulesByCode.has(code)) schedulesByCode.set(code, []);
        const dst = schedulesByCode.get(code);
        for (let s = 0; s < slots.length; s++) {
          dst.push(slots[s]);
        }
      }
    }
    return { groupsByCode, schedulesByCode };
  }

  function collectRegisteredGroups() {
    return collectRegisteredCourseMeta().groupsByCode;
  }

  function findRegisteredPanelByCode(code) {
    if (!code) return null;
    const panels = document.querySelectorAll("div.panel, .panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (!isLeafCoursePanel(panel) || !isElementVisible(panel)) continue;
      if (panel.querySelector("table.gridTable")) continue;
      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;
      if (typeof titleEl.closest === "function" && titleEl.closest(".panel") !== panel) continue;
      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      if (m && m[1] === code) {
        return panel;
      }
    }
    return null;
  }

  const SWAP_ICON_CLASS_RE =
    /\b(?:fa-exchange(?:-alt)?|fa-right-left|fa-arrows-h|fa-retweet|glyphicon-transfer|glyphicon-sort)\b/i;
  const SWAP_META_RE =
    /(?:chuyen\s*nhom|chuyển\s*nhóm|chuyennhom|chuyen[_-]nhom|doi\s*nhom|đổi\s*nhóm|doinhom|doi[_-]nhom|(?:^|[^\p{L}\p{N}_])swap(?=$|[^\p{L}\p{N}_]))/iu;
  const TRASH_ICON_CLASS_RE =
    /\b(?:fa-trash(?:-[a-z0-9-]+)?|glyphicon-trash|btn-danger|text-danger)\b/i;
  const TRASH_META_RE =
    /(?:^|[^\p{L}\p{N}_])(huy|hủy|xoa|xóa|delete|remove|trash)(?=$|[^\p{L}\p{N}_])/iu;
  const TRASH_FN_RE =
    /(?:huyMon|huyDangKy|huyKetQua|huyNhom|huy_mon|xoaMon|xoaKetQua|deleteMon|removeMon)/i;

  function isCollapseToggleControl(node) {
    if (!node || node.nodeType !== 1) return false;
    const dt = String(node.getAttribute("data-toggle") || "").trim().toLowerCase();
    const bsDt = String(node.getAttribute("data-bs-toggle") || "").trim().toLowerCase();
    return dt === "collapse" || bsDt === "collapse";
  }

  function isTrashOrDropControl(node) {
    if (!node || node.nodeType !== 1) return false;
    const cls = String(node.className || "");
    if (TRASH_ICON_CLASS_RE.test(cls)) return true;
    const blob = [
      node.id || "",
      node.getAttribute("name") || "",
      node.getAttribute("onclick") || "",
      node.getAttribute("title") || "",
      node.getAttribute("aria-label") || "",
      node.getAttribute("data-original-title") || "",
      node.getAttribute("href") || "",
      node.textContent || "",
    ].join(" ");
    if (TRASH_META_RE.test(blob) || TRASH_FN_RE.test(blob)) return true;
    if (typeof node.querySelectorAll === "function") {
      const icons = node.querySelectorAll("i, span, svg");
      for (let i = 0; i < icons.length; i++) {
        if (TRASH_ICON_CLASS_RE.test(String(icons[i].className || ""))) return true;
      }
    }
    return false;
  }

  function resolveHeadingActionWrapper(node, scope, forbiddenDescendant) {
    if (!node || node.nodeType !== 1) return null;
    let cur = node;
    while (cur && cur.nodeType === 1 && cur !== scope) {
      if (forbiddenDescendant && cur.contains(forbiddenDescendant)) break;
      const tag = cur.tagName;
      if (
        (tag === "A" ||
          tag === "BUTTON" ||
          cur.getAttribute("onclick") !== null ||
          cur.getAttribute("role") === "button") &&
        !isCollapseToggleControl(cur) &&
        !(cur.classList && cur.classList.contains("panel-title")) &&
        !(cur.classList && cur.classList.contains("panel-heading"))
      ) {
        return cur;
      }
      cur = cur.parentElement;
    }
    return node;
  }

  function findSwapButtonInPanel(panel) {
    if (!panel || !isLeafCoursePanel(panel)) return null;
    let heading = panel.querySelector(".panel-heading");
    if (heading && typeof heading.closest === "function" && heading.closest(".panel") !== panel) {
      heading = null;
    }

    // Priority 1: explicit swap icon class or swap onclick/title/aria-label/text inside heading or panel (outside table)
    const scopes = heading ? [heading, panel] : [panel];
    for (let s = 0; s < scopes.length; s++) {
      const scope = scopes[s];
      const candidates = scope.querySelectorAll('a, button, [onclick], [role="button"], i, span');
      for (let i = 0; i < candidates.length; i++) {
        const cand = candidates[i];
        if (!cand || cand.disabled || cand.getAttribute("aria-disabled") === "true") continue;
        if (hudEl && hudEl.contains(cand)) continue;
        if (isCollapseToggleControl(cand)) continue;
        if (cand.classList && cand.classList.contains("bkplan-tm-badge")) continue;
        if (typeof cand.closest === "function") {
          if (cand.closest(".bkplan-tm-badge") || cand.closest("table")) continue;
          if (cand.closest(".panel") !== panel) continue;
        }
        if (!isElementVisible(cand)) continue;
        if (isTrashOrDropControl(cand)) continue;

        const isPlainSpan =
          cand.tagName === "SPAN" &&
          cand.getAttribute("onclick") === null &&
          cand.getAttribute("role") !== "button";
        if (
          isPlainSpan &&
          typeof cand.querySelector === "function" &&
          cand.querySelector('a, button, [onclick], [role="button"]')
        ) {
          continue;
        }

        const cls = String(cand.className || "");
        let hasSwapIcon = SWAP_ICON_CLASS_RE.test(cls);
        if (!hasSwapIcon && typeof cand.querySelectorAll === "function") {
          const subIcons = cand.querySelectorAll("i, span, svg");
          for (let k = 0; k < subIcons.length; k++) {
            if (SWAP_ICON_CLASS_RE.test(String(subIcons[k].className || ""))) {
              hasSwapIcon = true;
              break;
            }
          }
        }
        const metaBlob = [
          cand.getAttribute("onclick") || "",
          cand.getAttribute("title") || "",
          cand.getAttribute("aria-label") || "",
          cand.getAttribute("data-original-title") || "",
          cand.textContent || "",
        ].join(" ");
        const hasSwapMeta = SWAP_META_RE.test(metaBlob);
        if (!hasSwapIcon && !hasSwapMeta) continue;

        if (!hasSwapIcon) {
          if (isPlainSpan) continue;
          if (COURSE_CODE_FIND_RE.test((cand.textContent || "").toUpperCase())) continue;
        }

        const resolved = resolveHeadingActionWrapper(cand, scope, null);
        if (
          resolved &&
          !isCollapseToggleControl(resolved) &&
          isElementVisible(resolved) &&
          !isTrashOrDropControl(resolved) &&
          !(resolved.closest && resolved.closest("table"))
        ) {
          return resolved;
        }
      }
    }

    // Priority 2: Bootstrap 3 structural fallback inside .panel-heading (control immediately preceding trash icon)
    if (heading) {
      const headingEls = heading.querySelectorAll('a, button, [onclick], [role="button"], i, span');
      let trashRoot = null;
      for (let i = 0; i < headingEls.length; i++) {
        const el = headingEls[i];
        if (!el || !isElementVisible(el)) continue;
        if (isCollapseToggleControl(el)) continue;
        if (el.classList && el.classList.contains("bkplan-tm-badge")) continue;
        if (
          typeof el.closest === "function" &&
          (el.closest(".bkplan-tm-badge") || el.closest(".panel-title"))
        ) {
          continue;
        }
        if (isTrashOrDropControl(el)) {
          const root = resolveHeadingActionWrapper(el, heading, null);
          if (root && !(typeof root.querySelectorAll === "function" && root.querySelectorAll("a, button").length > 1)) {
            trashRoot = root;
            break;
          }
        }
      }
      if (trashRoot) {
        let bestPrev = null;
        for (let i = 0; i < headingEls.length; i++) {
          const el = headingEls[i];
          if (el === trashRoot || trashRoot.contains(el)) break;
          if (!el || el.disabled || el.getAttribute("aria-disabled") === "true") continue;
          if (isCollapseToggleControl(el)) continue;
          if (el.contains(trashRoot)) continue;
          if (!isElementVisible(el)) continue;
          if (el.classList && el.classList.contains("bkplan-tm-badge")) continue;
          if (
            typeof el.closest === "function" &&
            (el.closest(".bkplan-tm-badge") || el.closest(".panel-title") || el.closest("table"))
          ) {
            continue;
          }
          if (isTrashOrDropControl(el)) continue;
          const resolved = resolveHeadingActionWrapper(el, heading, trashRoot);
          if (
            resolved &&
            !isCollapseToggleControl(resolved) &&
            resolved !== trashRoot &&
            !resolved.contains(trashRoot) &&
            !isTrashOrDropControl(resolved) &&
            !(resolved.closest && resolved.closest(".panel-title"))
          ) {
            bestPrev = resolved;
          }
        }
        if (bestPrev) return bestPrev;
      }
    }

    return null;
  }

  function hasPanelSwapButtonForTarget(target) {
    if (!target || target.action !== "swap_d1") return false;
    const panel = findRegisteredPanelByCode(target.code);
    return Boolean(panel && findSwapButtonInPanel(panel));
  }

  function syncActiveSwapPanelClass(activePanel) {
    const prev = document.querySelectorAll(".panel.bkplan-tm-d1-swap-active");
    for (let i = 0; i < prev.length; i++) {
      if (prev[i] !== activePanel) {
        prev[i].classList.remove("bkplan-tm-d1-swap-active");
      }
    }
    if (activePanel && isLeafCoursePanel(activePanel)) {
      activePanel.classList.add("bkplan-tm-d1-swap-active");
    }
  }

  function hasSettledEmptyRegisteredListInDom() {
    const containers = document.querySelectorAll(
      '#ketQuaDangKy, [id*="ketQuaDangKy" i], [id*="kqdk" i]'
    );
    for (let i = 0; i < containers.length; i++) {
      const el = containers[i];
      if (!el) continue;
      const txt = String(el.textContent || "").trim();
      if (!txt) continue;
      if (
        /chưa\s*đăng\s*ký|không\s*có\s*môn|tổng\s*số\s*tín\s*chỉ\s*[:\-]?\s*0\b/i.test(txt) ||
        Boolean(el.querySelector && el.querySelector("table tr"))
      ) {
        return true;
      }
    }
    return false;
  }

  function isTargetLiveCompleted(target, regMap) {
    if (!target) return false;
    if (target.action === "drop_d1") {
      if (findRegisteredPanelByCode(target.code)) {
        return false;
      }
      // Only mark drop_d1 completed once the registered D1 list has genuinely settled in DOM
      // (other courses loaded in regMap, this code was observed then removed, or the registered
      // container rendered an explicit empty-result state). Never complete on an empty AJAX shell.
      if (
        (regMap && regMap.size > 0) ||
        seenRegisteredCodes.has(target.code) ||
        hasSettledEmptyRegisteredListInDom()
      ) {
        return true;
      }
      return false;
    }
    if (!target.to_group) return false;
    const groups = regMap ? regMap.get(target.code) : null;
    if (!groups || groups.size === 0) return false;
    for (const domGrp of groups) {
      if (groupsMatch(target.to_group, domGrp)) return true;
    }
    return false;
  }

  function getEffectiveTargets(regMap) {
    const mapToUse = regMap || liveRegisteredMap;
    return resolveEffectiveTargets(state.targets, mapToUse, state.source === "share");
  }

  function orderTargetsForShare(list) {
    if (!Array.isArray(list) || state.source !== "share") return list || [];
    const rank = { drop_d1: 0, swap_d1: 1, new: 2, keep_d1: 3 };
    const decorated = list.map((t, idx) => ({ t, idx }));
    decorated.sort((a, b) => {
      const ra = a.t && a.t.action in rank ? rank[a.t.action] : 9;
      const rb = b.t && b.t.action in rank ? rank[b.t.action] : 9;
      if (ra !== rb) return ra - rb;
      return a.idx - b.idx;
    });
    return decorated.map((x) => x.t);
  }

  function getActionableTargets(effectiveTargets) {
    const src = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(liveRegisteredMap);
    const out = [];
    for (let i = 0; i < src.length; i++) {
      const t = src[i];
      if (t.action === "new" || t.action === "swap_d1" || t.action === "drop_d1") {
        out.push(t);
      }
    }
    return orderTargetsForShare(out);
  }

  function isTargetDoneOrCompleted(target, regMap) {
    if (!target) return true;
    return Boolean(state.doneCodes[target.code]) || isTargetLiveCompleted(target, regMap);
  }

  /* ==== tm/04b_dom_screen1_screen2.js ==== */
  /* ---- Screen 1: Đợt Đăng ký Highlight, Auto-Scroll & Fast Read-Only Nav Open ---- */

  function getScreen1DotLockInfo(clickEl, rowEl) {
    const targets = [clickEl, rowEl];
    for (let i = 0; i < targets.length; i++) {
      const node = targets[i];
      if (!node || node.nodeType !== 1) continue;
      if (
        node.disabled ||
        node.getAttribute("aria-disabled") === "true" ||
        (node.classList && node.classList.contains("disabled"))
      ) {
        return { closed: true, reason: "" };
      }
      const oc = String(node.getAttribute("onclick") || "");
      const m = SCREEN1_DOT_LOCK_RE.exec(oc);
      if (m) {
        const khongDkRaw = String(m[1] || "").trim().toLowerCase();
        const reason = String(m[2] !== undefined ? m[2] : m[3] || "").trim();
        if (khongDkRaw === "true" || khongDkRaw === "1") {
          return { closed: true, reason };
        }
        return { closed: false, reason };
      }
    }
    return { closed: false, reason: "" };
  }

  function findScreen1DotClickTarget(row) {
    if (!row || row.tagName !== "TR") return null;
    if (hudEl && hudEl.contains(row)) return null;
    if (row.closest("table.gridTable") || row.closest(".gridTable")) return null;
    if (row.closest('tr[onclick*="getThongTinNhomLopMonHoc"]')) return null;

    const enclosingPanel = row.closest("div.panel, .panel");
    if (enclosingPanel) {
      const panelTitleEl = enclosingPanel.querySelector(".panel-title, .panel-heading");
      const panelTitleTxt = String(panelTitleEl ? panelTitleEl.textContent : "").trim();
      if (
        COURSE_CODE_FIND_RE.test(panelTitleTxt.toUpperCase()) ||
        /đã\s*đăng\s*ký/i.test(panelTitleTxt)
      ) {
        return null;
      }
    }

    const rowText = getRowJoinedText(row);
    if (!DOT_CODE_TEST_RE.test(rowText) || TM_NAV_MUTATION_KEYWORDS_RE.test(rowText)) {
      return null;
    }

    const rowOc = String(row.getAttribute("onclick") || "");
    if (SCREEN1_DOT_ONCLICK_RE.test(rowOc) && !TM_WRITE_FN_RE.test(rowOc)) {
      return isElementVisible(row) ? row : null;
    }

    const clickables = row.querySelectorAll(
      '[onclick*="getLichDangKyByDotDKId"], [onclick*="getDanhSachDotDK"], [onclick*="ketQuaDangKyView"]'
    );
    for (let i = 0; i < clickables.length; i++) {
      const cand = clickables[i];
      if (!cand || cand.disabled || cand.getAttribute("aria-disabled") === "true") continue;
      if (cand.closest("td:last-child")) continue;
      if (!isElementVisible(cand)) continue;
      const oc = String(cand.getAttribute("onclick") || "");
      const txt = String(cand.textContent || "").trim();
      if (TM_WRITE_FN_RE.test(oc) || TM_NAV_MUTATION_KEYWORDS_RE.test(txt)) continue;
      if (SCREEN1_DOT_ONCLICK_RE.test(oc)) {
        return cand;
      }
    }
    return null;
  }

  function scoreFallbackDotCode(dotCode, rowOnclick) {
    const norm = normalizeDotCode(dotCode), m = MAIN_DOT_RE.exec(norm);
    if (!m) return -1;
    const token = m[2].toUpperCase(), plain = /^(?:BS|HC|DC|NC)(\d*)$/.exec(token), compound = /^D(\d+)(?:_(BS|HC|DC)(\d*))?$/.exec(token);
    let roundRank = -1;
    if (plain) {
      const num = Number(plain[1]) || 1;
      roundRank = (token.startsWith("BS") ? 400 : token.startsWith("NC") ? 100 : 300) + Math.min(num, 99);
    } else if (compound) {
      const dNum = Math.min(Number(compound[1]) || 0, 9);
      roundRank = compound[2] === "BS" ? 400 + Math.min(Number(compound[3]) || 1, 99) : 200 + dNum * 10 + (compound[2] ? 1 : 0);
    }
    if (roundRank < 0) return -1;
    const openBonus = /getLichDangKyByDotDKId\s*\([^,]+,[^,]+,[^,]+,\s*(?:false|0|''|"")/i.test(String(rowOnclick || "")) ? 1000000 : 0;
    return openBonus + (Number(m[1]) || 0) * 1000 + roundRank;
  }

  function getRowJoinedText(tr) {
    if (!tr) return "";
    const cells = [];
    const children = tr.children || [];
    for (let i = 0; i < children.length; i++) {
      if (children[i].tagName === "TD" || children[i].tagName === "TH") {
        cells.push(getCellOwnText(children[i]));
      }
    }
    return cells.length > 0 ? cells.join(" ") : String(tr.textContent || "").trim();
  }

  function highlightDotRegistrationScreen(hasTargets, dimOn, autoScrollOn, regMap) {
    const candidateRows = [];
    const seenRowSet = new Set();

    function addCandidateRow(tr) {
      if (!tr || tr.tagName !== "TR" || seenRowSet.has(tr)) return;
      if (hudEl && hudEl.contains(tr)) return;
      if (tr.closest("table.gridTable")) return;
      const oc = String(tr.getAttribute("onclick") || "");
      if (oc.includes("getThongTinNhomLopMonHoc")) return;
      seenRowSet.add(tr);
      candidateRows.push(tr);
    }

    // 1. Direct onclick matches
    const clickableNodes = document.querySelectorAll(
      '[onclick*="getLichDangKyByDotDKId"], [onclick*="ketQuaDangKyView"], [onclick*="getDanhSachDotDK"]'
    );
    for (let i = 0; i < clickableNodes.length; i++) {
      const tr = clickableNodes[i].tagName === "TR" ? clickableNodes[i] : clickableNodes[i].closest("tr");
      addCandidateRow(tr);
    }

    // 2. Tables whose header mentions "Đợt Đăng ký" with HKxxx_ / DTxxx_ rows
    const allTables = document.querySelectorAll("table");
    for (let t = 0; t < allTables.length; t++) {
      const tbl = allTables[t];
      if ((hudEl && hudEl.contains(tbl)) || tbl.classList.contains("gridTable")) continue;
      const headTr = tbl.querySelector("thead tr") || tbl.querySelector("tr");
      const headerTxt = getRowJoinedText(headTr);
      if (!/đợt\s*đăng\s*ký/i.test(headerTxt)) continue;
      const trs = tbl.querySelectorAll("tbody tr, tr");
      for (let r = 0; r < trs.length; r++) {
        if (trs[r].querySelector("th")) continue;
        DOT_CODE_FIND_RE.lastIndex = 0;
        if (DOT_CODE_FIND_RE.test(getRowJoinedText(trs[r]))) {
          addCandidateRow(trs[r]);
        }
      }
    }

    if (candidateRows.length === 0) return;

    const onScreen2Or3 = Boolean(
      hasEnteredScreen3 || findScreen3SearchControls() || isScreen2D1TableVisible(regMap)
    );
    const allowDotAutoScroll = Boolean(autoScrollOn && !onScreen2Or3 && canAutoScrollNow());
    const allowDotAutoNav = Boolean(
      hasTargets && !onScreen2Or3 && !hasEnteredScreen3 && state.prefs.autoStepSearch !== false
    );

    // Group rows by enclosing table
    hasScreen1DotHighlights = false;
    const byTable = new Map();
    for (let i = 0; i < candidateRows.length; i++) {
      const tr = candidateRows[i];
      clearRowHighlight(tr);
      const tbl = tr.closest("table") || document.body;
      if (!byTable.has(tbl)) byTable.set(tbl, []);
      byTable.get(tbl).push(tr);
    }

    const wantedDot = normalizeDotCode(state.dotCode || "");
    let wantedTermPrefix = "";
    if (/^(?:HK|DT)\d{3}$/i.test(wantedDot)) {
      wantedTermPrefix = wantedDot + "_";
    } else if (/^\d{3}$/.test(wantedDot)) {
      wantedTermPrefix = "HK" + wantedDot + "_";
    }

    byTable.forEach((rows, tbl) => {
      let bestRow = null;
      let bestDotCode = "";
      let bestTier = -1; // 3 = exact, 2 = open term prefix, 1 = closed term prefix, 0 = general fallback
      let bestScore = -2;

      for (let i = 0; i < rows.length; i++) {
        const tr = rows[i];
        const rowTxt = getRowJoinedText(tr).toUpperCase();
        const clickCand = findScreen1DotClickTarget(tr);
        const oc = String((clickCand || tr).getAttribute("onclick") || "");
        const rowLockInfo = getScreen1DotLockInfo(clickCand, tr);
        const codes = [];
        DOT_CODE_FIND_RE.lastIndex = 0;
        let match;
        while ((match = DOT_CODE_FIND_RE.exec(rowTxt)) !== null) {
          const code = normalizeDotCode(match[1]);
          if (code) codes.push(code);
        }
        if (codes.length === 0) continue;

        if (wantedDot && codes.indexOf(wantedDot) !== -1) {
          bestRow = tr;
          bestDotCode = wantedDot;
          bestTier = 3;
          break;
        }

        if (wantedTermPrefix) {
          for (let c = 0; c < codes.length; c++) {
            if (!codes[c].startsWith(wantedTermPrefix)) continue;
            const tier = rowLockInfo.closed ? 1 : 2;
            const sc = Math.max(0, scoreFallbackDotCode(codes[c], oc));
            if (tier > bestTier || (tier === bestTier && sc > bestScore)) {
              bestTier = tier;
              bestScore = sc;
              bestRow = tr;
              bestDotCode = normalizeDotCode(codes[c]);
            }
          }
        }

        if (bestTier <= 0) {
          for (let c = 0; c < codes.length; c++) {
            const sc = scoreFallbackDotCode(codes[c], oc);
            if (bestTier < 0 || sc > bestScore) {
              bestTier = 0;
              bestScore = sc;
              bestRow = tr;
              bestDotCode = normalizeDotCode(codes[c]);
            }
          }
        }
      }

      // If no HK main round matched and no wantedDot, pick first row with any dot code
      if (!bestRow && rows.length > 0) {
        for (let i = 0; i < rows.length; i++) {
          DOT_CODE_FIND_RE.lastIndex = 0;
          const mAny = DOT_CODE_FIND_RE.exec(getRowJoinedText(rows[i]));
          if (mAny && (bestDotCode = normalizeDotCode(mAny[1]))) {
            bestRow = rows[i];
            break;
          }
        }
      }

      if (!bestRow) return;

      const clickTarget = findScreen1DotClickTarget(bestRow);
      const lockInfo = getScreen1DotLockInfo(clickTarget, bestRow);
      const dotSessionKey = getPlanSessionKey() + "|" + (bestDotCode || "screen1_dot");
      const canAutoNav = Boolean(
        allowDotAutoNav &&
          !hasEnteredScreen3 &&
          clickTarget &&
          !lockInfo.closed &&
          isElementVisible(clickTarget) &&
          !autoClickedScreen1Keys.has(dotSessionKey) &&
          Date.now() - lastScreen1NavClickAt >= SCREEN1_NAV_COOLDOWN_MS
      );

      for (let i = 0; i < rows.length; i++) {
        const tr = rows[i];
        if (tr === bestRow) {
          tr.classList.add("bkplan-tm-dot-target");
          hasScreen1DotHighlights = true;
          const tds = getDirectCells(tr);
          let hostTd = tds.length >= 2 ? tds[1] : tds[0];
          for (let k = 0; k < tds.length; k++) {
            DOT_CODE_FIND_RE.lastIndex = 0;
            if (DOT_CODE_FIND_RE.test(getCellOwnText(tds[k]))) {
              hostTd = tds[k];
              break;
            }
          }
          const badgeText = canAutoNav
            ? `👉 Đang mở đợt ${bestDotCode || "BK Plan"} (Chỉ đọc)`
            : lockInfo.closed
              ? lockInfo.reason
                ? `★ ĐỢT BK PLAN · ${lockInfo.reason} (chưa tự mở)`
                : "★ ĐỢT BK PLAN · Đang đóng (chưa tự mở)"
              : "★ ĐỢT BK PLAN · BẤM VÀO ĐÂY";
          appendBadge(hostTd, badgeText, "bkplan-tm-badge-emerald-solid");
        } else if (dimOn) {
          tr.classList.add("bkplan-tm-row-dim");
          hasScreen1DotHighlights = true;
        }
      }

      if (allowDotAutoScroll && canAutoScrollNow() && !autoScrolledDotKeys.has(dotSessionKey)) {
        autoScrolledDotKeys.add(dotSessionKey);
        try {
          bestRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors.
        }
      }

      if (canAutoNav && clickTarget) {
        autoClickedScreen1Keys.add(dotSessionKey);
        lastScreen1NavClickAt = Date.now();
        setTimeout(() => {
          if (
            hasEnteredScreen3 ||
            findScreen3SearchControls() ||
            isScreen2D1TableVisible(collectRegisteredGroups()) ||
            !clickTarget.isConnected
          ) {
            return;
          }
          if (safeReadOnlyInteract(clickTarget, "open_screen1_dot_nav")) {
            scheduleHighlights();
          }
        }, 250);
      }
    });
  }

  /* ---- Screen 2: Highlight, Auto-Scroll & Read-Only Nav Click to ĐĂNG KÝ/ HIỆU CHỈNH ---- */

  function findScreen2CtaButton() {
    const candidates = document.querySelectorAll(
      'button, a, input[type="button"], input[type="submit"], span.btn, div.btn, [onclick*="getDanhSachMonHocDangKy"]'
    );

    let labelFallback = null;
    for (let i = 0; i < candidates.length; i++) {
      const node = candidates[i];
      if (!node || node.disabled) continue;
      if (hudEl && hudEl.contains(node)) continue;
      if (node.closest("#" + SEARCH_GUIDE_ID)) continue;
      if (node.closest(".modal") || node.closest('[role="dialog"]')) continue;
      if (node.closest("table.gridTable") || node.closest(".gridTable")) continue;
      if (node.closest("td:last-child")) continue;
      if (!isElementVisible(node)) continue;

      const enclosingPanel = node.closest("div.panel, .panel");
      if (enclosingPanel) {
        const panelTitleEl = enclosingPanel.querySelector(".panel-title, .panel-heading");
        const panelTitleTxt = String(panelTitleEl ? panelTitleEl.textContent : "").trim();
        if (
          COURSE_CODE_FIND_RE.test(panelTitleTxt.toUpperCase()) ||
          /danh\s*sách\s*đã\s*đăng\s*ký/i.test(panelTitleTxt)
        ) {
          continue;
        }
      }

      const labelTxt = String(
        node.tagName === "INPUT" ? node.value || "" : node.textContent || ""
      )
        .replace(/\s+/g, " ")
        .trim();
      const onclickTxt = String(node.getAttribute("onclick") || "");
      const hrefTxt = String(node.getAttribute("href") || "");
      const checkBlob = [labelTxt, onclickTxt, hrefTxt].join(" ");
      if (
        TM_WRITE_FN_RE.test(checkBlob) ||
        TM_KET_QUA_DANG_KY_RE.test(checkBlob) ||
        TM_NAV_MUTATION_KEYWORDS_RE.test(checkBlob)
      ) {
        continue;
      }

      if (SCREEN2_CTA_ONCLICK_RE.test(onclickTxt)) {
        return node;
      }
      if (!labelFallback && SCREEN2_CTA_EXACT_RE.test(labelTxt)) {
        labelFallback = node;
      }
    }
    return labelFallback;
  }

  function clearScreen1DotArtifacts(forceQuery) {
    if (!forceQuery && !hasScreen1DotHighlights) return;
    const prevDotRows = document.querySelectorAll("tr.bkplan-tm-dot-target, tr.bkplan-tm-row-dim");
    for (let i = 0; i < prevDotRows.length; i++) {
      const tr = prevDotRows[i];
      if (hudEl && hudEl.contains(tr)) continue;
      if (tr.closest("table.gridTable")) continue;
      const oc = String(tr.getAttribute("onclick") || "");
      if (oc.includes("getThongTinNhomLopMonHoc")) continue;
      if (
        tr.classList.contains("bkplan-tm-dot-target") ||
        (tr.classList.contains("bkplan-tm-row-dim") &&
          (SCREEN1_DOT_ONCLICK_RE.test(oc) || DOT_CODE_TEST_RE.test(getRowJoinedText(tr))))
      ) {
        clearRowHighlight(tr);
      }
    }
    hasScreen1DotHighlights = false;
  }

  function clearScreen2CtaArtifacts(forceQuery) {
    const oldCallout = document.getElementById(SCREEN2_CALLOUT_ID);
    if (oldCallout) oldCallout.remove();
    if (forceQuery || hasScreen2CtaHighlight) {
      const prevCtas = document.querySelectorAll(".bkplan-tm-cta-target");
      for (let i = 0; i < prevCtas.length; i++) {
        prevCtas[i].classList.remove("bkplan-tm-cta-target");
      }
      hasScreen2CtaHighlight = false;
    }
  }

  function clearSearchGuideIfPresent() {
    const oldGuide = document.getElementById(SEARCH_GUIDE_ID);
    if (oldGuide) oldGuide.remove();
  }

  function leaveScreen3Cleanup() {
    clearSearchGuideIfPresent();
    if (stepMachine.advanceTimer || stepMachine.code || stepMachine.phase !== "idle") {
      resetStepMachine("");
    }
    if (lastActiveScreen === "screen3") {
      syncActiveSwapPanelClass(null);
    }
  }

  function scrollScreen2CtaIntoView(ctaBtn) {
    if (!ctaBtn || !ctaBtn.isConnected || !isElementVisible(ctaBtn)) return;
    try {
      ctaBtn.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "center",
      });
    } catch {
      // Ignore scroll errors.
    }
  }

  function isScreen2D1TableVisible(regMap, cachedCtaBtn, cachedSearchCtx) {
    const searchCtx =
      cachedSearchCtx !== undefined ? cachedSearchCtx : findScreen3SearchControls();
    if (searchCtx) return false;
    const ctaBtn = cachedCtaBtn !== undefined ? cachedCtaBtn : findScreen2CtaButton();
    if (ctaBtn) return true;
    if (regMap && regMap.size > 0) return true;
    const panels = document.querySelectorAll(".panel-title, .panel-heading, h3, h4");
    for (let i = 0; i < panels.length; i++) {
      const p = panels[i];
      if (hudEl && hudEl.contains(p)) continue;
      if (!isElementVisible(p)) continue;
      const t = String(p.textContent || "");
      if (/bảng\s*đăng\s*ký\s*môn\s*học|kết\s*quả\s*đợt\s*1/i.test(t)) return true;
    }
    return false;
  }

  function highlightScreen2Cta(
    hasTargets,
    regMap,
    autoScrollOn,
    effectiveTargets,
    cachedCtaBtn,
    cachedSearchCtx
  ) {
    clearScreen2CtaArtifacts(true);

    // Only highlight Screen 2 when NOT already on Screen 3 (no search box present)
    const searchCtx =
      cachedSearchCtx !== undefined ? cachedSearchCtx : findScreen3SearchControls();
    if (searchCtx) {
      screen2MissingHintShown = false;
      return;
    }

    const ctaBtn = cachedCtaBtn !== undefined ? cachedCtaBtn : findScreen2CtaButton();
    if (!ctaBtn) {
      if (hasTargets && isScreen2D1TableVisible(regMap, ctaBtn, searchCtx) && !screen2MissingHintShown) {
        screen2MissingHintShown = true;
        setStatus(
          "Đang ở trang kết quả Đ1 · Chưa thấy nút ĐĂNG KÝ/ HIỆU CHỈNH (có thể chưa tới giờ mở đợt)",
          "info"
        );
      }
      return;
    }
    screen2MissingHintShown = false;
    if (!hasTargets) return;

    const actionable = getActionableTargets(effectiveTargets);
    let newRem = 0;
    let swapRem = 0;
    let dropRem = 0;
    for (let i = 0; i < actionable.length; i++) {
      if (isTargetDoneOrCompleted(actionable[i], regMap)) continue;
      if (actionable[i].action === "swap_d1") swapRem += 1;
      else if (actionable[i].action === "drop_d1") dropRem += 1;
      else newRem += 1;
    }
    const totalRem = newRem + swapRem + dropRem;

    const callout = createNode("span", "bkplan-tm-badge bkplan-tm-screen2-callout");
    callout.id = SCREEN2_CALLOUT_ID;

    if (totalRem > 0) {
      ctaBtn.classList.add("bkplan-tm-cta-target");
      hasScreen2CtaHighlight = true;
      const ctaSessionKey = getPlanSessionKey() + "|screen2_cta";
      const canAutoNav = Boolean(
        autoScrollOn &&
          !hasEnteredScreen3 &&
          state.prefs.autoStepSearch !== false &&
          !autoClickedScreen2Keys.has(ctaSessionKey) &&
          Date.now() - lastScreen2NavClickAt >= SCREEN2_NAV_COOLDOWN_MS
      );

      const parts = [];
      if (newRem > 0) parts.push(`${newRem} mới`);
      if (swapRem > 0) parts.push(`${swapRem} đổi Đ1`);
      if (dropRem > 0) parts.push(`${dropRem} hủy Đ1`);
      callout.classList.add("bkplan-tm-badge-emerald-solid");
      callout.textContent = canAutoNav
        ? "👉 Đang mở ĐKMH (Chỉ đọc)"
        : `★ BẤM VÀO ĐÂY (còn ${totalRem} bước: ${parts.join(" · ")})`;

      if (ctaBtn.parentElement) {
        ctaBtn.parentElement.insertBefore(callout, ctaBtn.nextSibling);
      }

      if (autoScrollOn && canAutoScrollNow() && !hasEnteredScreen3) {
        if (!autoScrolledScreen2Keys.has(ctaSessionKey)) {
          autoScrolledScreen2Keys.add(ctaSessionKey);
          scrollScreen2CtaIntoView(ctaBtn);
          // Reliable follow-up checks in case MyBK AJAX layout shifts push CTA below fold
          setTimeout(() => {
            if (
              !hasEnteredScreen3 &&
              !findScreen3SearchControls() &&
              canAutoScrollNow() &&
              ctaBtn.isConnected &&
              !isElementInViewport(ctaBtn)
            ) {
              scrollScreen2CtaIntoView(ctaBtn);
            }
          }, 250);
          setTimeout(() => {
            if (
              !hasEnteredScreen3 &&
              !findScreen3SearchControls() &&
              canAutoScrollNow() &&
              ctaBtn.isConnected &&
              !isElementInViewport(ctaBtn)
            ) {
              scrollScreen2CtaIntoView(ctaBtn);
            }
          }, 650);
        }
      }

      if (canAutoNav) {
        autoClickedScreen2Keys.add(ctaSessionKey);
        lastScreen2NavClickAt = Date.now();
        setTimeout(() => {
          if (hasEnteredScreen3 || findScreen3SearchControls() || !ctaBtn.isConnected) return;
          if (safeReadOnlyInteract(ctaBtn, "open_screen3_nav")) {
            scheduleHighlights();
          }
        }, 350);
      }
    } else {
      callout.classList.add("bkplan-tm-badge-teal");
      callout.textContent = "✓ Đã đủ tất cả môn — không cần hiệu chỉnh";
      if (ctaBtn.parentElement) {
        ctaBtn.parentElement.insertBefore(callout, ctaBtn.nextSibling);
      }
    }
  }

  /* ==== tm/04c_dom_screen3_assistant.js ==== */
  /* ---- Screen 3: Search Controls Detection & Guided Sequential Assistant ---- */

  function findScreen3SearchControls() {
    const inputs = document.querySelectorAll(SEARCH_INPUT_SELECTOR);
    let searchInput = null;
    for (let i = 0; i < inputs.length; i++) {
      const inp = inputs[i];
      if (hudEl && hudEl.contains(inp)) continue;
      if (inp.closest("#" + SEARCH_GUIDE_ID)) continue;
      if (!isElementVisible(inp)) continue;
      searchInput = inp;
      break;
    }
    if (!searchInput) return null;

    const group = searchInput.closest(".input-group") || searchInput.parentElement;
    if (!group) return null;

    let searchBtn = null;
    const scopes = [group];
    if (group.parentElement && group.parentElement !== document.body) {
      scopes.push(group.parentElement);
    }

    for (let s = 0; s < scopes.length && !searchBtn; s++) {
      const btns = scopes[s].querySelectorAll(
        'button, a, span.input-group-addon, input[type="button"]'
      );
      for (let b = 0; b < btns.length; b++) {
        const cand = btns[b];
        if (cand === searchInput) continue;
        if (hudEl && hudEl.contains(cand)) continue;
        if (cand.closest("#" + SEARCH_GUIDE_ID)) continue;
        if (!isElementVisible(cand)) continue;

        const txt = String(cand.tagName === "INPUT" ? cand.value || "" : cand.textContent || "").trim();
        const oc = String(cand.getAttribute("onclick") || "");
        if (isUnsafeSearchSubmitElement(cand)) continue;

        const hasSearchIcon = Boolean(
          cand.querySelector(".fa-search, .glyphicon-search, svg")
        );
        const hasSearchOnclick = /searchMonHoc/i.test(oc);
        const hasSearchText = /tìm/i.test(txt);

        if (hasSearchOnclick || hasSearchIcon || hasSearchText) {
          searchBtn = cand;
          break;
        }
      }
    }

    const effectiveGroup = searchBtn && group.contains(searchBtn) ? group : group.parentElement || group;
    hasEnteredScreen3 = true;
    return {
      input: searchInput,
      button: searchBtn,
      group: effectiveGroup,
      hostContainer: searchInput.closest(".input-group") || searchInput.parentElement,
    };
  }

  function findCourseRowByCode(code) {
    const rows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (hudEl && hudEl.contains(row)) continue;
      const info = extractCourseCodeFromRow(row);
      if (info && info.code === code) return row;
    }
    return null;
  }

  function inspectGridTableForTarget(target) {
    const tables = document.querySelectorAll("table.gridTable");
    const normTo = normalizeGroup(target.to_group);
    for (let t = 0; t < tables.length; t++) {
      const table = tables[t];
      if (hudEl && hudEl.contains(table)) continue;
      const ownerCode = resolveGridTableCourseCode(table);
      if (ownerCode !== target.code) continue;

      let fallbackMatch = null;
      const allTrs = table.querySelectorAll("tr");
      for (let r = 0; r < allTrs.length; r++) {
        const tr = allTrs[r];
        if (tr.closest("table") !== table) continue;
        const tds = getDirectCells(tr);
        if (tds.length < 8) continue;
        const rawGroup = getCellOwnText(tds[0]);
        if (!GROUP_CODE_RE.test(rawGroup)) continue;
        if (!normTo) continue;
        const normDom = normalizeGroup(rawGroup);
        if (normDom === normTo || (!fallbackMatch && groupsMatch(target.to_group, rawGroup))) {
          const seatText = getCellOwnText(tds[1]);
          const seatMatch = SEATS_RE.exec(seatText);
          const isFull = seatMatch
            ? Number(seatMatch[2]) === 0 || Number(seatMatch[1]) >= Number(seatMatch[2])
            : false;
          const info = { tableFound: true, groupFound: true, isFull, seatText };
          if (normDom === normTo) {
            return info;
          }
          fallbackMatch = info;
        }
      }
      if (fallbackMatch) return fallbackMatch;
      return { tableFound: true, groupFound: false, isFull: false, seatText: "" };
    }
    return { tableFound: false, groupFound: false, isFull: false, seatText: "" };
  }

  function detectSearchNotOpenMessage(searchCtx) {
    const scope =
      (searchCtx.hostContainer && searchCtx.hostContainer.parentElement) || document.body;
    const alerts = scope.querySelectorAll(".alert, .text-danger, .text-warning, td[colspan]");
    for (let i = 0; i < alerts.length; i++) {
      const node = alerts[i];
      if (hudEl && hudEl.contains(node)) continue;
      if (node.closest("#" + SEARCH_GUIDE_ID)) continue;
      if (!isElementVisible(node)) continue;
      const txt = String(node.textContent || "").trim();
      if (/không\s*tìm\s*thấy|không\s*mở\s*lớp|chưa\s*mở\s*lớp|không\s*có\s*dữ\s*liệu/i.test(txt)) {
        return true;
      }
    }
    return false;
  }

  function scrollToDropPanel(target, forceScroll) {
    if (!target) return null;
    const panel = findRegisteredPanelByCode(target.code);
    if (!panel) return null;
    const dropScrollKey = getPlanSessionKey() + "|" + target.code;
    if (forceScroll || (canAutoScrollNow() && !autoScrolledDropKeys.has(dropScrollKey))) {
      autoScrolledDropKeys.add(dropScrollKey);
      try {
        panel.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "center",
        });
      } catch {
        // Ignore scroll errors on detached elements.
      }
    }
    return panel;
  }

  function scrollToSwapPanel(target, forceScroll) {
    if (!target) return null;
    const panel = findRegisteredPanelByCode(target.code);
    if (!panel) return null;
    const swapBtn = findSwapButtonInPanel(panel);
    const scrollEl = swapBtn || panel;
    const swapScrollKey = getPlanSessionKey() + "|" + target.code;
    if (forceScroll || (canAutoScrollNow() && !autoScrolledSwapKeys.has(swapScrollKey))) {
      autoScrolledSwapKeys.add(swapScrollKey);
      try {
        scrollEl.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "center",
        });
      } catch {
        // Ignore scroll errors on detached elements.
      }
    }
    return { panel, swapBtn };
  }

  function findVisibleSwapGroupModals() {
    const out = [];
    const nodes = document.querySelectorAll('.modal, [role="dialog"]');
    const accepted = [];
    for (let i = 0; i < nodes.length; i++) {
      const node = nodes[i];
      if (!node || node.nodeType !== 1) continue;
      if (hudEl && hudEl.contains(node)) continue;
      if (!isElementVisible(node)) continue;
      let insideAccepted = false;
      for (let a = 0; a < accepted.length; a++) {
        if (accepted[a].contains(node)) {
          insideAccepted = true;
          break;
        }
      }
      if (insideAccepted) continue;

      const headings = node.querySelectorAll(".modal-title, .panel-title, .panel-heading, h1, h2, h3, h4");
      let headingBlob = "";
      let courseCode = "";
      for (let h = 0; h < headings.length; h++) {
        const txt = String(headings[h].textContent || "").trim();
        if (txt) {
          headingBlob += " " + txt;
          if (!courseCode) {
            const cm = COURSE_CODE_FIND_RE.exec(txt.toUpperCase());
            if (cm) courseCode = cm[1];
          }
        }
      }

      const fullText = String(node.textContent || "");
      if (!courseCode) {
        const cmAll = COURSE_CODE_FIND_RE.exec(fullText.toUpperCase());
        if (cmAll) courseCode = cmAll[1];
      }

      const tables = node.querySelectorAll("table");
      let targetTable = null;
      let tableMatchesSwap = false;
      for (let t = 0; t < tables.length; t++) {
        const tbl = tables[t];
        if (tbl.classList && tbl.classList.contains("gridTable")) continue;
        if (typeof tbl.closest === "function" && tbl.closest("table.gridTable")) continue;
        const tblText = String(tbl.textContent || "");
        const hasNhomLopHeader = /nhóm\s*lớp/i.test(tblText);
        const hasMaxCol = /số\s*sv\s*tối\s*đa/i.test(tblText);
        const hasChuyenBtn = Boolean(
          /chuyển\s*nhóm/i.test(tblText) ||
            tbl.querySelector('[onclick*="chuyenNhom"], [onclick*="doiNhom"]')
        );
        if (hasNhomLopHeader && (hasMaxCol || hasChuyenBtn)) {
          targetTable = tbl;
          tableMatchesSwap = true;
          break;
        }
        if (!targetTable && hasNhomLopHeader) {
          targetTable = tbl;
        }
      }

      const isSwapModal =
        tableMatchesSwap ||
        /đổi\s*nhóm|chuyển\s*nhóm/i.test(headingBlob) ||
        (/đổi\s*nhóm|chuyển\s*nhóm/i.test(fullText) && Boolean(targetTable));
      if (!isSwapModal || !targetTable) continue;

      accepted.push(node);
      out.push({ modal: node, table: targetTable, courseCode });
    }
    return out;
  }

  function rowHasCurrentGroupCheckmark(tr, tds) {
    if (!tr) return false;
    if (
      typeof tr.querySelector === "function" &&
      tr.querySelector(".fa-check, .fa-check-circle, .glyphicon-ok")
    ) {
      return true;
    }
    const lastTd = tds && tds.length > 0 ? tds[tds.length - 1] : null;
    if (lastTd) {
      const lastTxt = getCellOwnText(lastTd);
      if (/[✓✔]/.test(lastTxt) || /đang\s*học|hiện\s*tại|đã\s*đăng\s*ký/i.test(lastTxt)) {
        return true;
      }
    }
    return false;
  }

  function findSwapCtaButtonInRow(tr) {
    if (!tr || typeof tr.querySelectorAll !== "function") return null;
    const btns = tr.querySelectorAll('button, a, input[type="button"], input[type="submit"]');
    for (let i = 0; i < btns.length; i++) {
      const btn = btns[i];
      if (!btn || btn.disabled || btn.getAttribute("aria-disabled") === "true") continue;
      if (!isElementVisible(btn)) continue;
      const bTxt = String(btn.tagName === "INPUT" ? btn.value || "" : btn.textContent || "").trim();
      const bOc = String(btn.getAttribute("onclick") || "");
      if (/chuyển\s*nhóm|chuyen\s*nhom|chuyenNhom|đổi\s*nhóm|doiNhom|chọn/i.test(bTxt + " " + bOc)) {
        return btn;
      }
    }
    return null;
  }

  function parseSwapModalGroups(table) {
    const groups = [];
    if (!table || typeof table.querySelectorAll !== "function") return groups;

    let maxColIdx = 1;
    let regColIdx = 2;
    const allTrs = table.querySelectorAll("tr");
    let currentGroup = null;

    for (let r = 0; r < allTrs.length; r++) {
      const tr = allTrs[r];
      if (typeof tr.closest === "function" && tr.closest("table") !== table) continue;

      const ths = [];
      const kids = tr.children || [];
      for (let k = 0; k < kids.length; k++) {
        if (kids[k].tagName === "TH") ths.push(kids[k]);
      }
      if (ths.length > 0) {
        for (let c = 0; c < ths.length; c++) {
          const hTxt = String(ths[c].textContent || "").trim().toLowerCase();
          if (/tối\s*đa|\bmax\b/.test(hTxt)) maxColIdx = c;
          else if (/số\s*sv\s*đăng\s*ký|đã\s*đk|đã\s*đăng\s*ký/.test(hTxt)) regColIdx = c;
        }
        continue;
      }

      const tds = getDirectCells(tr);
      if (tds.length === 0) continue;

      const firstTxt = getCellOwnText(tds[0]);
      const isDayContinuation = tds.length <= 4 && parseExplicitDayCell(firstTxt) > 0;
      const isPrimaryRow = Boolean(firstTxt && GROUP_CODE_RE.test(firstTxt) && !isDayContinuation);

      if (isPrimaryRow) {
        let seatText = "";
        let isFull = false;
        const combinedSeat = tds.length > 1 ? SEATS_RE.exec(getCellOwnText(tds[1])) : null;
        if (combinedSeat) {
          const regN = Number(combinedSeat[1]);
          const maxN = Number(combinedSeat[2]);
          seatText = `${regN}/${maxN}`;
          isFull = maxN === 0 || regN >= maxN;
        } else if (tds.length > Math.max(maxColIdx, regColIdx)) {
          const maxRaw = getCellOwnText(tds[maxColIdx]);
          const regRaw = getCellOwnText(tds[regColIdx]);
          if (/^\d+$/.test(maxRaw) && /^\d+$/.test(regRaw)) {
            const maxN = Number(maxRaw);
            const regN = Number(regRaw);
            seatText = `${regN}/${maxN}`;
            isFull = maxN === 0 || regN >= maxN;
          }
        }

        const swapCtaBtn = findSwapCtaButtonInRow(tr);
        const isCurrentGroup = rowHasCurrentGroupCheckmark(tr, tds);
        currentGroup = {
          rawGroup: firstTxt,
          normGroup: normalizeGroup(firstTxt),
          primaryRow: tr,
          primaryTds: tds,
          rows: [tr],
          swapCtaBtn,
          isCurrentGroup,
          isFull,
          seatText,
        };
        groups.push(currentGroup);
      } else if (currentGroup) {
        currentGroup.rows.push(tr);
        if (!currentGroup.swapCtaBtn) {
          currentGroup.swapCtaBtn = findSwapCtaButtonInRow(tr);
        }
        if (!currentGroup.isCurrentGroup && rowHasCurrentGroupCheckmark(tr, tds)) {
          currentGroup.isCurrentGroup = true;
        }
      }
    }

    return groups;
  }

  function inspectSwapGroupModalForTarget(target) {
    if (!target || !target.code) {
      return { modalFound: false, groupFound: false, isFull: false, seatText: "", modal: null, group: null };
    }
    const modals = findVisibleSwapGroupModals();
    const normTo = normalizeGroup(target.to_group);
    for (let m = 0; m < modals.length; m++) {
      const entry = modals[m];
      if (entry.courseCode !== target.code) continue;
      const groups = parseSwapModalGroups(entry.table);
      let fallbackMatch = null;
      for (let g = 0; g < groups.length; g++) {
        const grp = groups[g];
        if (!normTo) continue;
        if (grp.normGroup === normTo) {
          return {
            modalFound: true,
            groupFound: true,
            isFull: grp.isFull,
            seatText: grp.seatText,
            modal: entry.modal,
            group: grp,
          };
        }
        if (!fallbackMatch && groupsMatch(target.to_group, grp.rawGroup)) {
          fallbackMatch = grp;
        }
      }
      if (fallbackMatch) {
        return {
          modalFound: true,
          groupFound: true,
          isFull: fallbackMatch.isFull,
          seatText: fallbackMatch.seatText,
          modal: entry.modal,
          group: fallbackMatch,
        };
      }
      return {
        modalFound: true,
        groupFound: false,
        isFull: false,
        seatText: "",
        modal: entry.modal,
        group: null,
      };
    }
    return { modalFound: false, groupFound: false, isFull: false, seatText: "", modal: null, group: null };
  }

  function scrollToSwapModalTarget(target, forceScroll) {
    const info = inspectSwapGroupModalForTarget(target);
    if (!info.modalFound || !info.group || !info.group.primaryRow) return info;
    const modalScrollKey =
      getPlanSessionKey() + "|" + target.code + "|" + normalizeGroup(target.to_group);
    if (forceScroll || (canAutoScrollNow() && !autoScrolledSwapModalKeys.has(modalScrollKey))) {
      autoScrolledSwapModalKeys.add(modalScrollKey);
      try {
        info.group.primaryRow.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "center",
        });
      } catch {
        // Ignore scroll errors on detached elements.
      }
    }
    return info;
  }

  function scrollToSearchArea(searchCtx, forceScroll, stepCode) {
    if (!searchCtx) return false;
    if (!forceScroll && !canAutoScrollNow()) return false;
    const searchScrollKey = stepCode ? getPlanSessionKey() + "|" + stepCode : "";
    if (!forceScroll && searchScrollKey && autoScrolledSearchKeys.has(searchScrollKey)) {
      return false;
    }
    const guideEl = document.getElementById(SEARCH_GUIDE_ID) || ensureSearchGuideDom(searchCtx);
    const targetEl =
      (guideEl && guideEl.isConnected && isElementVisible(guideEl) ? guideEl : null) ||
      (searchCtx.hostContainer && searchCtx.hostContainer.isConnected
        ? searchCtx.hostContainer
        : null) ||
      searchCtx.input;
    if (!targetEl || !targetEl.isConnected) return false;
    if (!forceScroll && isElementInViewport(targetEl)) return false;
    if (searchScrollKey) {
      autoScrolledSearchKeys.add(searchScrollKey);
    }
    try {
      targetEl.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "start",
      });
      return true;
    } catch {
      return false;
    }
  }

  function triggerSearchForTarget(target) {
    const searchCtx = findScreen3SearchControls();
    if (!searchCtx || !target) return false;
    if (target.action === "drop_d1") {
      resetStepMachine(target.code);
      stepMachine.lastStepUsedBottomPanel = true;
      const panel = scrollToDropPanel(target, true);
      const grpPart = target.from_group ? ` (${target.from_group})` : "";
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = panel
        ? `⏸ Chờ bạn tự bấm "Hủy" ${target.code}${grpPart}`
        : `✓ Đã hủy ${target.code} trên MyBK`;
      stepMachine.statusTone = panel ? "warn" : "ok";
      renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
      return true;
    }

    const swapModalInfo = scrollToSwapModalTarget(target, true);
    if (swapModalInfo.modalFound) {
      resetStepMachine(target.code);
      stepMachine.lastStepUsedBottomPanel = true;
      if (swapModalInfo.groupFound && !swapModalInfo.isFull) {
        stepMachine.phase = "awaiting_user";
        stepMachine.statusText = `⏸ Đang mở bảng Đổi nhóm ${target.code} — bấm "Chuyển nhóm" dòng ${target.to_group}`;
        stepMachine.statusTone = "ok";
      } else if (swapModalInfo.groupFound && swapModalInfo.isFull) {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Nhóm ${target.to_group} đã đầy (${swapModalInfo.seatText}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      } else {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Không thấy nhóm ${target.to_group} (${target.code}) trong bảng Đổi nhóm — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      }
      renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
      return true;
    }

    if (
      target.action === "swap_d1" &&
      !inspectGridTableForTarget(target).tableFound &&
      hasPanelSwapButtonForTarget(target)
    ) {
      resetStepMachine(target.code);
      stepMachine.lastStepUsedBottomPanel = true;
      const swapCtx = scrollToSwapPanel(target, true);
      if (swapCtx && swapCtx.panel) {
        syncActiveSwapPanelClass(swapCtx.panel);
      }
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = `⏸ Cuộn tới ${target.code} — bấm nút ⇄ để đổi sang ${target.to_group || "nhóm mới"}`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
      return true;
    }

    resetStepMachine(target.code);
    searchCtx.input.value = target.code;
    stepMachine.phase = "searched";
    stepMachine.statusText = `🔎 Đang tìm ${target.code}...`;
    stepMachine.statusTone = "info";
    renderScreen3SearchGuide(searchCtx, liveRegisteredMap, liveEffectiveTargets, liveExtraConflicts);
    scrollToSearchArea(searchCtx, true, target.code);
    if (searchCtx.button) {
      const btnRef = searchCtx.button;
      const expectedCode = target.code;
      setTimeout(() => {
        if (stepMachine.code !== expectedCode) return;
        if (safeReadOnlyInteract(btnRef, "search_submit")) {
          scheduleHighlights();
        } else if (stepMachine.phase === "searched") {
          stepMachine.phase = "idle";
          stepMachine.searchFailedCode = expectedCode;
          stepMachine.statusText = `Đã điền ${expectedCode} — bấm nút Tìm hoặc Enter để mở danh sách`;
          stepMachine.statusTone = "warn";
          const ctxNow = findScreen3SearchControls();
          if (ctxNow) {
            renderScreen3SearchGuide(
              ctxNow,
              liveRegisteredMap,
              liveEffectiveTargets,
              liveExtraConflicts
            );
          }
        }
      }, 0);
    }
    return true;
  }

  function advanceToNextStep(actionable, regMap) {
    if (actionable.length === 0) {
      resetStepMachine("");
      return;
    }
    const curIdx = actionable.findIndex((t) => t.code === stepMachine.code);
    const prevTarget = curIdx >= 0 ? actionable[curIdx] : null;
    const prevUsedBottomPanel = Boolean(
      stepMachine.lastStepUsedBottomPanel ||
        (prevTarget &&
          (prevTarget.action === "drop_d1" ||
            (prevTarget.action === "swap_d1" && hasPanelSwapButtonForTarget(prevTarget))))
    );
    const startIdx = curIdx >= 0 ? curIdx + 1 : 0;
    for (let offset = 0; offset < actionable.length; offset++) {
      const cand = actionable[(startIdx + offset) % actionable.length];
      if (!isTargetDoneOrCompleted(cand, regMap)) {
        const nextNeedsSearch = Boolean(
          cand.action === "new" || (cand.action === "swap_d1" && !hasPanelSwapButtonForTarget(cand))
        );
        const cameFromBottomPanel = prevUsedBottomPanel && nextNeedsSearch;
        resetStepMachine(cand.code, { scrollToSearch: cameFromBottomPanel });
        return;
      }
    }
    resetStepMachine("");
    stepMachine.phase = "done_all";
  }

  function ensureSearchGuideDom(searchCtx) {
    let guide = document.getElementById(SEARCH_GUIDE_ID);
    if (guide) return guide;
    if (!searchCtx || !searchCtx.hostContainer || !searchCtx.hostContainer.parentElement) {
      return null;
    }

    guide = createNode("div", "bkplan-tm-search-guide");
    guide.id = SEARCH_GUIDE_ID;
    guide.setAttribute("role", "region");
    guide.setAttribute("aria-label", "BK Plan Trợ lý tìm môn tuần tự");

    const topRow = createNode("div", "bkplan-tm-sg-top");
    const stepBadge = createNode("span", "bkplan-tm-sg-badge");
    stepBadge.setAttribute("data-sg-role", "badge");
    topRow.appendChild(stepBadge);

    const statusLine = createNode("span", "bkplan-tm-sg-status");
    statusLine.setAttribute("data-sg-role", "status");
    topRow.appendChild(statusLine);
    guide.appendChild(topRow);

    const warnLine = createNode("div", "bkplan-tm-sg-warn");
    warnLine.setAttribute("data-sg-role", "extra-warn");
    warnLine.setAttribute("role", "status");
    warnLine.hidden = true;
    guide.appendChild(warnLine);

    const ctrlRow = createNode("div", "bkplan-tm-sg-controls");

    const btnSearch = createNode(
      "button",
      "bkplan-tm-btn bkplan-tm-btn-primary bkplan-tm-sg-btn",
      "🔍 Tìm bước này"
    );
    btnSearch.setAttribute("type", "button");
    btnSearch.setAttribute("data-sg-role", "btn-search");
    btnSearch.addEventListener("click", () => {
      const actionable = getActionableTargets(liveEffectiveTargets);
      const active =
        actionable.find((t) => t.code === stepMachine.code) ||
        actionable.find((t) => !isTargetDoneOrCompleted(t, liveRegisteredMap));
      if (active) {
        triggerSearchForTarget(active);
      }
    });
    ctrlRow.appendChild(btnSearch);

    const btnNext = createNode(
      "button",
      "bkplan-tm-btn bkplan-tm-btn-ghost bkplan-tm-sg-btn",
      "Bước tiếp theo →"
    );
    btnNext.setAttribute("type", "button");
    btnNext.setAttribute("data-sg-role", "btn-next");
    btnNext.addEventListener("click", () => {
      const actionable = getActionableTargets(liveEffectiveTargets);
      advanceToNextStep(actionable, liveRegisteredMap);
      applyHighlights();
    });
    ctrlRow.appendChild(btnNext);

    const chkLabel = createNode("label", "bkplan-tm-toggle bkplan-tm-sg-toggle");
    const chk = createNode("input");
    chk.setAttribute("type", "checkbox");
    chk.setAttribute("data-sg-role", "chk-auto");
    chk.checked = Boolean(state.prefs.autoStepSearch);
    chk.addEventListener("change", () => {
      state.prefs.autoStepSearch = Boolean(chk.checked);
      if (autoStepCheckboxEl) autoStepCheckboxEl.checked = state.prefs.autoStepSearch;
      saveState();
      if (state.prefs.autoStepSearch && stepMachine.phase === "idle") {
        applyHighlights();
      }
    });
    chkLabel.appendChild(chk);
    chkLabel.appendChild(createNode("span", "", "Tự điền & tìm theo thứ tự"));
    ctrlRow.appendChild(chkLabel);

    guide.appendChild(ctrlRow);
    searchCtx.hostContainer.parentElement.insertBefore(guide, searchCtx.hostContainer);
    return guide;
  }

  function renderScreen3SearchGuide(searchCtx, regMap, effectiveTargets, extraConflicts) {
    const existing = document.getElementById(SEARCH_GUIDE_ID);
    const effTargets = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(regMap);
    const actionable = getActionableTargets(effTargets);
    const conflicts = Array.isArray(extraConflicts) ? extraConflicts : liveExtraConflicts;
    const warnText = formatExtraConflictsWarning(conflicts, state.source === "share");
    const shouldShowDoneBanner =
      effTargets.length > 0 &&
      (state.source === "share" ||
        Boolean(warnText) ||
        stepMachine.phase === "done_all" ||
        Boolean(stepMachine.waitingAdvanceFrom));

    if (!searchCtx || (actionable.length === 0 && !shouldShowDoneBanner)) {
      if (existing) existing.remove();
      return;
    }

    const guide = ensureSearchGuideDom(searchCtx);
    if (!guide) return;

    const badgeEl = guide.querySelector('[data-sg-role="badge"]');
    const statusLineEl = guide.querySelector('[data-sg-role="status"]');
    const warnEl = guide.querySelector('[data-sg-role="extra-warn"]');
    const btnSearchEl = guide.querySelector('[data-sg-role="btn-search"]');
    const btnNextEl = guide.querySelector('[data-sg-role="btn-next"]');
    const chkAutoEl = guide.querySelector('[data-sg-role="chk-auto"]');

    if (chkAutoEl) chkAutoEl.checked = Boolean(state.prefs.autoStepSearch);
    if (warnEl) {
      warnEl.textContent = warnText;
      warnEl.hidden = !warnText;
    }

    const total = actionable.length;
    if (total === 0) {
      if (badgeEl) {
        badgeEl.className = "bkplan-tm-sg-badge is-ok";
        badgeEl.textContent = `✓ Đã đúng ${effTargets.length}/${effTargets.length} môn`;
      }
      if (statusLineEl) {
        statusLineEl.className = "bkplan-tm-sg-status is-ok";
        statusLineEl.textContent = `🎉 Đã đủ tất cả ${effTargets.length}/${effTargets.length} môn đúng nhóm trên MyBK!`;
      }
      if (btnSearchEl) {
        btnSearchEl.textContent = "🔍 Tìm bước này";
        btnSearchEl.disabled = true;
      }
      if (btnNextEl) btnNextEl.disabled = true;
      return;
    }

    let doneCount = 0;
    for (let i = 0; i < total; i++) {
      if (isTargetDoneOrCompleted(actionable[i], regMap)) doneCount += 1;
    }

    if (stepMachine.phase === "done_all" || doneCount >= total) {
      if (badgeEl) {
        badgeEl.className = "bkplan-tm-sg-badge is-ok";
        badgeEl.textContent = `✓ ${total}/${total} bước`;
      }
      if (statusLineEl) {
        statusLineEl.className = "bkplan-tm-sg-status is-ok";
        statusLineEl.textContent = `🎉 Đã hoàn tất đủ ${total}/${total} bước!`;
      }
      if (btnSearchEl) {
        btnSearchEl.textContent = "🔍 Tìm bước này";
        btnSearchEl.disabled = true;
      }
      if (btnNextEl) btnNextEl.disabled = true;
      return;
    }

    const activeIdx = actionable.findIndex((t) => t.code === stepMachine.code);
    const active = activeIdx >= 0 ? actionable[activeIdx] : actionable[0];
    const stepNo = (activeIdx >= 0 ? activeIdx : 0) + 1;

    if (badgeEl) {
      badgeEl.className =
        active.action === "drop_d1"
          ? "bkplan-tm-sg-badge is-rose"
          : active.action === "swap_d1"
            ? "bkplan-tm-sg-badge is-amber"
            : "bkplan-tm-sg-badge is-emerald";
      const actionLabel =
        active.action === "drop_d1"
          ? active.from_group
            ? `HỦY Đ1 (${active.from_group})`
            : "HỦY MÔN Đ1"
          : active.action === "swap_d1"
            ? `ĐỔI Đ1: ${active.from_group || "Đ1"} → ${active.to_group || "?"}`
            : `Nhóm ${active.to_group || "?"} · ĐĂNG KÝ MỚI`;
      badgeEl.textContent = `Bước ${stepNo}/${total} · ${active.code} · ${actionLabel}`;
    }

    const activeHasPanelSwap = hasPanelSwapButtonForTarget(active);

    if (statusLineEl) {
      const grpPart = active.from_group ? ` (${active.from_group})` : "";
      statusLineEl.className = "bkplan-tm-sg-status is-" + (stepMachine.statusTone || "info");
      statusLineEl.textContent =
        stepMachine.statusText ||
        (active.action === "drop_d1"
          ? `⏸ Chờ bạn tự bấm "Hủy" ${active.code}${grpPart}`
          : activeHasPanelSwap
            ? `⏸ Cuộn tới ${active.code} — bấm nút ⇄ để đổi sang ${active.to_group || "nhóm mới"}`
            : `Sẵn sàng tìm ${active.code} (${active.to_group || "nhóm BK Plan"})`);
    }

    if (btnSearchEl) {
      btnSearchEl.textContent =
        active.action === "drop_d1"
          ? "↓ Cuộn tới môn cần hủy"
          : activeHasPanelSwap
            ? "↓ Cuộn tới nút ⇄ đổi nhóm"
            : "🔍 Tìm bước này";
      btnSearchEl.disabled = false;
    }
    if (btnNextEl) btnNextEl.disabled = total <= 1;
  }

  function runScreen3SearchAssistant(regMap, effectiveTargets, extraConflicts) {
    const searchCtx = findScreen3SearchControls();
    const effTargets = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(regMap);
    const actionable = getActionableTargets(effTargets);
    const conflicts = Array.isArray(extraConflicts) ? extraConflicts : liveExtraConflicts;
    if (!searchCtx || effTargets.length === 0) {
      const oldGuide = document.getElementById(SEARCH_GUIDE_ID);
      if (oldGuide) oldGuide.remove();
      return;
    }

    // Check if current active step JUST completed in Danh sách đã đăng ký -> calm 400ms settle advance
    if (stepMachine.code) {
      const curTarget =
        actionable.find((t) => t.code === stepMachine.code) ||
        effTargets.find((t) => t.code === stepMachine.code);
      if (curTarget && (curTarget.action === "keep_d1" || isTargetDoneOrCompleted(curTarget, regMap))) {
        if (stepMachine.waitingAdvanceFrom !== curTarget.code) {
          stepMachine.waitingAdvanceFrom = curTarget.code;
          stepMachine.statusText =
            curTarget.action === "drop_d1"
              ? `✓ Đã hủy ${curTarget.code} — qua bước tiếp...`
              : `✓ Xong ${curTarget.code} (${curTarget.to_group}) — qua bước tiếp...`;
          stepMachine.statusTone = "ok";
          if (stepMachine.advanceTimer) clearTimeout(stepMachine.advanceTimer);
          stepMachine.advanceTimer = setTimeout(() => {
            stepMachine.advanceTimer = null;
            const freshEff = getEffectiveTargets(liveRegisteredMap);
            advanceToNextStep(getActionableTargets(freshEff), liveRegisteredMap);
            applyHighlights();
          }, ADVANCE_SETTLE_MS);
        }
        renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
        return;
      }
    }

    if (actionable.length === 0) {
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Pick initial incomplete active step if none selected or invalid
    let activeStep = actionable.find((t) => t.code === stepMachine.code);
    if (!activeStep || isTargetDoneOrCompleted(activeStep, regMap)) {
      activeStep = actionable.find((t) => !isTargetDoneOrCompleted(t, regMap)) || null;
      if (!activeStep) {
        resetStepMachine("");
        stepMachine.phase = "done_all";
        renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
        return;
      }
      resetStepMachine(activeStep.code);
    }

    // Drop D1 step: never search in Chọn môn học đăng ký; scroll to Danh sách đã đăng ký panel & HARD-STOP
    if (activeStep.action === "drop_d1") {
      stepMachine.lastStepUsedBottomPanel = true;
      scrollToDropPanel(activeStep, false);
      const grpPart = activeStep.from_group ? ` (${activeStep.from_group})` : "";
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = `⏸ Chờ bạn tự bấm "Hủy" ${activeStep.code}${grpPart}`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Check if MyBK "Đổi nhóm lớp" modal is ALREADY open for activeStep -> hard-stop at manual "Chuyển nhóm"
    const swapModalInfo = inspectSwapGroupModalForTarget(activeStep);
    if (swapModalInfo.modalFound) {
      stepMachine.lastStepUsedBottomPanel = true;
      if (swapModalInfo.groupFound && !swapModalInfo.isFull) {
        stepMachine.phase = "awaiting_user";
        stepMachine.statusText = `⏸ Đang mở bảng Đổi nhóm ${activeStep.code} — bấm "Chuyển nhóm" dòng ${activeStep.to_group}`;
        stepMachine.statusTone = "ok";
      } else if (swapModalInfo.groupFound && swapModalInfo.isFull) {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Nhóm ${activeStep.to_group} đã đầy (${swapModalInfo.seatText}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      } else {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Không thấy nhóm ${activeStep.to_group} (${activeStep.code}) trong bảng Đổi nhóm — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      }
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Panel-based Swap D1 step: if registered panel exposes a ⇄ swap button, jump straight to ⇄ & HARD-STOP
    const gridInfoPre = inspectGridTableForTarget(activeStep);
    if (
      activeStep.action === "swap_d1" &&
      !gridInfoPre.tableFound &&
      hasPanelSwapButtonForTarget(activeStep)
    ) {
      stepMachine.lastStepUsedBottomPanel = true;
      const swapCtx = scrollToSwapPanel(activeStep, false);
      if (swapCtx && swapCtx.panel) {
        syncActiveSwapPanelClass(swapCtx.panel);
      }
      stepMachine.phase = "awaiting_user";
      stepMachine.statusText = `⏸ Cuộn tới ${activeStep.code} — bấm nút ⇄ để đổi sang ${activeStep.to_group || "nhóm mới"}`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Immediate jump back up to search bar / guide when transitioning from drop_d1 or panel swap_d1 -> search step
    let scrolledUpThisPass = false;
    if (stepMachine.pendingScrollToSearch) {
      stepMachine.pendingScrollToSearch = false;
      const searchStepKey = getPlanSessionKey() + "|" + activeStep.code;
      if (canAutoScrollNow() && !autoScrolledSearchKeys.has(searchStepKey)) {
        ensureSearchGuideDom(searchCtx);
        scrolledUpThisPass = scrollToSearchArea(searchCtx, true, activeStep.code);
      }
    }

    // Check if expanded table.gridTable for activeStep is already visible
    const gridInfo = gridInfoPre;
    if (gridInfo.tableFound) {
      if (gridInfo.groupFound && !gridInfo.isFull) {
        stepMachine.phase = "awaiting_user";
        stepMachine.statusText = `⏸ Chờ bạn tự bấm "Chọn" ${activeStep.code} (${activeStep.to_group})`;
        stepMachine.statusTone = "ok";
      } else if (gridInfo.groupFound && gridInfo.isFull) {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Nhóm ${activeStep.to_group} đã đầy (${gridInfo.seatText}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      } else {
        stepMachine.phase = "blocked_full_or_missing";
        stepMachine.statusText = `⚠ Không thấy nhóm ${activeStep.to_group} (${activeStep.code}) — chờ kiểm tra`;
        stepMachine.statusTone = "warn";
      }
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Check if course row for activeStep is in search results -> expand ONCE
    const courseRow = findCourseRowByCode(activeStep.code);
    if (courseRow) {
      if (
        state.prefs.autoStepSearch &&
        stepMachine.phase !== "expanded" &&
        stepMachine.phase !== "awaiting_user" &&
        stepMachine.phase !== "blocked_full_or_missing" &&
        stepMachine.expandFailedCode !== activeStep.code
      ) {
        stepMachine.phase = "expanded";
        stepMachine.statusText = `🔎 Đang mở nhóm lớp ${activeStep.code}...`;
        stepMachine.statusTone = "info";
        const expectedCode = activeStep.code;
        const targetGrpHint = activeStep.to_group ? ` ${activeStep.to_group}` : "";
        setTimeout(() => {
          if (stepMachine.code !== expectedCode) return;
          if (safeReadOnlyInteract(courseRow, "expand_course_row")) {
            scheduleHighlights();
          } else if (stepMachine.phase === "expanded") {
            stepMachine.phase = "idle";
            stepMachine.expandFailedCode = expectedCode;
            stepMachine.statusText = `Đã thấy ${expectedCode} — bấm trực tiếp vào dòng môn để mở nhóm${targetGrpHint}`;
            stepMachine.statusTone = "warn";
            const ctxNow = findScreen3SearchControls();
            if (ctxNow) {
              renderScreen3SearchGuide(
                ctxNow,
                liveRegisteredMap,
                liveEffectiveTargets,
                liveExtraConflicts
              );
            }
          }
        }, 0);
      } else if (stepMachine.phase === "idle" && stepMachine.expandFailedCode !== activeStep.code) {
        stepMachine.statusText = `Đã thấy ${activeStep.code} — bấm mở để chọn ${activeStep.to_group}`;
        stepMachine.statusTone = "info";
      }
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Check if search returned empty/not-open notice after we searched
    if (stepMachine.phase === "searched" && detectSearchNotOpenMessage(searchCtx)) {
      stepMachine.phase = "blocked_full_or_missing";
      stepMachine.statusText = `⚠ ${activeStep.code} chưa mở hoặc không tìm thấy — chờ kiểm tra`;
      stepMachine.statusTone = "warn";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      return;
    }

    // Auto-fill and trigger read-only search ONCE when idle and autoStepSearch is ON
    if (
      state.prefs.autoStepSearch &&
      stepMachine.phase === "idle" &&
      stepMachine.searchFailedCode !== activeStep.code
    ) {
      searchCtx.input.value = activeStep.code;
      stepMachine.phase = "searched";
      stepMachine.statusText = `🔎 Đang tìm ${activeStep.code}...`;
      stepMachine.statusTone = "info";
      renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
      if (!scrolledUpThisPass) {
        scrollToSearchArea(searchCtx, false, activeStep.code);
      }
      if (searchCtx.button) {
        const btnRef = searchCtx.button;
        const expectedCode = activeStep.code;
        setTimeout(() => {
          if (stepMachine.code !== expectedCode) return;
          if (safeReadOnlyInteract(btnRef, "search_submit")) {
            scheduleHighlights();
          } else if (stepMachine.phase === "searched") {
            stepMachine.phase = "idle";
            stepMachine.searchFailedCode = expectedCode;
            stepMachine.statusText = `Đã điền ${expectedCode} — bấm nút Tìm hoặc Enter để mở danh sách`;
            stepMachine.statusTone = "warn";
            const ctxNow = findScreen3SearchControls();
            if (ctxNow) {
              renderScreen3SearchGuide(
                ctxNow,
                liveRegisteredMap,
                liveEffectiveTargets,
                liveExtraConflicts
              );
            }
          }
        }, 0);
      }
      return;
    }

    renderScreen3SearchGuide(searchCtx, regMap, effTargets, conflicts);
  }

  /* ==== tm/04d_dom_screen3_highlighters.js ==== */
  /* ---- Existing Screen 3 Highlighters (Course Rows, Paired gridTable, Registered Panels) ---- */

  function resolveGridTableCourseCode(table) {
    if (!table) return "";

    const hostTr = table.parentElement ? table.parentElement.closest("tr") : null;
    if (hostTr) {
      let sib = hostTr.previousElementSibling;
      let steps = 0;
      while (sib && steps < 4) {
        if (sib.tagName === "TR") {
          const onclick = sib.getAttribute("onclick") || "";
          const extracted = extractCourseCodeFromRow(sib);
          if (extracted && (onclick.includes("getThongTinNhomLopMonHoc") || steps === 0)) {
            return extracted.code;
          }
        }
        sib = sib.previousElementSibling;
        steps += 1;
      }
    }

    let wrapper = table.parentElement;
    let climb = 0;
    while (wrapper && climb < 3) {
      let prev = wrapper.previousElementSibling;
      let pSteps = 0;
      while (prev && pSteps < 3) {
        const m = COURSE_CODE_FIND_RE.exec((prev.textContent || "").toUpperCase());
        if (m) return m[1];
        prev = prev.previousElementSibling;
        pSteps += 1;
      }
      wrapper = wrapper.parentElement;
      climb += 1;
    }

    const panel = table.closest(".panel");
    if (panel) {
      const titleEl = panel.querySelector(".panel-title, .panel-heading, h1, h2, h3, h4");
      if (titleEl) {
        const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
        if (m) return m[1];
      }
    }

    let cur = table;
    for (let d = 0; cur && d < 4; d++, cur = cur.parentElement) {
      const idTxt = String(cur.id || "").toUpperCase();
      const m = COURSE_CODE_FIND_RE.exec(idTxt);
      if (m) return m[1];
    }
    return "";
  }

  function isPairedScheduleRow(tr) {
    if (!tr || tr.tagName !== "TR") return false;
    const directTds = getDirectCells(tr);
    if (directTds.length >= 8) return false;
    const nestedTable = tr.querySelector("table");
    if (!nestedTable) return false;
    return nestedTable.querySelectorAll("td").length >= 4;
  }

  function highlightCourseSearchRows(targetMap, hasTargets, dimOn, nextSeen) {
    const rows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (hudEl && hudEl.contains(row)) continue;
      clearRowHighlight(row);

      const info = extractCourseCodeFromRow(row);
      if (!info) continue;
      const target = targetMap.get(info.code);
      if (target) {
        nextSeen.add(info.code);
        const badgeHost = info.tds.length >= 3 ? info.tds[2] : info.codeCell;
        if (target.action === "drop_d1") {
          row.classList.add("bkplan-tm-row-drop");
          appendBadge(
            badgeHost,
            target.from_group ? `✕ Cần hủy Đ1: ${target.from_group}` : "✕ Cần hủy Đ1",
            "bkplan-tm-badge-rose"
          );
        } else if (target.action === "swap_d1") {
          row.classList.add("bkplan-tm-row-swap");
          const label =
            target.from_group && target.to_group
              ? `⇄ Đổi Đ1: ${target.from_group} → ${target.to_group}`
              : `⇄ Đổi Đ1 → ${target.to_group || "?"}`;
          appendBadge(badgeHost, label, "bkplan-tm-badge-amber");
          if (target.tight) {
            appendBadge(badgeHost, "⚡ Sát chỗ", "bkplan-tm-badge-rose");
          }
        } else if (target.action === "keep_d1") {
          row.classList.add("bkplan-tm-row-keep");
          const keepBadge = target._reconciled
            ? target.to_group
              ? `✓ Đã đúng nhóm: ${target.to_group}`
              : "✓ Đã đúng nhóm"
            : target.to_group
              ? `✓ Giữ Đ1: ${target.to_group}`
              : "✓ Giữ Đ1";
          appendBadge(badgeHost, keepBadge, "bkplan-tm-badge-teal");
        } else {
          row.classList.add("bkplan-tm-row-new");
          appendBadge(
            badgeHost,
            target.to_group ? `★ BK Plan · Nhóm ${target.to_group}` : "★ BK Plan",
            "bkplan-tm-badge-emerald"
          );
          if (target.tight) {
            appendBadge(badgeHost, "⚡ Sát chỗ", "bkplan-tm-badge-amber");
          }
        }
      } else if (hasTargets && dimOn) {
        row.classList.add("bkplan-tm-row-dim");
      }
    }
  }

  function highlightExpandedGridTables(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen) {
    const tables = document.querySelectorAll("table.gridTable");
    for (let t = 0; t < tables.length; t++) {
      const table = tables[t];
      if (hudEl && hudEl.contains(table)) continue;

      const allTrs = table.querySelectorAll("tr");
      const outerRows = [];
      for (let r = 0; r < allTrs.length; r++) {
        if (allTrs[r].closest("table") === table) {
          outerRows.push(allTrs[r]);
          clearRowHighlight(allTrs[r]);
        }
      }

      if (!hasTargets) continue;
      const ownerCode = resolveGridTableCourseCode(table);
      const target = ownerCode ? targetMap.get(ownerCode) : null;
      if (!target) continue;

      nextSeen.add(ownerCode);
      const normTo = normalizeGroup(target.to_group);
      const normFrom = normalizeGroup(target.from_group);
      let hasExactTo = false;
      let hasExactFrom = false;
      for (let i = 0; i < outerRows.length; i++) {
        const tdsCheck = getDirectCells(outerRows[i]);
        if (tdsCheck.length < 8) continue;
        const rawG = getCellOwnText(tdsCheck[0]);
        if (!isValidGroupCode(rawG)) continue;
        const normG = normalizeGroup(rawG);
        if (normTo && normG === normTo) hasExactTo = true;
        if (normFrom && normG === normFrom) hasExactFrom = true;
      }
      let scrollTargetRow = null;

      for (let i = 0; i < outerRows.length; i++) {
        const row = outerRows[i];
        const tds = getDirectCells(row);
        if (tds.length < 8) continue;

        const rawGroup = getCellOwnText(tds[0]);
        if (!isValidGroupCode(rawGroup)) continue;
        const normGroup = normalizeGroup(rawGroup);

        const seatText = getCellOwnText(tds[1]);
        const seatMatch = SEATS_RE.exec(seatText);
        const isFull = seatMatch
          ? Number(seatMatch[2]) === 0 || Number(seatMatch[1]) >= Number(seatMatch[2])
          : false;

        const nextRow = i + 1 < outerRows.length ? outerRows[i + 1] : null;
        const pairedRow = isPairedScheduleRow(nextRow) ? nextRow : null;

        const isToMatch = Boolean(
          normTo && (hasExactTo ? normGroup === normTo : groupsMatch(target.to_group, rawGroup))
        );
        const isFromMatch = Boolean(
          target.action === "swap_d1" &&
            normFrom &&
            (hasExactFrom ? normGroup === normFrom : groupsMatch(target.from_group, rawGroup))
        );

        if (isToMatch) {
          row.classList.add("bkplan-tm-sec-target", "bkplan-tm-sec-pair-top");
          if (pairedRow) {
            pairedRow.classList.add("bkplan-tm-sec-target", "bkplan-tm-sec-pair-bot");
          }
          appendBadge(tds[0], "★ ĐÚNG NHÓM BK PLAN", "bkplan-tm-badge-emerald-solid");
          if (isFull) {
            appendBadge(tds[1], "⚠ ĐÃ ĐẦY", "bkplan-tm-badge-rose");
          }
          if (!scrollTargetRow) scrollTargetRow = row;
        } else if (isFromMatch) {
          row.classList.add("bkplan-tm-sec-swap-old", "bkplan-tm-sec-pair-top");
          if (pairedRow) {
            pairedRow.classList.add("bkplan-tm-sec-swap-old", "bkplan-tm-sec-pair-bot");
          }
          appendBadge(
            tds[0],
            `⇄ Nhóm Đ1 cũ (đổi sang ${target.to_group || "?"})`,
            "bkplan-tm-badge-amber"
          );
        } else if (dimOn) {
          row.classList.add("bkplan-tm-row-dim");
          if (pairedRow) pairedRow.classList.add("bkplan-tm-row-dim");
        }

        if (pairedRow) i += 1;
      }

      const gridScrollKey = getPlanSessionKey() + "|" + ownerCode + "|" + normTo;
      if (
        scrollTargetRow &&
        autoScrollOn &&
        canAutoScrollNow() &&
        !autoScrolledGridKeys.has(gridScrollKey)
      ) {
        autoScrolledGridKeys.add(gridScrollKey);
        try {
          scrollTargetRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors on detached elements.
        }
      }
    }
  }

  function highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen, extraConflicts) {
    const clashByCode = new Map();
    if (Array.isArray(extraConflicts)) {
      for (let i = 0; i < extraConflicts.length; i++) {
        const entry = extraConflicts[i];
        if (entry && entry.code && Array.isArray(entry.clashesWith) && entry.clashesWith.length > 0) {
          clashByCode.set(entry.code, entry.clashesWith[0]);
        }
      }
    }

    const panels = document.querySelectorAll(".panel");
    for (let p = 0; p < panels.length; p++) {
      const panel = panels[p];
      if (hudEl && hudEl.contains(panel)) continue;
      if (
        typeof panel.closest === "function" &&
        (panel.closest(".modal") || panel.closest('[role="dialog"]'))
      ) {
        continue;
      }
      panel.classList.remove("bkplan-tm-d1-drop", "bkplan-tm-d1-swap-active");
      const oldSwapBtns = panel.querySelectorAll(".bkplan-tm-swap-btn-target");
      for (let s = 0; s < oldSwapBtns.length; s++) {
        oldSwapBtns[s].classList.remove("bkplan-tm-swap-btn-target");
      }
      if (!isLeafCoursePanel(panel)) continue;

      const titleEl = panel.querySelector(".panel-title");
      if (!titleEl) continue;
      if (typeof titleEl.closest === "function" && titleEl.closest(".panel") !== panel) continue;

      const oldTitleBadges = titleEl.querySelectorAll(".bkplan-tm-badge");
      for (let b = 0; b < oldTitleBadges.length; b++) oldTitleBadges[b].remove();

      const m = COURSE_CODE_FIND_RE.exec((titleEl.textContent || "").toUpperCase());
      const code = m ? m[1] : "";
      if (!code) continue;

      const rows = panel.querySelectorAll("table tr");
      for (let r = 0; r < rows.length; r++) {
        if (typeof rows[r].closest === "function") {
          if (rows[r].closest("table.gridTable")) continue;
          if (rows[r].closest(".panel") !== panel) continue;
        }
        clearRowHighlight(rows[r]);
      }

      if (!hasTargets) continue;
      const target = targetMap.get(code);
      if (!target) {
        const clash = clashByCode.get(code);
        if (clash) {
          appendBadge(
            titleEl,
            `⚠ Trùng giờ ${clash.overlap} với ${clash.code}`,
            "bkplan-tm-badge-amber"
          );
        }
        continue;
      }

      nextSeen.add(code);
      if (target.action === "drop_d1") {
        panel.classList.add("bkplan-tm-d1-drop");
        appendBadge(titleEl, "✕ CẦN HỦY MÔN Đ1 NÀY", "bkplan-tm-badge-rose");
      }
      const normFrom = normalizeGroup(target.from_group);
      const normTo = normalizeGroup(target.to_group);
      const keepLabel =
        target.action === "keep_d1" && !target._reconciled ? "✓ Giữ nguyên Đ1" : "✓ Đã đúng nhóm";
      let matchedTargetGroup = false;
      let matchedOldSwapGroup = false;

      for (let r = 0; r < rows.length; r++) {
        const row = rows[r];
        if (typeof row.closest === "function") {
          if (row.closest("table.gridTable")) continue;
          if (row.closest(".panel") !== panel) continue;
        }
        const tds = getDirectCells(row);
        if (tds.length === 0) continue;

        const firstTxt = getCellOwnText(tds[0]);
        if (!isValidGroupCode(firstTxt)) continue;

        if (target.action === "drop_d1") {
          if (!normFrom || groupsMatch(target.from_group, firstTxt)) {
            row.classList.add("bkplan-tm-d1-drop");
            appendBadge(tds[0], "✕ CẦN HỦY MÔN Đ1 NÀY", "bkplan-tm-badge-rose");
          }
        } else if (normTo && groupsMatch(target.to_group, firstTxt)) {
          row.classList.add("bkplan-tm-d1-keep");
          appendBadge(tds[0], keepLabel, "bkplan-tm-badge-emerald");
          matchedTargetGroup = true;
        } else if (target.action === "swap_d1" && (!normFrom || groupsMatch(target.from_group, firstTxt))) {
          row.classList.add("bkplan-tm-d1-swap");
          appendBadge(tds[0], `⇄ Cần đổi → ${target.to_group || "?"}`, "bkplan-tm-badge-amber");
          matchedOldSwapGroup = true;
        }
      }

      if (target.action === "drop_d1") {
        // Title badge already applied above
      } else if (matchedTargetGroup) {
        appendBadge(titleEl, keepLabel, "bkplan-tm-badge-emerald");
      } else if (matchedOldSwapGroup || target.action === "swap_d1") {
        appendBadge(titleEl, `⇄ Cần đổi → ${target.to_group || "?"}`, "bkplan-tm-badge-amber");
        if (target.action === "swap_d1") {
          const swapBtn = findSwapButtonInPanel(panel);
          if (swapBtn) {
            swapBtn.classList.add("bkplan-tm-swap-btn-target");
          }
          if (stepMachine.code === code) {
            panel.classList.add("bkplan-tm-d1-swap-active");
          }
        }
      } else if (target.action === "keep_d1") {
        appendBadge(titleEl, keepLabel, "bkplan-tm-badge-emerald");
      }
    }
  }

  function highlightSwapGroupModals(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen) {
    const modals = findVisibleSwapGroupModals();
    for (let m = 0; m < modals.length; m++) {
      const entry = modals[m];
      const modal = entry.modal;
      const table = entry.table;
      const courseCode = entry.courseCode;

      const allTrs = table.querySelectorAll("tr");
      for (let r = 0; r < allTrs.length; r++) {
        if (!allTrs[r].closest || allTrs[r].closest("table") === table) {
          clearRowHighlight(allTrs[r]);
        }
      }
      const prevCtas = modal.querySelectorAll(".bkplan-tm-swap-cta-target");
      for (let c = 0; c < prevCtas.length; c++) {
        prevCtas[c].classList.remove("bkplan-tm-swap-cta-target");
      }

      if (!hasTargets || !courseCode) continue;
      const target = targetMap.get(courseCode);
      if (!target) continue;

      nextSeen.add(courseCode);
      const groups = parseSwapModalGroups(table);
      const normTo = normalizeGroup(target.to_group);
      const normFrom = normalizeGroup(target.from_group);
      let hasExactTo = false;
      let hasExactFrom = false;
      for (let i = 0; i < groups.length; i++) {
        if (normTo && groups[i].normGroup === normTo) hasExactTo = true;
        if (normFrom && groups[i].normGroup === normFrom) hasExactFrom = true;
      }

      let scrollTargetRow = null;
      for (let i = 0; i < groups.length; i++) {
        const g = groups[i];
        const isToMatch = Boolean(
          normTo && (hasExactTo ? g.normGroup === normTo : groupsMatch(target.to_group, g.rawGroup))
        );
        const isOldMatch = Boolean(
          g.isCurrentGroup ||
            (normFrom &&
              (hasExactFrom ? g.normGroup === normFrom : groupsMatch(target.from_group, g.rawGroup)))
        );

        const rowCount = g.rows.length;
        if (isToMatch) {
          for (let r = 0; r < rowCount; r++) {
            g.rows[r].classList.add("bkplan-tm-sec-target");
            if (r === 0) g.rows[r].classList.add("bkplan-tm-sec-pair-top");
            if (r === rowCount - 1) g.rows[r].classList.add("bkplan-tm-sec-pair-bot");
          }
          appendBadge(g.primaryTds[0], "★ ĐÚNG NHÓM BK PLAN", "bkplan-tm-badge-emerald-solid");
          if (g.swapCtaBtn && !g.isFull) {
            g.swapCtaBtn.classList.add("bkplan-tm-swap-cta-target");
          } else if (g.isFull) {
            const seatHost = g.primaryTds[2] || g.primaryTds[1] || g.primaryTds[0];
            appendBadge(seatHost, "⚠ ĐÃ ĐẦY", "bkplan-tm-badge-rose");
          }
          if (!scrollTargetRow) scrollTargetRow = g.primaryRow;
        } else if (isOldMatch) {
          for (let r = 0; r < rowCount; r++) {
            g.rows[r].classList.add("bkplan-tm-sec-swap-old");
            if (r === 0) g.rows[r].classList.add("bkplan-tm-sec-pair-top");
            if (r === rowCount - 1) g.rows[r].classList.add("bkplan-tm-sec-pair-bot");
          }
          appendBadge(
            g.primaryTds[0],
            `⇄ Nhóm hiện tại (đổi sang ${target.to_group || "?"})`,
            "bkplan-tm-badge-amber"
          );
        } else if (dimOn) {
          for (let r = 0; r < rowCount; r++) {
            g.rows[r].classList.add("bkplan-tm-row-dim");
          }
        }
      }

      const modalScrollKey = getPlanSessionKey() + "|" + courseCode + "|" + normTo;
      if (
        scrollTargetRow &&
        autoScrollOn &&
        canAutoScrollNow() &&
        !autoScrolledSwapModalKeys.has(modalScrollKey)
      ) {
        autoScrolledSwapModalKeys.add(modalScrollKey);
        try {
          scrollTargetRow.scrollIntoView({
            behavior: prefersReducedMotion() ? "auto" : "smooth",
            block: "center",
          });
        } catch {
          // Ignore scroll errors on detached elements.
        }
      }
    }
  }

  /* ==== tm/04e_dom_orchestrator.js ==== */
  /* ---- Screen-Scoped Master Highlight Orchestrator (All 3 MyBK Screens) ---- */

  function hasVisibleScreen3Dom() {
    const courseRows = document.querySelectorAll('tr[onclick*="getThongTinNhomLopMonHoc"]');
    for (let i = 0; i < courseRows.length; i++) {
      const row = courseRows[i];
      if ((!hudEl || !hudEl.contains(row)) && isElementVisible(row)) return true;
    }
    const gridTables = document.querySelectorAll("table.gridTable");
    for (let i = 0; i < gridTables.length; i++) {
      const tbl = gridTables[i];
      if ((!hudEl || !hudEl.contains(tbl)) && isElementVisible(tbl)) return true;
    }
    return findVisibleSwapGroupModals().length > 0;
  }

  function detectActiveMybkScreen(searchCtx, regMap, screen2Cta, hasScreen3Dom) {
    if (searchCtx || (hasScreen3Dom !== undefined ? hasScreen3Dom : hasVisibleScreen3Dom())) {
      return "screen3";
    }
    if (
      screen2Cta ||
      (regMap && regMap.size > 0) ||
      isScreen2D1TableVisible(regMap, screen2Cta, searchCtx)
    ) {
      return "screen2";
    }
    return "screen1";
  }

  function applyHighlights() {
    if (isApplying) return;
    isApplying = true;
    try {
      // Latch Screen 3 presence as early as possible before screen-scoped routing
      let searchCtx = null;
      try {
        searchCtx = findScreen3SearchControls();
      } catch {
        searchCtx = null;
      }

      let regMeta = { groupsByCode: new Map(), schedulesByCode: new Map() };
      try {
        regMeta = collectRegisteredCourseMeta();
      } catch {
        // Non-fatal registered course parse error.
      }
      liveRegisteredMap = regMeta.groupsByCode;
      liveRegisteredSchedules = regMeta.schedulesByCode;

      const effectiveTargets = resolveEffectiveTargets(
        state.targets,
        liveRegisteredMap,
        state.source === "share"
      );
      liveEffectiveTargets = effectiveTargets;

      const targetMap = new Map();
      for (let i = 0; i < effectiveTargets.length; i++) {
        targetMap.set(effectiveTargets[i].code, effectiveTargets[i]);
      }
      const hasTargets = targetMap.size > 0;
      const dimOn = Boolean(state.prefs.dimUnrelated);
      const autoScrollOn = Boolean(state.prefs.autoScroll);
      const nextSeen = new Set();

      try {
        liveExtraConflicts = hasTargets
          ? detectExtraRegisteredConflicts(targetMap, liveRegisteredMap, liveRegisteredSchedules)
          : [];
      } catch {
        liveExtraConflicts = [];
      }

      // Route scanning strictly to the active MyBK screen so DOM mutations do not rescan inactive screens
      let screen2Cta = null;
      let activeScreen = "screen1";
      try {
        if (searchCtx || hasVisibleScreen3Dom()) {
          activeScreen = "screen3";
        } else {
          screen2Cta = findScreen2CtaButton();
          activeScreen = detectActiveMybkScreen(searchCtx, liveRegisteredMap, screen2Cta, false);
        }
      } catch {
        activeScreen = searchCtx ? "screen3" : "screen1";
      }

      if (activeScreen === "screen1") {
        clearScreen2CtaArtifacts(false);
        leaveScreen3Cleanup();
        try {
          highlightDotRegistrationScreen(hasTargets, dimOn, autoScrollOn, liveRegisteredMap);
        } catch {
          // Non-fatal Screen 1 highlight error.
        }
        seenCodes = nextSeen;
      } else if (activeScreen === "screen2") {
        clearScreen1DotArtifacts(false);
        leaveScreen3Cleanup();
        try {
          highlightScreen2Cta(
            hasTargets,
            liveRegisteredMap,
            autoScrollOn,
            effectiveTargets,
            screen2Cta,
            searchCtx
          );
        } catch {
          // Non-fatal Screen 2 highlight error.
        }
        try {
          highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen, liveExtraConflicts);
        } catch {
          // Non-fatal Screen 2 registered panel error.
        }
        seenCodes = nextSeen;
      } else {
        clearScreen1DotArtifacts(false);
        clearScreen2CtaArtifacts(false);
        screen2MissingHintShown = false;
        try {
          highlightCourseSearchRows(targetMap, hasTargets, dimOn, nextSeen);
        } catch {
          // Non-fatal Screen 3 course row error.
        }
        try {
          highlightExpandedGridTables(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen);
        } catch {
          // Non-fatal Screen 3 gridTable error.
        }
        try {
          highlightRegisteredD1Panels(targetMap, hasTargets, nextSeen, liveExtraConflicts);
        } catch {
          // Non-fatal Screen 3 registered panel error.
        }
        try {
          highlightSwapGroupModals(targetMap, hasTargets, dimOn, autoScrollOn, nextSeen);
        } catch {
          // Non-fatal swap group modal error.
        }
        seenCodes = nextSeen;
        try {
          runScreen3SearchAssistant(liveRegisteredMap, effectiveTargets, liveExtraConflicts);
        } catch {
          // Non-fatal Screen 3 assistant error.
        }
      }
      lastActiveScreen = activeScreen;

      try {
        renderChecklist(effectiveTargets, liveExtraConflicts, Boolean(searchCtx));
      } catch {
        try {
          updateHudHeader(effectiveTargets);
        } catch {
          // Ignore HUD fallback header update error.
        }
      }
    } finally {
      if (mutationObserver && typeof mutationObserver.takeRecords === "function") {
        try {
          mutationObserver.takeRecords();
        } catch {
          // Ignore observer flush errors.
        }
      }
      isApplying = false;
    }
  }

  function scheduleHighlights() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      applyHighlights();
    }, DEBOUNCE_MS);
  }

  /* ==== tm/05_hud_ui.js ==== */
  /* ---- Floating Liquid-Glass HUD (Strictly createElement + textContent) ---- */

  function setStatus(message, tone) {
    if (!statusEl) return;
    statusEl.textContent = message || "";
    statusEl.classList.remove("is-ok", "is-err", "is-info");
    if (tone) statusEl.classList.add("is-" + tone);
    statusEl.hidden = !message;
    if (statusTimer) {
      clearTimeout(statusTimer);
      statusTimer = null;
    }
    if (message && tone !== "err") {
      statusTimer = setTimeout(() => {
        if (statusEl) {
          statusEl.textContent = "";
          statusEl.hidden = true;
        }
      }, 3600);
    }
  }

  function updateHudHeader(effectiveTargets) {
    if (!hudEl || !hudSubtitleEl || !hudBodyEl || !hudCollapseBtn) return;
    const list = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : liveEffectiveTargets.length > 0 || state.targets.length === 0
        ? liveEffectiveTargets
        : getEffectiveTargets(liveRegisteredMap);
    const total = list.length;
    let doneCount = 0;
    for (let i = 0; i < total; i++) {
      if (isTargetDoneOrCompleted(list[i], liveRegisteredMap)) doneCount += 1;
    }
    if (hudDupWarnEl) {
      hudDupWarnEl.hidden = !duplicateLegacyScriptDetected;
    }
    const dupSuffix = duplicateLegacyScriptDetected ? " · ⚠ Trùng bản cũ" : "";
    let nextSubtitle = "Chưa nạp phương án" + dupSuffix;
    if (total > 0) {
      const parts = [];
      if (state.dotCode) parts.push(state.dotCode);
      if (state.planLabel) parts.push(state.planLabel);
      parts.push(`${doneCount}/${total} xong`);
      nextSubtitle = parts.join(" · ") + dupSuffix;
    }
    if (hudSubtitleEl.textContent !== nextSubtitle) {
      hudSubtitleEl.textContent = nextSubtitle;
    }

    const collapsed = Boolean(state.prefs.collapsed);
    hudEl.classList.toggle("is-collapsed", collapsed);
    if (hudBodyEl.hidden !== collapsed) {
      hudBodyEl.hidden = collapsed;
    }
    const nextCollapseChar = collapsed ? "+" : "−";
    if (hudCollapseBtn.textContent !== nextCollapseChar) {
      hudCollapseBtn.textContent = nextCollapseChar;
    }
    hudCollapseBtn.setAttribute("aria-expanded", String(!collapsed));
    hudCollapseBtn.setAttribute(
      "title",
      collapsed ? "Mở rộng bảng BK Plan" : "Thu gọn bảng BK Plan"
    );
  }

  function computeChecklistSignature(displayTargets, hasScreen3Search) {
    if (!Array.isArray(displayTargets) || displayTargets.length === 0) {
      return "EMPTY";
    }
    const parts = [hasScreen3Search ? "S3:1" : "S3:0", String(state.source || "plan")];
    for (let i = 0; i < displayTargets.length; i++) {
      const item = displayTargets[i];
      const isLiveCompleted = isTargetLiveCompleted(item, liveRegisteredMap);
      const isDone = Boolean(state.doneCodes[item.code]) || isLiveCompleted;
      const isSeen = seenCodes.has(item.code);
      const btnKind = hasPanelSwapButtonForTarget(item)
        ? "swap"
        : hasScreen3Search && (item.action === "new" || item.action === "swap_d1")
          ? "find"
          : item.action === "drop_d1" &&
              (hasScreen3Search || Boolean(findRegisteredPanelByCode(item.code)))
            ? "drop"
            : "";
      parts.push(
        [
          item.code,
          item.action,
          item.from_group || "",
          item.to_group || "",
          item.name || "",
          item.schedule || "",
          item.tight ? "1" : "0",
          item._reconciled ? "1" : "0",
          isLiveCompleted ? "1" : "0",
          isDone ? "1" : "0",
          isSeen ? "1" : "0",
          btnKind,
        ].join("|")
      );
    }
    return parts.join("\n");
  }

  function renderChecklist(effectiveTargets, extraConflicts, hasScreen3SearchArg) {
    if (!listEl) return;
    const effRaw = Array.isArray(effectiveTargets)
      ? effectiveTargets
      : getEffectiveTargets(liveRegisteredMap);
    const displayTargets = orderTargetsForShare(effRaw);
    const conflicts = Array.isArray(extraConflicts) ? extraConflicts : liveExtraConflicts;
    updateHudHeader(displayTargets);

    if (hudWarnEl) {
      const warnText = formatExtraConflictsWarning(conflicts, state.source === "share");
      if (hudWarnEl.textContent !== warnText) {
        hudWarnEl.textContent = warnText;
      }
      const nextWarnHidden = !warnText;
      if (hudWarnEl.hidden !== nextWarnHidden) {
        hudWarnEl.hidden = nextWarnHidden;
      }
    }

    const hasScreen3Search =
      typeof hasScreen3SearchArg === "boolean"
        ? hasScreen3SearchArg
        : Boolean(findScreen3SearchControls());
    const nextSig = computeChecklistSignature(displayTargets, hasScreen3Search);
    if (nextSig === lastChecklistSig && listEl.firstChild) {
      return;
    }

    const prevScrollTop = typeof listEl.scrollTop === "number" ? listEl.scrollTop : 0;
    while (listEl.firstChild) {
      listEl.removeChild(listEl.firstChild);
    }

    if (displayTargets.length === 0) {
      const empty = createNode(
        "div",
        "bkplan-tm-empty",
        "Mở từ Trợ lý ĐKMH trên BK Plan hoặc dán JSON vào ô trên."
      );
      listEl.appendChild(empty);
      lastChecklistSig = nextSig;
      return;
    }

    for (let i = 0; i < displayTargets.length; i++) {
      const item = displayTargets[i];
      const isLiveCompleted = isTargetLiveCompleted(item, liveRegisteredMap);
      const isDone = Boolean(state.doneCodes[item.code]) || isLiveCompleted;
      const isSeen = seenCodes.has(item.code);

      const row = createNode("div", "bkplan-tm-item" + (isDone ? " is-done" : ""));

      const chk = createNode("input", "bkplan-tm-done-chk");
      chk.setAttribute("type", "checkbox");
      chk.checked = isDone;
      chk.setAttribute("aria-label", `Đánh dấu đã xong ${item.code}`);
      chk.addEventListener("change", () => {
        const nextDone = Boolean(chk.checked) || isLiveCompleted;
        state.doneCodes[item.code] = Boolean(chk.checked);
        if (chk.checked !== nextDone) {
          chk.checked = nextDone;
        }
        saveState();
        row.classList.toggle("is-done", nextDone);
        lastChecklistSig = computeChecklistSignature(
          displayTargets,
          Boolean(findScreen3SearchControls())
        );
        updateHudHeader(displayTargets);
      });
      row.appendChild(chk);

      const codeBtn = createNode("button", "bkplan-tm-code-btn", item.code);
      codeBtn.setAttribute("type", "button");
      codeBtn.setAttribute("title", `Bấm để copy mã ${item.code} vào clipboard`);
      codeBtn.addEventListener("click", () => {
        copyTextToClipboard(item.code, (ok) => {
          setStatus(
            ok ? `Đã copy mã ${item.code} — dán vào ô tìm môn MyBK` : `Mã môn: ${item.code}`,
            ok ? "ok" : "info"
          );
        });
      });
      row.appendChild(codeBtn);

      const itemHasPanelSwap = hasPanelSwapButtonForTarget(item);
      if (itemHasPanelSwap) {
        const swapScrollBtn = createNode("button", "bkplan-tm-find-btn bkplan-tm-swap-btn", "⇄");
        swapScrollBtn.setAttribute("type", "button");
        swapScrollBtn.setAttribute(
          "title",
          `Cuộn tới nút ⇄ đổi nhóm ${item.code} → ${item.to_group || "?"}`
        );
        swapScrollBtn.setAttribute("aria-label", `Cuộn tới nút đổi nhóm ${item.code}`);
        swapScrollBtn.addEventListener("click", () => {
          if (findScreen3SearchControls()) {
            triggerSearchForTarget(item);
          } else {
            const swapCtx = scrollToSwapPanel(item, true);
            if (!swapCtx) {
              setStatus(`Không thấy khung môn ${item.code} trong Danh sách đã đăng ký.`, "info");
            }
          }
        });
        row.appendChild(swapScrollBtn);
      } else if (hasScreen3Search && (item.action === "new" || item.action === "swap_d1")) {
        const findBtn = createNode("button", "bkplan-tm-find-btn", "🔍");
        findBtn.setAttribute("type", "button");
        findBtn.setAttribute("title", `Tìm nhanh ${item.code} trong khung tìm kiếm MyBK`);
        findBtn.setAttribute("aria-label", `Tìm nhanh ${item.code}`);
        findBtn.addEventListener("click", () => {
          triggerSearchForTarget(item);
        });
        row.appendChild(findBtn);
      } else if (
        item.action === "drop_d1" &&
        (hasScreen3Search || Boolean(findRegisteredPanelByCode(item.code)))
      ) {
        const dropBtn = createNode("button", "bkplan-tm-find-btn bkplan-tm-drop-btn", "↓");
        dropBtn.setAttribute("type", "button");
        dropBtn.setAttribute(
          "title",
          `Cuộn nhanh tới môn ${item.code} cần hủy trong Danh sách đã đăng ký`
        );
        dropBtn.setAttribute("aria-label", `Cuộn tới môn cần hủy ${item.code}`);
        dropBtn.addEventListener("click", () => {
          if (findScreen3SearchControls()) {
            triggerSearchForTarget(item);
          } else {
            const panel = scrollToDropPanel(item, true);
            if (!panel) {
              setStatus(`Không thấy khung môn ${item.code} trong Danh sách đã đăng ký.`, "info");
            }
          }
        });
        row.appendChild(dropBtn);
      }

      const info = createNode("div", "bkplan-tm-item-info");
      const topLine = createNode("div", "bkplan-tm-item-top");

      const grpText =
        item.action === "drop_d1"
          ? item.from_group
            ? `Hủy Đ1: ${item.from_group}`
            : "Hủy Đ1"
          : item.action === "swap_d1"
            ? `${item.from_group || "Đ1"} → ${item.to_group || "?"}`
            : item.action === "keep_d1"
              ? item._reconciled
                ? item.to_group || "Đ1"
                : `Giữ ${item.to_group || "Đ1"}`
              : item.to_group || "Mới";
      const grpCls =
        item.action === "drop_d1"
          ? "bkplan-tm-pill is-rose"
          : item.action === "swap_d1"
            ? "bkplan-tm-pill is-amber"
            : item.action === "keep_d1"
              ? "bkplan-tm-pill is-teal"
              : "bkplan-tm-pill is-emerald";
      topLine.appendChild(createNode("span", grpCls, grpText));

      if (isLiveCompleted) {
        topLine.appendChild(
          createNode(
            "span",
            "bkplan-tm-pill is-emerald",
            item.action === "drop_d1" ? "✓ Đã hủy trên MyBK" : "✓ Đã đúng nhóm"
          )
        );
      } else {
        if (item.tight) {
          topLine.appendChild(createNode("span", "bkplan-tm-pill is-rose", "⚡ Sát chỗ"));
        }
        if (isSeen) {
          topLine.appendChild(createNode("span", "bkplan-tm-seen", "● Đã thấy"));
        }
      }
      info.appendChild(topLine);

      if (item.name || item.schedule) {
        const subText = item.name || item.schedule;
        const sub = createNode("div", "bkplan-tm-item-sub", subText);
        if (item.schedule && item.name) {
          sub.setAttribute("title", `${item.name} — ${item.schedule}`);
        }
        info.appendChild(sub);
      }

      row.appendChild(info);
      listEl.appendChild(row);
    }
    if (prevScrollTop > 0 && typeof listEl.scrollTop === "number") {
      listEl.scrollTop = prevScrollTop;
    }
    lastChecklistSig = nextSig;
  }

  function injectStyles() {
    const existing = document.getElementById(STYLE_ID);
    if (existing) {
      const existingVer = String(existing.getAttribute("data-bkplan-tm-version") || "").trim();
      if (existingVer && compareSemver(existingVer, SCRIPT_VERSION) >= 0) {
        return;
      }
      duplicateLegacyScriptDetected = true;
      try {
        existing.remove();
      } catch {
        if (existing.parentElement) existing.parentElement.removeChild(existing);
      }
    }
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.setAttribute("data-bkplan-tm-version", SCRIPT_VERSION);
    style.textContent = `
      /* BK Plan Read-Only 3-Screen MyBK DKMH Highlighter v${SCRIPT_VERSION} */
      tr.bkplan-tm-row-new > td {
        background-color: rgba(16, 185, 129, 0.14) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-swap > td {
        background-color: rgba(245, 158, 11, 0.16) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-keep > td {
        background-color: rgba(20, 184, 166, 0.11) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-drop > td {
        background-color: rgba(244, 63, 94, 0.14) !important;
        transition: background-color 150ms ease-out, opacity 150ms ease-out;
      }
      tr.bkplan-tm-dot-target > td {
        background-color: rgba(16, 185, 129, 0.18) !important;
        border-top: 2px solid #059669 !important;
        border-bottom: 2px solid #059669 !important;
        transition: background-color 150ms ease-out;
      }
      tr.bkplan-tm-dot-target > td:first-child {
        box-shadow: inset 4px 0 0 #059669 !important;
      }
      tr.bkplan-tm-row-dim {
        opacity: 0.42 !important;
        transition: opacity 150ms ease-out;
      }
      tr.bkplan-tm-row-dim:hover {
        opacity: 1 !important;
      }

      .bkplan-tm-cta-target {
        outline: 3px solid #10b981 !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 6px rgba(16, 185, 129, 0.28), 0 8px 22px -4px rgba(5, 150, 105, 0.42) !important;
        transition: box-shadow 180ms ease-out, outline-color 180ms ease-out;
      }
      .bkplan-tm-screen2-callout {
        margin-left: 8px;
        margin-top: 4px;
        margin-bottom: 4px;
      }

      tr.bkplan-tm-sec-target > td {
        background-color: rgba(16, 185, 129, 0.16) !important;
        box-shadow: inset 0 0 0 1px rgba(16, 185, 129, 0.25);
      }
      tr.bkplan-tm-sec-target.bkplan-tm-sec-pair-top > td {
        border-top: 2px solid #059669 !important;
      }
      tr.bkplan-tm-sec-target.bkplan-tm-sec-pair-bot > td {
        border-bottom: 2px solid #059669 !important;
      }
      tr.bkplan-tm-sec-target > td:first-child {
        box-shadow: inset 4px 0 0 #059669 !important;
      }

      tr.bkplan-tm-sec-swap-old > td,
      tr.bkplan-tm-d1-swap > td {
        background-color: rgba(245, 158, 11, 0.17) !important;
      }
      tr.bkplan-tm-sec-swap-old.bkplan-tm-sec-pair-top > td {
        border-top: 2px solid #d97706 !important;
      }
      tr.bkplan-tm-sec-swap-old.bkplan-tm-sec-pair-bot > td {
        border-bottom: 2px solid #d97706 !important;
      }
      tr.bkplan-tm-sec-swap-old > td:first-child,
      tr.bkplan-tm-d1-swap > td:first-child {
        box-shadow: inset 4px 0 0 #d97706 !important;
        padding-left: 10px !important;
      }

      tr.bkplan-tm-d1-keep > td {
        background-color: rgba(16, 185, 129, 0.1) !important;
      }
      tr.bkplan-tm-d1-keep > td:first-child {
        box-shadow: inset 4px 0 0 #0d9488 !important;
        padding-left: 10px !important;
      }

      .panel.bkplan-tm-d1-drop {
        border: 2px solid #e11d48 !important;
        box-shadow: 0 0 0 3px rgba(225, 29, 72, 0.2), 0 6px 18px -6px rgba(159, 18, 57, 0.35) !important;
      }
      .panel.bkplan-tm-d1-drop > .panel-heading {
        box-shadow: inset 4px 0 0 #fb7185 !important;
      }
      .panel.bkplan-tm-d1-swap-active {
        border: 2px solid #d97706 !important;
        box-shadow: 0 0 0 3px rgba(245, 158, 11, 0.22), 0 6px 18px -6px rgba(180, 83, 9, 0.32) !important;
      }
      .panel.bkplan-tm-d1-swap-active > .panel-heading {
        box-shadow: inset 4px 0 0 #f59e0b !important;
      }
      .bkplan-tm-swap-btn-target {
        outline: 3px solid #f59e0b !important;
        outline-offset: 2px !important;
        border-radius: 6px !important;
        box-shadow: 0 0 0 5px rgba(245, 158, 11, 0.3), 0 4px 12px rgba(217, 119, 6, 0.35) !important;
        transition: box-shadow 160ms ease-out, outline-color 160ms ease-out;
      }
      .bkplan-tm-swap-cta-target {
        outline: 3px solid #10b981 !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 5px rgba(16, 185, 129, 0.3), 0 6px 16px rgba(5, 150, 105, 0.38) !important;
        transition: box-shadow 160ms ease-out, outline-color 160ms ease-out;
      }
      tr.bkplan-tm-d1-drop > td {
        background-color: rgba(244, 63, 94, 0.14) !important;
      }
      tr.bkplan-tm-d1-drop > td:first-child {
        box-shadow: inset 4px 0 0 #e11d48 !important;
        padding-left: 10px !important;
      }
      tr.bkplan-tm-d1-keep > td .bkplan-tm-badge,
      tr.bkplan-tm-d1-swap > td .bkplan-tm-badge,
      tr.bkplan-tm-d1-drop > td .bkplan-tm-badge {
        display: table;
        margin: 4px 0 0 0;
      }

      .bkplan-tm-badge {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        margin-left: 6px;
        padding: 2px 7px;
        border-radius: 9999px;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
        font-size: 11px;
        font-weight: 700;
        line-height: 1.35;
        letter-spacing: 0.01em;
        vertical-align: middle;
        white-space: nowrap;
      }
      .bkplan-tm-badge-emerald {
        background: #d1fae5;
        color: #065f46;
        border: 1px solid #34d399;
      }
      .bkplan-tm-badge-emerald-solid {
        background: #047857;
        color: #ffffff;
        border: 1px solid #065f46;
        box-shadow: 0 2px 8px rgba(4, 120, 87, 0.38);
      }
      .bkplan-tm-badge-amber {
        background: #fef3c7;
        color: #92400e;
        border: 1px solid #f59e0b;
      }
      .bkplan-tm-badge-teal {
        background: #ccfbf1;
        color: #115e59;
        border: 1px solid #2dd4bf;
      }
      .bkplan-tm-badge-rose {
        background: #ffe4e6;
        color: #9f1239;
        border: 1px solid #fb7185;
      }

      /* Screen 3 Inline Search Guide Banner */
      #${SEARCH_GUIDE_ID} {
        display: flex;
        flex-direction: column;
        gap: 8px;
        margin-bottom: 10px;
        padding: 10px 12px;
        scroll-margin-top: 20px;
        border-radius: 12px;
        background: #0c0c10;
        border: 1px solid rgba(255, 255, 255, 0.16);
        box-shadow: 0 8px 20px -8px rgba(0, 0, 0, 0.72);
        color: #f4f4f5;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
        font-size: 13px;
        line-height: 1.45;
      }
      .bkplan-tm-sg-top {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
      }
      .bkplan-tm-sg-badge {
        display: inline-flex;
        align-items: center;
        padding: 3px 9px;
        border-radius: 9999px;
        font-size: 12px;
        font-weight: 700;
        white-space: nowrap;
      }
      .bkplan-tm-sg-badge.is-emerald,
      .bkplan-tm-sg-badge.is-ok {
        background: #047857;
        color: #ffffff;
      }
      .bkplan-tm-sg-badge.is-amber {
        background: #f0a83a;
        color: #161005;
      }
      .bkplan-tm-sg-badge.is-rose {
        background: #be123c;
        color: #ffffff;
      }
      .bkplan-tm-sg-status {
        font-size: 13px;
        font-weight: 600;
        line-height: 1.4;
        color: #e4e4e7;
      }
      .bkplan-tm-sg-status.is-ok {
        color: #6ee7b7;
      }
      .bkplan-tm-sg-status.is-warn {
        color: #fcd34d;
      }
      .bkplan-tm-sg-controls {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
      }
      .bkplan-tm-sg-btn {
        flex: 0 0 auto !important;
        padding: 5px 10px !important;
      }
      .bkplan-tm-sg-btn:disabled {
        opacity: 0.45;
        cursor: not-allowed;
      }
      .bkplan-tm-sg-toggle {
        margin-left: auto;
      }
      .bkplan-tm-sg-warn,
      .bkplan-tm-extra-warn {
        padding: 7px 9px;
        border-radius: 8px;
        font-size: 12px;
        font-weight: 600;
        line-height: 1.45;
        background: rgba(245, 158, 11, 0.16);
        border: 1px solid rgba(245, 158, 11, 0.42);
        color: #fde68a;
      }
      .bkplan-tm-sg-warn[hidden],
      .bkplan-tm-extra-warn[hidden] {
        display: none !important;
      }
      .bkplan-tm-dup-warn {
        padding: 8px 10px;
        border-radius: 9px;
        font-size: 12px;
        font-weight: 600;
        line-height: 1.45;
        background: rgba(244, 63, 94, 0.2);
        border: 1px solid rgba(251, 113, 133, 0.55);
        color: #ffe4e6;
      }
      .bkplan-tm-dup-warn[hidden] {
        display: none !important;
      }

      /* Floating Pure Black OLED HUD */
      #${HUD_ID} {
        position: fixed;
        right: 16px;
        bottom: 16px;
        z-index: 2147483000;
        width: 348px;
        max-width: calc(100vw - 24px);
        max-height: calc(100vh - 32px);
        display: flex;
        flex-direction: column;
        border-radius: 16px;
        background: rgba(10, 10, 13, 0.94);
        -webkit-backdrop-filter: blur(20px) saturate(140%);
        backdrop-filter: blur(20px) saturate(140%);
        border: 1px solid rgba(255, 255, 255, 0.14);
        box-shadow:
          inset 0 1px 0 rgba(255, 255, 255, 0.12),
          0 18px 42px -12px rgba(0, 0, 0, 0.78);
        color: #f4f4f5;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
        font-size: 13px;
        line-height: 1.45;
        overflow: hidden;
      }
      #${HUD_ID}.is-collapsed {
        width: auto;
        min-width: 248px;
      }
      #${HUD_ID} * {
        box-sizing: border-box;
      }

      .bkplan-tm-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        padding: 10px 12px;
        background: #14141a;
        border-bottom: 1px solid rgba(255, 255, 255, 0.1);
      }
      #${HUD_ID}.is-collapsed .bkplan-tm-head {
        border-bottom: none;
      }
      .bkplan-tm-head-info {
        min-width: 0;
        display: flex;
        flex-direction: column;
        gap: 2px;
      }
      .bkplan-tm-title-row {
        display: flex;
        align-items: center;
        gap: 6px;
        font-weight: 700;
        font-size: 13px;
        color: #fafafa;
        white-space: nowrap;
      }
      .bkplan-tm-shield-dot {
        width: 8px;
        height: 8px;
        border-radius: 9999px;
        background: #10b981;
        box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.24);
        flex-shrink: 0;
      }
      .bkplan-tm-sub {
        font-size: 12px;
        color: #a1a1aa;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .bkplan-tm-collapse-btn {
        width: 28px;
        height: 28px;
        border-radius: 8px;
        border: 1px solid rgba(255, 255, 255, 0.18);
        background: rgba(255, 255, 255, 0.08);
        color: #f4f4f5;
        font-size: 16px;
        font-weight: 700;
        line-height: 1;
        cursor: pointer;
        flex-shrink: 0;
        transition: background-color 140ms ease-out, border-color 140ms ease-out;
      }
      .bkplan-tm-collapse-btn:hover {
        background: rgba(255, 255, 255, 0.16);
        border-color: rgba(255, 255, 255, 0.34);
      }

      .bkplan-tm-body {
        display: flex;
        flex-direction: column;
        gap: 10px;
        padding: 10px 12px 12px;
        overflow-y: auto;
        min-height: 0;
      }
      #${HUD_ID}.is-collapsed .bkplan-tm-body,
      #${HUD_ID} [hidden] {
        display: none !important;
      }

      .bkplan-tm-textarea {
        width: 100%;
        min-height: 58px;
        max-height: 110px;
        resize: vertical;
        padding: 7px 9px;
        border-radius: 10px;
        border: 1px solid rgba(255, 255, 255, 0.16);
        background: #050507;
        color: #f4f4f5;
        font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
        font-size: 12px;
        line-height: 1.45;
      }
      .bkplan-tm-textarea:focus {
        outline: 2px solid #f4f4f5;
        outline-offset: 1px;
      }

      .bkplan-tm-actions {
        display: flex;
        align-items: center;
        gap: 7px;
      }
      .bkplan-tm-btn {
        padding: 6px 11px;
        border-radius: 9px;
        border: 1px solid transparent;
        font-family: inherit;
        font-size: 12px;
        font-weight: 600;
        cursor: pointer;
        transition: background-color 140ms ease-out, border-color 140ms ease-out, transform 100ms ease-out;
      }
      .bkplan-tm-btn:active {
        transform: scale(0.98);
      }
      .bkplan-tm-btn-primary {
        flex: 1 1 auto;
        background: #f4f4f5;
        border-color: #f4f4f5;
        color: #09090b;
      }
      .bkplan-tm-btn-primary:hover {
        background: #ffffff;
        border-color: #ffffff;
      }
      .bkplan-tm-btn-ghost {
        background: rgba(255, 255, 255, 0.06);
        border-color: rgba(255, 255, 255, 0.16);
        color: #d4d4d8;
      }
      .bkplan-tm-btn-ghost:hover {
        background: rgba(255, 255, 255, 0.14);
        color: #ffffff;
      }

      .bkplan-tm-status {
        padding: 6px 9px;
        border-radius: 8px;
        font-size: 12px;
        font-weight: 600;
        line-height: 1.4;
        background: rgba(255, 255, 255, 0.08);
        border: 1px solid rgba(255, 255, 255, 0.18);
        color: #e4e4e7;
      }
      .bkplan-tm-status.is-ok {
        background: rgba(16, 185, 129, 0.16);
        border-color: rgba(52, 211, 153, 0.4);
        color: #a7f3d0;
      }
      .bkplan-tm-status.is-err {
        background: rgba(244, 63, 94, 0.16);
        border-color: rgba(251, 113, 133, 0.42);
        color: #fecdd3;
      }

      .bkplan-tm-list {
        display: flex;
        flex-direction: column;
        gap: 6px;
        max-height: 220px;
        overflow-y: auto;
        padding-right: 2px;
      }
      .bkplan-tm-empty {
        padding: 9px 10px;
        border-radius: 10px;
        background: rgba(255, 255, 255, 0.04);
        border: 1px dashed rgba(255, 255, 255, 0.18);
        color: #d4d4d8;
        font-size: 12px;
        line-height: 1.45;
      }
      .bkplan-tm-item {
        display: flex;
        align-items: flex-start;
        gap: 6px;
        padding: 7px 8px;
        border-radius: 10px;
        background: rgba(255, 255, 255, 0.05);
        border: 1px solid rgba(255, 255, 255, 0.1);
        transition: background-color 140ms ease-out, opacity 140ms ease-out;
      }
      .bkplan-tm-item.is-done {
        opacity: 0.55;
      }
      .bkplan-tm-done-chk {
        margin: 3px 0 0;
        width: 15px;
        height: 15px;
        accent-color: #10b981;
        cursor: pointer;
        flex-shrink: 0;
      }
      .bkplan-tm-code-btn {
        padding: 2px 7px;
        border-radius: 7px;
        border: 1px solid rgba(255, 255, 255, 0.24);
        background: #1e1e26;
        color: #f4f4f5;
        font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
        font-variant-numeric: tabular-nums slashed-zero;
        font-size: 12px;
        font-weight: 700;
        cursor: pointer;
        flex-shrink: 0;
        transition: background-color 140ms ease-out, border-color 140ms ease-out;
      }
      .bkplan-tm-code-btn:hover {
        background: #2c2c38;
        border-color: rgba(255, 255, 255, 0.44);
      }
      .bkplan-tm-find-btn {
        padding: 2px 5px;
        border-radius: 7px;
        border: 1px solid rgba(255, 255, 255, 0.18);
        background: rgba(255, 255, 255, 0.08);
        color: #f4f4f5;
        font-size: 12px;
        line-height: 1.3;
        cursor: pointer;
        flex-shrink: 0;
        transition: background-color 140ms ease-out, border-color 140ms ease-out;
      }
      .bkplan-tm-find-btn:hover {
        background: rgba(16, 185, 129, 0.28);
        border-color: rgba(52, 211, 153, 0.55);
      }
      .bkplan-tm-drop-btn:hover {
        background: rgba(244, 63, 94, 0.28);
        border-color: rgba(251, 113, 133, 0.55);
      }
      .bkplan-tm-swap-btn:hover {
        background: rgba(245, 158, 11, 0.28);
        border-color: rgba(251, 191, 36, 0.55);
      }
      .bkplan-tm-item-info {
        min-width: 0;
        flex: 1 1 auto;
        display: flex;
        flex-direction: column;
        gap: 3px;
      }
      .bkplan-tm-item-top {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 4px;
      }
      .bkplan-tm-pill {
        display: inline-flex;
        align-items: center;
        padding: 1px 6px;
        border-radius: 9999px;
        font-size: 11px;
        font-weight: 700;
        white-space: nowrap;
      }
      .bkplan-tm-pill.is-emerald {
        background: rgba(16, 185, 129, 0.2);
        color: #6ee7b7;
      }
      .bkplan-tm-pill.is-amber {
        background: rgba(245, 158, 11, 0.22);
        color: #fcd34d;
      }
      .bkplan-tm-pill.is-teal {
        background: rgba(20, 184, 166, 0.2);
        color: #5eead4;
      }
      .bkplan-tm-pill.is-rose {
        background: rgba(244, 63, 94, 0.24);
        color: #fda4af;
      }
      .bkplan-tm-seen {
        font-size: 11px;
        font-weight: 700;
        color: #34d399;
        white-space: nowrap;
      }
      .bkplan-tm-item-sub {
        font-size: 12px;
        color: #c4c4cc;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }

      .bkplan-tm-toggles {
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 7px 10px;
        padding-top: 8px;
        border-top: 1px solid rgba(255, 255, 255, 0.1);
      }
      .bkplan-tm-toggle {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        font-size: 12px;
        color: #d4d4d8;
        cursor: pointer;
        user-select: none;
      }
      .bkplan-tm-toggle input {
        width: 14px;
        height: 14px;
        margin: 0;
        accent-color: #10b981;
        cursor: pointer;
      }

      @media (prefers-reduced-motion: reduce) {
        tr.bkplan-tm-row-new > td,
        tr.bkplan-tm-row-swap > td,
        tr.bkplan-tm-row-keep > td,
        tr.bkplan-tm-row-drop > td,
        tr.bkplan-tm-dot-target > td,
        tr.bkplan-tm-row-dim,
        .bkplan-tm-cta-target,
        .bkplan-tm-swap-btn-target,
        .bkplan-tm-swap-cta-target,
        .bkplan-tm-btn,
        .bkplan-tm-collapse-btn,
        .bkplan-tm-code-btn,
        .bkplan-tm-find-btn,
        .bkplan-tm-item {
          transition: none !important;
          transform: none !important;
        }
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function mountHud() {
    const existing = document.getElementById(HUD_ID);
    if (existing) {
      const existingVer = String(existing.getAttribute("data-bkplan-tm-version") || "").trim();
      if (existingVer && compareSemver(existingVer, SCRIPT_VERSION) >= 0) {
        return;
      }
      duplicateLegacyScriptDetected = true;
      try {
        existing.remove();
      } catch {
        if (existing.parentElement) existing.parentElement.removeChild(existing);
      }
    }

    hudEl = createNode("aside");
    hudEl.id = HUD_ID;
    hudEl.setAttribute("data-bkplan-tm-version", SCRIPT_VERSION);
    hudEl.setAttribute("aria-label", "BK Plan Trợ lý tô sáng MyBK DKMH");

    const head = createNode("div", "bkplan-tm-head");
    const headInfo = createNode("div", "bkplan-tm-head-info");
    const titleRow = createNode("div", "bkplan-tm-title-row");
    titleRow.appendChild(createNode("span", "bkplan-tm-shield-dot"));
    titleRow.appendChild(createNode("span", "", "BK Plan · Chỉ đọc 100%"));
    headInfo.appendChild(titleRow);
    hudSubtitleEl = createNode("div", "bkplan-tm-sub", "Chưa nạp phương án");
    headInfo.appendChild(hudSubtitleEl);
    head.appendChild(headInfo);

    hudCollapseBtn = createNode("button", "bkplan-tm-collapse-btn", "−");
    hudCollapseBtn.setAttribute("type", "button");
    hudCollapseBtn.addEventListener("click", () => {
      state.prefs.collapsed = !state.prefs.collapsed;
      saveState();
      updateHudHeader();
    });
    head.appendChild(hudCollapseBtn);
    hudEl.appendChild(head);

    hudBodyEl = createNode("div", "bkplan-tm-body");

    hudDupWarnEl = createNode(
      "div",
      "bkplan-tm-dup-warn",
      "⚠ Phát hiện bản script BK Plan cũ (v1.0/v1.1) đang chạy song song! Mở Tampermonkey Dashboard và xóa bản cũ (@namespace onrender.com) rồi F5 để hết giật/nhảy."
    );
    hudDupWarnEl.setAttribute("data-tm-role", "dup-warn");
    hudDupWarnEl.setAttribute("role", "alert");
    hudDupWarnEl.hidden = !duplicateLegacyScriptDetected;
    hudBodyEl.appendChild(hudDupWarnEl);

    textareaEl = createNode("textarea", "bkplan-tm-textarea");
    textareaEl.setAttribute("rows", "3");
    textareaEl.setAttribute("spellcheck", "false");
    textareaEl.setAttribute(
      "placeholder",
      "Dán JSON BK Plan hoặc nhập mỗi dòng:\nSP1033:A01\nMT1005:A04->A01"
    );
    textareaEl.value = state.rawInput || "";
    hudBodyEl.appendChild(textareaEl);

    const actions = createNode("div", "bkplan-tm-actions");
    const applyBtn = createNode("button", "bkplan-tm-btn bkplan-tm-btn-primary", "Áp dụng tô sáng");
    applyBtn.setAttribute("type", "button");
    applyBtn.addEventListener("click", () => {
      const res = parseUserInput(textareaEl.value);
      if (!res.ok) {
        setStatus(res.error, "err");
        return;
      }
      const prevDotCode = state.dotCode;
      const prevTargets = state.targets;
      state.doneCodes = reconcileDoneCodes(
        prevDotCode,
        prevTargets,
        res.dotCode || "",
        res.targets,
        state.doneCodes
      );
      state.source = normalizeSource(res.source);
      state.rawInput = textareaEl.value;
      state.planLabel = res.planLabel;
      state.dotCode = res.dotCode || "";
      state.dotLabel = res.dotLabel || res.dotCode || "";
      state.targets = res.targets;
      state.updatedAt = Date.now();
      resetAutoSessionGuards();
      resetStepMachine("");
      saveState();
      if (res.targets.length > 0) {
        safeGmSetValue(STORAGE_KEY, JSON.stringify(buildCanonicalPayloadFromState()));
      } else {
        safeGmSetValue(STORAGE_KEY, "");
      }
      applyHighlights();
      if (res.targets.length > 0) {
        setStatus(`Đã áp dụng tô sáng ${res.targets.length} môn (${res.planLabel}).`, "ok");
      } else {
        setStatus("Đã xóa cấu hình tô sáng.", "info");
      }
    });
    actions.appendChild(applyBtn);

    const clearBtn = createNode("button", "bkplan-tm-btn bkplan-tm-btn-ghost", "Xóa");
    clearBtn.setAttribute("type", "button");
    clearBtn.addEventListener("click", () => {
      textareaEl.value = "";
      state.source = "plan";
      state.rawInput = "";
      state.planLabel = "";
      state.dotCode = "";
      state.dotLabel = "";
      state.targets = [];
      state.doneCodes = {};
      state.updatedAt = Date.now();
      resetAutoSessionGuards();
      resetStepMachine("");
      saveState();
      safeGmSetValue(STORAGE_KEY, "");
      applyHighlights();
      setStatus("Đã xóa danh sách tô sáng.", "info");
    });
    actions.appendChild(clearBtn);
    hudBodyEl.appendChild(actions);

    statusEl = createNode("div", "bkplan-tm-status");
    statusEl.hidden = true;
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "polite");
    hudBodyEl.appendChild(statusEl);

    hudWarnEl = createNode("div", "bkplan-tm-extra-warn");
    hudWarnEl.setAttribute("data-tm-role", "extra-warn");
    hudWarnEl.setAttribute("role", "status");
    hudWarnEl.hidden = true;
    hudBodyEl.appendChild(hudWarnEl);

    lastChecklistSig = "";
    listEl = createNode("div", "bkplan-tm-list");
    hudBodyEl.appendChild(listEl);

    const toggles = createNode("div", "bkplan-tm-toggles");

    const dimLabel = createNode("label", "bkplan-tm-toggle");
    dimCheckboxEl = createNode("input");
    dimCheckboxEl.setAttribute("type", "checkbox");
    dimCheckboxEl.checked = Boolean(state.prefs.dimUnrelated);
    dimCheckboxEl.addEventListener("change", () => {
      state.prefs.dimUnrelated = Boolean(dimCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    dimLabel.appendChild(dimCheckboxEl);
    dimLabel.appendChild(createNode("span", "", "Làm mờ môn khác"));
    toggles.appendChild(dimLabel);

    const scrollLabel = createNode("label", "bkplan-tm-toggle");
    scrollCheckboxEl = createNode("input");
    scrollCheckboxEl.setAttribute("type", "checkbox");
    scrollCheckboxEl.checked = Boolean(state.prefs.autoScroll);
    scrollCheckboxEl.addEventListener("change", () => {
      state.prefs.autoScroll = Boolean(scrollCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    scrollLabel.appendChild(scrollCheckboxEl);
    scrollLabel.appendChild(createNode("span", "", "Tự cuộn tới nhóm đúng"));
    toggles.appendChild(scrollLabel);

    const autoStepLabel = createNode("label", "bkplan-tm-toggle");
    autoStepCheckboxEl = createNode("input");
    autoStepCheckboxEl.setAttribute("type", "checkbox");
    autoStepCheckboxEl.checked = Boolean(state.prefs.autoStepSearch);
    autoStepCheckboxEl.addEventListener("change", () => {
      state.prefs.autoStepSearch = Boolean(autoStepCheckboxEl.checked);
      saveState();
      applyHighlights();
    });
    autoStepLabel.appendChild(autoStepCheckboxEl);
    autoStepLabel.appendChild(createNode("span", "", "Tự điền & tìm theo thứ tự"));
    toggles.appendChild(autoStepLabel);

    hudBodyEl.appendChild(toggles);
    hudEl.appendChild(hudBodyEl);
    document.body.appendChild(hudEl);

    renderChecklist();
  }

  /* ---- MutationObserver & Live Sync Listeners ---- */

  function isOwnMutationNode(node) {
    if (!node) return false;
    if (node.nodeType === 3) {
      return Boolean(node.parentElement && isOwnMutationNode(node.parentElement));
    }
    if (node.nodeType !== 1) return false;
    if (
      node.id === HUD_ID ||
      node.id === STYLE_ID ||
      node.id === SEARCH_GUIDE_ID ||
      node.id === SCREEN2_CALLOUT_ID
    ) {
      return true;
    }
    if (node.classList && node.classList.contains("bkplan-tm-badge")) return true;
    if (hudEl && hudEl.contains(node)) return true;
    const guide = document.getElementById(SEARCH_GUIDE_ID);
    if (guide && guide.contains(node)) return true;
    const callout = document.getElementById(SCREEN2_CALLOUT_ID);
    if (callout && callout.contains(node)) return true;
    if (
      typeof node.closest === "function" &&
      (node.closest("#" + SCREEN2_CALLOUT_ID) || node.closest(".bkplan-tm-badge"))
    ) {
      return true;
    }
    return false;
  }

  function startObserver() {
    if (typeof MutationObserver === "undefined" || !document.body) return;
    if (mutationObserver) {
      try {
        mutationObserver.disconnect();
      } catch {
        // Ignore observer disconnect errors.
      }
      mutationObserver = null;
    }
    const observer = new MutationObserver((mutations) => {
      if (isApplying) return;
      const guide = document.getElementById(SEARCH_GUIDE_ID);
      const callout = document.getElementById(SCREEN2_CALLOUT_ID);
      for (let i = 0; i < mutations.length; i++) {
        const m = mutations[i];
        const target = m.target;
        if (target) {
          if (hudEl && hudEl.contains(target)) continue;
          if (guide && guide.contains(target)) continue;
          if (callout && callout.contains(target)) continue;
          if (
            target.nodeType === 1 &&
            ((target.classList && target.classList.contains("bkplan-tm-badge")) ||
              (typeof target.closest === "function" &&
                (target.closest("#" + SCREEN2_CALLOUT_ID) ||
                  target.closest(".bkplan-tm-badge"))))
          ) {
            continue;
          }
          if (
            target.nodeType === 3 &&
            target.parentElement &&
            isOwnMutationNode(target.parentElement)
          ) {
            continue;
          }
        }
        let externalChange = false;
        const added = m.addedNodes || [];
        for (let a = 0; a < added.length; a++) {
          if (!isOwnMutationNode(added[a])) {
            externalChange = true;
            break;
          }
        }
        if (!externalChange) {
          const removed = m.removedNodes || [];
          for (let r = 0; r < removed.length; r++) {
            if (!isOwnMutationNode(removed[r])) {
              externalChange = true;
              break;
            }
          }
        }
        if (externalChange) {
          scheduleHighlights();
          return;
        }
      }
    });
    mutationObserver = observer;
    observer.observe(document.body, { childList: true, subtree: true });
  }

  function startMybkLiveSyncListeners() {
    safeGmAddValueChangeListener(STORAGE_KEY, (_key, _oldVal, newVal) => {
      if (!newVal) return;
      const norm = normalizeV1Payload(newVal);
      if (!norm || norm.targets.length === 0) return;
      if (norm.updated_at && norm.updated_at < state.updatedAt) return;
      if (hasSamePlanTargets(state, norm) && (norm.updated_at || 0) <= (state.updatedAt || 0)) {
        return;
      }
      adoptIncomingPayload(norm, { persistGm: false });
      setStatus(`Đã đồng bộ từ BK Plan · ${norm.targets.length} môn`, "ok");
    });

    window.addEventListener("message", (ev) => {
      if (!ev || ev.source !== window || ev.origin !== window.location.origin) return;
      if (!ev.data || typeof ev.data !== "object" || ev.data.type !== "bkplan-local-sync") return;
      const norm = normalizeV1Payload(ev.data.payload);
      if (!norm || norm.targets.length === 0) return;
      if (hasSamePlanTargets(state, norm) && (norm.updated_at || 0) <= (state.updatedAt || 0)) {
        return;
      }
      adoptIncomingPayload(norm, { persistGm: false });
      setStatus(`Đã đồng bộ từ BK Plan · ${norm.targets.length} môn`, "ok");
    });
  }

  function bootMybkSurface() {
    const activeVer =
      document.documentElement && document.documentElement.dataset
        ? String(document.documentElement.dataset.bkplanTmActiveVersion || "").trim()
        : "";
    if (activeVer && compareSemver(activeVer, SCRIPT_VERSION) >= 0) {
      return;
    }
    if (activeVer && compareSemver(activeVer, SCRIPT_VERSION) < 0) {
      duplicateLegacyScriptDetected = true;
    }
    try {
      if (document.documentElement && document.documentElement.dataset) {
        document.documentElement.dataset.bkplanTmActiveVersion = SCRIPT_VERSION;
      }
    } catch {
      // Ignore dataset write errors.
    }

    attachUserScrollListeners();

    state = loadState();
    let initialStatus = "";

    const hashPayload = readHashPayload();
    if (hashPayload && hashPayload.targets.length > 0) {
      const shouldPersistGm =
        state.targets.length === 0 || hasSamePlanTargets(state, hashPayload);
      adoptIncomingPayload(hashPayload, { persistGm: shouldPersistGm });
      stripBkplanHash();
      initialStatus = shouldPersistGm
        ? `Đã nhận từ BK Plan · Tô sáng ${hashPayload.targets.length} môn`
        : `Đã nhận từ liên kết · Tô sáng ${hashPayload.targets.length} môn (chỉ áp dụng tab này)`;
    } else {
      const gmRaw = safeGmGetValue(STORAGE_KEY, null);
      const gmPayload = normalizeV1Payload(gmRaw);
      if (
        gmPayload &&
        gmPayload.targets.length > 0 &&
        (gmPayload.updated_at > state.updatedAt || state.targets.length === 0)
      ) {
        adoptIncomingPayload(gmPayload, { persistGm: false });
        initialStatus = `Đã nhận từ BK Plan · Tô sáng ${gmPayload.targets.length} môn`;
      } else if (state.targets.length > 0) {
        initialStatus = `Đang tô sáng ${state.targets.length} môn đã lưu`;
      }
    }

    injectStyles();
    mountHud();
    if (initialStatus) {
      setStatus(initialStatus, "ok");
    }
    startObserver();
    startMybkLiveSyncListeners();
    applyHighlights();
  }

  /* ---- Entrypoint ---- */

  function boot() {
    if (!document.body) return;
    if (isBkPlanOrigin()) {
      bootBkPlanBridge();
      return;
    }
    if (isMybkDkmhSurface()) {
      bootMybkSurface();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();
