  /* ==========================================================================
     Privacy-First Schedule Share Codec (BK1Z- / BK1-), Modal & Friend-Match
     ========================================================================== */

  const SHARE_MAX_INPUT_LEN = 16384;
  const SHARE_MAX_DECOMPRESSED_BYTES = 65536;

  function bytesToBase64Url(bytes) {
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  }

  function base64UrlToBytes(b64url) {
    const clean = String(b64url || "").trim();
    if (!clean || !/^[A-Za-z0-9_-]+$/.test(clean)) {
      throw new Error("Mã chia sẻ chứa ký tự không hợp lệ.");
    }
    const padLen = (4 - (clean.length % 4)) % 4;
    const b64 = clean.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat(padLen);
    let bin = "";
    try {
      bin = atob(b64);
    } catch {
      throw new Error("Không thể giải mã chuỗi base64 của mã lịch.");
    }
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) {
      out[i] = bin.charCodeAt(i);
    }
    return out;
  }

  async function deflateRawBytes(inputBytes) {
    if (typeof CompressionStream !== "function") return null;
    const stream = new Blob([inputBytes]).stream().pipeThrough(new CompressionStream("deflate-raw"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }

  async function inflateRawBytes(inputBytes, maxBytes = SHARE_MAX_DECOMPRESSED_BYTES) {
    if (typeof DecompressionStream !== "function") {
      throw new Error("Trình duyệt chưa hỗ trợ giải nén BK1Z (cần trình duyệt hiện đại hơn).");
    }
    const ds = new DecompressionStream("deflate-raw");
    const writer = ds.writable.getWriter();
    const reader = ds.readable.getReader();
    let aborted = false;
    const writePromise = (async () => {
      try {
        await writer.write(inputBytes);
        await writer.close();
      } catch {
        // Ignore write abort if reader stopped early on size limit.
      }
    })();
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        if (value) {
          total += value.byteLength;
          if (total > maxBytes) {
            aborted = true;
            try {
              await reader.cancel();
            } catch {
              // Ignore cancel errors.
            }
            throw new Error("Mã chia sẻ vượt quá giới hạn dung lượng an toàn (64 KB).");
          }
          chunks.push(value);
        }
      }
    } catch (err) {
      if (aborted) throw err;
      throw new Error("Mã lịch BK1Z bị lỗi hoặc bị cắt cụt — hãy copy lại đầy đủ.");
    } finally {
      await writePromise;
    }
    const out = new Uint8Array(total);
    let offset = 0;
    for (const ch of chunks) {
      out.set(ch, offset);
      offset += ch.byteLength;
    }
    return out;
  }

  function buildShareCourseTuplesFromPlan(plan) {
    if (!plan) return [];
    const metaByCode = new Map();
    for (const c of state.result?.candidates || []) {
      if (c?.code) metaByCode.set(String(c.code).trim().toUpperCase(), c);
    }
    for (const d of state.result?.d1_courses || []) {
      const k = String(d?.code || "").trim().toUpperCase();
      if (k && !metaByCode.has(k)) metaByCode.set(k, d);
    }
    for (const a of plan.added_courses || []) {
      const k = String(a?.code || "").trim().toUpperCase();
      if (k) metaByCode.set(k, { ...(metaByCode.get(k) || {}), ...a });
    }
    for (const st of plan.steps || []) {
      const k = String(st?.code || "").trim().toUpperCase();
      if (k) {
        const prev = metaByCode.get(k) || {};
        metaByCode.set(k, {
          ...prev,
          code: k,
          name: st.name || prev.name || k,
          credits: st.credits ?? prev.credits ?? 0,
          group: st.to_group || st.group || prev.group || "",
        });
      }
    }

    const byCode = new Map();
    const order = [];
    for (const [dayStr, items] of Object.entries(plan.day_schedule || {})) {
      const day = Math.round(Number(dayStr));
      if (!Number.isInteger(day) || day < 2 || day > 8) continue;
      for (const it of items || []) {
        const code = String(it?.code || "").trim().toUpperCase().slice(0, 24);
        if (!code || code.length < 2) continue;
        const start = Math.round(Number(it.start));
        const end = Math.round(Number(it.end));
        if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end > 16 || start > end) {
          continue;
        }
        if (!byCode.has(code)) {
          const meta = metaByCode.get(code) || {};
          byCode.set(code, {
            code,
            group: String(it.group || meta.group || "").trim().toUpperCase().slice(0, 32),
            credits: Number.isFinite(Number(meta.credits)) ? Number(meta.credits) : 0,
            name: String(it.name || meta.name || code).trim().slice(0, 120),
            slots: [],
            slotKeys: new Set(),
          });
          order.push(code);
        }
        const rec = byCode.get(code);
        if (!rec.group && it.group) {
          rec.group = String(it.group).trim().toUpperCase().slice(0, 32);
        }
        const room = String(it.room || "").trim().slice(0, 48);
        const campus = String(it.campus || "").trim().slice(0, 16);
        const rawWeeks = Array.isArray(it.week_list)
          ? it.week_list
          : Array.isArray(it.weeks)
            ? it.weeks
            : [];
        const weekList = Array.from(
          new Set(
            rawWeeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
          )
        ).sort((a, b) => a - b);
        const sk = `${day}:${start}:${end}:${room}:${weekList.join(",")}`;
        if (!rec.slotKeys.has(sk) && rec.slots.length < 16) {
          rec.slotKeys.add(sk);
          rec.slots.push(
            weekList.length ? [day, start, end, room, campus, weekList] : [day, start, end, room, campus]
          );
        }
      }
    }

    // Include TBA / slotless courses (e.g. ĐATN, TTTN) that are in steps/added_courses but not day_schedule.
    for (const st of plan.steps || []) {
      const code = String(st?.code || "").trim().toUpperCase().slice(0, 24);
      if (!code || code.length < 2 || byCode.has(code)) continue;
      if (String(st?.action || "").toUpperCase().includes("HỦY")) continue;
      const meta = metaByCode.get(code) || {};
      byCode.set(code, {
        code,
        group: String(st.to_group || st.from_group || meta.group || "").trim().toUpperCase().slice(0, 32),
        credits: Number.isFinite(Number(st.credits ?? meta.credits)) ? Number(st.credits ?? meta.credits) : 0,
        name: String(st.name || meta.name || code).trim().slice(0, 120),
        slots: [],
        slotKeys: new Set(),
      });
      order.push(code);
    }
    for (const a of plan.added_courses || []) {
      const code = String(a?.code || "").trim().toUpperCase().slice(0, 24);
      if (!code || code.length < 2 || byCode.has(code)) continue;
      const meta = metaByCode.get(code) || {};
      byCode.set(code, {
        code,
        group: String(a.group || meta.group || "").trim().toUpperCase().slice(0, 32),
        credits: Number.isFinite(Number(a.credits ?? meta.credits)) ? Number(a.credits ?? meta.credits) : 0,
        name: String(a.name || meta.name || code).trim().slice(0, 120),
        slots: [],
        slotKeys: new Set(),
      });
      order.push(code);
    }

    return order.slice(0, 30).map((code) => {
      const rec = byCode.get(code);
      return [rec.code, rec.group, rec.credits, rec.name, rec.slots];
    });
  }

  function sharePayload(plan, { includeCustom = false, includeBusy = false } = {}) {
    const dotCode = String(
      state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || state.activeTerm || ""
    )
      .trim()
      .slice(0, 32);
    const varIdx = Number(plan.variant_index || 1);
    const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
    const varSuffix = plan.repair ? " (Nhóm đã chỉnh)" : varIdx > 1 && varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
    const planLabel = `Phương án #${Number(plan.rank || 1)}${varSuffix}`.slice(0, 48);
    const courses = buildShareCourseTuplesFromPlan(plan);

    // STRICT PRIVACY DEFAULT: zero PII, zero notes, and omit `b` unless explicitly opted in.
    const payload = {
      v: 1,
      d: dotCode,
      l: planLabel,
      c: courses,
    };

    const optBlocks = [];
    if (includeCustom || includeBusy) {
      for (const b of state.customBlocks || []) {
        if (!b) continue;
        const isBusy = b.kind === "busy";
        if (isBusy && !includeBusy) continue;
        if (!isBusy && !includeCustom) continue;
        const day = Math.round(Number(b.day));
        const start = Math.round(Number(b.start_period));
        const end = Math.round(Number(b.end_period));
        if (day < 2 || day > 8 || start < 1 || end > 16 || start > end) continue;
        const color = CUSTOM_BLOCK_COLORS.has(String(b.color || "").toLowerCase())
          ? String(b.color).toLowerCase()
          : "violet";
        const blockRow = [
          String(b.title || "").trim().slice(0, 80),
          String(b.code || "").trim().slice(0, 24),
          day,
          start,
          end,
          String(b.room || "").trim().slice(0, 48),
          color,
          isBusy ? "busy" : "custom",
          b.avoid_conflict ? 1 : 0,
        ];
        const bWeeks = typeof normalizeSlotWeekList === "function" ? normalizeSlotWeekList(b) : [];
        if (bWeeks.length) blockRow.push(bWeeks);
        optBlocks.push(blockRow);
        if (optBlocks.length >= 40) break;
      }
    }
    if (optBlocks.length > 0) {
      payload.b = optBlocks;
    }

    return payload;
  }

  async function encodeShareScheduleCode(plan, options) {
    if (!plan) return { code: "", prefix: "BK1", courseCount: 0, blockCount: 0 };
    const payload = sharePayload(plan, options);
    const jsonText = JSON.stringify(payload);
    const rawBytes = new TextEncoder().encode(jsonText);
    const compressed = await deflateRawBytes(rawBytes);
    const useCompressed = Boolean(compressed && compressed.byteLength < rawBytes.byteLength);
    const prefix = useCompressed ? "BK1Z" : "BK1";
    const encoded = `${prefix}-${bytesToBase64Url(useCompressed ? compressed : rawBytes)}`;
    return {
      code: encoded,
      prefix,
      courseCount: payload.c.length,
      blockCount: payload.b?.length || 0,
    };
  }

  async function decodeShareScheduleCode(rawInput) {
    let text = String(rawInput ?? "").trim();
    if (!text) {
      throw new Error("Vui lòng dán mã chia sẻ BK1Z-... hoặc link #share=...");
    }
    if (text.length > SHARE_MAX_INPUT_LEN) {
      throw new Error("Mã chia sẻ quá dài (tối đa 16.384 ký tự).");
    }

    // Extract code from full URL, #share=..., or ?share=...
    const shareParamMatch = text.match(/(?:[#?&]|^)share=([^\s&#]+)/i);
    if (shareParamMatch && shareParamMatch[1]) {
      try {
        text = decodeURIComponent(shareParamMatch[1]).trim();
      } catch {
        text = shareParamMatch[1].trim();
      }
    } else {
      const tokenMatch = text.match(/\b(BK1Z?-[A-Za-z0-9_-]+)\b/);
      if (tokenMatch && tokenMatch[1]) {
        text = tokenMatch[1];
      }
    }

    let isCompressed = false;
    let body = "";
    if (text.startsWith("BK1Z-")) {
      isCompressed = true;
      body = text.slice(5);
    } else if (text.startsWith("BK1-")) {
      isCompressed = false;
      body = text.slice(4);
    } else {
      throw new Error("Định dạng mã không hợp lệ (mã hợp lệ phải bắt đầu bằng BK1Z- hoặc BK1-).");
    }

    const bytes = base64UrlToBytes(body);
    let utf8Bytes = bytes;
    if (isCompressed) {
      utf8Bytes = await inflateRawBytes(bytes, SHARE_MAX_DECOMPRESSED_BYTES);
    } else if (bytes.byteLength > SHARE_MAX_DECOMPRESSED_BYTES) {
      throw new Error("Mã chia sẻ vượt quá giới hạn dung lượng an toàn (64 KB).");
    }

    let parsed = null;
    try {
      const jsonStr = new TextDecoder("utf-8", { fatal: true }).decode(utf8Bytes);
      parsed = JSON.parse(jsonStr);
    } catch {
      throw new Error("Không thể đọc nội dung JSON của mã lịch — mã có thể bị sửa hoặc cắt cụt.");
    }

    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Cấu trúc mã lịch không hợp lệ.");
    }
    if (parsed.v !== 1) {
      throw new Error(`Phiên bản mã lịch (v=${String(parsed.v ?? "?")}) chưa được hỗ trợ.`);
    }

    const dotCode = String(parsed.d ?? "").trim().slice(0, 32);
    const label = String(parsed.l ?? "Lịch bạn bè").trim().slice(0, 60) || "Lịch bạn bè";

    if (!Array.isArray(parsed.c) || parsed.c.length > 30) {
      throw new Error("Danh sách môn học trong mã chia sẻ không hợp lệ.");
    }

    const seenCourses = new Set();
    const courses = [];
    for (const row of parsed.c) {
      if (!Array.isArray(row) || row.length < 5) {
        throw new Error("Dữ liệu một môn học trong mã chia sẻ bị sai định dạng.");
      }
      const code = String(row[0] ?? "").trim().toUpperCase().slice(0, 24);
      if (code.length < 2 || !/^[A-Z0-9._-]+$/.test(code)) {
        throw new Error(`Mã môn học không hợp lệ trong mã chia sẻ (${code || "?"}).`);
      }
      if (seenCourses.has(code)) continue;
      seenCourses.add(code);
      const group = String(row[1] ?? "").trim().toUpperCase().slice(0, 32);
      const rawCredits = Number(row[2]);
      const credits = Number.isFinite(rawCredits) ? Math.max(0, Math.min(20, rawCredits)) : 0;
      const name = String(row[3] ?? code).trim().slice(0, 120) || code;
      const rawSlots = row[4];
      if (!Array.isArray(rawSlots) || rawSlots.length > 16) {
        throw new Error(`Lịch tiết của môn ${code} không hợp lệ.`);
      }
      const slots = [];
      for (const s of rawSlots) {
        if (!Array.isArray(s) || s.length < 3) {
          throw new Error(`Khung giờ học của môn ${code} bị sai định dạng.`);
        }
        const day = Number(s[0]);
        const start = Number(s[1]);
        const end = Number(s[2]);
        if (
          !Number.isInteger(day) ||
          day < 2 ||
          day > 8 ||
          !Number.isInteger(start) ||
          !Number.isInteger(end) ||
          start < 1 ||
          end > 16 ||
          start > end
        ) {
          throw new Error(`Thứ hoặc tiết học ngoài phạm vi hợp lệ ở môn ${code}.`);
        }
        const rawWeeks = Array.isArray(s[5]) ? s[5] : [];
        const weekList = Array.from(
          new Set(
            rawWeeks.map((v) => Number(v)).filter((n) => Number.isInteger(n) && n >= 1 && n <= 53)
          )
        ).sort((a, b) => a - b);
        slots.push({
          day,
          start,
          end,
          room: String(s[3] ?? "").trim().slice(0, 48),
          campus: String(s[4] ?? "").trim().slice(0, 16),
          week_list: weekList,
        });
      }
      courses.push({ code, group, credits, name, slots });
    }

    const blocks = [];
    if (parsed.b !== undefined) {
      if (!Array.isArray(parsed.b) || parsed.b.length > 40) {
        throw new Error("Danh sách khối tùy chỉnh trong mã chia sẻ không hợp lệ.");
      }
      for (const row of parsed.b) {
        if (!Array.isArray(row) || row.length < 5) {
          throw new Error("Dữ liệu khối lịch riêng trong mã chia sẻ bị sai định dạng.");
        }
        const title = String(row[0] ?? "").trim().slice(0, 80);
        if (!title) continue;
        const code = String(row[1] ?? "").trim().slice(0, 24);
        const day = Number(row[2]);
        const start = Number(row[3]);
        const end = Number(row[4]);
        if (
          !Number.isInteger(day) ||
          day < 2 ||
          day > 8 ||
          !Number.isInteger(start) ||
          !Number.isInteger(end) ||
          start < 1 ||
          end > 16 ||
          start > end
        ) {
          throw new Error("Khung giờ của khối lịch riêng nằm ngoài phạm vi hợp lệ.");
        }
        const room = String(row[5] ?? "").trim().slice(0, 48);
        const rawColor = String(row[6] ?? "violet").trim().toLowerCase();
        const color = CUSTOM_BLOCK_COLORS.has(rawColor) ? rawColor : "violet";
        const kind = row[7] === "busy" ? "busy" : "custom";
        const avoidConflict = Boolean(row[8]);
        const bWeeks =
          Array.isArray(row[9]) && typeof normalizeSlotWeekList === "function"
            ? normalizeSlotWeekList(row[9])
            : [];
        blocks.push({
          title,
          code,
          day,
          start_period: start,
          end_period: end,
          weeks: bWeeks,
          room,
          color,
          kind,
          avoid_conflict: avoidConflict,
        });
      }
    }

    if (courses.length === 0 && blocks.length === 0) {
      throw new Error("Mã chia sẻ không chứa môn học hay khối lịch nào.");
    }

    return {
      version: 1,
      dotCode,
      label,
      courses,
      blocks,
    };
  }

  function buildFriendMatchSlotLookup(plan) {
    if (state.friendMatchMode === "off" || !(state.friendTargets || []).length) return null;
    const targets = new Map();
    for (const t of state.friendTargets || []) {
      const c = String(t?.code || "").trim().toUpperCase();
      if (!c) continue;
      const g = normalizeGroupKey(t?.group || "");
      if (!targets.has(c) || g) targets.set(c, g);
    }
    const exactCodes = new Set(
      (plan?.friend_match?.exact_group_codes || []).map((c) => String(c || "").trim().toUpperCase())
    );
    const matchedCodes = new Set(
      (plan?.friend_match?.matched_codes || []).map((c) => String(c || "").trim().toUpperCase())
    );
    return { targets, exactCodes, matchedCodes };
  }

  function renderFriendMatchBar(plan) {
    const bar = $("friendMatchBar");
    if (!bar) return;
    const active = state.friendMatchMode !== "off" && (state.friendTargets || []).length > 0;
    bar.hidden = !active;
    if (!active) return;

    const statsEl = $("friendMatchStats");
    if (statsEl) {
      const fm = plan?.friend_match;
      if (fm && Number(fm.total_targets || 0) > 0) {
        statsEl.textContent = `${Number(fm.matched_courses || 0)}/${Number(fm.total_targets || 0)} môn · ${Number(fm.matched_exact_groups || 0)} chung nhóm`;
      } else {
        statsEl.textContent = `${state.friendTargets.length} môn mục tiêu`;
      }
    }

    document.querySelectorAll("#friendMatchModeSwitch [data-fm-mode]").forEach((btn) => {
      const isAct = btn.dataset.fmMode === state.friendMatchMode;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-selected", String(isAct));
    });
  }

  function classifySharedCourses(decoded) {
    const hasWs = Boolean(state.hasWorkspace && state.result);
    if (!hasWs) {
      return {
        hasWorkspace: false,
        counts: { exact: 0, course: 0, none: 0 },
        items: decoded.courses.map((c) => ({
          course: c,
          status: "preview",
          reason: "",
          matchedSection: null,
          isD1: false,
        })),
      };
    }

    const courseSections = state.result?.course_sections || {};
    const excludedMap = new Map();
    for (const ex of state.result?.excluded || []) {
      const k = String(ex?.code || "").trim().toUpperCase();
      if (k) excludedMap.set(k, String(ex.reason || "").trim());
    }
    const d1Codes = new Set(
      (state.result?.d1_courses || []).map((d) => String(d?.code || "").trim().toUpperCase())
    );

    const counts = { exact: 0, course: 0, none: 0 };
    const items = decoded.courses.map((c) => {
      const code = c.code;
      const secs = Array.isArray(courseSections[code]) ? courseSections[code] : [];
      const isD1 = d1Codes.has(code) || secs.some((s) => Boolean(s?.is_d1_original));
      const userExcluded = state.excludedCodes.has(code);

      if (!secs.length || userExcluded) {
        counts.none += 1;
        const rawReason = userExcluded
          ? "Bạn đang ẩn môn này"
          : excludedMap.get(code) || "Không nằm trong môn học được kỳ này";
        return {
          course: c,
          status: "none",
          reason: rawReason,
          matchedSection: null,
          isD1,
        };
      }

      const targetGrpKey = normalizeGroupKey(c.group);
      let matchedSection = null;
      if (targetGrpKey) {
        matchedSection = secs.find((s) => sectionMatchesGroup(s, targetGrpKey)) || null;
      }
      const secRemaining = (sec) => {
        if (!sec) return 0;
        if (sec.is_d1_original) return 1;
        if (sec.remaining != null && Number.isFinite(Number(sec.remaining))) {
          return Number(sec.remaining);
        }
        if (sec.capacity != null && sec.registered != null) {
          return Number(sec.capacity) - Number(sec.registered);
        }
        return sec.is_full ? 0 : 1;
      };

      if (matchedSection && secRemaining(matchedSection) > 0) {
        counts.exact += 1;
        return {
          course: c,
          status: "exact",
          reason: `Còn mở nhóm ${matchedSection.group}`,
          matchedSection,
          isD1,
        };
      }

      counts.course += 1;
      const reason = matchedSection
        ? `Nhóm ${matchedSection.group} đã hết chỗ (có ${secs.length} nhóm khác)`
        : `Có ${secs.length} nhóm lớp mở trong học kỳ`;
      return {
        course: c,
        status: "course",
        reason,
        matchedSection: null,
        isD1,
      };
    });

    return { hasWorkspace: true, counts, items };
  }

  function getShareCourseToneClass(code, status, toneByCode) {
    if (status === "exact") return "is-exact";
    if (status === "course") return "is-course";
    if (status === "none") return "is-none";
    const idx = toneByCode.get(code) ?? 0;
    return `is-tone-${idx % 5}`;
  }

  function renderSharePreviewDetail(decoded, compat) {
    const detailEl = $("sharePreviewDetail");
    if (!detailEl) return;
    const focusedCode = state.shareModal.focusedCode;
    if (!decoded || !focusedCode) {
      detailEl.hidden = true;
      detailEl.innerHTML = "";
      return;
    }
    const course = (decoded.courses || []).find((c) => c.code === focusedCode);
    if (!course) {
      detailEl.hidden = true;
      detailEl.innerHTML = "";
      return;
    }
    const item = (compat?.items || []).find((it) => it.course.code === focusedCode);
    const slotStr = (course.slots || [])
      .map((s) => `${Number(s.day) === 8 ? "CN" : `T${s.day}`} (${s.start}–${s.end}${s.room ? ` · ${s.room}` : ""})`)
      .join(", ");
    const subParts = [
      course.code,
      course.group ? `Nhóm ${course.group}` : "",
      course.credits ? `${course.credits} TC` : "",
      slotStr,
      item?.reason || "",
    ].filter(Boolean);
    const isValidTmCode = isValidCourseCode(course.code);
    const isSelected = state.shareModal.selectedCodes.has(course.code);
    const actionBtnHtml = isValidTmCode
      ? `<button type="button" class="btn ${isSelected ? "btn-secondary" : "btn-primary"} btn-xs" data-share-toggle-code="${escapeHtml(course.code)}">${
          isSelected ? "✓ Đang chọn cho Tampermonkey" : "+ Chọn lại cho Tampermonkey"
        }</button>`
      : "";

    detailEl.innerHTML = `
      <div class="share-detail-main">
        <span class="share-detail-title">${escapeHtml(course.name)}</span>
        <span class="share-detail-sub num">${escapeHtml(subParts.join(" · "))}</span>
      </div>
      ${actionBtnHtml}`;
    detailEl.hidden = false;
  }

  function renderSharePreviewGrid(decoded, compat, toneByCode) {
    const grid = $("sharePreviewGrid");
    const metaEl = $("sharePreviewMeta");
    if (!grid) return;

    const statusByCode = new Map();
    for (const item of compat?.items || []) {
      statusByCode.set(item.course.code, item.status);
    }

    let hasDay8 = false;
    let minP = 16;
    let maxP = 1;
    let slotlessCount = 0;
    const cards = [];

    for (const c of decoded.courses || []) {
      const st = statusByCode.get(c.code) || "preview";
      const toneCls = getShareCourseToneClass(c.code, st, toneByCode);
      const isSelected = state.shareModal.selectedCodes.has(c.code);
      const cSlots = Array.isArray(c.slots) ? c.slots : [];
      if (!cSlots.length) slotlessCount += 1;
      for (const s of cSlots) {
        if (s.day < 2 || s.day > 8) continue;
        if (s.day === 8) hasDay8 = true;
        minP = Math.min(minP, s.start);
        maxP = Math.max(maxP, s.end);
        const periodTag = s.start === s.end ? `T${s.start}` : `T${s.start}–${s.end}`;
        const metaLine = [s.room, periodTag].filter(Boolean).join(" · ");
        const dayLbl = s.day === 8 ? "CN" : `T${s.day}`;
        const weekList = Array.isArray(s.week_list)
          ? s.week_list
          : Array.isArray(s.weeks)
            ? s.weeks
            : [];
        const weekCompact =
          weekList.length && typeof formatCompactWeekRange === "function"
            ? formatCompactWeekRange(weekList, weekList[0])
            : "";
        cards.push({
          day: s.day,
          start: s.start,
          end: s.end,
          week_list: weekList,
          weekCompact,
          code: c.code,
          courseCode: c.code,
          group: c.group || "",
          name: c.name || "",
          meta: metaLine,
          tip: `${c.name} (${c.code}${c.group ? ` · Nhóm ${c.group}` : ""}) · ${dayLbl} Tiết ${s.start}–${s.end}${s.room ? ` · ${s.room}` : ""}${weekList.length ? ` · Tuần ${weekList.join(", ")}` : ""}`,
          cls: [
            toneCls,
            !isSelected ? "is-excluded" : "",
            state.shareModal.focusedCode === c.code ? "is-focused" : "",
          ]
            .filter(Boolean)
            .join(" "),
        });
      }
    }

    for (const b of decoded.blocks || []) {
      if (b.day < 2 || b.day > 8) continue;
      if (b.day === 8) hasDay8 = true;
      minP = Math.min(minP, b.start_period);
      maxP = Math.max(maxP, b.end_period);
      const periodTag =
        b.start_period === b.end_period
          ? `Tiết ${b.start_period}`
          : `Tiết ${b.start_period}–${b.end_period}`;
      const dayLbl = b.day === 8 ? "CN" : `T${b.day}`;
      cards.push({
        day: b.day,
        start: b.start_period,
        end: b.end_period,
        code: b.title,
        courseCode: "",
        group: b.kind === "busy" ? "Bận" : "Riêng",
        name: b.room || "",
        meta: periodTag,
        tip: `${b.title} · ${dayLbl} ${periodTag}${b.room ? ` · ${b.room}` : ""}`,
        cls: "is-block",
      });
    }

    const days = hasDay8 ? [2, 3, 4, 5, 6, 7, 8] : [2, 3, 4, 5, 6, 7];

    if (minP > maxP) {
      minP = 2;
      maxP = 10;
    }
    minP = Math.max(1, Math.min(16, minP));
    maxP = Math.max(minP, Math.min(16, maxP));
    const totalRows = maxP - minP + 1;

    if (metaEl) {
      const slotlessSuffix =
        slotlessCount > 0 ? ` · ${slotlessCount} môn chưa có giờ (xem Danh sách)` : "";
      metaEl.textContent = `T2–${hasDay8 ? "CN" : "T7"} · Tiết ${minP}–${maxP}${slotlessSuffix}`;
    }

    grid.style.gridTemplateColumns = `48px repeat(${days.length}, minmax(92px, 1fr))`;
    grid.style.gridTemplateRows = `auto repeat(${totalRows}, 28px)`;

    const parts = [`<div class="spg-head" style="grid-column:1;grid-row:1">Tiết</div>`];
    days.forEach((d, idx) => {
      const lastColCls = idx === days.length - 1 ? " is-last-col" : "";
      parts.push(
        `<div class="spg-head${lastColCls}" style="grid-column:${idx + 2};grid-row:1">${d === 8 ? "CN" : `Thứ ${d}`}</div>`
      );
    });

    for (let p = minP; p <= maxP; p++) {
      const r = p - minP + 2;
      const isLunchAfter = p === 6 && maxP > 6;
      const isLastRow = p === maxP;
      const rowMods = [isLunchAfter ? "is-lunch-after" : "", isLastRow ? "is-last-row" : ""]
        .filter(Boolean)
        .join(" ");
      const clockStart = PERIOD_TIMES[p]?.[0] || "";
      parts.push(
        `<div class="spg-period mono ${rowMods}" style="grid-column:1;grid-row:${r}"><span>${p}</span>${
          clockStart ? `<span class="spg-period-clock">${clockStart}</span>` : ""
        }</div>`
      );
      days.forEach((_, idx) => {
        const cellMods = [rowMods, idx === days.length - 1 ? "is-last-col" : ""]
          .filter(Boolean)
          .join(" ");
        parts.push(
          `<div class="spg-cell-bg ${cellMods}" style="grid-column:${idx + 2};grid-row:${r}"></div>`
        );
      });
    }

    const clusterDayCards = (dayCards) => {
      if (typeof buildDayOverlapClusters === "function") {
        return buildDayOverlapClusters(dayCards, (x) => x.start, (x) => x.end);
      }
      const sorted = [...dayCards].sort((a, b) => a.start - b.start || b.end - a.end);
      const clusters = [];
      for (const item of sorted) {
        const cur = clusters[clusters.length - 1];
        if (!cur || item.start > cur.end) {
          clusters.push({ start: item.start, end: item.end, items: [item] });
        } else {
          cur.items.push(item);
          if (item.end > cur.end) cur.end = item.end;
        }
      }
      return clusters.map((cl) => {
        const laneEnds = [];
        const placed = cl.items.map((item) => {
          let lane = laneEnds.findIndex((endP) => endP < item.start);
          if (lane < 0) {
            lane = laneEnds.length;
            laneEnds.push(item.end);
          } else {
            laneEnds[lane] = item.end;
          }
          return {
            item,
            lane,
            rowStart: item.start - cl.start + 1,
            rowSpan: Math.max(1, item.end - item.start + 1),
          };
        });
        return { ...cl, laneCount: Math.max(1, laneEnds.length), placed };
      });
    };

    const renderSpgCardHtml = (card, styleStr, isDisjointOverlap = false) => {
      const rSpan = Math.max(1, card.end - card.start + 1);
      const spanCls = rSpan >= 3 ? " is-tall" : "";
      const sharedCls = isDisjointOverlap ? " is-week-shared" : "";
      const tag = card.courseCode ? "button" : "div";
      const attrs = card.courseCode
        ? `type="button" data-share-card-code="${escapeHtml(card.courseCode)}"`
        : "";
      const weekBadgeHtml =
        isDisjointOverlap && card.weekCompact
          ? `<span class="spg-card-week num">${escapeHtml(card.weekCompact)}</span>`
          : "";
      const nameHtml =
        rSpan >= 2 && card.name
          ? `<span class="spg-card-name">${escapeHtml(card.name)}</span>`
          : "";
      const metaHtml =
        rSpan >= 3 && card.meta
          ? `<span class="spg-card-meta num">${escapeHtml(card.meta)}</span>`
          : "";
      const tipStr = isDisjointOverlap ? `${card.tip} · Khác tuần — không trùng lịch` : card.tip;
      return `<${tag} ${attrs} class="spg-card ${card.cls}${spanCls}${sharedCls}" style="${styleStr}" title="${escapeHtml(tipStr)}">
          <span class="spg-card-top">
            <span class="spg-card-code mono">${escapeHtml(card.code)}</span>
            ${weekBadgeHtml || (card.group ? `<span class="spg-card-group mono">${escapeHtml(card.group)}</span>` : "")}
          </span>
          ${nameHtml}
          ${metaHtml}
        </${tag}>`;
    };

    for (const d of days) {
      const col = days.indexOf(d) + 2;
      const dayCards = cards.filter((c) => c.day === d);
      for (const cl of clusterDayCards(dayCards)) {
        if (cl.items.length === 1) {
          const card = cl.items[0];
          const rStart = card.start - minP + 2;
          const rSpan = Math.max(1, card.end - card.start + 1);
          parts.push(renderSpgCardHtml(card, `grid-column:${col};grid-row:${rStart} / span ${rSpan}`, false));
        } else {
          const cStart = cl.start - minP + 2;
          const cSpan = Math.max(1, cl.end - cl.start + 1);
          const inner = cl.placed
            .map(({ item, lane, rowStart, rowSpan }) => {
              const isDisjoint =
                typeof slotsAreDisjointWeeks === "function"
                  ? cl.items.some(
                      (other) =>
                        other !== item &&
                        item.start <= other.end &&
                        other.start <= item.end &&
                        slotsAreDisjointWeeks(item, other)
                    )
                  : false;
              return renderSpgCardHtml(
                item,
                `grid-column:${lane + 1};grid-row:${rowStart} / span ${rowSpan}`,
                isDisjoint
              );
            })
            .join("");
          parts.push(
            `<div class="spg-overlap-cell" style="grid-column:${col};grid-row:${cStart} / span ${cSpan};grid-template-columns:repeat(${cl.laneCount}, minmax(0, 1fr));grid-template-rows:repeat(${cSpan}, minmax(0, 1fr))">${inner}</div>`
          );
        }
      }
    }

    grid.innerHTML = parts.join("");
    renderSharePreviewDetail(decoded, compat);
  }

  function syncShareViewModeUi() {
    const mode = state.shareModal.viewMode === "list" ? "list" : "grid";
    const previewWrap = $("sharePreviewWrap");
    const listWrap = $("shareCourseListWrap");
    if (previewWrap) previewWrap.hidden = mode !== "grid";
    if (listWrap) listWrap.hidden = mode !== "list";
    document.querySelectorAll("#shareViewSwitch [data-share-view]").forEach((btn) => {
      const active = btn.dataset.shareView === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });
  }

  function syncShareTampermonkeyCard(decoded) {
    const card = $("shareTmCard");
    const noLoginPill = $("shareTmNoLoginPill");
    const launchBtn = $("btnShareLaunchMybkTm");
    const copyBtn = $("btnShareCopyTmJson");
    const toggleAllBtn = $("btnShareToggleAllCourses");
    if (!card) return;

    const validCourses = (decoded?.courses || []).filter((c) => isValidCourseCode(c?.code));
    if (!decoded || !validCourses.length) {
      card.hidden = true;
      return;
    }

    syncTampermonkeyInstallBadge();
    const payload = buildTampermonkeyPayloadFromShare(decoded, state.shareModal.selectedCodes);
    const selectedCount = payload ? payload.targets.length : 0;
    const allSelected = selectedCount === validCourses.length;

    card.hidden = false;
    if (noLoginPill) noLoginPill.hidden = Boolean(state.hasWorkspace);
    if (launchBtn) {
      launchBtn.disabled = selectedCount === 0;
      launchBtn.textContent =
        selectedCount > 0 ? `Mở MyBK (${selectedCount} môn) ↗` : "Chọn ≥ 1 môn";
      launchBtn.title =
        selectedCount > 0
          ? `Mở MyBK ĐKMH và tự động tô sáng ${selectedCount} môn đã chọn (không cần đăng nhập)`
          : "Chọn ít nhất 1 môn để mở MyBK và tự tô sáng";
    }
    if (copyBtn) {
      copyBtn.disabled = selectedCount === 0;
    }
    if (toggleAllBtn) {
      toggleAllBtn.textContent = allSelected ? "Bỏ chọn hết" : "Chọn tất cả";
    }
  }

  function renderDecodedShareView(decoded) {
    const wrap = $("shareDecodedWrap");
    const summaryEl = $("shareDecodedSummary");
    const listEl = $("shareCourseList");
    const listCountEl = $("shareViewListCount");
    const blocksWrap = $("shareImportBlocksWrap");
    const blocksChk = $("shareImportBlocks");
    const blocksLbl = $("shareImportBlocksLabel");
    const friendActions = $("shareFriendMatchActions");
    const btnMatch = $("btnApplyFriendMatch");
    const btnPin = $("btnApplyFriendPin");
    if (!wrap || !decoded) return;

    const compat = classifySharedCourses(decoded);
    const toneByCode = new Map();
    decoded.courses.forEach((c, idx) => {
      toneByCode.set(c.code, idx);
    });

    const totalCredits = decoded.courses.reduce((acc, c) => acc + Number(c.credits || 0), 0);
    const dotPart = decoded.dotCode ? ` · ${escapeHtml(decoded.dotCode)}` : "";
    const metaRight = `${decoded.courses.length} môn · ${totalCredits} TC${decoded.blocks.length ? ` · +${decoded.blocks.length} khối` : ""}`;

    let pillsHtml = "";
    if (compat.hasWorkspace) {
      pillsHtml = `
        <div class="share-summary-pills">
          <span class="share-compat-pill is-exact num">🟢 ${compat.counts.exact} chung nhóm</span>
          <span class="share-compat-pill is-course num">🟡 ${compat.counts.course} cùng môn</span>
          <span class="share-compat-pill is-none num">⚪ ${compat.counts.none} không học được</span>
        </div>`;
    }

    if (summaryEl) {
      summaryEl.innerHTML = `
        <div class="share-summary-top">
          <span>${escapeHtml(decoded.label)}${dotPart}</span>
          <span class="share-summary-meta num">${escapeHtml(metaRight)}</span>
        </div>
        ${pillsHtml}`;
    }

    if (listCountEl) {
      listCountEl.textContent = String(decoded.courses.length);
    }

    if (listEl) {
      listEl.innerHTML = compat.items
        .map(({ course, status, reason }) => {
          const toneCls = getShareCourseToneClass(course.code, status, toneByCode);
          const isValidTmCode = isValidCourseCode(course.code);
          const isChecked = isValidTmCode && state.shareModal.selectedCodes.has(course.code);
          const slotStr = (course.slots || [])
            .map((s) => `${Number(s.day) === 8 ? "CN" : `T${s.day}`} (${s.start}–${s.end}${s.room ? ` · ${s.room}` : ""})`)
            .join(", ");
          const subLine = [
            course.code,
            course.group ? `Nhóm ${course.group}` : "",
            course.credits ? `${course.credits} TC` : "",
            slotStr || "Chưa có tiết cố định",
          ]
            .filter(Boolean)
            .join(" · ");
          let statusHtml = "";
          if (status === "exact") {
            statusHtml = `<span class="share-compat-pill is-exact" title="${escapeHtml(reason)}">🟢 Chung nhóm</span>`;
          } else if (status === "course") {
            statusHtml = `<span class="share-compat-pill is-course" title="${escapeHtml(reason)}">🟡 Cùng môn</span>`;
          } else if (status === "none") {
            statusHtml = `<span class="share-compat-pill is-none" title="${escapeHtml(reason)}">⚪ Không học được</span>`;
          }
          const checkHtml = isValidTmCode
            ? `<input type="checkbox" class="share-course-check" data-share-pick-code="${escapeHtml(course.code)}" ${isChecked ? "checked" : ""} aria-label="Chọn ${escapeHtml(course.code)} cho Tampermonkey">`
            : "";
          return `
            <div class="share-course-row${isValidTmCode && !isChecked ? " is-unchecked" : ""}" data-share-row-code="${escapeHtml(course.code)}">
              <label class="share-course-pick">
                ${checkHtml}
                <span class="share-course-dot ${toneCls}" aria-hidden="true"></span>
              </label>
              <div class="share-course-main">
                <span class="share-course-title">${escapeHtml(course.name)}</span>
                <span class="share-course-sub num">${escapeHtml(subLine)}</span>
              </div>
              ${statusHtml ? `<div class="share-course-status">${statusHtml}</div>` : ""}
            </div>`;
        })
        .join("");
    }

    renderSharePreviewGrid(decoded, compat, toneByCode);
    syncShareViewModeUi();
    syncShareTampermonkeyCard(decoded);

    if (blocksWrap && blocksChk && blocksLbl) {
      const bCount = decoded.blocks.length;
      blocksWrap.hidden = !compat.hasWorkspace || bCount === 0;
      blocksChk.checked = false; // Always default OFF for privacy/safety
      blocksLbl.textContent = `Nhập kèm ${bCount} khối lịch riêng từ mã này`;
    }

    const canApply = Boolean(compat.hasWorkspace && decoded.courses.length > 0);
    const eligibleCount = compat.counts.exact + compat.counts.course;
    if (friendActions) {
      friendActions.hidden = !compat.hasWorkspace;
    }
    if (btnMatch) {
      btnMatch.disabled = !canApply;
      btnMatch.title = canApply
        ? "Tối ưu xếp lịch gần giống bạn bè nhất (ưu tiên chung nhóm lớp)"
        : "Hãy quét MyBK hoặc mở ngành mẫu trước để ghép lịch";
    }
    if (btnPin) {
      btnPin.disabled = !canApply || eligibleCount === 0;
      btnPin.title = !canApply
        ? "Hãy quét MyBK hoặc mở ngành mẫu trước để ghim môn"
        : eligibleCount === 0
          ? "Không có môn hợp lệ nào để ghim vào lịch hiện tại"
          : `Ghim cứng tối đa ${eligibleCount} môn hợp lệ không trùng giờ`;
    }

    wrap.hidden = false;
  }

  function clearShareExport() {
    const share = state.shareModal;
    share.exportSeq++;
    share.lastRawCode = "";
    $("shareCodeOutput").value = "";
    $("shareCodeMeta").textContent = "0 ký tự";
    $("sharePrivacyBadge").textContent = "";
    $("sharePlanSummary").textContent = "";
    $("btnCopyShareCode").disabled = true;
    $("btnCopyShareLink").disabled = true;
  }

  function notifyShareDialogClosed() {
    state.shareModal.dialogOpen = false;
    state.shareModal.decodeSeq++;
    clearShareExport();
  }

  function notifyShareSourceChanged() {
    if (state.shareModal.dialogOpen && state.shareModal.tab === "export") refreshShareExportCode();
  }

  async function runShareDecode() {
    const inp = $("inpShareCode");
    const errEl = $("shareDecodeError");
    const recoveryEl = $("shareDecodeRecovery");
    const wrap = $("shareDecodedWrap");
    if (!inp) return;
    const reqSeq = (state.shareModal.decodeSeq = (state.shareModal.decodeSeq || 0) + 1);
    if (errEl) {
      errEl.hidden = true;
      errEl.textContent = "";
    }
    if (recoveryEl) recoveryEl.hidden = true;
    try {
      const decoded = await decodeShareScheduleCode(inp.value);
      if (reqSeq !== state.shareModal.decodeSeq) return;
      const courses = Array.isArray(decoded.courses) ? decoded.courses : [];
      const slotlessCount = courses.filter(
        (c) => !Array.isArray(c?.slots) || c.slots.length === 0
      ).length;
      const hasGridItems =
        courses.some((c) => Array.isArray(c?.slots) && c.slots.length > 0) ||
        (Array.isArray(decoded.blocks) && decoded.blocks.length > 0);
      state.shareModal.decoded = decoded;
      state.shareModal.selectedCodes = new Set(
        courses
          .filter((c) => Array.isArray(c?.slots) && c.slots.length > 0)
          .map((c) => String(c?.code || "").trim().toUpperCase())
          .filter((code) =>
            typeof isValidCourseCode === "function"
              ? isValidCourseCode(code)
              : /^[A-Z]{2}\d{3}[A-Z0-9]$/.test(code)
          )
      );
      state.shareModal.focusedCode = "";
      state.shareModal.viewMode = hasGridItems ? "grid" : "list";
      state.shareModal.previewVisible = true;
      renderDecodedShareView(decoded);
      if (slotlessCount > 0) {
        showToast(
          `${slotlessCount} môn chưa có khung tiết cố định — xem hoặc chọn ở tab Danh sách.`,
          "info"
        );
      }
      sfx()?.playPop("in");
    } catch (err) {
      if (reqSeq !== state.shareModal.decodeSeq) return;
      state.shareModal.decoded = null;
      state.shareModal.selectedCodes = new Set();
      state.shareModal.focusedCode = "";
      if (wrap) wrap.hidden = true;
      const reason = String(err?.message || "Mã chia sẻ bị hỏng hoặc thiếu ký tự.").trim();
      if (errEl) {
        errEl.textContent = `${reason} Kiểm tra lại đoạn mã đã sao chép hoặc bấm "Xóa mã chia sẻ lỗi" để dọn ô nhập và đường dẫn.`;
        errEl.hidden = false;
      }
      if (recoveryEl) recoveryEl.hidden = false;
      sfx()?.playError();
    }
  }

  async function refreshShareExportCode() {
    clearShareExport();
    const share = state.shareModal;
    const revision = share.exportSeq;
    const plan = getSelectedPlan();
    const emptyBox = $("shareExportEmpty");
    const exportBody = $("shareExportBody");
    if (!plan || !state.hasWorkspace) {
      if (emptyBox) emptyBox.hidden = false;
      if (exportBody) exportBody.hidden = true;
      return;
    }
    if (emptyBox) emptyBox.hidden = true;
    if (exportBody) exportBody.hidden = false;

    const allBlocks = state.customBlocks || [];
    const customBlocks = allBlocks.filter((b) => b && b.kind !== "busy");
    const busyBlocks = allBlocks.filter((b) => b && b.kind === "busy");

    const chkCustom = $("shareIncludeCustom");
    const chkBusy = $("shareIncludeBusy");
    if ($("shareCustomCount")) $("shareCustomCount").textContent = String(customBlocks.length);
    if ($("shareBusyCount")) $("shareBusyCount").textContent = String(busyBlocks.length);
    if (chkCustom) {
      chkCustom.disabled = customBlocks.length === 0;
      if (customBlocks.length === 0) chkCustom.checked = false;
    }
    if (chkBusy) {
      chkBusy.disabled = busyBlocks.length === 0;
      if (busyBlocks.length === 0) chkBusy.checked = false;
    }

    const includeCustom = Boolean(chkCustom?.checked && customBlocks.length > 0);
    const includeBusy = Boolean(chkBusy?.checked && busyBlocks.length > 0);

    $("shareCodeMeta").textContent = "Đang tạo mã…";
    let res;
    try {
      res = await encodeShareScheduleCode(plan, { includeCustom, includeBusy });
    } catch {
      if (revision === share.exportSeq) $("shareCodeMeta").textContent = "Không tạo được mã. Hãy thử lại.";
      return;
    }
    if (revision !== share.exportSeq) return;
    share.lastRawCode = res.code;
    $("btnCopyShareCode").disabled = false;
    $("btnCopyShareLink").disabled = false;

    const dotCode = String(
      state.workspaceMeta?.dot_dk_name || state.workspaceMeta?.term || state.activeTerm || ""
    ).trim();
    if ($("sharePlanSummary")) {
      const varIdx = Number(plan.variant_index || 1);
      const varTotal = Math.max(1, Number(plan.variant_total || plan.variant_count || 1));
      const varSuffix = plan.repair ? " (Nhóm đã chỉnh)" : varIdx > 1 && varTotal > 1 ? ` (Cách ${varIdx}/${varTotal})` : "";
      const parts = [
        `Phương án #${Number(plan.rank || 1)}${varSuffix}`,
        `${Number(plan.total_credits || 0)} TC`,
        `${res.courseCount} môn`,
        dotCode,
      ].filter(Boolean);
      $("sharePlanSummary").textContent = parts.join(" · ");
    }

    const privacyEl = $("sharePrivacyBadge");
    if (privacyEl) {
      if (res.blockCount > 0) {
        privacyEl.className = "share-privacy-pill is-shared-private";
        privacyEl.textContent = `Đang kèm ${res.blockCount} khối riêng tư trong mã`;
      } else {
        privacyEl.className = "share-privacy-pill is-private";
        privacyEl.textContent = "Không kèm lịch riêng & thông tin cá nhân";
      }
    }

    if ($("shareCodeOutput")) {
      $("shareCodeOutput").value = res.code;
    }
    if ($("shareCodeMeta")) {
      $("shareCodeMeta").textContent = `${res.code.length} ký tự`;
    }
  }

  function setShareModalTab(tab) {
    const nextTab = tab === "import" ? "import" : "export";
    state.shareModal.tab = nextTab;
    const isExport = nextTab === "export";
    $("shareTabBtnExport")?.classList.toggle("is-active", isExport);
    $("shareTabBtnExport")?.setAttribute("aria-selected", String(isExport));
    $("shareTabBtnImport")?.classList.toggle("is-active", !isExport);
    $("shareTabBtnImport")?.setAttribute("aria-selected", String(!isExport));
    if ($("shareTabExport")) $("shareTabExport").hidden = !isExport;
    if ($("shareTabImport")) $("shareTabImport").hidden = isExport;
    if (isExport) {
      refreshShareExportCode();
    } else {
      clearShareExport();
    }
  }

  function openShareModal(initialTab = "export", { prefillCode = "", autoDecode = false, fromHash = false, triggerEl = null } = {}) {
    const modal = $("shareScheduleModal");
    if (!modal) return;
    state.shareModal.dialogOpen = true;
    state.shareModal.openedFromHash = Boolean(fromHash);
    // Privacy default: ALWAYS reset opt-in toggles to OFF every time modal opens!
    if ($("shareIncludeCustom")) $("shareIncludeCustom").checked = false;
    if ($("shareIncludeBusy")) $("shareIncludeBusy").checked = false;

    const targetTab = initialTab === "import" || !state.hasWorkspace ? "import" : "export";
    setShareModalTab(targetTab);

    if (prefillCode && $("inpShareCode")) {
      $("inpShareCode").value = prefillCode;
    }
    if ($("shareDecodeError")) {
      $("shareDecodeError").hidden = true;
      $("shareDecodeError").textContent = "";
    }
    if ($("shareDecodeRecovery")) {
      $("shareDecodeRecovery").hidden = true;
    }

    const focusTarget = targetTab === "import" ? $("inpShareCode") : $("shareCodeOutput");
    syncTampermonkeyInstallBadge();
    openModal(modal, triggerEl, focusTarget);

    if (autoDecode && prefillCode) {
      runShareDecode();
    } else if (state.shareModal.decoded) {
      renderDecodedShareView(state.shareModal.decoded);
    }
  }

  function mergeDecodedBlocksOptIn(decoded) {
    if (!$("shareImportBlocks")?.checked || !decoded?.blocks?.length) return 0;
    const blockDedupKey = (b) => {
      const ws = typeof normalizeSlotWeekList === "function" ? normalizeSlotWeekList(b) : [];
      return `${Number(b.day)}:${Number(b.start_period)}:${Number(b.end_period)}:${String(b.title || "").trim().toLowerCase()}:${ws.join(",")}`;
    };
    const existingKeys = new Set((state.customBlocks || []).map(blockDedupKey));
    const additions = [];
    for (const raw of decoded.blocks) {
      const key = blockDedupKey(raw);
      if (existingKeys.has(key)) continue;
      const sanitized = sanitizeCustomBlock({
        ...raw,
        id: generateCustomBlockId(),
        note: "",
        include_in_calendar: raw.kind !== "busy",
      });
      if (!sanitized) continue;
      additions.push(sanitized);
      existingKeys.add(key);
    }
    if (!additions.length) return 0;
    if (!canAddCustomBlocks(additions.length)) return null;
    state.customBlocks.push(...additions);
    saveCustomBlocks();
    return additions.length;
  }

  function slotsOverlapRanges(slotsA, slotsB) {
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
    for (const a of slotsA || []) {
      for (const b of slotsB || []) {
        if (
          Number(a.day) === Number(b.day) &&
          Number(a.start) <= Number(b.end) &&
          Number(a.end) >= Number(b.start) &&
          shareWeek(a, b)
        ) {
          return true;
        }
      }
    }
    return false;
  }

  function applyFriendMatchFromDecoded() {
    const decoded = state.shareModal.decoded;
    if (!decoded || !state.hasWorkspace || !decoded.courses.length) return;

    const blocksAdded = mergeDecodedBlocksOptIn(decoded);
    if (blocksAdded === null) return;
    state.friendTargets = decoded.courses.slice(0, 25).map((c) => ({
      code: c.code,
      group: c.group || "",
    }));
    state.friendMatchMode = "balanced";
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    clearShareHashFromUrl();
    state.shareModal.openedFromHash = false;
    closeModal($("shareScheduleModal"), false);
    resetVariantState();
    renderFriendMatchBar(getSelectedPlan());
    sfx()?.playSuccess();
    const blkMsg = blocksAdded > 0 ? ` (+${blocksAdded} khối lịch riêng)` : "";
    showToast(`Đã bật ghép lịch bạn bè (${state.friendTargets.length} môn${blkMsg}) — đang tìm phương án khớp nhất!`);
    runSolve();
  }

  function applyFriendPinFromDecoded() {
    const decoded = state.shareModal.decoded;
    if (!decoded || !state.hasWorkspace || !decoded.courses.length) return;
    const blocksAdded = mergeDecodedBlocksOptIn(decoded);
    if (blocksAdded === null) return;
    const compat = classifySharedCourses(decoded);

    const occupiedByCode = new Map();
    // Track existing locked groups by course code so friend's section for the same course
    // replaces our own old lock instead of self-clashing (and frees old slots for later courses).
    for (const [rawCode, grp] of Object.entries(state.lockedGroups || {})) {
      const normCode = String(rawCode || "").trim().toUpperCase();
      if (!normCode) continue;
      const secs = state.result?.course_sections?.[normCode] || state.result?.course_sections?.[rawCode] || [];
      const found = secs.find((s) =>
      typeof sectionMatchesGroup === "function"
        ? sectionMatchesGroup(s, grp)
        : normalizeGroupKey(s?.group) === normalizeGroupKey(grp)
    );
      if (Array.isArray(found?.slots) && found.slots.length) {
        occupiedByCode.set(normCode, found.slots);
      }
    }

    const ordered = [
      ...compat.items.filter((i) => i.status === "exact"),
      ...compat.items.filter((i) => i.status === "course"),
    ];

    let pinnedExact = 0;
    let pinnedCourse = 0;
    let skippedClash = 0;
    const touchedFriendCodes = [];

    for (const item of ordered) {
      const code = String(item.course.code || "").trim().toUpperCase();
      if (!code) continue;
      if (item.status === "exact" && item.matchedSection) {
        const secSlots = Array.isArray(item.matchedSection.slots) ? item.matchedSection.slots : [];
        const otherOccupied = [];
        for (const [occCode, slots] of occupiedByCode.entries()) {
          if (occCode !== code) otherOccupied.push(...slots);
        }
        if (slotsOverlapRanges(secSlots, otherOccupied)) {
          skippedClash += 1;
          continue;
        }
        state.lockedGroups[code] = item.matchedSection.group;
        state.excludedCodes.delete(code);
        if (!item.isD1) state.pinnedCodes.add(code);
        occupiedByCode.set(code, secSlots);
        touchedFriendCodes.push(code);
        pinnedExact += 1;
      } else if (item.status === "course") {
        state.excludedCodes.delete(code);
        if (!item.isD1) {
          state.pinnedCodes.add(code);
          touchedFriendCodes.push(code);
          pinnedCourse += 1;
        }
      }
    }

    if (touchedFriendCodes.length > 0 || blocksAdded > 0) {
      captureEditStabilityAnchor({ excludeCodes: touchedFriendCodes });
    }
    clearShareHashFromUrl();
    state.shareModal.openedFromHash = false;
    closeModal($("shareScheduleModal"), false);
    resetVariantState();
    renderPinChips();
    sfx()?.playSuccess();

    const parts = [];
    if (pinnedExact) parts.push(`${pinnedExact} môn chung nhóm`);
    if (pinnedCourse) parts.push(`${pinnedCourse} môn cùng mã`);
    if (skippedClash) parts.push(`bỏ qua ${skippedClash} môn trùng giờ`);
    if (blocksAdded) parts.push(`+${blocksAdded} khối`);
    showToast(
      parts.length
        ? `Đã ghim ${parts.join(", ")} — đang xếp lại lịch!`
        : "Không có môn hợp lệ nào mới được ghim."
    );
    runSolve();
  }

  // Share Modal & Friend-Match Event Bindings
  $("btnShareSchedule")?.addEventListener("click", (e) => {
    openShareModal("export", { triggerEl: e.currentTarget });
  });

  $("btnShareScheduleMobile")?.addEventListener("click", (e) => {
    openShareModal("export", { triggerEl: e.currentTarget });
  });

  $("btnOpenShareFromAuth")?.addEventListener("click", (e) => {
    openShareModal("import", { triggerEl: e.currentTarget });
  });

  $("btnCloseShareModal")?.addEventListener("click", () => {
    closeModal($("shareScheduleModal"), true);
  });

  $("shareScheduleModal")?.addEventListener("click", (e) => {
    if (e.target === $("shareScheduleModal")) {
      closeModal($("shareScheduleModal"), true);
    }
  });

  $("shareTabBtnExport")?.addEventListener("click", () => setShareModalTab("export"));
  $("shareTabBtnImport")?.addEventListener("click", () => setShareModalTab("import"));
  $("btnShareGoImport")?.addEventListener("click", () => setShareModalTab("import"));

  $("shareIncludeCustom")?.addEventListener("change", () => refreshShareExportCode());
  $("shareIncludeBusy")?.addEventListener("change", () => refreshShareExportCode());

  $("shareCodeOutput")?.addEventListener("click", (e) => {
    e.currentTarget.select();
  });

  $("btnCopyShareCode")?.addEventListener("click", async () => {
    const code = state.shareModal.lastRawCode;
    if (!code) return;
    const ok = await copyTextToClipboard(code);
    if (ok) {
      sfx()?.playSuccess();
      showToast("Đã copy mã chia sẻ lịch!");
    } else {
      showToast("Không thể copy tự động — hãy chọn và nhấn Ctrl+C.", "warn");
    }
  });

  $("btnCopyShareLink")?.addEventListener("click", async () => {
    const code = state.shareModal.lastRawCode;
    if (!code) return;
    const link = `${window.location.origin}${window.location.pathname}#share=${code}`;
    const ok = await copyTextToClipboard(link);
    if (ok) {
      sfx()?.playSuccess();
      showToast("Đã copy link chia sẻ (#share=...)!");
    } else {
      showToast("Không thể copy link tự động — hãy copy mã lịch.", "warn");
    }
  });

  $("btnDecodeShareCode")?.addEventListener("click", () => runShareDecode());
  $("btnClearCorruptShare")?.addEventListener("click", () => {
    clearShareHashFromUrl();
    if ($("inpShareCode")) $("inpShareCode").value = "";
    state.shareModal.decoded = null;
    state.shareModal.selectedCodes = new Set();
    state.shareModal.focusedCode = "";
    state.shareModal.openedFromHash = false;
    if ($("shareDecodeError")) {
      $("shareDecodeError").hidden = true;
      $("shareDecodeError").textContent = "";
    }
    if ($("shareDecodeRecovery")) $("shareDecodeRecovery").hidden = true;
    if ($("shareDecodedWrap")) $("shareDecodedWrap").hidden = true;
    $("inpShareCode")?.focus();
    sfx()?.playPop("out");
    showToast("Đã xóa mã chia sẻ lỗi khỏi ô nhập và đường dẫn.");
    announceStatus("Đã xóa mã chia sẻ lỗi khỏi ô nhập và đường dẫn.");
  });
  $("inpShareCode")?.addEventListener("paste", () => {
    setTimeout(() => runShareDecode(), 0);
  });

  function toggleShareCourseSelection(code) {
    const normCode = String(code || "").trim().toUpperCase();
    const decoded = state.shareModal.decoded;
    if (!decoded || !isValidCourseCode(normCode)) return;
    if (state.shareModal.selectedCodes.has(normCode)) {
      state.shareModal.selectedCodes.delete(normCode);
    } else {
      state.shareModal.selectedCodes.add(normCode);
    }
    renderDecodedShareView(decoded);
  }

  $("shareViewSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-share-view]");
    if (!btn) return;
    const nextView = btn.dataset.shareView === "list" ? "list" : "grid";
    if (state.shareModal.viewMode === nextView) return;
    state.shareModal.viewMode = nextView;
    state.shareModal.previewVisible = nextView === "grid";
    syncShareViewModeUi();
    sfx()?.playTap();
  });

  $("sharePreviewGrid")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-share-card-code]");
    if (!card || !state.shareModal.decoded) return;
    const code = String(card.dataset.shareCardCode || "").trim().toUpperCase();
    if (!code) return;
    state.shareModal.focusedCode = state.shareModal.focusedCode === code ? "" : code;
    renderDecodedShareView(state.shareModal.decoded);
    sfx()?.playTap();
  });

  $("sharePreviewDetail")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-share-toggle-code]");
    if (!btn) return;
    toggleShareCourseSelection(btn.dataset.shareToggleCode);
    sfx()?.playTap();
  });

  $("shareCourseList")?.addEventListener("change", (e) => {
    const chk = e.target.closest("[data-share-pick-code]");
    if (!chk || !state.shareModal.decoded) return;
    const code = String(chk.dataset.sharePickCode || "").trim().toUpperCase();
    if (!code) return;
    if (chk.checked) {
      state.shareModal.selectedCodes.add(code);
    } else {
      state.shareModal.selectedCodes.delete(code);
    }
    renderDecodedShareView(state.shareModal.decoded);
    sfx()?.playTap();
  });

  $("btnShareToggleAllCourses")?.addEventListener("click", () => {
    const decoded = state.shareModal.decoded;
    if (!decoded) return;
    const validCodes = (decoded.courses || [])
      .map((c) => String(c?.code || "").trim().toUpperCase())
      .filter((code) => isValidCourseCode(code));
    const allSelected = validCodes.length > 0 && validCodes.every((c) => state.shareModal.selectedCodes.has(c));
    state.shareModal.selectedCodes = allSelected ? new Set() : new Set(validCodes);
    renderDecodedShareView(decoded);
    sfx()?.playTap();
  });

  $("btnShareLaunchMybkTm")?.addEventListener("click", () => {
    const decoded = state.shareModal.decoded;
    const payload = buildTampermonkeyPayloadFromShare(decoded, state.shareModal.selectedCodes);
    if (!payload || !payload.targets.length) {
      showToast("Hãy chọn ít nhất 1 môn hợp lệ để gửi sang Tampermonkey.", "error");
      return;
    }
    pushPayloadToTampermonkey(payload);
    const hashB64 = encodePayloadToBase64Url(payload);
    const targetUrl = hashB64 ? `${MYBK_DKMH_URL}#bkplan=${hashB64}` : MYBK_DKMH_URL;
    window.open(targetUrl, "_blank", "noopener,noreferrer");
    sfx()?.playSuccess();
    const installedVer = detectInstalledTampermonkeyVersion();
    showToast(
      installedVer
        ? `Đã đẩy ${payload.targets.length} môn từ mã chia sẻ sang Tampermonkey & mở MyBK ĐKMH!`
        : `Đã mở MyBK ĐKMH kèm cấu hình ${payload.targets.length} môn — bấm "Cài trợ lý" để tự tô sáng!`
    );
  });

  $("btnShareCopyTmJson")?.addEventListener("click", async () => {
    const decoded = state.shareModal.decoded;
    const payload = buildTampermonkeyPayloadFromShare(decoded, state.shareModal.selectedCodes);
    if (!payload || !payload.targets.length) {
      showToast("Hãy chọn ít nhất 1 môn hợp lệ để copy cấu hình Tampermonkey.", "error");
      return;
    }
    const jsonText = JSON.stringify(payload, null, 2);
    const copied = await copyTextToClipboard(jsonText);
    if (copied) {
      sfx()?.playPop("in");
      showToast(
        `Đã copy JSON cấu hình Tampermonkey (${payload.targets.length} môn) — dán vào hộp BK Plan trên MyBK ĐKMH.`
      );
    } else {
      showToast("Trình duyệt chặn tự động copy — hãy cấp quyền clipboard rồi thử lại.", "error");
    }
  });

  $("btnShareInstallTmExt")?.addEventListener("click", handleInstallTmExtensionClick);
  $("btnShareInstallTmScript")?.addEventListener("click", handleInstallTmClick);
  $("btnShareDownloadTmScript")?.addEventListener("click", () => {
    sfx()?.playSuccess();
    showToast("Đang tải bkplan-dkmh-highlighter.user.js (chỉ đọc 100%)");
  });

  $("btnApplyFriendMatch")?.addEventListener("click", () => applyFriendMatchFromDecoded());
  $("btnApplyFriendPin")?.addEventListener("click", () => applyFriendPinFromDecoded());

  $("friendMatchModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-fm-mode]");
    if (!btn) return;
    const nextMode = btn.dataset.fmMode;
    if (!["important_first", "balanced", "max_match"].includes(nextMode)) return;
    if (state.friendMatchMode === nextMode) return;
    state.friendMatchMode = nextMode;
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    renderFriendMatchBar(getSelectedPlan());
    resetVariantState();
    sfx()?.playTap();
    runSolve();
  });

  $("btnFriendMatchChange")?.addEventListener("click", (e) => {
    openShareModal("import", { triggerEl: e.currentTarget });
  });

  $("btnFriendMatchClear")?.addEventListener("click", () => {
    state.friendTargets = [];
    state.friendMatchMode = "off";
    clearEditStabilityAnchor();
    state.selectedRank = 1;
    renderFriendMatchBar(null);
    resetVariantState();
    sfx()?.playPop("out");
    showToast("Đã tắt chế độ ghép lịch bạn bè — đang xếp lại lịch gốc.");
    runSolve();
  });

