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
