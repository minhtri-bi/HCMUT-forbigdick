  const COURSE_CODE_EXACT_RE = /^[A-Z]{2}\d{3}[0-9A-Z]$/;
  const COURSE_CODE_FIND_RE = /\b([A-Z]{2}\d{3}[0-9A-Z])\b/;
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
  const DOT_CODE_FIND_RE = /\b((?:HK|DT)\d{3}_[A-Z0-9]+)\b/gi;
  const DOT_CODE_TEST_RE = /\b(?:HK|DT)\d{3}_[A-Z0-9]+\b/i;
  const MAIN_DOT_RE = /^HK(\d{3})_(D(\d+)|HC|BS)$/i;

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

