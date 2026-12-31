  /* ========================================================================
     GPA Calculator & Retake Strategy Studio (HCMUT Official Scale)
     ======================================================================== */

  const GPA_TARGET_LETTERS = ["F", "D", "D+", "C", "C+", "B", "B+", "A", "A+"];
  const GPA_AUTO_STEPS = ["D", "D+", "C", "C+", "B", "B+", "A"];
  const GPA_RETAKE_LETTERS = ["B", "B+", "A", "A+"];

  function gradeRow(letter) {
    return getGpaScale().find((row) => row.letter === letter);
  }

  const GPA_WEIGHT_PRESETS = {
    "20/30/50": [
      { name: "BTL / Bài tập", weight: 20 },
      { name: "Giữa kỳ", weight: 30 },
      { name: "Cuối kỳ", weight: 50 },
    ],
    "10/20/20/50": [
      { name: "Chuyên cần / Quiz", weight: 10 },
      { name: "Bài tập / Lab", weight: 20 },
      { name: "Giữa kỳ", weight: 20 },
      { name: "Cuối kỳ", weight: 50 },
    ],
    "30/70": [
      { name: "Quá trình / GK", weight: 30 },
      { name: "Cuối kỳ", weight: 70 },
    ],
  };

  function roundHalfUp1(x) {
    return Math.floor(x * 10 + 0.5 + 1e-9) / 10;
  }

  function getGpaScale() {
    const raw = state.result?.gpa_summary?.scale;
    return Array.isArray(raw) ? raw : [];
  }

  function scoreToHcmutGrade(score10) {
    const rounded = roundHalfUp1(Math.max(0, Math.min(10, Number(score10) || 0)));
    const scale = getGpaScale();
    for (const row of scale) {
      if (rounded >= Number(row.min_score) - 1e-9) {
        return {
          letter: row.letter,
          gpa4: Number(row.gpa4),
          label: row.label || "",
          rounded,
        };
      }
    }
    return { letter: "F", gpa4: 0.0, label: "Không đạt", rounded };
  }

  function classifyGpa4(g4) {
    // Round to 2 decimal places before comparing tier thresholds so displayed 3.20 always maps to Giỏi.
    const val = Math.round((Number(g4) || 0) * 100) / 100;
    if (val >= 3.6 - 1e-9) {
      return { label: "Xuất sắc", rank: 4, nextLabel: null, nextThreshold: null };
    }
    if (val >= 3.2 - 1e-9) {
      return { label: "Giỏi", rank: 3, nextLabel: "Xuất sắc", nextThreshold: 3.6 };
    }
    if (val >= 2.5 - 1e-9) {
      return { label: "Khá", rank: 2, nextLabel: "Giỏi", nextThreshold: 3.2 };
    }
    if (val >= 2.0 - 1e-9) {
      return { label: "Trung bình", rank: 1, nextLabel: "Khá", nextThreshold: 2.5 };
    }
    return { label: "Yếu / Cảnh báo", rank: 0, nextLabel: "Trung bình", nextThreshold: 2.0 };
  }

  function gpaClassPillTone(label) {
    if (label === "Xuất sắc" || label === "Giỏi") return "pill-emerald";
    if (label === "Khá") return "pill-blue";
    if (label === "Trung bình") return "pill-amber";
    return "pill-crimson";
  }

  function formatWeightNum(val) {
    const n = Math.round((Number(val) || 0) * 100) / 100;
    return Number.isInteger(n) ? String(n) : String(n);
  }

  function nextGpaUid(prefix = "g") {
    state.gpa.nextId += 1;
    return `${prefix}_${state.gpa.nextId}`;
  }

  const GPA_NON_GPA_PREFIXES = ["PE", "MI", "SA", "SK", "ENG_", "JPN_", "FRA_", "CNTT", "MOS"];
  const GPA_NON_GPA_CATEGORIES = new Set(["pe", "defense", "grad_condition"]);
  const GPA_CNTN_D3_RE = /^[A-Z]{2}\d{3}[A-Z]$/;
  const GPA_NON_GPA_EXACT_CODES = new Set([
    "LA0017",
    "LA0019",
    "SP1041",
    "SP1043",
    "SP1013",
    "SP1015",
    "SP1017",
    "SP1019",
    "SP1021",
    "SP1023",
    "SP1025",
    "SP1027",
    "SP1045",
    "LA1045",
    "LA1047",
    "LA2017",
    "LA2019",
    "LA3025",
    "LA3027",
    "LA4007",
    "LA4009",
    "LA1049",
    "LA1051",
    "LA1053",
    "LA1055",
    "LA2021",
    "LA2023",
    "LA2025",
    "LA2027",
    "LA3029",
    "LA3031",
    "LA3033",
    "LA3035",
    "LA4011",
    "LA4013",
    "LA4015",
    "LA4017",
    "LA1021",
    "LA1023",
    "LA2005",
    "LA2007",
    "LA2009",
    "LA3013",
    "LA1025",
    "LA2011",
    "LA2013",
    "LA3017",
  ]);

  function isNonGpaCourseClient(course) {
    if (!course || typeof course !== "object") return true;
    const rawCredits = Number(course.credits);
    if (!Number.isFinite(rawCredits) || rawCredits <= 0) return true;
    if (course.counted_in_gpa === false) return true;
    const st = String(course.gpa_status || "").toLowerCase();
    if (st === "exempt" || st === "non_gpa") return true;
    const cat = String(course.category || course.canonical_category || "").toLowerCase();
    if (GPA_NON_GPA_CATEGORIES.has(cat)) return true;
    const code = String(course.code || "").trim().toUpperCase();
    if (
      code &&
      (GPA_NON_GPA_PREFIXES.some((p) => code.startsWith(p)) ||
        GPA_CNTN_D3_RE.test(code) ||
        GPA_NON_GPA_EXACT_CODES.has(code))
    ) {
      return true;
    }
    return false;
  }

  function hashShortHex(str) {
    let h = 0x811c9dc5;
    const s = String(str ?? "");
    for (let i = 0; i < s.length; i += 1) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 0x01000193);
    }
    return (h >>> 0).toString(16).padStart(8, "0");
  }

  function resolveGpaProgramContext(summary) {
    const raw = summary?.program_context;
    const meta = state.workspaceMeta || {};
    const ch = state.result?.curriculum_health || {};
    const pd = state.result?.student_profile?.program_detection || {};
    const totalReq = Number(
      raw?.total_credits_required ??
        ch.total_credits_required ??
        ch.total_required ??
        meta.total_credits_required ??
        0
    );
    return {
      program_id: String(raw?.program_id || pd.program_id || meta.program_id || "").trim(),
      program_code: String(raw?.program_code || meta.program_code || "").trim(),
      major: String(raw?.major || pd.major || ch.major || meta.program_name || "").trim(),
      faculty: String(raw?.faculty || pd.faculty || ch.faculty || meta.faculty_name || "").trim(),
      cohort: String(raw?.cohort || pd.cohort || ch.cohort || "").trim(),
      cohort_year:
        raw?.cohort_year != null
          ? Number(raw.cohort_year)
          : pd.cohort_year != null
            ? Number(pd.cohort_year)
            : meta.cohort_year != null
              ? Number(meta.cohort_year)
              : null,
      applicable_label: String(raw?.applicable_label || pd.applicable_label || "").trim(),
      confidence_pct:
        raw?.confidence_pct != null
          ? Number(raw.confidence_pct)
          : pd.confidence_pct != null
            ? Number(pd.confidence_pct)
            : null,
      match_source: String(raw?.match_source || pd.reason || "").trim(),
      is_manual_override: Boolean(raw?.is_manual_override ?? meta.manual_program_override),
      total_credits_required: Number.isFinite(totalReq) && totalReq > 0 ? totalReq : 0,
      total_credits_source: String(raw?.total_credits_source || ch.total_credits_source || "").trim(),
    };
  }

  function resolveGpaCreditReconciliation(summary, progCtx = null) {
    const raw = summary?.credit_reconciliation;
    const ctx = progCtx || resolveGpaProgramContext(summary);
    const cur = summary?.current || {};
    const ch = state.result?.curriculum_health || {};
    const st = state.result?.standing || {};
    const graded = Array.isArray(summary?.graded_courses) ? summary.graded_courses : [];

    const totalReq = Number(
      raw?.total_required ?? ctx.total_credits_required ?? ch.total_required ?? ch.total_credits_required ?? 0
    );
    const earnedTctl = Number(
      raw?.earned_tctl ?? cur.earned_credits ?? ch.total_earned ?? ch.earned_credits ?? st.earned_credits ?? 0
    );
    const gpaCredits = Number(raw?.gpa_credits ?? cur.gpa_credits ?? 0);
    const exemptCredits = Number(raw?.exempt_credits ?? cur.exempt_credits ?? 0);
    const failedGpaCredits = Number(
      raw?.failed_gpa_credits ??
        cur.failed_gpa_credits ??
        graded.reduce(
          (acc, g) =>
            acc +
            (String(g.letter || "").toUpperCase() === "F" && g.counted_in_gpa
              ? Math.max(0, Number(g.credits) || 0)
              : 0),
          0
        )
    );
    const nonGpaExcluded = Number(
      raw?.non_gpa_excluded_credits ??
        graded.reduce((acc, g) => {
          const lt = String(g.letter || "").toUpperCase();
          if (lt === "MT" || lt === "DT") return acc;
          return acc + (g.counted_in_gpa === false ? Math.max(0, Number(g.credits) || 0) : 0);
        }, 0)
    );
    const outsideCtdt = Number(
      raw?.outside_ctdt_credits ??
        graded.reduce((acc, g) => acc + (g.in_ctdt === false ? Math.max(0, Number(g.credits) || 0) : 0), 0)
    );
    const outsideCtdtEarned = Number(raw?.outside_ctdt_earned_credits ?? 0);
    const activeNew = Number(
      raw?.active_new_credits ?? cur.active_new_credits ?? st.active_credits ?? ch.total_active ?? 0
    );
    const activeRetake = Number(
      raw?.active_retake_credits ??
        cur.active_retake_credits ??
        Math.max(0, Number(cur.active_credits ?? 0) - activeNew)
    );
    const plannedNew = Number(raw?.planned_new_credits ?? 0);
    const plannedRetake = Number(raw?.planned_retake_credits ?? 0);
    const remNow =
      raw?.remaining_to_graduate_now != null
        ? Math.max(0, Number(raw.remaining_to_graduate_now))
        : totalReq > 0
          ? Math.max(0, totalReq - earnedTctl)
          : 0;
    const remAfterActive =
      raw?.remaining_after_active != null
        ? Math.max(0, Number(raw.remaining_after_active))
        : totalReq > 0
          ? Math.max(0, totalReq - earnedTctl - activeNew)
          : 0;
    const retakeTotal = Number(
      raw?.retake_total_credits ??
        graded.reduce(
          (acc, g) =>
            acc +
            (Number(g.retake_credits || 0) ||
              (Number(g.attempts || 1) > 1 ? Math.max(0, Number(g.credits) || 0) : 0)),
          0
        )
    );
    const retakeRatioPct =
      raw?.retake_ratio_pct != null
        ? Number(raw.retake_ratio_pct)
        : totalReq > 0
          ? Math.round((retakeTotal / totalReq) * 1000) / 10
          : 0;
    const retakeExceeds5 = Boolean(
      raw?.retake_exceeds_5pct ??
        summary?.graduation_horizon?.retake_honors_downgrade_risk ??
        (totalReq > 0 && retakeRatioPct > 5.0)
    );

    return {
      total_required: totalReq,
      earned_tctl: earnedTctl,
      gpa_credits: gpaCredits,
      exempt_credits: exemptCredits,
      failed_gpa_credits: failedGpaCredits,
      non_gpa_excluded_credits: nonGpaExcluded,
      outside_ctdt_credits: outsideCtdt,
      outside_ctdt_earned_credits: outsideCtdtEarned,
      active_new_credits: activeNew,
      active_retake_credits: activeRetake,
      planned_new_credits: plannedNew,
      planned_retake_credits: plannedRetake,
      remaining_to_graduate_now: remNow,
      remaining_after_active: remAfterActive,
      retake_total_credits: retakeTotal,
      retake_ratio_pct: retakeRatioPct,
      retake_exceeds_5pct: retakeExceeds5,
    };
  }

  function computeGpaDataFingerprint(summary) {
    const cur = summary?.current || {};
    const progCtx = resolveGpaProgramContext(summary);
    const activeSig = (summary?.active_courses || [])
      .map((c) => `${String(c.code || "").toUpperCase()}:${Number(c.credits) || 0}:${c.is_retake ? 1 : 0}`)
      .sort()
      .join(",");
    const gradedSig = (summary?.graded_courses || [])
      .map(
        (g) =>
          `${String(g.code || "").toUpperCase()}:${String(g.letter || "")}:${Number(g.attempts || 1)}:${g.in_ctdt === false ? 0 : 1}`
      )
      .sort()
      .join(",");
    return hashShortHex(
      [
        progCtx.program_id,
        progCtx.total_credits_required,
        progCtx.is_manual_override ? 1 : 0,
        Number(cur.earned_credits ?? 0),
        Number(cur.gpa_credits ?? 0),
        Math.round(Number(cur.total_points_4 ?? 0) * 100),
        cur.mybk_gpa_4 ?? "",
        activeSig,
        gradedSig,
        (summary?.retake_candidates || []).length,
        (summary?.d1_extra_courses || []).length,
        (state.result?.candidates || []).length,
      ].join("|")
    );
  }

  function getGpaStorageKey(summary = null) {
    const meta = state.workspaceMeta || {};
    const sum = summary || getFallbackGpaSummary();
    const progCtx = resolveGpaProgramContext(sum);
    const cur = sum?.current || {};
    const srcMode = String(meta.source_mode || meta.scan_audit?.source_mode || "").toLowerCase();
    const isDemo = Boolean(
      state.isDemoWorkspace || srcMode === "demo" || srcMode.startsWith("catalog_demo:")
    );
    const modeTag = isDemo ? "demo" : "live";
    const prog =
      String(progCtx.program_id || meta.program_id || meta.program_code || meta.program_name || "hcmut")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_|_$/g, "") || "hcmut";
    const cohort =
      String(progCtx.cohort_year ?? meta.cohort_year ?? "0")
        .trim()
        .replace(/[^0-9a-zA-Z]+/g, "") || "0";
    const term =
      String(meta.active_term || meta.dot_dk_name || meta.term || "term")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_|_$/g, "") || "term";
    const activeCodes = (sum?.active_courses || [])
      .map((c) => `${String(c.code || "").toUpperCase()}:${Number(c.credits) || 0}`)
      .sort()
      .join(",");
    const txHash = hashShortHex(
      `${Number(cur.earned_credits ?? 0)}|${Number(cur.gpa_credits ?? 0)}|${Math.round(Number(cur.total_points_4 ?? 0) * 100)}|${activeCodes}`
    );
    return `hcmut_gpa_studio_v1_${modeTag}_${prog}_${cohort}_${term}_${txHash}`;
  }

  function getFallbackGpaSummary() {
    const raw = state.result?.gpa_summary;
    if (raw && raw.current) return raw;
    const st = state.result?.standing || {};
    const g4 = Number(st.gpa_4 ?? 0);
    const hasG10 = st.gpa_10 != null && Number.isFinite(Number(st.gpa_10));
    const g10 = hasG10 ? Number(st.gpa_10) : null;
    const earned = Number(st.earned_credits ?? 0);
    const cls = classifyGpa4(g4);
    return {
      scale: getGpaScale(),
      current: {
        earned_credits: earned,
        gpa_credits: earned,
        exempt_credits: 0,
        active_credits: Number(st.active_credits ?? 0),
        active_new_credits: Number(st.active_credits ?? 0),
        active_retake_credits: 0,
        failed_gpa_credits: 0,
        total_points_4: earned * g4,
        total_points_10: g10 != null ? earned * g10 : null,
        computed_gpa_4: g4,
        computed_gpa_10: g10,
        mybk_gpa_4: st.gpa_4 ?? null,
        mybk_gpa_10: g10,
        classification: cls.label,
        next_tier_label: cls.nextLabel,
        next_tier_gpa4: cls.nextThreshold,
      },
      graded_courses: [],
      retake_candidates: [],
      active_courses: [],
      d1_extra_courses: [],
      planned_courses: [],
    };
  }

  function cloneDefaultComponents(rawComps) {
    const base =
      Array.isArray(rawComps) && rawComps.length
        ? rawComps
        : [
            { name: "BTL / Bài tập", weight: 20, score: null },
            { name: "Giữa kỳ", weight: 30, score: null },
            { name: "Cuối kỳ", weight: 50, score: null },
          ];
    return base.slice(0, 10).map((c, idx) => ({
      id: nextGpaUid("cmp"),
      name: String(c?.name ?? `Thành phần ${idx + 1}`),
      weight: Number.isFinite(Number(c?.weight)) ? Number(c.weight) : 0,
      score:
        c?.score === null || c?.score === undefined || c?.score === ""
          ? null
          : Number.isFinite(Number(c.score))
            ? Number(c.score)
            : null,
    }));
  }

  function allowedRetakeTargets(currentLetter) {
    const curRank = GPA_TARGET_LETTERS.indexOf(String(currentLetter || "F").toUpperCase());
    const opts = GPA_RETAKE_LETTERS.filter((l) => GPA_TARGET_LETTERS.indexOf(l) > curRank);
    return opts.length ? opts : ["A+"];
  }

  function defaultRetakeTarget(currentLetter) {
    const opts = allowedRetakeTargets(currentLetter);
    return opts.includes("A") ? "A" : opts[opts.length - 1];
  }

  function buildDefaultGpaState(summary) {
    const cur = summary?.current || {};
    const curG4Val = Number(cur.computed_gpa_4 ?? 0);
    const defaultTarget =
      cur.next_tier_gpa4 != null && Number.isFinite(Number(cur.next_tier_gpa4))
        ? Number(cur.next_tier_gpa4)
        : curG4Val >= 3.6 - 1e-9
          ? Math.min(4.0, Math.max(3.6, Number(curG4Val.toFixed(2))))
          : 3.2;
    const activeCourses = (summary?.active_courses || [])
      .filter((c) => !isNonGpaCourseClient(c))
      .map((c) => ({
        id: nextGpaUid("crs"),
        code: String(c.code || "").trim().toUpperCase(),
        name: String(c.name || c.code || "Môn học"),
        credits: Math.max(0, Number(c.credits) || 0),
        catalog: String(c.catalog || ""),
        source: c.source || "active",
        is_custom: false,
        is_user_added: false,
        is_retake: Boolean(c.is_retake),
        prior_gpa4: c.prior_gpa4 != null ? Number(c.prior_gpa4) : null,
        prior_score: c.prior_score != null ? Number(c.prior_score) : null,
        included: true,
        targetLetter: "B+",
        manualScore: null,
        components: cloneDefaultComponents(c.default_components),
      }));
    const retakeSelections = {};
    for (const cand of summary?.retake_candidates || []) {
      const code = String(cand.code || "").trim().toUpperCase();
      if (!code) continue;
      retakeSelections[code] = {
        selected: false,
        targetLetter: defaultRetakeTarget(cand.current_letter),
      };
    }
    return {
      calcMode: "components",
      compactCards: false,
      targetCumGpa4: Math.max(0, Math.min(4, defaultTarget)),
      activeCourses,
      retakeSelections,
      showBRetakes: false,
    };
  }

  function saveGpaStateToStorage() {
    if (!state.gpa.initializedKey) return;
    try {
      const payload = {
        calcMode: state.gpa.calcMode,
        compactCards: Boolean(state.gpa.compactCards),
        targetCumGpa4: state.gpa.targetCumGpa4,
        showBRetakes: state.gpa.showBRetakes,
        retakeSelections: state.gpa.retakeSelections,
        activeCourses: state.gpa.activeCourses.map((c) => ({
          code: c.code,
          name: c.name,
          credits: c.credits,
          catalog: c.catalog,
          source: c.source,
          is_custom: c.is_custom,
          is_user_added: c.is_user_added,
          is_retake: c.is_retake,
          prior_gpa4: c.prior_gpa4,
          prior_score: c.prior_score,
          included: c.included,
          targetLetter: c.targetLetter,
          manualScore: c.manualScore,
          components: c.components.map((cm) => ({
            name: cm.name,
            weight: cm.weight,
            score: cm.score,
          })),
        })),
      };
      localStorage.setItem(state.gpa.initializedKey, JSON.stringify(payload));
    } catch {
      // Ignore storage quota/privacy errors.
    }
  }

  function initGpaStateForWorkspace(storageKey, summary, ignoreStorage = false) {
    const def = buildDefaultGpaState(summary);
    let restored = null;
    if (!ignoreStorage) {
      try {
        const raw = localStorage.getItem(storageKey);
        if (raw) restored = JSON.parse(raw);
      } catch {
        restored = null;
      }
    }

    if (restored && typeof restored === "object") {
      if (restored.calcMode === "manual" || restored.calcMode === "components") {
        def.calcMode = restored.calcMode;
      }
      if (typeof restored.compactCards === "boolean") {
        def.compactCards = restored.compactCards;
      }
      if (Number.isFinite(Number(restored.targetCumGpa4))) {
        def.targetCumGpa4 = Math.max(0, Math.min(4, Number(restored.targetCumGpa4)));
      }
      if (typeof restored.showBRetakes === "boolean") {
        def.showBRetakes = restored.showBRetakes;
      }
      if (restored.retakeSelections && typeof restored.retakeSelections === "object") {
        for (const [code, sel] of Object.entries(restored.retakeSelections)) {
          if (def.retakeSelections[code] && sel && typeof sel === "object") {
            const cand = (summary?.retake_candidates || []).find(
              (r) => String(r.code || "").toUpperCase() === code
            );
            const allowed = cand ? allowedRetakeTargets(cand.current_letter) : GPA_RETAKE_LETTERS;
            const tgt = allowed.includes(sel.targetLetter)
              ? sel.targetLetter
              : def.retakeSelections[code].targetLetter;
            def.retakeSelections[code] = {
              selected: Boolean(sel.selected),
              targetLetter: tgt,
            };
          }
        }
      }
      if (Array.isArray(restored.activeCourses)) {
        const validRestored = restored.activeCourses
          .filter((c) => c && typeof c === "object" && Array.isArray(c.components) && c.components.length >= 1)
          .map((c) => ({
            id: nextGpaUid("crs"),
            code: String(c.code || "").trim().toUpperCase(),
            name: String(c.name || c.code || "Môn tùy chỉnh"),
            credits: Math.max(0, Number(c.credits) || 0),
            catalog: String(c.catalog || ""),
            source: String(c.source || "active"),
            is_custom: Boolean(c.is_custom),
            is_user_added: Boolean(c.is_user_added),
            is_retake: Boolean(c.is_retake),
            prior_gpa4: c.prior_gpa4 != null && Number.isFinite(Number(c.prior_gpa4)) ? Number(c.prior_gpa4) : null,
            prior_score: c.prior_score != null && Number.isFinite(Number(c.prior_score)) ? Number(c.prior_score) : null,
            included: c.included !== false,
            targetLetter: GPA_TARGET_LETTERS.includes(c.targetLetter) ? c.targetLetter : "B+",
            manualScore:
              c.manualScore !== null && c.manualScore !== undefined && c.manualScore !== "" && Number.isFinite(Number(c.manualScore))
                ? Number(c.manualScore)
                : null,
            components: cloneDefaultComponents(c.components),
          }));

        // Reconcile restored edits onto fresh backend active_courses without discarding newly scanned courses
        const restoredByCode = new Map();
        const extraRestored = [];
        for (const rc of validRestored) {
          if (rc.code && !rc.is_custom && !restoredByCode.has(rc.code)) {
            restoredByCode.set(rc.code, rc);
          } else {
            extraRestored.push(rc);
          }
        }
        const merged = [];
        const usedCodes = new Set();
        for (const fresh of def.activeCourses) {
          const prev = fresh.code ? restoredByCode.get(fresh.code) : null;
          if (prev) {
            merged.push({
              ...fresh,
              included: prev.included,
              targetLetter: prev.targetLetter,
              manualScore: prev.manualScore,
              components: prev.components,
            });
          } else {
            merged.push(fresh);
          }
          if (fresh.code) usedCodes.add(fresh.code);
        }
        for (const rc of validRestored) {
          if (rc.is_custom) {
            merged.push(rc);
          } else if (rc.is_user_added && rc.code && !usedCodes.has(rc.code) && rc.credits > 0) {
            merged.push(rc);
            usedCodes.add(rc.code);
          }
        }
        def.activeCourses = merged;
      }
    }

    state.gpa.initializedKey = storageKey;
    state.gpa.dataFingerprint = computeGpaDataFingerprint(summary);
    state.gpa.calcMode = def.calcMode;
    state.gpa.compactCards = Boolean(def.compactCards);
    if (state.gpa.expandedCardIds instanceof Set) {
      state.gpa.expandedCardIds.clear();
    } else {
      state.gpa.expandedCardIds = new Set();
    }
    state.gpa.targetCumGpa4 = def.targetCumGpa4;
    state.gpa.activeCourses = def.activeCourses;
    state.gpa.retakeSelections = def.retakeSelections;
    state.gpa.showBRetakes = def.showBRetakes;
  }

  function evaluateGpaCourse(course, calcMode = state.gpa.calcMode) {
    const comps = course.components || [];
    let weightSum = 0;
    let earnedWeighted = 0;
    let blankWeight = 0;
    const blankComps = [];
    let hasInvalidScore = false;

    for (const cm of comps) {
      const w = Number.isFinite(Number(cm.weight)) ? Math.max(0, Number(cm.weight)) : 0;
      weightSum += w;
      const isBlank = cm.score === null || cm.score === undefined || cm.score === "";
      if (isBlank) {
        if (w > 0) {
          blankWeight += w;
          blankComps.push({ name: cm.name || "Thành phần", weight: w });
        }
      } else {
        const sc = Number(cm.score);
        if (!Number.isFinite(sc) || sc < 0 || sc > 10) {
          hasInvalidScore = true;
        } else {
          earnedWeighted += sc * (w / 100);
        }
      }
    }

    const roundedWeightSum = Math.round(weightSum * 100) / 100;

    // 1. Direct manual 10-point score takes immediate precedence in both modes
    const hasManual =
      course.manualScore !== null && course.manualScore !== undefined && course.manualScore !== "";
    if (hasManual) {
      const sc = Number(course.manualScore);
      if (!Number.isFinite(sc) || sc < 0 || sc > 10) {
        return {
          status: "invalid_manual",
          isManual: true,
          isCompleted: false,
          weightSum: roundedWeightSum,
        };
      }
      const final10 = roundHalfUp1(sc);
      const grade = scoreToHcmutGrade(final10);
      return {
        status: "manual",
        isManual: true,
        isCompleted: true,
        weightSum: roundedWeightSum,
        rawManual: sc,
        final10,
        letter: grade.letter,
        gpa4: grade.gpa4,
        label: grade.label,
      };
    }

    // 2. Manual mode with blank manualScore: cleanly use selected letter grade without weight warnings
    if (calcMode === "manual") {
      return {
        status: "manual_blank",
        isManual: true,
        isCompleted: false,
        weightSum: roundedWeightSum,
      };
    }

    // 3. Weighted component mode
    const weightOk = Math.abs(roundedWeightSum - 100) <= 0.01;

    if (!weightOk) {
      return {
        status: "weight_mismatch",
        weightSum: roundedWeightSum,
        isCompleted: false,
      };
    }

    if (hasInvalidScore) {
      return {
        status: "invalid_score",
        weightSum: roundedWeightSum,
        isCompleted: false,
      };
    }

    if (blankComps.length === 0) {
      const final10 = roundHalfUp1(earnedWeighted);
      const grade = scoreToHcmutGrade(final10);
      return {
        status: "completed",
        weightSum: roundedWeightSum,
        isCompleted: true,
        final10,
        letter: grade.letter,
        gpa4: grade.gpa4,
        label: grade.label,
      };
    }

    const remFrac = blankWeight / 100;
    const maxRaw = earnedWeighted + 10.0 * remFrac;
    const maxFinal10 = roundHalfUp1(maxRaw);
    const maxGrade = scoreToHcmutGrade(maxFinal10);

    const calcForLetter = (letter) => {
      const cutoff = gradeRow(letter).min_score;
      if (roundHalfUp1(earnedWeighted) >= cutoff - 1e-9) {
        return { kind: "guaranteed", required: 0, tone: "emerald" };
      }
      const rawTarget = cutoff > 0 ? Math.max(0, cutoff - 0.05) : 0;
      const rawReq = (rawTarget - earnedWeighted) / remFrac;
      if (maxFinal10 < cutoff - 1e-9) {
        return {
          kind: "impossible",
          required: rawReq,
          maxFinal10,
          maxLetter: maxGrade.letter,
          tone: "rose",
        };
      }
      let req = Math.max(0, Math.min(10.0, Math.ceil((rawReq - 1e-9) * 10) / 10));
      if (roundHalfUp1(earnedWeighted + req * remFrac) < cutoff - 1e-9 && req < 10.0) {
        req = Math.min(10.0, Math.round((req + 0.1) * 10) / 10);
      }
      const tone = req <= 7.0 ? "emerald" : req <= 8.5 ? "blue" : "amber";
      return { kind: "needed", required: req, tone };
    };

    return {
      status: "pending",
      weightSum: roundedWeightSum,
      isCompleted: false,
      earnedWeighted,
      blankComps,
      blankWeight: Math.round(blankWeight * 100) / 100,
      maxFinal10,
      maxLetter: maxGrade.letter,
      targetOutcome: calcForLetter(course.targetLetter || "B+"),
      calcForLetter,
    };
  }

  function solveRequiredTermAvgGpa4(fixedPts4, crTotal, targetCum, pendingItems) {
    let pendingCredits = 0;
    for (const item of pendingItems || []) {
      pendingCredits += Number(item?.credits || 0);
    }
    if (pendingCredits <= 0 || crTotal <= 0) {
      const maxRaw = crTotal > 0 ? fixedPts4 / crTotal : 0.0;
      const status = maxRaw >= targetCum - 1e-9 ? "already_met" : "impossible";
      return { required: null, maxAchievable: maxRaw, status };
    }

    let maxPts4 = fixedPts4;
    for (const item of pendingItems) {
      maxPts4 += item.credits * Math.max(0.0, 4.0 - item.floor);
    }
    const maxAchievable = maxPts4 / crTotal;
    const targetPts4 = targetCum * crTotal;
    if (targetPts4 <= fixedPts4 + 1e-9) {
      return { required: 0.0, maxAchievable, status: "already_met" };
    }

    const sorted = [...pendingItems].sort((a, b) => a.floor - b.floor);
    let curX = sorted[0].floor;
    let curPts = fixedPts4;
    let slope = 0;
    let reqRaw = null;
    let idx = 0;
    const nItems = sorted.length;
    while (idx < nItems) {
      const xK = sorted[idx].floor;
      if (xK > curX && slope > 0) {
        const nextPts = curPts + slope * (xK - curX);
        if (targetPts4 <= nextPts + 1e-9) {
          reqRaw = curX + (targetPts4 - curPts) / slope;
          break;
        }
        curPts = nextPts;
      }
      curX = xK;
      while (idx < nItems && sorted[idx].floor <= xK + 1e-12) {
        slope += sorted[idx].credits;
        idx += 1;
      }
    }
    if (reqRaw === null) {
      reqRaw = curX + (targetPts4 - curPts) / slope;
    }

    if (reqRaw <= 1e-9) {
      return { required: 0.0, maxAchievable, status: "already_met" };
    }
    if (reqRaw <= 4.0 + 1e-9) {
      return { required: reqRaw, maxAchievable, status: "feasible" };
    }
    return { required: reqRaw, maxAchievable, status: "impossible" };
  }

  function computeGpaProjection(draft = state.gpa, summary = getFallbackGpaSummary()) {
    const cur = summary.current || {};
    const progCtx =
      typeof resolveGpaProgramContext === "function"
        ? resolveGpaProgramContext(summary)
        : summary?.program_context || { total_credits_required: 0 };
    const recon =
      typeof resolveGpaCreditReconciliation === "function"
        ? resolveGpaCreditReconciliation(summary, progCtx)
        : summary?.credit_reconciliation || {
            total_required: Number(progCtx.total_credits_required || 0),
            failed_gpa_credits: Number(cur.failed_gpa_credits || 0),
            remaining_to_graduate_now: 0,
          };
    const baseGpaCredits = Number(cur.gpa_credits ?? 0);
    const basePoints4 = Number(cur.total_points_4 ?? 0);
    const hasBasePoints10 = cur.total_points_10 != null && Number.isFinite(Number(cur.total_points_10));
    const basePoints10 = hasBasePoints10 ? Number(cur.total_points_10) : null;
    const curGpa4 =
      cur.computed_gpa_4 != null && Number.isFinite(Number(cur.computed_gpa_4))
        ? Number(cur.computed_gpa_4)
        : baseGpaCredits > 0
          ? basePoints4 / baseGpaCredits
          : 0;
    const curGpa10 =
      cur.computed_gpa_10 != null && Number.isFinite(Number(cur.computed_gpa_10))
        ? Number(cur.computed_gpa_10)
        : baseGpaCredits > 0 && basePoints10 != null
          ? basePoints10 / baseGpaCredits
          : null;

    const gradedByCode = new Map();
    for (const gc of summary.graded_courses || []) {
      const code = String(gc.code || "").trim().toUpperCase();
      if (code) gradedByCode.set(code, gc);
    }

    let addedGpaCredits = 0;
    let passingAddedGpaCredits = 0;
    let deltaPoints4 = 0;
    let deltaPoints10 = 0;

    let fixedAddedCredits = 0;
    let fixedDeltaPts4 = 0;
    let pendingNewCredits = 0;
    let pendingTotalCredits = 0;
    const pendingItems = [];

    let activeIncludedCount = 0;
    let activeIncludedCredits = 0;
    let activeFailedRetakeCredits = 0;
    let pendingActiveCount = 0;
    let termCredits = 0;
    let termPoints4 = 0;
    let termPoints10 = 0;
    let termCompletedCount = 0;
    const activeCodeSet = new Set();

    for (const course of draft.activeCourses) {
      if (!course.included) continue;
      const tc = Math.max(0, Number(course.credits) || 0);
      if (tc <= 0) continue;
      activeIncludedCount += 1;
      activeIncludedCredits += tc;
      const code = String(course.code || "").trim().toUpperCase();
      if (code) activeCodeSet.add(code);

      const ev = evaluateGpaCourse(course, draft.calcMode);
      const gradedRec = code ? gradedByCode.get(code) : null;
      const priorLtUp = String(course.prior_letter || gradedRec?.letter || "").toUpperCase();
      const isHardNonGpaFail = ["KD", "KĐ", "CT", "V", "VT"].includes(priorLtUp);
      const isPriorCounted =
        !isHardNonGpaFail &&
        ((course.is_retake && course.prior_gpa4 != null) ||
          Boolean(gradedRec && gradedRec.counted_in_gpa));
      const priorGpa4 =
        course.prior_gpa4 != null
          ? Number(course.prior_gpa4)
          : gradedRec?.gpa4 != null
            ? Number(gradedRec.gpa4)
            : 0;
      const priorScore10 =
        course.prior_score != null
          ? Number(course.prior_score)
          : gradedRec?.score != null
            ? Number(gradedRec.score)
            : 0;
      const isPriorFailed =
        isPriorCounted &&
        (String(gradedRec?.letter || "").toUpperCase() === "F" || priorGpa4 <= 1e-9);

      const target = ev.isCompleted ? null : gradeRow(course.targetLetter || "B+");
      const courseGpa4 = ev.isCompleted ? ev.gpa4 : target.gpa4;
      const courseScore10 = ev.isCompleted ? ev.final10 : target.representative_score;
      const coursePasses = courseGpa4 >= 1.0 - 1e-9;

      termCredits += tc;
      termPoints4 += tc * courseGpa4;
      termPoints10 += tc * courseScore10;
      if (ev.isCompleted) termCompletedCount += 1;

      if (isPriorCounted) {
        if (isPriorFailed && coursePasses) activeFailedRetakeCredits += tc;
        const d4 = tc * Math.max(0, courseGpa4 - priorGpa4);
        const d10 = tc * Math.max(0, courseScore10 - priorScore10);
        deltaPoints4 += d4;
        deltaPoints10 += d10;
        if (ev.isCompleted) {
          fixedDeltaPts4 += d4;
        } else {
          pendingActiveCount += 1;
          pendingTotalCredits += tc;
          pendingItems.push({ credits: tc, floor: Math.max(0, Math.min(4, priorGpa4)) });
        }
      } else {
        addedGpaCredits += tc;
        if (coursePasses) passingAddedGpaCredits += tc;
        deltaPoints4 += tc * courseGpa4;
        deltaPoints10 += tc * courseScore10;
        if (ev.isCompleted) {
          fixedAddedCredits += tc;
          fixedDeltaPts4 += tc * courseGpa4;
        } else {
          pendingActiveCount += 1;
          pendingNewCredits += tc;
          pendingTotalCredits += tc;
          pendingItems.push({ credits: tc, floor: 0 });
        }
      }
    }

    let selectedRetakeCount = 0;
    let selectedFailedRetakeCredits = 0;
    let retakeDeltaPts4 = 0;
    let retakeDeltaPts10 = 0;
    for (const cand of summary.retake_candidates || []) {
      const code = String(cand.code || "").trim().toUpperCase();
      if (!code) continue;
      const sel = draft.retakeSelections[code];
      if (!sel?.selected) continue;
      if (activeCodeSet.has(code)) continue;
      selectedRetakeCount += 1;
      const tc = Math.max(0, Number(cand.credits) || 0);
      if (String(cand.current_letter || "").toUpperCase() === "F") {
        selectedFailedRetakeCredits += tc;
      }
      const tgt = sel.targetLetter || defaultRetakeTarget(cand.current_letter);
      const proj = cand.projections?.[tgt];
      const tgtGpa4 = proj?.gpa4 != null ? Number(proj.gpa4) : gradeRow(tgt).gpa4;
      const tgtScore10 = proj?.score10 != null ? Number(proj.score10) : gradeRow(tgt).representative_score;
      const curG4 = Number(cand.current_gpa4 ?? 0);
      const curS10 = Number(cand.current_score ?? 0);
      const d4 = tc * Math.max(0, tgtGpa4 - curG4);
      const d10 = tc * Math.max(0, tgtScore10 - curS10);
      retakeDeltaPts4 += d4;
      retakeDeltaPts10 += d10;
    }

    deltaPoints4 += retakeDeltaPts4;
    deltaPoints10 += retakeDeltaPts10;
    fixedDeltaPts4 += retakeDeltaPts4;

    const projGpaCredits = baseGpaCredits + addedGpaCredits;
    const projPoints4 = basePoints4 + deltaPoints4;
    const projPoints10 = basePoints10 != null ? basePoints10 + deltaPoints10 : null;
    const projGpa4 = projGpaCredits > 0 ? projPoints4 / projGpaCredits : curGpa4;
    const projGpa10 =
      projGpaCredits > 0 && projPoints10 != null
        ? projPoints10 / projGpaCredits
        : curGpa10;
    const deltaGpa4 = projGpa4 - curGpa4;
    const retakeOnlyDelta4 = projGpaCredits > 0 ? retakeDeltaPts4 / projGpaCredits : 0;

    const targetCum = Math.max(0, Math.min(4, Number(draft.targetCumGpa4) || 0));
    const totalCreditsWithPending = baseGpaCredits + fixedAddedCredits + pendingNewCredits;
    const fixedPts4 = basePoints4 + fixedDeltaPts4;
    const rev = solveRequiredTermAvgGpa4(fixedPts4, totalCreditsWithPending, targetCum, pendingItems);
    const requiredTermAvg = rev.required;
    const maxPossibleGpa4 = totalCreditsWithPending > 0 ? rev.maxAchievable : projGpa4;
    const targetStatus = rev.status;

    // Horizon 2: Graduation target over remaining CTĐT credits
    // Parity with gpa_engine.py: failed_gpa_credits (F) are already in baseGpaCredits with 0 pts,
    // so passing them fills remaining TCTL without increasing the final graduation GPA denominator.
    const gh = summary.graduation_horizon || null;
    const failedGpaCredits = Math.max(
      0,
      Number(recon.failed_gpa_credits ?? cur.failed_gpa_credits ?? 0)
    );
    const studioFailedRetakeCredits = Math.min(
      failedGpaCredits,
      activeFailedRetakeCredits + selectedFailedRetakeCredits
    );
    const baseRemBeforeActive =
      gh?.remaining_gpa_credits_now != null && Number.isFinite(Number(gh.remaining_gpa_credits_now))
        ? Math.max(0, Number(gh.remaining_gpa_credits_now))
        : recon.total_required > 0
          ? Math.max(0, recon.remaining_to_graduate_now)
          : 0;
    const hasGradHorizon = recon.total_required > 0 || baseRemBeforeActive > 0;
    const gradFutureCredits = hasGradHorizon
      ? Math.max(0, baseRemBeforeActive - passingAddedGpaCredits - studioFailedRetakeCredits)
      : 0;
    const unretakenFailedFuture = Math.max(0, failedGpaCredits - studioFailedRetakeCredits);
    const futureNewGpaDenom = Math.max(0, gradFutureCredits - unretakenFailedFuture);
    const gradPendingItems = [
      ...pendingItems,
      ...(gradFutureCredits > 0 ? [{ credits: gradFutureCredits, floor: 0 }] : []),
    ];
    const gradAllRemainingCredits = pendingTotalCredits + gradFutureCredits;
    const gradTotalCredits = totalCreditsWithPending + futureNewGpaDenom;
    const gradRev =
      hasGradHorizon && gradAllRemainingCredits > 0
        ? solveRequiredTermAvgGpa4(fixedPts4, gradTotalCredits, targetCum, gradPendingItems)
        : null;
    const gradAfterActiveDenom = projGpaCredits + futureNewGpaDenom;
    const gradAfterActiveRequired =
      hasGradHorizon && gradFutureCredits > 0
        ? (targetCum * gradAfterActiveDenom - projPoints4) / gradFutureCredits
        : null;
    const gradAfterActiveMax =
      hasGradHorizon && gradFutureCredits > 0 && gradAfterActiveDenom > 0
        ? Math.min(4.0, (projPoints4 + gradFutureCredits * 4.0) / gradAfterActiveDenom)
        : projGpa4;

    const termGpa4 = termCredits > 0 ? termPoints4 / termCredits : null;
    const termGpa10 = termCredits > 0 ? termPoints10 / termCredits : null;
    const termClass = termGpa4 != null ? classifyGpa4(termGpa4) : null;

    const curClass = classifyGpa4(curGpa4);
    const projClass = classifyGpa4(projGpa4);
    const rankUp =
      projClass.rank > curClass.rank
        ? `${cur.classification || curClass.label} → ${projClass.label}`
        : null;

    return {
      summary,
      cur,
      progCtx,
      recon,
      curGpa4,
      curGpa10,
      baseGpaCredits,
      termGpa4,
      termGpa10,
      termCredits,
      termCompletedCount,
      termClass,
      projGpaCredits,
      projPoints4,
      projGpa4,
      projGpa10,
      deltaGpa4,
      curClass,
      projClass,
      rankUp,
      activeIncludedCount,
      activeIncludedCredits,
      pendingActiveCount,
      pendingTotalCredits,
      selectedRetakeCount,
      retakeOnlyDelta4,
      targetCum,
      fixedPts4,
      targetStatus,
      requiredTermAvg,
      maxPossibleGpa4,
      hasGradHorizon,
      gradFutureCredits,
      gradAllRemainingCredits,
      gradRev,
      gradAfterActiveRequired,
      gradAfterActiveMax,
      activeCodeSet,
    };
  }

