  /* ========================================================================
     00. Schedule, Group, Week & Campus Primitives (Frontend SSOT)
     ======================================================================== */

  const PERIOD_TIMES = {
    1: ["06:00", "06:50"],
    2: ["07:00", "07:50"],
    3: ["08:00", "08:50"],
    4: ["09:00", "09:50"],
    5: ["10:00", "10:50"],
    6: ["11:00", "11:50"],
    7: ["12:00", "12:50"],
    8: ["13:00", "13:50"],
    9: ["14:00", "14:50"],
    10: ["15:00", "15:50"],
    11: ["16:00", "16:50"],
    12: ["17:00", "17:50"],
    13: ["18:00", "18:50"],
    14: ["19:00", "19:50"],
    15: ["20:00", "20:50"],
    16: ["21:00", "21:50"],
  };

  const COURSE_CODE_RE = /^[A-Z]{2}\d{3}[0-9A-Z]$/;
  const PHYSICAL_CAMPUSES = new Set(["CS1", "CS2"]);

  function isValidCourseCode(raw) {
    const code = String(raw || "").trim().toUpperCase();
    return COURSE_CODE_RE.test(code);
  }

  function normalizeCampus(rawCampus, room = "") {
    const raw = String(rawCampus || "").trim().toUpperCase();
    if (raw) {
      if (
        raw === "CS1" ||
        raw === "1" ||
        /\b(?:CS\s*1|CO\s*SO\s*1|CƠ\s*SỞ\s*1)\b/.test(raw) ||
        raw.includes("BK-CS1") ||
        raw.includes("COSO1") ||
        raw.includes("LY THUONG KIET") ||
        raw.includes("LÝ THƯỜNG KIỆT") ||
        raw === "LTK"
      ) {
        return "CS1";
      }
      if (
        raw === "CS2" ||
        raw === "2" ||
        /\b(?:CS\s*2|CO\s*SO\s*2|CƠ\s*SỞ\s*2)\b/.test(raw) ||
        raw.includes("BK-CS2") ||
        raw.includes("COSO2") ||
        raw.includes("DI AN") ||
        raw.includes("DĨ AN") ||
        raw.includes("THU DUC") ||
        raw.includes("THỦ ĐỨC") ||
        raw.includes("LANG DAI HOC") ||
        raw.includes("LÀNG ĐẠI HỌC")
      ) {
        return "CS2";
      }
      if (
        raw.includes("ONLINE") ||
        raw.includes("TRUC TUYEN") ||
        raw.includes("TRỰC TUYẾN") ||
        raw.includes("ELEARNING") ||
        raw.includes("E-LEARNING")
      ) {
        return "ONLINE";
      }
    }
    const rm = String(room || "").trim().toUpperCase();
    if (rm) {
      if (
        rm.includes("ONLINE") ||
        rm.includes("TRUC TUYEN") ||
        rm.includes("TRỰC TUYẾN") ||
        rm.includes("ELEARNING") ||
        rm.includes("E-LEARNING")
      ) {
        return "ONLINE";
      }
      if (/^H[1236][- .\s]\w+/.test(rm)) return "CS2";
      if (/^[ABC]\d{1,2}[- .\s]\w+/.test(rm)) return "CS1";
    }
    return "";
  }

  function isPhysicalCampusSwitch(campusA, campusB, roomA = "", roomB = "") {
    const a = normalizeCampus(campusA, roomA);
    const b = normalizeCampus(campusB, roomB);
    return (a === "CS1" && b === "CS2") || (a === "CS2" && b === "CS1");
  }

  function normalizeGroupKey(group) {
    const clean = String(group || "")
      .trim()
      .toUpperCase()
      .replace(/[\s/_-]+/g, "_")
      .replace(/^_+|_+$/g, "");
    const parts = clean.split("_");
    if (parts.length === 2 && parts[0] && parts[0] === parts[1]) {
      return parts[0];
    }
    return clean;
  }

  function groupLabelMatches(candidate, target) {
    const normRaw = (raw) =>
      String(raw || "")
        .trim()
        .toUpperCase()
        .replace(/[\s/_-]+/g, "_")
        .replace(/^_+|_+$/g, "");
    const cRaw = normRaw(candidate);
    const tRaw = normRaw(target);
    if (!cRaw || !tRaw) return false;
    if (cRaw === tRaw) return true;
    if (!tRaw.includes("_") && cRaw.startsWith(`${tRaw}_`)) return true;
    return !cRaw.includes("_") && tRaw.startsWith(`${cRaw}_`);
  }

  function sectionMatchesGroup(secOrGroup, targetGroup) {
    const target = String(targetGroup || "").trim();
    if (!target) return false;
    if (typeof secOrGroup === "string") {
      return groupLabelMatches(secOrGroup, target);
    }
    if (!secOrGroup || typeof secOrGroup !== "object") return false;
    const lbl = String(secOrGroup.label || "").trim();
    const grp = String(secOrGroup.group || "").trim();
    const sub = String(secOrGroup.subgroup || "").trim();
    return groupLabelMatches(lbl || (sub ? `${grp}/${sub}` : grp), target);
  }

  function parseWeekInputStrict(raw) {
    if (raw == null) return { ok: true, weeks: [], error: "" };
    if (Array.isArray(raw)) {
      const uniq = new Set();
      for (const v of raw) {
        if (typeof v === "boolean") {
          return { ok: false, weeks: [], error: "Tuần học phải là số nguyên từ 1 đến 53." };
        }
        const n = Number(v);
        if (!Number.isInteger(n) || n < 1 || n > 53) {
          return { ok: false, weeks: [], error: "Tuần học phải nằm trong khoảng 1–53." };
        }
        uniq.add(n);
      }
      return { ok: true, weeks: Array.from(uniq).sort((a, b) => a - b), error: "" };
    }

    const cleaned = String(raw).trim();
    if (!cleaned) return { ok: true, weeks: [], error: "" };

    if (cleaned.includes("|")) {
      const uniq = new Set();
      for (const rawTok of cleaned.split("|")) {
        const tok = rawTok.trim();
        if (!tok || tok === "-" || tok === "--" || tok === "0" || tok === "00") continue;
        if (!/^\d{1,2}$/.test(tok)) {
          return { ok: false, weeks: [], error: "Định dạng tuần không hợp lệ (VD: 1-8 hoặc 2,4,6,8)." };
        }
        const num = Number(tok);
        if (num < 1 || num > 53) {
          return { ok: false, weeks: [], error: "Tuần học phải nằm trong khoảng 1–53." };
        }
        uniq.add(num);
      }
      return { ok: true, weeks: Array.from(uniq).sort((a, b) => a - b), error: "" };
    }

    if (/^[0-9-]+$/.test(cleaned)) {
      const singleRange = cleaned.match(/^(\d{1,2})-(\d{1,2})$/);
      if (!singleRange) {
        const isPositional =
          cleaned.length >= 3 &&
          cleaned.length <= 53 &&
          Array.from(cleaned).every((ch, idx) => ch === "-" || ch === String((idx + 1) % 10));
        if (isPositional) {
          const posWeeks = [];
          for (let i = 0; i < cleaned.length && i < 53; i += 1) {
            if (cleaned[i] !== "-") posWeeks.push(i + 1);
          }
          return { ok: true, weeks: posWeeks, error: "" };
        }
        const toks = cleaned.split(/-+/).filter(Boolean);
        if (
          toks.length >= 2 &&
          toks.every((t) => t.length >= 1 && t.length <= 2) &&
          toks.every((t) => Number(t) >= 1 && Number(t) <= 53)
        ) {
          const nums = toks.map(Number);
          if (new Set(nums).size === nums.length && (nums.length >= 3 || nums.some((n) => n >= 10))) {
            return { ok: true, weeks: nums.sort((a, b) => a - b), error: "" };
          }
        }
        if (cleaned.length >= 8 && (cleaned.match(/-/g) || []).length >= 2) {
          const weeks = [];
          for (let i = 0; i < Math.min(53, cleaned.length); i++) {
            if (cleaned[i] !== "-") weeks.push(i + 1);
          }
          return { ok: true, weeks, error: "" };
        }
      }
    }

    const uniq = new Set();
    const parts = cleaned.split(/[,;\s]+/).filter(Boolean);
    for (const part of parts) {
      const m = part.match(/^(\d{1,2})(?:[-–](\d{1,2}))?$/);
      if (!m) {
        return {
          ok: false,
          weeks: [],
          error: "Định dạng tuần chưa đúng — dùng danh sách hoặc khoảng tuần (VD: 1-8, 2,4,6,8 hoặc 35-52, 1).",
        };
      }
      const first = Number(m[1]);
      const last = m[2] != null ? Number(m[2]) : first;
      if (first >= 1 && first <= last && last <= 53) {
        for (let w = first; w <= last; w += 1) uniq.add(w);
      } else if (first >= 30 && first <= 53 && last >= 1 && last <= 15) {
        const yearEnd = Math.max(52, first);
        for (let w = first; w <= yearEnd; w += 1) uniq.add(w);
        for (let w = 1; w <= last; w += 1) uniq.add(w);
      } else {
        return {
          ok: false,
          weeks: [],
          error: "Khoảng tuần không hợp lệ (mỗi tuần trong 1–53, tuần đầu ≤ tuần cuối hoặc giao năm HK1).",
        };
      }
    }
    return { ok: true, weeks: Array.from(uniq).sort((a, b) => a - b), error: "" };
  }

  function parseWeekList(raw) {
    const parsed = parseWeekInputStrict(raw);
    return parsed.ok ? parsed.weeks : [];
  }

  function normalizeSlotWeekList(it) {
    const cleanArray = (arr) => {
      const uniq = new Set();
      for (const v of arr) {
        if (typeof v === "boolean") continue;
        const n = Number(v);
        if (Number.isInteger(n) && n >= 1 && n <= 53) uniq.add(n);
      }
      return Array.from(uniq).sort((a, b) => a - b);
    };
    if (Array.isArray(it)) {
      return cleanArray(it);
    }
    if (typeof it === "string") {
      return parseWeekList(it);
    }
    const target = it?.customBlock && typeof it.customBlock === "object" ? it.customBlock : it;
    if (Array.isArray(target?.week_list) && target.week_list.length > 0) {
      const cleaned = cleanArray(target.week_list);
      if (cleaned.length > 0) return cleaned;
    }
    if (Array.isArray(target?.weeks) && target.weeks.length > 0) {
      const cleaned = cleanArray(target.weeks);
      if (cleaned.length > 0) return cleaned;
    }
    if (target?.weeks_raw) {
      return parseWeekList(target.weeks_raw);
    }
    return [];
  }

  function slotsOverlapPeriods(a, b) {
    const as = Number(a?.start ?? a?.start_period);
    const ae = Number(a?.end ?? a?.end_period);
    const bs = Number(b?.start ?? b?.start_period);
    const be = Number(b?.end ?? b?.end_period);
    return (
      Number.isFinite(as) &&
      Number.isFinite(ae) &&
      Number.isFinite(bs) &&
      Number.isFinite(be) &&
      as <= be &&
      bs <= ae
    );
  }

  function weeksOverlap(a, b) {
    const wa = normalizeSlotWeekList(a);
    const wb = normalizeSlotWeekList(b);
    if (!wa.length || !wb.length) return true;
    const setB = new Set(wb);
    return wa.some((w) => setB.has(w));
  }

  function slotsShareWeekJs(a, b) {
    return weeksOverlap(a, b);
  }

  function slotsAreDisjointWeeks(a, b) {
    if (!a || !b) return false;
    const wa = normalizeSlotWeekList(a);
    const wb = normalizeSlotWeekList(b);
    if (!wa.length || !wb.length) return false;
    return !weeksOverlap(wa, wb);
  }

  function formatCompactWeekRange(weekList, startWeek) {
    const ws = normalizeSlotWeekList(weekList);
    if (!ws.length) {
      const sw = Number(startWeek);
      return Number.isInteger(sw) && sw > 0 ? `T${sw}` : "";
    }
    if (ws.length === 1) return `T${ws[0]}`;
    let contiguous = true;
    let sameParityGapped = true;
    for (let i = 1; i < ws.length; i += 1) {
      const diff = ws[i] - ws[i - 1];
      if (diff !== 1) contiguous = false;
      if (diff < 2 || diff % 2 !== 0) sameParityGapped = false;
    }
    if (contiguous) return `T${ws[0]}–${ws[ws.length - 1]}`;
    if (sameParityGapped) {
      return ws.length <= 3
        ? `T${ws.join(",")}`
        : `T${ws[0]},${ws[1]}…${ws[ws.length - 1]}`;
    }
    const runs = [];
    let runStart = ws[0];
    let runEnd = ws[0];
    for (let i = 1; i < ws.length; i += 1) {
      if (ws[i] === runEnd + 1) {
        runEnd = ws[i];
      } else {
        runs.push(runStart === runEnd ? String(runStart) : `${runStart}–${runEnd}`);
        runStart = ws[i];
        runEnd = ws[i];
      }
    }
    runs.push(runStart === runEnd ? String(runStart) : `${runStart}–${runEnd}`);
    const joined = `T${runs.join(",")}`;
    return joined.length <= 10 ? joined : `T${runs[0]}…${ws[ws.length - 1]}`;
  }

  function formatWeekListForInput(weekList) {
    const ws = normalizeSlotWeekList(weekList);
    if (!ws.length) return "";
    const runs = [];
    let runStart = ws[0];
    let runEnd = ws[0];
    for (let i = 1; i < ws.length; i += 1) {
      if (ws[i] === runEnd + 1) {
        runEnd = ws[i];
      } else {
        runs.push(runStart === runEnd ? String(runStart) : `${runStart}-${runEnd}`);
        runStart = ws[i];
        runEnd = ws[i];
      }
    }
    runs.push(runStart === runEnd ? String(runStart) : `${runStart}-${runEnd}`);
    return runs.join(", ");
  }

  function formatSectionCompactWeeks(sec) {
    const slots = Array.isArray(sec?.slots) ? sec.slots : [];
    const labels = [];
    const seen = new Set();
    for (const sl of slots) {
      const ws = normalizeSlotWeekList(sl);
      if (!ws.length) continue;
      const lbl = formatCompactWeekRange(ws, ws[0]);
      if (lbl && !seen.has(lbl)) {
        seen.add(lbl);
        labels.push(lbl);
      }
    }
    return labels.join(" / ");
  }

  function slotsHaveCampusTravelViolation(slotA, slotB, minGap = 2, forbidSwitch = false) {
    if (!slotA || !slotB) return false;
    if (Number(slotA.day) !== Number(slotB.day)) return false;
    if (!weeksOverlap(slotA, slotB)) return false;
    if (!isPhysicalCampusSwitch(slotA.campus, slotB.campus, slotA.room, slotB.room)) return false;
    const gap =
      Math.max(Number(slotA.start ?? slotA.start_period), Number(slotB.start ?? slotB.start_period)) -
      Math.min(Number(slotA.end ?? slotA.end_period), Number(slotB.end ?? slotB.end_period)) -
      1;
    if (gap < 0) return false;
    return Boolean(forbidSwitch) || gap < Number(minGap);
  }

  function slotsConflictJs(slotA, slotB, minGap = 2, forbidSwitch = false) {
    if (!slotA || !slotB) return false;
    if (Number(slotA.day) !== Number(slotB.day)) return false;
    if (!weeksOverlap(slotA, slotB)) return false;
    const aStart = Number(slotA.start ?? slotA.start_period);
    const aEnd = Number(slotA.end ?? slotA.end_period);
    const bStart = Number(slotB.start ?? slotB.start_period);
    const bEnd = Number(slotB.end ?? slotB.end_period);
    const gap = Math.max(aStart, bStart) - Math.min(aEnd, bEnd) - 1;
    if (gap < 0) return true;
    return (
      isPhysicalCampusSwitch(slotA.campus, slotB.campus, slotA.room, slotB.room) &&
      (Boolean(forbidSwitch) || gap < Number(minGap))
    );
  }

  function findSectionClashes(sec, courseCode, curPlan, opts = {}) {
    const secSlots = Array.isArray(sec?.slots) ? sec.slots : [];
    if (!secSlots.length && !sec?.hits_busy) return [];

    const readDomEl = (id) => {
      if (typeof getRuntimeDomById === "function") return getRuntimeDomById(id);
      if (typeof globalThis !== "undefined" && typeof globalThis.$ === "function") {
        return globalThis.$(id);
      }
      if (typeof document !== "undefined" && typeof document.getElementById === "function") {
        return document.getElementById(id);
      }
      return null;
    };
    const runtimeState =
      typeof getRuntimeScheduleState === "function"
        ? getRuntimeScheduleState()
        : typeof globalThis !== "undefined" && globalThis.state && typeof globalThis.state === "object"
          ? globalThis.state
          : null;

    const ignored = new Set();
    const selfNorm = String(courseCode || "").trim().toUpperCase();
    if (selfNorm) ignored.add(selfNorm);
    for (const c of opts.ignoreCodes || []) {
      const norm = String(c || "").trim().toUpperCase();
      if (norm) ignored.add(norm);
    }

    const resolveMinGap = () => {
      if (
        opts.minGapPeriods !== undefined &&
        opts.minGapPeriods !== null &&
        String(opts.minGapPeriods).trim() !== ""
      ) {
        const n = Number(opts.minGapPeriods);
        if (Number.isFinite(n)) return Math.max(0, Math.min(12, Math.round(n)));
      }
      const domEl = readDomEl("inpMinGap");
      if (domEl && String(domEl.value ?? "").trim() !== "") {
        const n = Number(domEl.value);
        if (Number.isFinite(n)) return Math.max(0, Math.min(12, Math.round(n)));
      }
      if (
        runtimeState?.filter?.min_gap_periods !== undefined &&
        runtimeState?.filter?.min_gap_periods !== null
      ) {
        const n = Number(runtimeState.filter.min_gap_periods);
        if (Number.isFinite(n)) return Math.max(0, Math.min(12, Math.round(n)));
      }
      return 2;
    };
    const minGap = resolveMinGap();
    const forbidSwitchEl = readDomEl("chkForbidSwitch");
    const forbidSwitch =
      opts.forbidSameDaySwitch !== undefined
        ? Boolean(opts.forbidSameDaySwitch)
        : forbidSwitchEl
          ? Boolean(forbidSwitchEl.checked)
          : Boolean(runtimeState?.filter?.forbid_same_day_switch);

    const checkCampusSwitch = (cA, cB, rA = "", rB = "") => {
      if (typeof isPhysicalCampusSwitch === "function") {
        return isPhysicalCampusSwitch(cA, cB, rA, rB);
      }
      const a = String(cA || "").trim().toUpperCase();
      const b = String(cB || "").trim().toUpperCase();
      return (a === "CS1" && b === "CS2") || (a === "CS2" && b === "CS1");
    };

    const shareWeek = (a, b) => {
      if (typeof weeksOverlap === "function") return weeksOverlap(a, b);
      if (typeof slotsShareWeekJs === "function") return slotsShareWeekJs(a, b);
      const extract = (obj) => {
        const raw = Array.isArray(obj?.week_list)
          ? obj.week_list
          : Array.isArray(obj?.weeks)
            ? obj.weeks
            : [];
        return raw.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53);
      };
      const wa = extract(a);
      const wb = extract(b);
      if (!wa.length || !wb.length) return true;
      const setB = new Set(wb);
      return wa.some((w) => setB.has(w));
    };

    const courseClashKind = new Map();
    if (secSlots.length && curPlan?.day_schedule) {
      for (const dayArr of Object.values(curPlan.day_schedule)) {
        if (!Array.isArray(dayArr)) continue;
        for (const other of dayArr) {
          if (!other) continue;
          const otherCode = String(other.code || "").trim().toUpperCase();
          if (!otherCode || ignored.has(otherCode)) continue;
          const oDay = Number(other.day);
          const oStart = Number(other.start);
          const oEnd = Number(other.end);
          for (const s of secSlots) {
            if (Number(s.day) !== oDay) continue;
            if (!shareWeek(s, other)) continue;
            const sStart = Number(s.start);
            const sEnd = Number(s.end);
            const gap = Math.max(sStart, oStart) - Math.min(sEnd, oEnd) - 1;
            if (gap < 0) {
              courseClashKind.set(otherCode, "overlap");
            } else if (
              checkCampusSwitch(s.campus, other.campus, s.room, other.room) &&
              (forbidSwitch || gap < minGap)
            ) {
              if (!courseClashKind.has(otherCode)) {
                courseClashKind.set(otherCode, "travel");
              }
            }
          }
        }
      }
    }

    const clashes = [];
    // Also detect intra-section CS1↔CS2 same-day campus travel violations (parity with backend solver)
    let hasIntraSwitch = false;
    for (let i = 0; i < secSlots.length && !hasIntraSwitch; i += 1) {
      const a = secSlots[i];
      for (let j = i + 1; j < secSlots.length; j += 1) {
        const b = secSlots[j];
        if (Number(a.day) !== Number(b.day)) continue;
        if (!shareWeek(a, b)) continue;
        if (!checkCampusSwitch(a.campus, b.campus, a.room, b.room)) continue;
        const gap =
          Math.max(Number(a.start), Number(b.start)) -
          Math.min(Number(a.end), Number(b.end)) -
          1;
        if (forbidSwitch || gap < minGap) {
          hasIntraSwitch = true;
          break;
        }
      }
    }
    if (hasIntraSwitch) {
      clashes.push("Tự chuyển cơ sở (CS1↔CS2)");
    }
    for (const [codeKey, kind] of courseClashKind.entries()) {
      clashes.push(kind === "travel" ? `${codeKey} (CS1↔CS2)` : codeKey);
    }

    const customBlocks = Array.isArray(opts.customBlocks)
      ? opts.customBlocks
      : Array.isArray(runtimeState?.customBlocks)
        ? runtimeState.customBlocks
        : [];
    const seenBusyLabels = new Set();
    let matchedBusy = false;
    if (secSlots.length && customBlocks.length) {
      for (const b of customBlocks) {
        if (!b || !b.avoid_conflict) continue;
        const bDay = Number(b.day);
        const bStart = Number(b.start_period);
        const bEnd = Number(b.end_period);
        const hits = secSlots.some(
          (s) =>
            Number(s.day) === bDay &&
            Number(s.start) <= bEnd &&
            bStart <= Number(s.end) &&
            shareWeek(s, b)
        );
        if (hits) {
          matchedBusy = true;
          const lbl =
            b.kind === "busy"
              ? "Giờ bận"
              : String(b.title || "").trim().slice(0, 18) || "Khối riêng";
          if (!seenBusyLabels.has(lbl)) {
            seenBusyLabels.add(lbl);
            clashes.push(lbl);
          }
        }
      }
    }
    if (Boolean(sec?.hits_busy) && !matchedBusy && !seenBusyLabels.has("Giờ bận")) {
      clashes.push("Giờ bận");
    }

    return clashes;
  }

  /* ---- End 00_schedule_primitives ---- */
