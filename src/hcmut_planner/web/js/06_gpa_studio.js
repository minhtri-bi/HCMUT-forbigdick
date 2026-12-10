  /* ========================================================================
     GPA Calculator & Retake Strategy Studio (HCMUT Official Scale)
     ======================================================================== */

  const GPA_DEFAULT_SCALE = [
    { letter: "A+", min_score: 9.5, max_score: 10.0, gpa4: 4.0, label: "Xuất sắc" },
    { letter: "A", min_score: 8.5, max_score: 9.4, gpa4: 4.0, label: "Giỏi" },
    { letter: "B+", min_score: 8.0, max_score: 8.4, gpa4: 3.5, label: "Khá giỏi" },
    { letter: "B", min_score: 7.0, max_score: 7.9, gpa4: 3.0, label: "Khá" },
    { letter: "C+", min_score: 6.5, max_score: 6.9, gpa4: 2.5, label: "TB khá" },
    { letter: "C", min_score: 5.5, max_score: 6.4, gpa4: 2.0, label: "Trung bình" },
    { letter: "D+", min_score: 5.0, max_score: 5.4, gpa4: 1.5, label: "TB yếu" },
    { letter: "D", min_score: 4.0, max_score: 4.9, gpa4: 1.0, label: "Yếu (đạt)" },
    { letter: "F", min_score: 0.0, max_score: 3.9, gpa4: 0.0, label: "Không đạt" },
  ];

  const GPA_TARGET_LETTERS = ["F", "D", "D+", "C", "C+", "B", "B+", "A", "A+"];
  const GPA_AUTO_STEPS = ["D", "D+", "C", "C+", "B", "B+", "A"];
  const GPA_RETAKE_LETTERS = ["B", "B+", "A", "A+"];

  const GPA_CUTOFFS = {
    "A+": 9.5,
    A: 8.5,
    "B+": 8.0,
    B: 7.0,
    "C+": 6.5,
    C: 5.5,
    "D+": 5.0,
    D: 4.0,
    F: 0.0,
  };

  const GPA_LETTER_4 = {
    "A+": 4.0,
    A: 4.0,
    "B+": 3.5,
    B: 3.0,
    "C+": 2.5,
    C: 2.0,
    "D+": 1.5,
    D: 1.0,
    F: 0.0,
  };

  const GPA_LETTER_REP10 = {
    "A+": 9.6,
    A: 8.8,
    "B+": 8.2,
    B: 7.5,
    "C+": 6.7,
    C: 6.0,
    "D+": 5.2,
    D: 4.5,
    F: 2.0,
  };

  const GPA_LETTER_RANK = {
    F: 0,
    D: 1,
    "D+": 2,
    C: 3,
    "C+": 4,
    B: 5,
    "B+": 6,
    A: 7,
    "A+": 8,
  };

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
    return Array.isArray(raw) && raw.length ? raw : GPA_DEFAULT_SCALE;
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
      scale: GPA_DEFAULT_SCALE,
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
    const curRank = GPA_LETTER_RANK[String(currentLetter || "F").toUpperCase()] ?? 0;
    const opts = GPA_RETAKE_LETTERS.filter((l) => (GPA_LETTER_RANK[l] ?? 0) > curRank);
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

  function evaluateGpaCourse(course) {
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
    if (state.gpa.calcMode === "manual") {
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
      const cutoff = GPA_CUTOFFS[letter] ?? 7.0;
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

  function computeGpaProjection() {
    const summary = getFallbackGpaSummary();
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

    for (const course of state.gpa.activeCourses) {
      if (!course.included) continue;
      const tc = Math.max(0, Number(course.credits) || 0);
      if (tc <= 0) continue;
      activeIncludedCount += 1;
      activeIncludedCredits += tc;
      const code = String(course.code || "").trim().toUpperCase();
      if (code) activeCodeSet.add(code);

      const ev = evaluateGpaCourse(course);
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

      const courseGpa4 = ev.isCompleted
        ? ev.gpa4
        : GPA_LETTER_4[course.targetLetter] ?? 3.5;
      const courseScore10 = ev.isCompleted
        ? ev.final10
        : GPA_LETTER_REP10[course.targetLetter] ?? 8.2;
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
      const sel = state.gpa.retakeSelections[code];
      if (!sel?.selected) continue;
      if (activeCodeSet.has(code)) continue;
      selectedRetakeCount += 1;
      const tc = Math.max(0, Number(cand.credits) || 0);
      if (String(cand.current_letter || "").toUpperCase() === "F") {
        selectedFailedRetakeCredits += tc;
      }
      const tgt = sel.targetLetter || defaultRetakeTarget(cand.current_letter);
      const proj = cand.projections?.[tgt];
      const tgtGpa4 = proj?.gpa4 != null ? Number(proj.gpa4) : GPA_LETTER_4[tgt] ?? 4.0;
      const tgtScore10 = proj?.score10 != null ? Number(proj.score10) : GPA_LETTER_REP10[tgt] ?? 8.8;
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

    const targetCum = Math.max(0, Math.min(4, Number(state.gpa.targetCumGpa4) || 0));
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

  function describeRequiredTermBand(avg) {
    if (avg <= 1.5) return "cỡ D / D+";
    if (avg <= 2.2) return "cỡ C";
    if (avg <= 2.75) return "cỡ C+ / B";
    if (avg <= 3.25) return "cỡ B / B+";
    if (avg <= 3.65) return "cỡ B+ / A";
    return "cỡ A";
  }

  function formatManualBadgeInfo(course, ev) {
    if (ev.status === "manual" || ev.status === "completed") {
      const tone = ev.gpa4 >= 3.5 ? "emerald" : ev.gpa4 >= 3.0 ? "blue" : ev.gpa4 >= 1.0 ? "amber" : "rose";
      return {
        hidden: false,
        tone,
        text: `${ev.final10.toFixed(1)} · ${ev.letter} (${ev.gpa4.toFixed(1)})`,
        title: `Làm tròn 0.5 lên → ${ev.final10.toFixed(1)} (${ev.letter} · ${ev.gpa4.toFixed(1)}/4.0)`,
      };
    }
    if (ev.status === "invalid_manual") {
      return {
        hidden: false,
        tone: "rose",
        text: "0–10",
        title: "Điểm hệ 10 phải từ 0 đến 10",
      };
    }
    return {
      hidden: true,
      tone: "muted",
      text: "",
      title: "",
    };
  }

  function formatCourseResultHtml(course, ev) {
    if (ev.status === "manual" || ev.status === "manual_blank") {
      return { hidden: true, tone: "blue", html: "" };
    }
    if (ev.status === "invalid_manual") {
      return {
        hidden: false,
        tone: "rose",
        html: `Điểm nhập tay: <strong class="num">0 – 10</strong>`,
      };
    }
    if (ev.status === "weight_mismatch") {
      return {
        hidden: false,
        tone: "amber",
        html: `Trọng số <strong class="num">${formatWeightNum(ev.weightSum)}%</strong> (cần 100%)`,
      };
    }
    if (ev.status === "invalid_score") {
      return {
        hidden: false,
        tone: "rose",
        html: `Điểm cột: <strong class="num">0 – 10</strong>`,
      };
    }
    if (ev.status === "completed") {
      const tone = ev.gpa4 >= 3.5 ? "emerald" : ev.gpa4 >= 3.0 ? "blue" : ev.gpa4 >= 1.0 ? "amber" : "rose";
      return {
        hidden: false,
        tone,
        html: `Tổng kết <strong class="num">${ev.final10.toFixed(1)}</strong> · <strong class="num">${escapeHtml(ev.letter)}</strong> (<span class="num">${ev.gpa4.toFixed(1)}</span>)`,
      };
    }
    const tgt = course.targetLetter || "B+";
    const out = ev.targetOutcome;
    if (out.kind === "guaranteed") {
      return {
        hidden: false,
        tone: "emerald",
        html: `Đã chắc <strong class="num">${escapeHtml(tgt)}</strong>`,
      };
    }
    if (out.kind === "impossible") {
      return {
        hidden: false,
        tone: "rose",
        html: `Tối đa <strong class="num">${out.maxFinal10.toFixed(1)} (${escapeHtml(out.maxLetter)})</strong>`,
      };
    }
    if (ev.blankWeight >= 99.99) {
      return {
        hidden: false,
        tone: out.tone,
        html: `Cần ≥ <strong class="num">${out.required.toFixed(1)}</strong> → <strong class="num">${escapeHtml(tgt)}</strong>`,
      };
    }
    if (ev.blankComps.length === 1) {
      const b = ev.blankComps[0];
      return {
        hidden: false,
        tone: out.tone,
        html: `<strong>${escapeHtml(b.name)}</strong> ≥ <strong class="num">${out.required.toFixed(1)}</strong> → <strong class="num">${escapeHtml(tgt)}</strong>`,
      };
    }
    return {
      hidden: false,
      tone: out.tone,
      html: `Còn lại (<span class="num">${formatWeightNum(ev.blankWeight)}%</span>) ≥ <strong class="num">${out.required.toFixed(1)}</strong> → <strong class="num">${escapeHtml(tgt)}</strong>`,
    };
  }

  const GPA_NEXT_LETTER_LADDER = ["F", "D", "D+", "C", "C+", "B", "B+", "A"];

  function computeCourseNextGradeDelta(course, p) {
    const tc = Math.max(0, Number(course?.credits) || 0);
    if (!course || !course.included || tc <= 0) {
      return {
        hidden: true,
        isMaxed: false,
        actionable: false,
        curLetter: "",
        nextLetter: "",
        deltaCum: 0,
        deltaTerm: 0,
        text: "",
        title: "",
      };
    }
    const ev = evaluateGpaCourse(course);
    const rawLetter = String(ev.isCompleted && ev.letter ? ev.letter : course.targetLetter || "B+").toUpperCase();
    const curGpa4 = ev.isCompleted ? ev.gpa4 : (GPA_LETTER_4[rawLetter] ?? 3.5);
    if (rawLetter === "A" || rawLetter === "A+" || curGpa4 >= 4.0 - 1e-9) {
      return {
        hidden: false,
        isMaxed: true,
        actionable: false,
        curLetter: rawLetter,
        nextLetter: "",
        deltaCum: 0,
        deltaTerm: 0,
        text: "Tối đa 4.0",
        title: "Môn này đã đạt mức tối đa 4.0/4.0 theo thang ĐH Bách Khoa",
      };
    }

    const ladderIdx = GPA_NEXT_LETTER_LADDER.indexOf(rawLetter);
    const nextLetter =
      ladderIdx >= 0 && ladderIdx < GPA_NEXT_LETTER_LADDER.length - 1
        ? GPA_NEXT_LETTER_LADDER[ladderIdx + 1]
        : "A";
    const nextGpa4 = GPA_LETTER_4[nextLetter] ?? 4.0;

    const code = String(course.code || "").trim().toUpperCase();
    const gradedRec = code
      ? (p.summary?.graded_courses || []).find(
          (g) => String(g?.code || "").trim().toUpperCase() === code
        )
      : null;
    const isPriorCounted =
      (course.is_retake && course.prior_gpa4 != null) ||
      Boolean(gradedRec && gradedRec.counted_in_gpa);
    const priorGpa4 =
      course.prior_gpa4 != null
        ? Number(course.prior_gpa4)
        : gradedRec?.gpa4 != null
          ? Number(gradedRec.gpa4)
          : 0;

    const gainPts = isPriorCounted
      ? tc * (Math.max(0, nextGpa4 - priorGpa4) - Math.max(0, curGpa4 - priorGpa4))
      : tc * Math.max(0, nextGpa4 - curGpa4);
    const deltaCum = p.projGpaCredits > 0 ? gainPts / p.projGpaCredits : 0;
    const deltaTerm = p.termCredits > 0 ? (tc * Math.max(0, nextGpa4 - curGpa4)) / p.termCredits : 0;
    const actionable = !ev.isCompleted;
    const deltaStr = `+${deltaCum.toFixed(2)}`;
    const tipParts = [
      `Nâng 1 bậc ${rawLetter} → ${nextLetter}: GPA tích lũy ${deltaStr}`,
      p.termCredits > 0 ? `GPA kỳ này +${deltaTerm.toFixed(2)}` : "",
      isPriorCounted && deltaCum <= 1e-9 ? "(chưa vượt điểm cũ)" : "",
      actionable ? `Bấm để đổi mục tiêu sang ${nextLetter}` : "",
    ].filter(Boolean);

    return {
      hidden: false,
      isMaxed: false,
      actionable,
      curLetter: rawLetter,
      nextLetter,
      deltaCum,
      deltaTerm,
      text: `${rawLetter} → ${nextLetter}: ${deltaStr}`,
      title: tipParts.join(" · "),
    };
  }

  function getGpaExpandTooltip(expanded, isManual = state.gpa.calcMode === "manual") {
    if (expanded) {
      return isManual ? "Thu gọn ô nhập điểm tay" : "Thu gọn cột điểm";
    }
    return isManual ? "Mở rộng nhập điểm tay" : "Mở rộng nhập điểm thành phần";
  }

  function syncGpaNextGradeDeltasInPlace(p) {
    const list = $("gpaActiveList");
    if (!list) return;
    for (const course of state.gpa.activeCourses) {
      const safeId =
        typeof CSS !== "undefined" && typeof CSS.escape === "function"
          ? CSS.escape(String(course.id))
          : String(course.id).replace(/"/g, '\\"');
      const card = list.querySelector(`[data-gpa-course-id="${safeId}"]`);
      if (!card) continue;
      const chip = card.querySelector("[data-course-next-delta]");
      if (!chip) continue;
      const info = computeCourseNextGradeDelta(course, p);
      chip.hidden = Boolean(info.hidden);
      chip.disabled = !info.actionable;
      chip.className = `gpa-next-delta-chip num${info.isMaxed ? " is-maxed" : ""}${info.actionable ? " is-actionable" : ""}`;
      chip.dataset.bumpGrade = info.actionable ? info.nextLetter : "";
      chip.textContent = info.text;
      chip.title = info.title;
      chip.setAttribute("aria-label", info.title || info.text);
    }
  }

  function syncGpaCalcModeUi() {
    const isManual = state.gpa.calcMode === "manual";
    const isCompact = Boolean(state.gpa.compactCards);
    const section = $("gpaActiveSection");
    if (section) {
      section.classList.toggle("is-manual-mode", isManual);
      section.classList.toggle("is-compact-cards", isCompact);
    }
    document.querySelectorAll("#gpaCalcModeSwitch [data-gpa-calc-mode]").forEach((btn) => {
      const on = btn.dataset.gpaCalcMode === state.gpa.calcMode;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
    });
    const compactBtn = $("btnGpaCompactToggle");
    if (compactBtn) {
      compactBtn.classList.toggle("is-active", isCompact);
      compactBtn.setAttribute("aria-pressed", String(isCompact));
      compactBtn.textContent = isCompact ? "Mở rộng" : "Thu gọn";
      compactBtn.title = isCompact
        ? isManual
          ? "Mở rộng toàn bộ thẻ môn để hiển thị ô nhập điểm tay"
          : "Mở rộng toàn bộ thẻ môn để xem đầy đủ bảng cột điểm"
        : isManual
          ? "Thu gọn thẻ môn để quét nhanh GPA và bấm mở rộng từng môn khi cần nhập điểm tay"
          : "Thu gọn thẻ môn để quét nhanh GPA và bấm mở rộng từng môn khi cần nhập cột điểm";
    }
    $("gpaActiveList")
      ?.querySelectorAll("[data-toggle-course-expand]")
      .forEach((btn) => {
        const exp = btn.getAttribute("aria-expanded") === "true";
        btn.title = getGpaExpandTooltip(exp, isManual);
      });
    if ($("gpaActiveHeading")) {
      $("gpaActiveHeading").textContent = "Điểm kỳ này";
    }
  }

  function updateGpaCourseCardInPlace(courseId) {
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    const card = document.querySelector(`[data-gpa-course-id="${courseId}"]`);
    if (!course || !card) return;
    const ev = evaluateGpaCourse(course);

    const pillEl = card.querySelector("[data-weight-pill]");
    const autoBtn = card.querySelector("[data-auto-fill-weight]");
    const resEl = card.querySelector("[data-course-result]");
    const targetSel = card.querySelector("[data-course-target]");
    const manualBar = card.querySelector("[data-manual-bar]");
    const manualArrow = card.querySelector("[data-manual-arrow]");
    const manualBadge = card.querySelector("[data-manual-badge]");
    const clearManualBtn = card.querySelector("[data-clear-manual]");

    if (ev.isCompleted && ev.letter) {
      course.targetLetter = ev.letter;
      if (targetSel && document.activeElement !== targetSel) {
        targetSel.value = ev.letter;
      }
    }
    if (targetSel) {
      targetSel.title = ev.isCompleted ? "Điểm chữ đã quy đổi" : "Mục tiêu điểm chữ";
    }

    const weightOk = Math.abs(ev.weightSum - 100) <= 0.01;
    if (pillEl) {
      pillEl.hidden = weightOk;
      pillEl.textContent = `${formatWeightNum(ev.weightSum)}%`;
      pillEl.classList.remove("pill-emerald", "pill-amber", "pill-crimson");
      pillEl.classList.add(ev.weightSum > 100 ? "pill-crimson" : "pill-amber");
    }
    if (autoBtn) {
      autoBtn.hidden = weightOk;
    }
    if (resEl) {
      const formatted = formatCourseResultHtml(course, ev);
      resEl.hidden = Boolean(formatted.hidden);
      resEl.classList.remove("is-emerald", "is-blue", "is-amber", "is-rose");
      resEl.classList.add(`is-${formatted.tone}`);
      resEl.innerHTML = formatted.html;
    }

    const hasManual =
      course.manualScore !== null && course.manualScore !== undefined && course.manualScore !== "";
    const badge = formatManualBadgeInfo(course, ev);
    if (manualBar) {
      manualBar.classList.toggle("has-value", hasManual);
    }
    if (manualArrow) {
      manualArrow.hidden = Boolean(badge.hidden);
    }
    if (manualBadge) {
      manualBadge.hidden = Boolean(badge.hidden);
      manualBadge.className = `gpa-manual-badge is-${badge.tone} num`;
      manualBadge.textContent = badge.text;
      manualBadge.title = badge.title;
    }
    if (clearManualBtn) {
      clearManualBtn.hidden = !hasManual;
    }

    card.classList.toggle("is-excluded", !course.included);
  }

  function updateGpaScaleTrackInPlace(p) {
    const curPct = Math.max(0, Math.min(100, (p.curGpa4 / 4) * 100));
    const projPct = Math.max(0, Math.min(100, (p.projGpa4 / 4) * 100));
    const targetPct = Math.max(0, Math.min(100, (p.targetCum / 4) * 100));

    const curBar = $("gpaTrackCurBar");
    const projBar = $("gpaTrackProjBar");
    const curDot = $("gpaTrackCurDot");
    const projDot = $("gpaTrackProjDot");
    const projTag = $("gpaTrackProjTag");
    const targetPin = $("gpaTrackTargetPin");
    const targetCap = $("gpaTrackTargetCap");

    if (curBar) {
      const curRight = Math.max(0, 100 - curPct);
      curBar.style.clipPath = `inset(0 ${curRight.toFixed(2)}% 0 0 round 9999px)`;
    }
    if (projBar) {
      const isGain = p.deltaGpa4 > 0.005;
      const isDrop = p.deltaGpa4 < -0.005;
      const leftPct = Math.min(curPct, projPct);
      const rightPct = Math.max(0, 100 - Math.max(curPct, projPct));
      projBar.style.clipPath = `inset(0 ${rightPct.toFixed(2)}% 0 ${leftPct.toFixed(2)}% round 9999px)`;
      projBar.classList.toggle("is-gain", isGain);
      projBar.classList.toggle("is-drop", isDrop);
    }
    if (curDot) {
      curDot.style.left = `${curPct.toFixed(2)}%`;
      curDot.title = `GPA hiện tại: ${p.curGpa4.toFixed(2)} / 4.0`;
    }
    if (projDot) {
      const isGain = p.deltaGpa4 > 0.005;
      const isDrop = p.deltaGpa4 < -0.005;
      projDot.style.left = `${projPct.toFixed(2)}%`;
      projDot.title = `GPA dự kiến: ${p.projGpa4.toFixed(2)} / 4.0`;
      projDot.classList.toggle("is-gain", isGain);
      projDot.classList.toggle("is-drop", isDrop);
      projDot.classList.toggle("is-align-right", projPct >= 88);
      projDot.classList.toggle("is-align-left", projPct <= 12);
    }
    if (projTag) {
      projTag.textContent = p.projGpa4.toFixed(2);
    }
    if (targetPin) {
      targetPin.style.left = `${targetPct.toFixed(2)}%`;
      targetPin.classList.toggle("is-reached", p.projGpa4 >= p.targetCum - 1e-9);
      targetPin.classList.toggle("is-align-right", targetPct >= 84);
      targetPin.classList.toggle("is-align-left", targetPct <= 16);
    }
    if (targetCap) {
      targetCap.textContent = p.targetCum.toFixed(2);
    }
    document.querySelectorAll("#gpaScaleTrackBand [data-track-target]").forEach((btn) => {
      const val = Number(btn.dataset.trackTarget);
      btn.classList.toggle("is-active", Math.abs(val - p.targetCum) < 0.005);
    });
  }

  function updateGpaSummaryInPlace() {
    if (!$("viewGpa")) return;
    const p = computeGpaProjection();
    const cur = p.cur;
    const curClassLabel = cur.classification || p.curClass.label;

    // Ledger Col 1: Current GPA
    if ($("gpaCur4")) animateNumberTick($("gpaCur4"), p.curGpa4, (v) => v.toFixed(2));
    if ($("gpaCurMybk")) {
      const hasMybk = cur.mybk_gpa_4 != null && Number.isFinite(Number(cur.mybk_gpa_4));
      const mybkDisp = hasMybk ? Number(cur.mybk_gpa_4).toFixed(1) : "";
      const differsFrom1Dec = hasMybk && p.curGpa4.toFixed(1) !== mybkDisp;
      if (differsFrom1Dec) {
        $("gpaCurMybk").hidden = false;
        $("gpaCurMybk").textContent = `MyBK ${mybkDisp}`;
      } else {
        $("gpaCurMybk").hidden = true;
      }
    }
    if ($("gpaCur10")) {
      $("gpaCur10").textContent =
        p.curGpa10 != null && Number.isFinite(p.curGpa10) ? `Hệ 10: ${p.curGpa10.toFixed(2)}` : "Hệ 10: --";
    }
    if ($("gpaCurCredits")) {
      $("gpaCurCredits").textContent = `${p.baseGpaCredits} TC GPA`;
    }
    if ($("gpaCurClassPill")) {
      $("gpaCurClassPill").textContent = curClassLabel;
      $("gpaCurClassPill").className = `pill ${gpaClassPillTone(curClassLabel)}`;
    }
    if ($("gpaCurGap")) {
      const nextLabel = cur.next_tier_label ?? p.curClass.nextLabel;
      const nextG4 = cur.next_tier_gpa4 ?? p.curClass.nextThreshold;
      if (nextLabel && nextG4 != null) {
        const gap = Math.max(0, Number(nextG4) - p.curGpa4);
        $("gpaCurGap").hidden = false;
        $("gpaCurGap").textContent = `+${gap.toFixed(2)} → ${nextLabel}`;
      } else {
        $("gpaCurGap").hidden = true;
        $("gpaCurGap").textContent = "";
      }
    }

    // Ledger Col 1b: Current Semester GPA (GPA kỳ này)
    const hasTermGpa = p.termGpa4 != null && Number.isFinite(p.termGpa4) && p.termCredits > 0;
    if ($("gpaTerm4")) {
      if (hasTermGpa) {
        animateNumberTick($("gpaTerm4"), p.termGpa4, (v) => v.toFixed(2));
      } else {
        $("gpaTerm4").textContent = "--";
      }
    }
    if ($("gpaTerm10")) {
      $("gpaTerm10").textContent =
        hasTermGpa && p.termGpa10 != null && Number.isFinite(p.termGpa10)
          ? `Hệ 10: ${p.termGpa10.toFixed(2)}`
          : "Hệ 10: --";
    }
    if ($("gpaTermCredits")) {
      $("gpaTermCredits").textContent = `${p.activeIncludedCount} môn · ${p.termCredits} TC kỳ này`;
    }
    if ($("gpaTermClassPill")) {
      if (hasTermGpa && p.termClass) {
        $("gpaTermClassPill").textContent = p.termClass.label;
        $("gpaTermClassPill").className = `pill ${gpaClassPillTone(p.termClass.label)}`;
      } else {
        $("gpaTermClassPill").textContent = "--";
        $("gpaTermClassPill").className = "pill pill-neutral";
      }
    }
    if ($("gpaTermNote")) {
      if (!hasTermGpa) {
        $("gpaTermNote").textContent = "Chọn hoặc thêm môn để tính";
      } else if (p.termCompletedCount >= p.activeIncludedCount) {
        $("gpaTermNote").textContent = `Đã chốt ${p.termCompletedCount}/${p.activeIncludedCount} môn`;
      } else if (p.termCompletedCount > 0) {
        $("gpaTermNote").textContent = `Đã nhập ${p.termCompletedCount}/${p.activeIncludedCount} môn · còn lại theo mục tiêu`;
      } else {
        $("gpaTermNote").textContent = "Tính theo mục tiêu điểm chữ";
      }
    }
    if ($("gpaActiveTermPill")) {
      $("gpaActiveTermPill").hidden = !hasTermGpa;
      if (hasTermGpa) {
        const s10 = p.termGpa10 != null && Number.isFinite(p.termGpa10) ? ` · Hệ 10: ${p.termGpa10.toFixed(2)}` : "";
        $("gpaActiveTermPill").textContent = `GPA kỳ này: ${p.termGpa4.toFixed(2)}${s10}`;
      }
    }

    // Ledger Col 2: Projected GPA
    if ($("gpaProj4")) animateNumberTick($("gpaProj4"), p.projGpa4, (v) => v.toFixed(2));
    if ($("gpaProjDeltaPill")) {
      const sign = p.deltaGpa4 >= 0 ? "+" : "";
      $("gpaProjDeltaPill").textContent = `${sign}${p.deltaGpa4.toFixed(2)}`;
      $("gpaProjDeltaPill").className = `pill num ${
        p.deltaGpa4 > 0.005 ? "pill-emerald" : p.deltaGpa4 < -0.005 ? "pill-crimson" : "pill-neutral"
      }`;
    }
    if ($("gpaRankUpPill")) {
      if (p.rankUp) {
        $("gpaRankUpPill").hidden = false;
        $("gpaRankUpPill").textContent = p.rankUp;
      } else {
        $("gpaRankUpPill").hidden = true;
      }
    }
    if ($("gpaProj10")) {
      $("gpaProj10").textContent =
        p.projGpa10 != null && Number.isFinite(p.projGpa10) ? `Hệ 10: ${p.projGpa10.toFixed(2)}` : "Hệ 10: --";
    }
    if ($("gpaProjCredits")) {
      $("gpaProjCredits").textContent = `${p.projGpaCredits} TC GPA`;
    }

    // Ledger Col 3: 2-Horizon Target Cumulative GPA Reverse-Solver Verdict
    document.querySelectorAll("#gpaTargetPresets [data-gpa-target]").forEach((btn) => {
      const val = Number(btn.dataset.gpaTarget);
      btn.classList.toggle("is-active", Math.abs(val - p.targetCum) < 0.005);
    });

    const verdictEl = $("gpaTargetVerdict");
    const gradSubEl = $("gpaTargetGradSub");
    let gradSubText = "";
    if (verdictEl) {
      verdictEl.classList.remove("is-emerald", "is-blue", "is-amber", "is-rose");
      if (p.pendingTotalCredits <= 0) {
        if (p.projGpa4 >= p.targetCum - 1e-9) {
          verdictEl.classList.add("is-emerald");
          verdictEl.textContent = `Đạt mục tiêu ${p.targetCum.toFixed(2)}`;
          if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradAfterActiveRequired != null) {
            const maint = Math.max(0, p.gradAfterActiveRequired);
            gradSubText =
              maint <= 1e-9
                ? `Đã chắc mốc ${p.targetCum.toFixed(2)} qua ${p.gradFutureCredits} TC còn lại`
                : `Giữ đến TN (${p.gradFutureCredits} TC còn lại): TB ≥ ${Math.min(4, maint).toFixed(2)}`;
          }
        } else if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradAfterActiveRequired != null) {
          if (p.gradAfterActiveRequired <= 4.0 + 1e-9) {
            const need = Math.max(0, p.gradAfterActiveRequired);
            const tone = need <= 3.0 ? "is-emerald" : need <= 3.6 ? "is-blue" : "is-amber";
            verdictEl.classList.add(tone);
            verdictEl.textContent = `Cần TB ${need.toFixed(2)} (${describeRequiredTermBand(need)}) cho ${p.gradFutureCredits} TC còn lại`;
          } else {
            verdictEl.classList.add("is-rose");
            verdictEl.textContent = `Tối đa đến TN: ${p.gradAfterActiveMax.toFixed(2)} (${p.gradFutureCredits} TC) · cần cải thiện`;
          }
        } else {
          verdictEl.classList.add("is-amber");
          verdictEl.textContent = `Dự kiến ${p.projGpa4.toFixed(2)} · cần cải thiện`;
        }
      } else if (p.requiredTermAvg <= 1e-9) {
        verdictEl.classList.add("is-emerald");
        verdictEl.textContent = `Đạt mục tiêu ${p.targetCum.toFixed(2)}`;
        if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradRev?.required != null) {
          const maint = Math.max(0, p.gradRev.required);
          if (maint > 1e-9 && maint <= 4.0 + 1e-9) {
            gradSubText = `Đến TN (${p.gradAllRemainingCredits} TC còn lại): TB ≥ ${maint.toFixed(2)}`;
          }
        }
      } else if (p.requiredTermAvg <= 4.0 + 1e-9) {
        const tone = p.requiredTermAvg <= 3.0 ? "is-emerald" : p.requiredTermAvg <= 3.6 ? "is-blue" : "is-amber";
        verdictEl.classList.add(tone);
        const band = describeRequiredTermBand(p.requiredTermAvg);
        verdictEl.textContent = `Cần TB ${p.requiredTermAvg.toFixed(2)} (${band}) · ${p.pendingTotalCredits} TC`;
        if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradRev) {
          if (p.gradRev.required != null && p.gradRev.required <= 4.0 + 1e-9) {
            gradSubText = `Đến TN (${p.gradAllRemainingCredits} TC còn lại): cần TB ${Math.max(0, p.gradRev.required).toFixed(2)}`;
          } else {
            gradSubText = `Tối đa đến TN (${p.gradAllRemainingCredits} TC): ${p.gradRev.maxAchievable.toFixed(2)}`;
          }
        }
      } else if (p.hasGradHorizon && p.gradFutureCredits > 0 && p.gradRev) {
        if (p.gradRev.required != null && p.gradRev.required <= 4.0 + 1e-9) {
          const needGrad = Math.max(0, p.gradRev.required);
          verdictEl.classList.add(needGrad <= 3.3 ? "is-blue" : "is-amber");
          verdictEl.textContent = `Kỳ này tối đa ${p.maxPossibleGpa4.toFixed(2)} · Cần TB ${needGrad.toFixed(2)} cho ${p.gradAllRemainingCredits} TC còn lại`;
        } else {
          verdictEl.classList.add("is-rose");
          verdictEl.textContent = `Kỳ này tối đa ${p.maxPossibleGpa4.toFixed(2)} · Tối đa đến TN: ${p.gradRev.maxAchievable.toFixed(2)} (cần cải thiện)`;
        }
      } else {
        verdictEl.classList.add("is-rose");
        verdictEl.textContent = `Tối đa ${p.maxPossibleGpa4.toFixed(2)} · cần cải thiện`;
      }
    }
    if (gradSubEl) {
      gradSubEl.hidden = !gradSubText;
      gradSubEl.textContent = gradSubText;
    }

    if ($("btnAutoAssignTargets")) {
      $("btnAutoAssignTargets").disabled = p.pendingTotalCredits <= 0;
    }

    if ($("gpaActiveSubtitle")) {
      $("gpaActiveSubtitle").textContent = `${p.activeIncludedCount} môn · ${p.activeIncludedCredits} TC`;
    }

    if ($("gpaRetakeSummaryPill")) {
      const sign = p.retakeOnlyDelta4 >= 0 ? "+" : "";
      $("gpaRetakeSummaryPill").hidden = p.selectedRetakeCount === 0;
      $("gpaRetakeSummaryPill").textContent = `${p.selectedRetakeCount} môn · ${sign}${p.retakeOnlyDelta4.toFixed(2)}`;
    }
    if ($("btnClearGpaRetakes")) {
      $("btnClearGpaRetakes").hidden = p.selectedRetakeCount === 0;
    }

    updateGpaScaleTrackInPlace(p);
    syncGpaNextGradeDeltasInPlace(p);
    syncGpaRetakeRowsInPlace(p.activeCodeSet);
  }

  function syncGpaRetakeRowsInPlace(activeCodeSet) {
    const list = $("gpaRetakeList");
    if (!list) return;
    list.querySelectorAll("[data-retake-code]").forEach((row) => {
      const code = row.dataset.retakeCode;
      const dupEl = row.querySelector("[data-retake-dup]");
      if (dupEl) dupEl.hidden = !activeCodeSet.has(code);
      const pinBtn = row.querySelector("[data-pin-retake]");
      if (pinBtn) {
        const pinned = state.pinnedCodes.has(code);
        pinBtn.textContent = pinned ? "★ Đã ghim" : "Ghim học lại";
        pinBtn.classList.toggle("is-pinned", pinned);
        pinBtn.classList.toggle("btn-primary", pinned);
        pinBtn.classList.toggle("btn-ghost", !pinned);
      }
    });
  }

  function renderGpaAddCourseSelect() {
    const sel = $("selAddGpaCourse");
    if (!sel) return;
    const summary = getFallbackGpaSummary();
    const existingCodes = new Set(
      state.gpa.activeCourses.map((c) => String(c.code || "").toUpperCase()).filter(Boolean)
    );

    const d1Opts = [];
    const seen = new Set(existingCodes);
    for (const c of summary.d1_extra_courses || []) {
      const code = String(c.code || "").toUpperCase();
      if (!code || seen.has(code) || isNonGpaCourseClient(c)) continue;
      seen.add(code);
      d1Opts.push(
        `<option value="${escapeHtml(code)}">${escapeHtml(c.name)} (${escapeHtml(code)} · ${c.credits} TC)</option>`
      );
    }

    const plannedOpts = [];
    for (const c of summary.planned_courses || []) {
      const code = String(c.code || "").toUpperCase();
      if (!code || seen.has(code) || isNonGpaCourseClient(c)) continue;
      seen.add(code);
      plannedOpts.push(
        `<option value="${escapeHtml(code)}">${escapeHtml(c.name)} (${escapeHtml(code)} · ${c.credits} TC)</option>`
      );
    }

    const otherOpts = [];
    for (const c of [...(state.result?.candidates || []), ...(summary.retake_candidates || [])]) {
      const code = String(c.code || "").toUpperCase();
      if (!code || seen.has(code) || isNonGpaCourseClient(c)) continue;
      seen.add(code);
      otherOpts.push(
        `<option value="${escapeHtml(code)}">${escapeHtml(c.name)} (${escapeHtml(code)} · ${c.credits} TC)</option>`
      );
    }

    const parts = [`<option value="">Thêm môn...</option>`];
    if (d1Opts.length) {
      parts.push(`<optgroup label="Môn đã ĐK Đợt 1">${d1Opts.join("")}</optgroup>`);
    }
    if (plannedOpts.length) {
      parts.push(`<optgroup label="Môn trong phương án Xếp lịch">${plannedOpts.join("")}</optgroup>`);
    }
    if (otherOpts.length) {
      parts.push(`<optgroup label="Môn mở trong kỳ / Cải thiện">${otherOpts.join("")}</optgroup>`);
    }
    sel.innerHTML = parts.join("");
  }

  function renderGpaActiveCoursesList() {
    const container = $("gpaActiveList");
    if (!container) return;
    const courses = state.gpa.activeCourses;

    if (!courses.length) {
      container.innerHTML = `<div class="empty-state">Chưa có môn đang học. Chọn môn ở trên hoặc bấm <strong>+ Tùy chỉnh</strong>.</div>`;
      return;
    }

    const p = computeGpaProjection();
    const expandedIds = state.gpa.expandedCardIds instanceof Set ? state.gpa.expandedCardIds : new Set();

    container.innerHTML = courses
      .map((course) => {
        const ev = evaluateGpaCourse(course);
        const weightOk = Math.abs(ev.weightSum - 100) <= 0.01;
        const weightPillCls = ev.weightSum > 100 ? "pill-crimson" : "pill-amber";
        const formattedRes = formatCourseResultHtml(course, ev);
        const nextDelta = computeCourseNextGradeDelta(course, p);
        const isCardExpanded = expandedIds.has(course.id);
        const manualBadge = formatManualBadgeInfo(course, ev);
        const hasManual =
          course.manualScore !== null && course.manualScore !== undefined && course.manualScore !== "";
        const manualValStr = hasManual ? String(course.manualScore) : "";
        const effTarget = ev.isCompleted && ev.letter ? ev.letter : course.targetLetter || "B+";

        const targetOpts = GPA_TARGET_LETTERS.map(
          (l) => `<option value="${escapeHtml(l)}" ${effTarget === l ? "selected" : ""}>${escapeHtml(l)}</option>`
        ).join("");

        const metaParts = [];
        if (course.code) metaParts.push(`<span class="mono">${escapeHtml(course.code)}</span>`);
        metaParts.push(`<span class="num">${course.credits} TC</span>`);
        if (course.is_retake) metaParts.push(`<span class="gpa-inline-flag is-amber">Cải thiện</span>`);

        const titleHtml = course.is_custom
          ? `<div class="gpa-custom-fields">
               <input type="text" class="gpa-custom-name-inp" data-custom-field="name" value="${escapeHtml(course.name)}" placeholder="Tên môn tùy chỉnh" aria-label="Tên môn tùy chỉnh">
               <label class="gpa-custom-tc-wrap">
                 <input type="number" class="gpa-custom-tc-inp mono" data-custom-field="credits" min="1" max="10" step="1" value="${course.credits}" aria-label="Số tín chỉ">
                 <span>TC</span>
               </label>
             </div>`
          : `<div class="gpa-course-name">${escapeHtml(course.name)}</div>
             <div class="gpa-course-meta">${metaParts.join('<span class="gpa-meta-sep" aria-hidden="true">·</span>')}</div>`;

        const compRowsHtml = course.components
          .map((cm, idx) => {
            const scoreVal = cm.score === null || cm.score === undefined ? "" : String(cm.score);
            const disRemove = course.components.length <= 1 ? "disabled" : "";
            return `
              <div class="gpa-comp-row" data-comp-id="${escapeHtml(cm.id)}">
                <input type="text" class="gpa-comp-name-inp" data-comp-field="name" value="${escapeHtml(cm.name)}" placeholder="Cột ${idx + 1}" aria-label="Tên thành phần điểm">
                <input type="number" class="gpa-comp-weight-inp mono" data-comp-field="weight" min="0" max="100" step="1" value="${formatWeightNum(cm.weight)}" placeholder="%" aria-label="Trọng số phần trăm">
                <input type="number" class="gpa-comp-score-inp mono" data-comp-field="score" min="0" max="10" step="0.1" value="${escapeHtml(scoreVal)}" placeholder="--" aria-label="Điểm thang 10">
                <button type="button" class="gpa-comp-remove" data-remove-comp="${escapeHtml(cm.id)}" ${disRemove} aria-label="Xóa thành phần">×</button>
              </div>`;
          })
          .join("");

        const canDeleteCourse = course.is_custom || course.is_user_added;
        const canAddComp = course.components.length < 10;

        return `
          <article class="gpa-course-sheet gpa-course-card ${course.included ? "" : "is-excluded"}${isCardExpanded ? " is-card-expanded" : ""}" data-gpa-course-id="${escapeHtml(course.id)}">
            <div class="gpa-course-head">
              <div class="gpa-course-title-wrap">
                <input type="checkbox" class="gpa-course-include" data-course-include ${course.included ? "checked" : ""} aria-label="Tính môn ${escapeHtml(course.name)} vào GPA dự kiến">
                <div class="gpa-course-info">${titleHtml}</div>
              </div>
              <div class="gpa-course-head-right">
                <select class="gpa-target-select num" data-course-target title="${ev.isCompleted ? "Điểm chữ đã quy đổi" : "Mục tiêu điểm chữ"}" aria-label="Điểm chữ môn ${escapeHtml(course.name)}">${targetOpts}</select>
                <button type="button" class="gpa-card-expand-btn" data-toggle-course-expand="${escapeHtml(course.id)}" aria-expanded="${String(isCardExpanded)}" aria-label="${isCardExpanded ? "Thu gọn" : "Mở rộng"} chi tiết điểm môn ${escapeHtml(course.name)}" title="${escapeHtml(getGpaExpandTooltip(isCardExpanded))}">
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"></polyline></svg>
                </button>
                ${
                  canDeleteCourse
                    ? `<button type="button" class="icon-btn" data-remove-course="${escapeHtml(course.id)}" aria-label="Xóa môn khỏi bảng tính" title="Xóa môn">×</button>`
                    : ""
                }
              </div>
            </div>

            <div class="gpa-weight-bar">
              <div class="gpa-weight-presets">
                <button type="button" class="gpa-weight-preset num" data-weight-preset="20/30/50">20/30/50</button>
                <button type="button" class="gpa-weight-preset num" data-weight-preset="10/20/20/50">10/20/20/50</button>
                <button type="button" class="gpa-weight-preset num" data-weight-preset="30/70">30/70</button>
              </div>
              <div class="gpa-weight-status">
                <span class="pill ${weightPillCls} num" data-weight-pill ${weightOk ? "hidden" : ""}>${formatWeightNum(ev.weightSum)}%</span>
                <button type="button" class="btn btn-secondary btn-xs" data-auto-fill-weight ${weightOk ? "hidden" : ""}>Bù 100%</button>
              </div>
            </div>

            <div class="gpa-comp-table">
              <div class="gpa-comp-head">
                <span>Cột điểm</span>
                <span>%</span>
                <span>Điểm</span>
                <span></span>
              </div>
              ${compRowsHtml}
            </div>

            <div class="gpa-course-foot">
              <div class="gpa-course-foot-top">
                <button type="button" class="btn btn-ghost btn-xs" data-add-comp ${canAddComp ? "" : "disabled"}>+ Thêm</button>
                ${course.components.length >= 8 ? `<span class="muted num">${course.components.length}/10</span>` : ""}
              </div>
              <div class="gpa-card-delta-row">
                <div class="gpa-course-result is-${formattedRes.tone}" data-course-result ${formattedRes.hidden ? "hidden" : ""}>${formattedRes.html}</div>
                <button type="button" class="gpa-next-delta-chip num${nextDelta.isMaxed ? " is-maxed" : ""}${nextDelta.actionable ? " is-actionable" : ""}" data-course-next-delta data-bump-grade="${escapeHtml(nextDelta.actionable ? nextDelta.nextLetter : "")}" ${nextDelta.hidden ? "hidden" : ""} ${nextDelta.actionable ? "" : "disabled"} title="${escapeHtml(nextDelta.title)}" aria-label="${escapeHtml(nextDelta.title || nextDelta.text)}">${escapeHtml(nextDelta.text)}</button>
              </div>
              <div class="gpa-manual-bar ${hasManual ? "has-value" : ""}" data-manual-bar>
                <label class="gpa-manual-label" for="inpManual_${escapeHtml(course.id)}">Điểm tay</label>
                <input type="number" id="inpManual_${escapeHtml(course.id)}" class="gpa-manual-score-inp mono" data-manual-score min="0" max="10" step="0.1" value="${escapeHtml(manualValStr)}" placeholder="0–10" aria-label="Nhập điểm hệ 10 môn ${escapeHtml(course.name)}">
                <span class="gpa-manual-arrow" data-manual-arrow ${manualBadge.hidden ? "hidden" : ""} aria-hidden="true">→</span>
                <span class="gpa-manual-badge is-${manualBadge.tone} num" data-manual-badge ${manualBadge.hidden ? "hidden" : ""} title="${escapeHtml(manualBadge.title)}">${escapeHtml(manualBadge.text)}</span>
                <button type="button" class="gpa-manual-clear" data-clear-manual ${hasManual ? "" : "hidden"} aria-label="Xóa điểm nhập tay" title="Xóa điểm nhập tay">×</button>
              </div>
            </div>
          </article>`;
      })
      .join("");
    pruneDisconnectedFastTooltip();
  }

  function formatRetakeImpactInfo(cand, targetLetter, baseGpaCredits, curGpa4) {
    const proj = cand.projections?.[targetLetter];
    if (proj && proj.delta_gpa4 != null && proj.projected_gpa4 != null) {
      const d = Number(proj.delta_gpa4);
      const p4 = Number(proj.projected_gpa4);
      return {
        text: `+${d.toFixed(2)}`,
        title: `GPA tích lũy tăng +${d.toFixed(2)} lên ${p4.toFixed(2)} / 4.0`,
      };
    }
    const tc = Math.max(0, Number(cand.credits) || 0);
    const tgt4 = GPA_LETTER_4[targetLetter] ?? 4.0;
    const cur4 = Number(cand.current_gpa4 ?? 0);
    const d = baseGpaCredits > 0 ? (tc * Math.max(0, tgt4 - cur4)) / baseGpaCredits : 0;
    const nextGpa = curGpa4 + d;
    return {
      text: `+${d.toFixed(2)}`,
      title: `GPA tích lũy tăng +${d.toFixed(2)} lên ${nextGpa.toFixed(2)} / 4.0`,
    };
  }

  function renderGpaRetakesList() {
    const container = $("gpaRetakeList");
    if (!container) return;
    const p = computeGpaProjection();
    const cands = p.summary.retake_candidates || [];
    const termTag = state.workspaceMeta?.term || state.workspaceMeta?.dot_dk_name || "kỳ này";

    const filtered = cands.filter((c) => {
      const letter = String(c.current_letter || "").toUpperCase();
      if (letter === "B" && !state.gpa.showBRetakes) return false;
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state">Không có môn dưới ngưỡng cải thiện${state.gpa.showBRetakes ? "" : " (thử bật Gồm điểm B)"}.</div>`;
      return;
    }

    container.innerHTML = filtered
      .map((cand) => {
        const code = String(cand.code || "").toUpperCase();
        const sel = state.gpa.retakeSelections[code] || {
          selected: false,
          targetLetter: defaultRetakeTarget(cand.current_letter),
        };
        const allowed = allowedRetakeTargets(cand.current_letter);
        const targetOpts = allowed
          .map((l) => `<option value="${escapeHtml(l)}" ${sel.targetLetter === l ? "selected" : ""}>→ ${escapeHtml(l)}</option>`)
          .join("");
        const impact = formatRetakeImpactInfo(cand, sel.targetLetter, p.baseGpaCredits, p.curGpa4);
        const curScoreStr =
          cand.current_score != null && Number.isFinite(Number(cand.current_score))
            ? Number(cand.current_score).toFixed(1)
            : "--";
        const isMandatoryF = String(cand.current_letter || "").toUpperCase() === "F";
        const gradeCls = isMandatoryF
          ? "is-rose"
          : ["D", "D+", "C"].includes(cand.current_letter)
            ? "is-amber"
            : "is-neutral";
        const isDup = p.activeCodeSet.has(code);
        const isPinned = state.pinnedCodes.has(code);
        const detailTip = [
          cand.priority_label || "",
          cand.catalog ? `Khối ${cand.catalog}` : "",
          cand.workload != null ? `Độ nặng ${cand.workload}/5` : "",
          cand.open_in_term ? `Đang mở lớp ${termTag}` : "",
          impact.title || "",
        ]
          .filter(Boolean)
          .join(" · ");

        return `
          <div class="gpa-retake-row ${sel.selected ? "is-selected" : ""}" data-retake-code="${escapeHtml(code)}">
            <div class="gpa-retake-top">
              <input type="checkbox" class="gpa-retake-check" data-retake-toggle="${escapeHtml(code)}" ${sel.selected ? "checked" : ""} aria-label="Chọn cải thiện môn ${escapeHtml(cand.name)}">
              <div class="gpa-retake-info">
                <div class="gpa-retake-name-line">
                  <span class="gpa-retake-name">${escapeHtml(cand.name)}</span>
                  ${isMandatoryF ? `<span class="gpa-retake-mandatory-pill">Bắt buộc</span>` : ""}
                  <span class="gpa-retake-grade ${gradeCls} num">${escapeHtml(cand.current_letter)} · ${curScoreStr}</span>
                  ${detailTip ? `<button type="button" class="inline-help-btn" data-help-title="${escapeHtml(`${cand.name} (${code})`)}" data-help-body="${escapeHtml(detailTip)}" data-help-anchor="gpa" aria-label="Xem chi tiết học cải thiện ${escapeHtml(code)}">?</button>` : ""}
                </div>
                <div class="gpa-retake-meta">
                  <span class="mono">${escapeHtml(code)}</span>
                  <span class="gpa-meta-sep" aria-hidden="true">·</span>
                  <span class="num">${cand.credits} TC</span>
                  ${cand.open_in_term ? `<span class="gpa-meta-sep" aria-hidden="true">·</span><span class="gpa-open-dot">Mở ${escapeHtml(termTag)}</span>` : ""}
                  <span class="gpa-retake-dup" data-retake-dup ${isDup ? "" : "hidden"}>· Đã ở kỳ này</span>
                </div>
              </div>
            </div>
            <div class="gpa-retake-actions">
              <div class="gpa-retake-calc">
                <select class="gpa-retake-target-sel num" data-retake-target="${escapeHtml(code)}" aria-label="Mục tiêu cải thiện môn ${escapeHtml(cand.name)}">${targetOpts}</select>
                <span class="gpa-retake-impact num" data-retake-impact>${impact.text}</span>
              </div>
              ${
                cand.open_in_term
                  ? `<button type="button" class="btn ${isPinned ? "btn-primary is-pinned" : "btn-ghost"} btn-xs gpa-retake-pin-btn" data-pin-retake="${escapeHtml(code)}">${isPinned ? "★ Đã ghim" : "Ghim học lại"}</button>`
                  : ""
              }
            </div>
          </div>`;
      })
      .join("");
  }

  function renderGpaProgramStrip() {
    const strip = $("gpaProgramStrip");
    if (!strip) return;
    const summary = getFallbackGpaSummary();
    const progCtx = resolveGpaProgramContext(summary);
    const recon = resolveGpaCreditReconciliation(summary, progCtx);

    const titleEl = $("gpaProgramTitle");
    const metaEl = $("gpaProgramMeta");
    const srcPill = $("gpaProgramSourcePill");
    const resetBtn = $("btnGpaResetProgram");

    const majorName = progCtx.major || "Chưa xác định CTĐT";
    const cohortTxt =
      progCtx.applicable_label ||
      progCtx.cohort ||
      (progCtx.cohort_year ? formatCohortLabel(progCtx.cohort_year) : "");
    const metaParts = [progCtx.faculty, cohortTxt, progCtx.program_code ? `Mã ${progCtx.program_code}` : ""]
      .filter(Boolean);

    if (titleEl) titleEl.textContent = majorName;
    if (metaEl) metaEl.textContent = metaParts.length ? metaParts.join(" · ") : "Đối chiếu mặc định HCMUT";

    if (srcPill) {
      let label = "Chưa khớp CTĐT";
      let cls = "pill pill-neutral";
      if (progCtx.is_manual_override) {
        label = "Chọn thủ công";
        cls = "pill pill-amber";
      } else if (progCtx.program_id || progCtx.major) {
        label = "Tự nhận diện";
        cls = "pill pill-emerald";
      }
      srcPill.textContent = label;
      srcPill.className = cls;
      const tipParts = [];
      if (progCtx.confidence_pct != null && Number.isFinite(progCtx.confidence_pct)) {
        tipParts.push(`Độ tin cậy ${Math.round(progCtx.confidence_pct)}%`);
      }
      if (progCtx.match_source) {
        const matchMap = {
          manual: "Chọn thủ công",
          catalog: "Khớp danh mục CTĐT",
          mybk: "Đọc từ MyBK",
          fallback: "Mặc định HCMUT",
        };
        tipParts.push(matchMap[progCtx.match_source] || progCtx.match_source);
      }
      if (progCtx.total_credits_source) {
        const srcMap = { catalog: "CTĐT chính thức", mybk: "MyBK", fallback: "Mặc định" };
        tipParts.push(`Tổng TC: ${srcMap[progCtx.total_credits_source] || progCtx.total_credits_source}`);
      }
      srcPill.title = tipParts.join(" · ");
    }

    if (resetBtn) {
      resetBtn.hidden = !progCtx.is_manual_override;
    }

    // Credit Reconciliation Progress Bar
    const progWrap = $("gpaReconProgress");
    const totalReq = Number(recon.total_required || 0);
    const earned = Number(recon.earned_tctl || 0);
    const activeNew = Number(recon.active_new_credits || 0);
    const activeRetake = Number(recon.active_retake_credits || 0);
    const remAfter = Number(recon.remaining_after_active || 0);

    if (progWrap) {
      if (totalReq > 0) {
        progWrap.hidden = false;
        const pct = Math.min(100, Math.round((earned / totalReq) * 100));
        const earnedPct = Math.max(0, Math.min(100, (earned / totalReq) * 100));
        const activePct = Math.max(0, Math.min(100 - earnedPct, (activeNew / totalReq) * 100));
        if ($("gpaReconTctlVal")) {
          $("gpaReconTctlVal").textContent = `TCTL: ${earned} / ${totalReq} TC (${pct}%)`;
        }
        if ($("gpaReconRemainingVal")) {
          $("gpaReconRemainingVal").textContent = `Còn lại: ${remAfter} TC`;
        }
        const earnedEl = $("gpaReconBarEarned");
        const activeEl = $("gpaReconBarActive");
        const trackEl = earnedEl?.parentElement || activeEl?.parentElement || null;
        const hasEarned = earnedPct > 0;
        const hasActive = activePct > 0;
        if (trackEl) {
          trackEl.classList.toggle("has-earned", hasEarned);
          trackEl.classList.toggle("has-active", hasActive);
        }
        if (earnedEl) {
          earnedEl.style.width = `${earnedPct.toFixed(1)}%`;
          earnedEl.classList.toggle("is-empty", !hasEarned);
        }
        if (activeEl) {
          activeEl.style.width = `${activePct.toFixed(1)}%`;
          activeEl.classList.toggle("is-empty", !hasActive);
        }
      } else {
        progWrap.hidden = true;
      }
    }

    // Scannable Reconciliation Metric Pills
    const pillsEl = $("gpaReconPills");
    if (pillsEl) {
      const pills = [];
      if (totalReq <= 0) {
        pills.push(`<span class="gpa-recon-pill">TCTL: <strong>${earned} TC</strong></span>`);
      }
      pills.push(`<span class="gpa-recon-pill">TC tính GPA: <strong>${recon.gpa_credits}</strong></span>`);
      const exemptNonGpa = Number(recon.exempt_credits || 0) + Number(recon.non_gpa_excluded_credits || 0);
      if (exemptNonGpa > 0) {
        const subTip = [
          recon.exempt_credits > 0 ? `Miễn MT/DT: ${recon.exempt_credits} TC` : "",
          recon.non_gpa_excluded_credits > 0 ? `Không tính GPA: ${recon.non_gpa_excluded_credits} TC` : "",
        ]
          .filter(Boolean)
          .join(" · ");
        pills.push(
          `<span class="gpa-recon-pill" title="${escapeHtml(subTip)}">Miễn / Không tính GPA: <strong>${exemptNonGpa}</strong></span>`
        );
      }
      if (Number(recon.outside_ctdt_credits || 0) > 0) {
        pills.push(
          `<span class="gpa-recon-pill is-muted" title="Các môn có trong bảng điểm nhưng ngoài khung CTĐT đang đối chiếu">Ngoài CTĐT: <strong>${recon.outside_ctdt_credits}</strong></span>`
        );
      }
      if (activeNew > 0 || activeRetake > 0) {
        const activeTxt =
          activeRetake > 0 ? `${activeNew} TC mới (+${activeRetake} TC học lại)` : `${activeNew} TC mới`;
        pills.push(
          `<span class="gpa-recon-pill rm-pill-active rm-legend-pill"><span class="rm-legend-swatch is-active" aria-hidden="true"></span>Đang học: <strong>${escapeHtml(activeTxt)}</strong></span>`
        );
      }
      if (totalReq > 0) {
        pills.push(`<span class="gpa-recon-pill">Còn lại: <strong>${remAfter} TC</strong></span>`);
      }
      if (recon.retake_exceeds_5pct) {
        const ratioTxt =
          recon.retake_ratio_pct != null && Number.isFinite(recon.retake_ratio_pct)
            ? `${recon.retake_total_credits} TC học lại (${recon.retake_ratio_pct.toFixed(1)}% CTĐT > 5%) — theo quy chế có thể bị hạ 1 bậc bằng tốt nghiệp Khá/Giỏi/Xuất sắc.`
            : "Tổng tín chỉ học lại vượt 5% CTĐT — lưu ý quy chế hạ bậc bằng tốt nghiệp.";
        pills.push(
          `<span class="pill pill-amber num gpa-recon-warn" title="${escapeHtml(ratioTxt)}">Học lại &gt;5% TC · lưu ý hạ bậc TN</span>`
        );
      }
      pillsEl.innerHTML = pills.join("");
    }

    // Update Import from Plan button tooltip with active plan rank
    const importBtn = $("btnGpaImportPlan");
    if (importBtn) {
      const plan = getPlanByRankOrVariant(state.selectedRank);
      importBtn.title = plan
        ? `Nhập các môn từ Phương án #${plan.rank} (${plan.total_credits} TC) ở tab Xếp lịch`
        : "Nhập các môn từ phương án đang chọn ở tab Xếp lịch";
    }
  }

  function getFilteredGpaProgramEntries() {
    const all = getCatalogEntries();
    const facFilter = state.gpa.programPickerFacultyId || "ALL";
    const q = foldVi(state.gpa.programPickerQuery).trim();
    return all.filter((entry) => {
      if (facFilter !== "ALL" && entry.facultyId !== facFilter) return false;
      if (!q) return true;
      const hay = foldVi(
        `${entry.facultyName} ${entry.majorName} ${entry.majorId} ${entry.cohorts
          .map(
            (c) =>
              `${c.cohort || ""} ${c.cohort_year || ""} ${c.applicable_label || ""} ${c.k_range || ""} ${c.program_id || ""} ${c.program_code || ""}`
          )
          .join(" ")}`
      );
      return hay.includes(q);
    });
  }

  function renderGpaProgramPickerCohorts() {
    const majSel = $("selGpaProgMajor");
    const cohSel = $("selGpaProgCohort");
    const applyBtn = $("btnGpaApplyProgram");
    if (!cohSel) return;

    const entries = getCatalogEntries();
    const chosenKey = majSel?.value || state.gpa.programPickerMajorKey;
    const chosen = entries.find((e) => e.majorKey === chosenKey);
    if (!chosen || !chosen.cohorts.length) {
      cohSel.innerHTML = `<option value="">Chọn ngành trước</option>`;
      cohSel.disabled = true;
      if (applyBtn) applyBtn.disabled = true;
      return;
    }

    const activeProgId = resolveGpaProgramContext(getFallbackGpaSummary()).program_id;
    const prevVal = cohSel.value;
    cohSel.disabled = false;
    cohSel.innerHTML = chosen.cohorts
      .map((c) => {
        const lbl =
          String(c.applicable_label || "").trim() ||
          String(c.cohort || "").trim() ||
          formatCohortLabel(c.cohort_year || c.program_id);
        const tcPart = c.total_credits != null ? ` · ${c.total_credits} TC` : "";
        return `<option value="${escapeHtml(String(c.program_id))}">${escapeHtml(lbl)}${escapeHtml(tcPart)}</option>`;
      })
      .join("");

    const validIds = new Set(chosen.cohorts.map((c) => String(c.program_id)));
    if (prevVal && validIds.has(prevVal)) {
      cohSel.value = prevVal;
    } else if (activeProgId && validIds.has(activeProgId)) {
      cohSel.value = activeProgId;
    } else {
      const defCohort = pickDefaultCatalogCohort(chosen.cohorts);
      cohSel.value = String((defCohort || chosen.cohorts[0]).program_id);
    }
    if (applyBtn) applyBtn.disabled = !cohSel.value || state.gpa.programPickerSaving;
  }

  function renderGpaProgramPickerOptions() {
    const facSel = $("selGpaProgFaculty");
    const majSel = $("selGpaProgMajor");
    if (!facSel || !majSel) return;

    const faculties = Array.isArray(state.catalogPrograms?.faculties)
      ? state.catalogPrograms.faculties
      : [];
    const facOpts = [`<option value="ALL">Tất cả ${faculties.length || 13} Khoa</option>`];
    for (const f of faculties) {
      facOpts.push(`<option value="${escapeHtml(String(f.id ?? ""))}">${escapeHtml(String(f.name ?? ""))}</option>`);
    }
    facSel.innerHTML = facOpts.join("");
    facSel.value = state.gpa.programPickerFacultyId || "ALL";

    const filtered = getFilteredGpaProgramEntries();
    if (!filtered.length) {
      state.gpa.programPickerMajorKey = null;
      majSel.innerHTML = `<option value="">Không có ngành khớp</option>`;
      majSel.disabled = true;
      renderGpaProgramPickerCohorts();
      return;
    }

    if (!filtered.some((e) => e.majorKey === state.gpa.programPickerMajorKey)) {
      state.gpa.programPickerMajorKey = filtered[0].majorKey;
    }
    majSel.disabled = false;
    majSel.innerHTML = filtered
      .map(
        (e) =>
          `<option value="${escapeHtml(e.majorKey)}">${escapeHtml(e.majorName)}${
            state.gpa.programPickerFacultyId === "ALL" && e.facultyName ? ` — ${escapeHtml(e.facultyName)}` : ""
          }</option>`
      )
      .join("");
    majSel.value = state.gpa.programPickerMajorKey;
    renderGpaProgramPickerCohorts();
  }

  function closeGpaProgramPicker() {
    state.gpa.programPickerOpen = false;
    const panel = $("gpaProgramPicker");
    const btn = $("btnGpaChangeProgram");
    if (panel) panel.hidden = true;
    if (btn) btn.setAttribute("aria-expanded", "false");
    if ($("gpaProgramPickerErr")) $("gpaProgramPickerErr").hidden = true;
  }

  async function openGpaProgramPicker() {
    const panel = $("gpaProgramPicker");
    const btn = $("btnGpaChangeProgram");
    const errEl = $("gpaProgramPickerErr");
    if (!panel) return;
    if (errEl) errEl.hidden = true;

    state.gpa.programPickerOpen = true;
    panel.hidden = false;
    if (btn) btn.setAttribute("aria-expanded", "true");

    if (!state.catalogPrograms) {
      if ($("selGpaProgMajor")) {
        $("selGpaProgMajor").innerHTML = `<option value="">Đang tải 68 ngành...</option>`;
        $("selGpaProgMajor").disabled = true;
      }
      if ($("selGpaProgCohort")) {
        $("selGpaProgCohort").innerHTML = `<option value="">Đang tải...</option>`;
        $("selGpaProgCohort").disabled = true;
      }
      if ($("btnGpaApplyProgram")) $("btnGpaApplyProgram").disabled = true;
      try {
        const data = await apiGet("/api/catalog/programs");
        if (!data || !Array.isArray(data.faculties)) {
          throw new Error("Danh mục CTĐT không hợp lệ.");
        }
        state.catalogPrograms = data;
      } catch (err) {
        if (errEl) {
          errEl.hidden = false;
          errEl.textContent = `Không tải được danh mục ngành: ${err.message}`;
        }
        return;
      }
    }

    // Pre-select currently matched program
    const activeProgId = resolveGpaProgramContext(getFallbackGpaSummary()).program_id;
    state.gpa.programPickerQuery = "";
    state.gpa.programPickerFacultyId = "ALL";
    if ($("inpGpaProgSearch")) $("inpGpaProgSearch").value = "";
    if (activeProgId) {
      const match = getCatalogEntries().find((e) =>
        e.cohorts.some((c) => String(c.program_id) === activeProgId)
      );
      if (match) {
        state.gpa.programPickerMajorKey = match.majorKey;
      }
    }
    renderGpaProgramPickerOptions();
    $("inpGpaProgSearch")?.focus();
  }

  async function applyGpaProgramOverride(programId) {
    if (state.gpa.programPickerSaving) return;
    const errEl = $("gpaProgramPickerErr");
    const applyBtn = $("btnGpaApplyProgram");
    const resetBtn = $("btnGpaResetProgram");
    if (errEl) errEl.hidden = true;

    state.gpa.programPickerSaving = true;
    if (applyBtn) {
      applyBtn.disabled = true;
      applyBtn.textContent = "Đang đối chiếu...";
    }
    if (resetBtn) resetBtn.disabled = true;

    try {
      const data = await apiPost("/api/workspace/program", { program_id: programId || "" });
      if (!data || data.ok === false) {
        throw new Error(data?.message || data?.error || "Không thể cập nhật CTĐT đối chiếu.");
      }
      closeGpaProgramPicker();
      state.gpa.initializedKey = null;
      state.gpa.dataFingerprint = null;
      if (data.workspace_meta !== undefined || data.result !== undefined) {
        applyStatePayload({ ...data, has_workspace: true }, { applyHash: false });
      } else {
        await refreshState();
      }
      const nextCtx = resolveGpaProgramContext(getFallbackGpaSummary());
      showToast(
        programId
          ? `Đã đối chiếu CTĐT: ${nextCtx.major || programId}`
          : `Đã khôi phục tự nhận diện CTĐT (${nextCtx.major || "HCMUT"})`
      );
    } catch (err) {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = err.message || "Không thể đổi CTĐT đối chiếu.";
      }
      showToast(`Không thể đổi CTĐT: ${err.message}`, "error");
    } finally {
      state.gpa.programPickerSaving = false;
      if (applyBtn) {
        applyBtn.textContent = "Áp dụng CTĐT";
        applyBtn.disabled = !$("selGpaProgCohort")?.value;
      }
      if (resetBtn) resetBtn.disabled = false;
    }
  }

  function classifyGpaAuditItem(item) {
    const rawStatus = String(item?.gpa_status || "").toLowerCase();
    const letter = String(item?.letter || "").trim().toUpperCase();
    const inCtdt = item?.in_ctdt !== false;
    const counted = Boolean(item?.counted_in_gpa);
    const attempts = Math.max(1, Number(item?.attempts) || 1);
    const retakeTc = Math.max(0, Number(item?.retake_credits) || 0);

    let status = rawStatus;
    if (!status) {
      if (letter === "MT" || letter === "DT") status = "exempt";
      else if (letter === "F" && counted) status = "failed_in_gpa";
      else if (!counted) status = "non_gpa";
      else if (!inCtdt) status = "outside_ctdt";
      else status = "counted";
    }

    const isCounted = counted || status === "counted" || status === "failed_in_gpa";
    const isExemptOrNonGpa = status === "exempt" || status === "non_gpa" || (!counted && status !== "outside_ctdt");
    const isOutside = !inCtdt || status === "outside_ctdt";
    const isFailedOrRetake = letter === "F" || status === "failed_in_gpa" || attempts > 1 || retakeTc > 0;

    return { status, letter, inCtdt, counted, attempts, isCounted, isExemptOrNonGpa, isOutside, isFailedOrRetake };
  }

  function renderGpaAuditTable() {
    const detailsEl = $("gpaAuditDetails");
    const tbody = $("gpaAuditTableBody");
    if (!detailsEl || !tbody) return;
    const summary = getFallbackGpaSummary();
    const graded = Array.isArray(summary.graded_courses) ? summary.graded_courses : [];

    const enriched = graded.map((item) => ({ item, meta: classifyGpaAuditItem(item) }));
    const counts = {
      all: enriched.length,
      counted: enriched.filter((e) => e.meta.isCounted).length,
      exempt_non_gpa: enriched.filter((e) => e.meta.isExemptOrNonGpa).length,
      outside_ctdt: enriched.filter((e) => e.meta.isOutside).length,
      failed_retake: enriched.filter((e) => e.meta.isFailedOrRetake).length,
    };

    if ($("gpaAuditSummaryTitle")) {
      $("gpaAuditSummaryTitle").textContent = `Đối chiếu bảng điểm & tín chỉ (${counts.all} môn)`;
    }
    if ($("gpaAuditSummaryMeta")) {
      const metaParts = [`${counts.counted} tính GPA`];
      if (counts.exempt_non_gpa > 0) metaParts.push(`${counts.exempt_non_gpa} miễn/0 TC`);
      if (counts.outside_ctdt > 0) metaParts.push(`${counts.outside_ctdt} ngoài CTĐT`);
      if (counts.failed_retake > 0) metaParts.push(`${counts.failed_retake} F/học lại`);
      $("gpaAuditSummaryMeta").textContent = counts.all > 0 ? metaParts.join(" · ") : "Chưa có dữ liệu bảng điểm";
    }

    const filterLabels = {
      all: "Tất cả",
      counted: "Tính GPA",
      exempt_non_gpa: "Miễn / Không tính GPA",
      outside_ctdt: "Ngoài CTĐT",
      failed_retake: "Điểm F / Học lại",
    };
    const activeFilter = state.gpa.auditFilter || "all";
    document.querySelectorAll("#gpaAuditFilters [data-gpa-audit-filter]").forEach((btn) => {
      const fk = btn.dataset.gpaAuditFilter;
      const on = fk === activeFilter;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", String(on));
      btn.textContent = `${filterLabels[fk] || fk} (${counts[fk] ?? 0})`;
    });

    const filtered = enriched.filter(({ meta }) => {
      if (activeFilter === "counted") return meta.isCounted;
      if (activeFilter === "exempt_non_gpa") return meta.isExemptOrNonGpa;
      if (activeFilter === "outside_ctdt") return meta.isOutside;
      if (activeFilter === "failed_retake") return meta.isFailedOrRetake;
      return true;
    });

    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted gpa-audit-empty">Không có môn nào khớp bộ lọc này.</td></tr>`;
      return;
    }

    const statusBadge = (meta) => {
      if (meta.status === "exempt") return `<span class="gpa-audit-tag is-neutral">Miễn (${escapeHtml(meta.letter || "MT")})</span>`;
      if (meta.status === "non_gpa") return `<span class="gpa-audit-tag is-neutral">Không tính GPA</span>`;
      if (meta.status === "failed_in_gpa") return `<span class="gpa-audit-tag is-rose">Chưa đạt · Tính GPA</span>`;
      if (meta.status === "outside_ctdt") {
        return meta.counted
          ? `<span class="gpa-audit-tag is-amber">Ngoài CTĐT · Tính GPA</span>`
          : `<span class="gpa-audit-tag is-amber">Ngoài CTĐT</span>`;
      }
      return `<span class="gpa-audit-tag is-emerald">Tính GPA</span>`;
    };

    tbody.innerHTML = filtered
      .map(({ item, meta }) => {
        const code = String(item.code || "").trim().toUpperCase();
        const name = String(item.name || code || "Môn học").trim();
        const credits = Math.max(0, Number(item.credits) || 0);
        const letter = meta.letter || "--";
        const gpa4Str =
          item.gpa4 != null && Number.isFinite(Number(item.gpa4))
            ? Number(item.gpa4).toFixed(1)
            : "--";
        const scoreStr =
          item.score != null && Number.isFinite(Number(item.score))
            ? Number(item.score).toFixed(1)
            : "";
        const gradeTone =
          letter === "F"
            ? "is-rose"
            : ["A+", "A", "B+"].includes(letter)
              ? "is-emerald"
              : ["D", "D+", "C"].includes(letter)
                ? "is-amber"
                : "is-neutral";
        const blockTxt = String(item.block_label || item.catalog || "").trim();
        const blockHtml = blockTxt
          ? `<span class="gpa-audit-block">${escapeHtml(blockTxt)}</span>`
          : !meta.inCtdt
            ? `<span class="gpa-audit-block is-muted">Ngoài CTĐT</span>`
            : "";
        const extraOutsideBadge =
          !meta.inCtdt && meta.status !== "outside_ctdt"
            ? `<span class="gpa-audit-tag is-amber">Ngoài CTĐT</span>`
            : "";
        const attemptsHtml =
          meta.attempts > 1
            ? `<span class="pill pill-amber num">${meta.attempts} lần</span>`
            : `<span class="num muted">1</span>`;

        return `
          <tr>
            <td class="mono"><strong>${escapeHtml(code)}</strong></td>
            <td class="gpa-audit-name-cell">${escapeHtml(name)}</td>
            <td class="num">${credits}</td>
            <td class="num">
              <span class="gpa-audit-grade ${gradeTone}">${escapeHtml(letter)}</span>
              <span class="muted">${escapeHtml(gpa4Str)}${scoreStr ? ` (${escapeHtml(scoreStr)})` : ""}</span>
            </td>
            <td>
              <div class="gpa-audit-status-cell">
                ${blockHtml}
                ${statusBadge(meta)}
                ${extraOutsideBadge}
              </div>
            </td>
            <td class="num">${attemptsHtml}</td>
          </tr>`;
      })
      .join("");
  }

  function importSelectedPlanCoursesToGpa() {
    const summary = getFallbackGpaSummary();
    const plan = getPlanByRankOrVariant(state.selectedRank);
    const existingCodes = new Set(
      state.gpa.activeCourses.map((c) => String(c.code || "").trim().toUpperCase()).filter(Boolean)
    );
    const gradedByCode = new Map();
    for (const g of summary.graded_courses || []) {
      const c = String(g.code || "").trim().toUpperCase();
      if (c) gradedByCode.set(c, g);
    }
    const retakeByCode = new Map();
    for (const r of summary.retake_candidates || []) {
      const c = String(r.code || "").trim().toUpperCase();
      if (c) retakeByCode.set(c, r);
    }

    const rawList = [];
    let sourceLabel = "phương án Xếp lịch";
    if (plan) {
      sourceLabel = `Phương án #${plan.rank}`;
      const steps = Array.isArray(plan.steps) ? plan.steps : [];
      if (steps.length) {
        for (const st of steps) {
          if (!st || String(st.action || "").trim().toUpperCase() === "HỦY MÔN Đ1") continue;
          rawList.push(st);
        }
      } else if (Array.isArray(plan.added_courses) && plan.added_courses.length) {
        for (const c of plan.added_courses) rawList.push(c);
      }
    }
    if (!rawList.length && Array.isArray(summary.planned_courses)) {
      for (const c of summary.planned_courses) rawList.push(c);
    }

    if (!rawList.length) {
      showToast("Chưa có phương án xếp lịch để nhập môn vào bảng tính GPA.", "warn");
      return;
    }

    let addedCount = 0;
    let skippedNonGpa = 0;
    for (const src of rawList) {
      const code = String(src.code || "").trim().toUpperCase();
      if (!code || existingCodes.has(code)) continue;
      if (isNonGpaCourseClient(src)) {
        skippedNonGpa += 1;
        continue;
      }
      const credits = Number(src.credits);
      if (!Number.isFinite(credits) || credits <= 0) {
        skippedNonGpa += 1;
        continue;
      }
      const gradedMatch = gradedByCode.get(code);
      const retakeMatch = retakeByCode.get(code);
      const isRetake = Boolean(
        src.is_retake || retakeMatch || (gradedMatch && gradedMatch.counted_in_gpa)
      );
      const priorGpa4 =
        src.prior_gpa4 != null
          ? Number(src.prior_gpa4)
          : retakeMatch?.current_gpa4 != null
            ? Number(retakeMatch.current_gpa4)
            : gradedMatch?.gpa4 != null
              ? Number(gradedMatch.gpa4)
              : null;
      const priorScore =
        src.prior_score != null
          ? Number(src.prior_score)
          : retakeMatch?.current_score != null
            ? Number(retakeMatch.current_score)
            : gradedMatch?.score != null
              ? Number(gradedMatch.score)
              : null;

      state.gpa.activeCourses.push({
        id: nextGpaUid("crs"),
        code,
        name: String(src.name || code),
        credits,
        catalog: String(src.catalog || ""),
        source: "plan",
        is_custom: false,
        is_user_added: true,
        is_retake: isRetake,
        prior_gpa4: priorGpa4,
        prior_score: priorScore,
        included: true,
        targetLetter: "B+",
        manualScore: null,
        components: cloneDefaultComponents(src.default_components),
      });
      existingCodes.add(code);
      addedCount += 1;
    }

    if (addedCount > 0) {
      renderGpaAddCourseSelect();
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      const skipNote = skippedNonGpa > 0 ? ` (bỏ qua ${skippedNonGpa} môn 0 TC/không tính GPA)` : "";
      showToast(`Đã thêm ${addedCount} môn từ ${sourceLabel}${skipNote}`);
    } else {
      showToast(`Tất cả môn tính GPA trong ${sourceLabel} đã có sẵn trong bảng tính.`);
    }
  }

  function renderGpaScaleTable() {
    const tbody = $("gpaScaleTableBody");
    if (!tbody) return;
    const scale = getGpaScale();
    tbody.innerHTML = scale
      .map(
        (row) => `
          <tr>
            <td class="num"><strong>${escapeHtml(row.letter)}</strong></td>
            <td class="num">${Number(row.min_score).toFixed(1)} – ${Number(row.max_score).toFixed(1)}</td>
            <td class="num">${Number(row.gpa4).toFixed(1)}</td>
            <td>${escapeHtml(row.label || "")}</td>
          </tr>`
      )
      .join("");
  }

  function renderGpaFull() {
    if (!$("viewGpa")) return;
    if ($("inpGpaTargetCum") && document.activeElement !== $("inpGpaTargetCum")) {
      $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
    }
    if ($("chkGpaShowB")) {
      $("chkGpaShowB").checked = state.gpa.showBRetakes;
    }
    renderGpaProgramStrip();
    renderGpaAddCourseSelect();
    syncGpaCalcModeUi();
    renderGpaActiveCoursesList();
    renderGpaRetakesList();
    renderGpaAuditTable();
    renderGpaScaleTable();
    updateGpaSummaryInPlace();
  }

  function syncGpaStudioWithWorkspace() {
    if (!$("viewGpa")) return;
    const summary = getFallbackGpaSummary();
    const key = getGpaStorageKey(summary);
    const fp = computeGpaDataFingerprint(summary);
    if (state.gpa.initializedKey !== key) {
      closeGpaProgramPicker();
      initGpaStateForWorkspace(key, summary, false);
      renderGpaFull();
      return;
    }
    if (state.gpa.dataFingerprint !== fp) {
      state.gpa.dataFingerprint = fp;
      renderGpaProgramStrip();
      renderGpaAddCourseSelect();
      renderGpaRetakesList();
      renderGpaAuditTable();
      updateGpaSummaryInPlace();
      return;
    }
    renderGpaProgramStrip();
    renderGpaAddCourseSelect();
    updateGpaSummaryInPlace();
  }

  function autoAssignCourseTargets() {
    const p = computeGpaProjection();
    const gradedByCode = new Map();
    for (const g of p.summary?.graded_courses || []) {
      if (g?.code) gradedByCode.set(String(g.code).trim().toUpperCase(), g);
    }

    const pendingEntries = [];
    for (const course of state.gpa.activeCourses) {
      const tc = Math.max(0, Number(course.credits) || 0);
      if (!course.included || tc <= 0) continue;
      const ev = evaluateGpaCourse(course);
      if (ev.isCompleted) continue;

      let achievable = [...GPA_AUTO_STEPS];
      if (ev.status === "pending" && typeof ev.calcForLetter === "function") {
        const filtered = GPA_AUTO_STEPS.filter((l) => ev.calcForLetter(l).kind !== "impossible");
        if (filtered.length) achievable = filtered;
        else achievable = ["D"];
      }
      const code = String(course.code || "").trim().toUpperCase();
      const gradedRec = code ? gradedByCode.get(code) : null;
      const isPriorCounted =
        (course.is_retake && course.prior_gpa4 != null) ||
        Boolean(gradedRec && gradedRec.counted_in_gpa);
      const rawPrior =
        course.prior_gpa4 != null
          ? Number(course.prior_gpa4)
          : gradedRec?.gpa4 != null
            ? Number(gradedRec.gpa4)
            : 0;
      const floor = isPriorCounted ? Math.max(0, Math.min(4, Number.isFinite(rawPrior) ? rawPrior : 0)) : 0;

      pendingEntries.push({
        course,
        ev,
        credits: tc,
        floor,
        achievable,
        stepIdx: 0,
      });
    }

    if (!pendingEntries.length) {
      showToast("Không có môn đang học chưa có điểm để chia mục tiêu.");
      return;
    }

    const targetPts4 = p.targetCum * p.projGpaCredits;
    const achievedPts = () => {
      let pts = p.fixedPts4;
      for (const e of pendingEntries) {
        const g4 = GPA_LETTER_4[e.achievable[e.stepIdx]] ?? 0;
        pts += e.credits * Math.max(0, g4 - e.floor);
      }
      return pts;
    };
    const nextImprovingIdx = (entry) => {
      for (let i = entry.stepIdx + 1; i < entry.achievable.length; i += 1) {
        const g4 = GPA_LETTER_4[entry.achievable[i]] ?? 0;
        if (g4 > entry.floor + 1e-9) return i;
      }
      return -1;
    };

    // Start at the lowest achievable step and evenly bump the lowest effective-grade course (prefer higher credits)
    let guard = 0;
    while (achievedPts() < targetPts4 - 1e-9 && guard < 200) {
      guard += 1;
      const candidates = pendingEntries.filter((e) => nextImprovingIdx(e) !== -1);
      if (!candidates.length) break;
      candidates.sort((a, b) => {
        const gA = Math.max(a.floor, GPA_LETTER_4[a.achievable[a.stepIdx]] ?? 0);
        const gB = Math.max(b.floor, GPA_LETTER_4[b.achievable[b.stepIdx]] ?? 0);
        if (Math.abs(gA - gB) > 1e-9) return gA - gB;
        return b.credits - a.credits;
      });
      const pick = candidates[0];
      pick.stepIdx = nextImprovingIdx(pick);
    }

    const reached = achievedPts() >= targetPts4 - 1e-9;
    for (const e of pendingEntries) {
      const nextLetter = e.achievable[e.stepIdx];
      e.course.targetLetter = nextLetter;
      const card = document.querySelector(`[data-gpa-course-id="${e.course.id}"]`);
      const sel = card?.querySelector("[data-course-target]");
      if (sel) sel.value = nextLetter;
      updateGpaCourseCardInPlace(e.course.id);
    }

    updateGpaSummaryInPlace();
    saveGpaStateToStorage();

    if (reached) {
      showToast(`Đã tự chia mục tiêu vào ${pendingEntries.length} môn để đạt GPA ${p.targetCum.toFixed(2)}`);
    } else {
      showToast(
        `Đã đặt mục tiêu tối đa khả thi — kết hợp thêm môn cải thiện để đạt ${p.targetCum.toFixed(2)}`
      );
    }
  }

  /* ---- GPA Studio Event Bindings ---- */
  $("gpaScaleTrackBand")?.addEventListener("click", (e) => {
    const milestoneBtn = e.target.closest("[data-track-target]");
    if (milestoneBtn) {
      const val = Number(milestoneBtn.dataset.trackTarget);
      if (!Number.isFinite(val)) return;
      state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, val));
      if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }
    if (e.target.closest("#gpaTrackTargetPin")) {
      const cycle = [3.0, 3.2, 3.6];
      const cur = Number(state.gpa.targetCumGpa4) || 3.2;
      const idx = cycle.findIndex((v) => Math.abs(v - cur) < 0.01);
      const nextVal = cycle[(idx + 1) % cycle.length];
      state.gpa.targetCumGpa4 = nextVal;
      if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = nextVal.toFixed(2);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  // GPA Studio Interactive Bindings (Focus-Preserving In-Place Updates)
  $("inpGpaTargetCum")?.addEventListener("input", (e) => {
    const raw = e.target.value;
    if (raw === "") return;
    const num = Number(raw);
    if (!Number.isFinite(num)) return;
    state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, num));
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaTargetPresets")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-target]");
    if (!btn) return;
    const val = Number(btn.dataset.gpaTarget);
    if (!Number.isFinite(val)) return;
    state.gpa.targetCumGpa4 = Math.max(0, Math.min(4, val));
    if ($("inpGpaTargetCum")) $("inpGpaTargetCum").value = state.gpa.targetCumGpa4.toFixed(2);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnAutoAssignTargets")?.addEventListener("click", () => {
    autoAssignCourseTargets();
  });

  $("btnGpaChangeProgram")?.addEventListener("click", () => {
    if (state.gpa.programPickerOpen) {
      closeGpaProgramPicker();
    } else {
      openGpaProgramPicker();
    }
  });

  $("btnGpaCancelProgram")?.addEventListener("click", () => {
    closeGpaProgramPicker();
    $("btnGpaChangeProgram")?.focus();
  });

  $("inpGpaProgSearch")?.addEventListener("input", (e) => {
    state.gpa.programPickerQuery = e.target.value || "";
    renderGpaProgramPickerOptions();
  });

  $("selGpaProgFaculty")?.addEventListener("change", (e) => {
    state.gpa.programPickerFacultyId = e.target.value || "ALL";
    renderGpaProgramPickerOptions();
  });

  $("selGpaProgMajor")?.addEventListener("change", (e) => {
    state.gpa.programPickerMajorKey = e.target.value || null;
    renderGpaProgramPickerCohorts();
  });

  $("selGpaProgCohort")?.addEventListener("change", () => {
    if ($("btnGpaApplyProgram")) {
      $("btnGpaApplyProgram").disabled = !$("selGpaProgCohort")?.value || state.gpa.programPickerSaving;
    }
  });

  $("btnGpaApplyProgram")?.addEventListener("click", () => {
    const pid = String($("selGpaProgCohort")?.value || "").trim();
    if (!pid) return;
    applyGpaProgramOverride(pid);
  });

  $("btnGpaResetProgram")?.addEventListener("click", () => {
    applyGpaProgramOverride("");
  });

  $("btnGpaImportPlan")?.addEventListener("click", () => {
    importSelectedPlanCoursesToGpa();
  });

  $("gpaAuditFilters")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-audit-filter]");
    if (!btn) return;
    const nextFilter = btn.dataset.gpaAuditFilter || "all";
    if (state.gpa.auditFilter === nextFilter) return;
    state.gpa.auditFilter = nextFilter;
    renderGpaAuditTable();
  });

  $("btnAddSelectedGpaCourse")?.addEventListener("click", () => {
    const sel = $("selAddGpaCourse");
    const code = String(sel?.value || "").trim().toUpperCase();
    if (!code) {
      showToast("Hãy chọn một môn từ danh sách trước khi thêm.");
      return;
    }
    if (state.gpa.activeCourses.some((c) => String(c.code || "").toUpperCase() === code)) {
      showToast(`Môn ${code} đã có trong bảng tính GPA.`);
      return;
    }
    const summary = getFallbackGpaSummary();
    const d1Match = (summary.d1_extra_courses || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const planMatch = (summary.planned_courses || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const candMatch = (state.result?.candidates || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const retakeMatch = (summary.retake_candidates || []).find(
      (c) => String(c.code || "").toUpperCase() === code
    );
    const src = d1Match || planMatch || candMatch || retakeMatch;
    if (!src) return;

    const rawCredits = Number(src.credits);
    if (!Number.isFinite(rawCredits) || rawCredits <= 0 || isNonGpaCourseClient(src)) {
      showToast(`Môn ${code} có 0 TC hoặc không tính GPA nên không thể thêm vào bảng tính.`, "warn");
      return;
    }

    const gradedMatch = (summary.graded_courses || []).find(
      (g) => String(g.code || "").toUpperCase() === code
    );
    const isRetake = Boolean(
      src.is_retake || retakeMatch || (gradedMatch && gradedMatch.counted_in_gpa)
    );
    const priorGpa4 =
      src.prior_gpa4 != null
        ? Number(src.prior_gpa4)
        : retakeMatch?.current_gpa4 != null
          ? Number(retakeMatch.current_gpa4)
          : gradedMatch?.gpa4 != null
            ? Number(gradedMatch.gpa4)
            : null;
    const priorScore =
      src.prior_score != null
        ? Number(src.prior_score)
        : retakeMatch?.current_score != null
          ? Number(retakeMatch.current_score)
          : gradedMatch?.score != null
            ? Number(gradedMatch.score)
            : null;

    state.gpa.activeCourses.push({
      id: nextGpaUid("crs"),
      code,
      name: String(src.name || code),
      credits: rawCredits,
      catalog: String(src.catalog || ""),
      source: src.source || (d1Match ? "d1" : planMatch ? "plan" : "catalog"),
      is_custom: false,
      is_user_added: true,
      is_retake: isRetake,
      prior_gpa4: priorGpa4,
      prior_score: priorScore,
      included: true,
      targetLetter: "B+",
      manualScore: null,
      components: cloneDefaultComponents(src.default_components),
    });

    renderGpaAddCourseSelect();
    renderGpaActiveCoursesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
    showToast(`Đã thêm ${src.name || code} (${code}) vào bảng tính GPA`);
  });

  let gpaCustomPresetKey = "20/30/50";

  function syncGpaCustomModalUi() {
    const crVal = Math.max(1, Math.min(12, Math.round(Number($("inpGpaCustomCredits")?.value) || 3)));
    document.querySelectorAll("#gpaCustomCourseModal [data-custom-tc]").forEach((btn) => {
      const match = Number(btn.dataset.customTc) === crVal;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", String(match));
    });
    document.querySelectorAll("#gpaCustomWeightPresets [data-custom-preset]").forEach((btn) => {
      const match = btn.dataset.customPreset === gpaCustomPresetKey;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", String(match));
    });
    const isRetake = Boolean($("chkGpaCustomRetake")?.checked);
    if ($("gpaCustomPriorRow")) $("gpaCustomPriorRow").hidden = !isRetake;
  }

  function openGpaCustomCourseModal(triggerEl = null) {
    const modal = $("gpaCustomCourseModal");
    if (!modal) return;
    const customNum = state.gpa.activeCourses.filter((c) => c.is_custom).length + 1;
    gpaCustomPresetKey = "20/30/50";
    if ($("inpGpaCustomName")) {
      $("inpGpaCustomName").value = "";
      $("inpGpaCustomName").placeholder = `vd: Môn tùy chỉnh ${customNum}`;
    }
    if ($("inpGpaCustomCode")) $("inpGpaCustomCode").value = "";
    if ($("inpGpaCustomCredits")) $("inpGpaCustomCredits").value = "3";
    if ($("selGpaCustomTarget")) $("selGpaCustomTarget").value = "B+";
    if ($("inpGpaCustomScore10")) $("inpGpaCustomScore10").value = "";
    if ($("chkGpaCustomRetake")) $("chkGpaCustomRetake").checked = false;
    if ($("selGpaCustomPrior")) $("selGpaCustomPrior").value = "C";
    if ($("gpaCustomModalErr")) {
      $("gpaCustomModalErr").hidden = true;
      $("gpaCustomModalErr").textContent = "";
    }
    syncGpaCustomModalUi();
    openModal(modal, triggerEl, $("inpGpaCustomName"));
  }

  $("btnAddCustomGpaCourse")?.addEventListener("click", (e) => {
    openGpaCustomCourseModal(e.currentTarget);
  });

  $("btnCloseGpaCustomModal")?.addEventListener("click", () => closeModal($("gpaCustomCourseModal"), true));
  $("btnCancelGpaCustomModal")?.addEventListener("click", () => closeModal($("gpaCustomCourseModal"), true));
  $("gpaCustomCourseModal")?.addEventListener("click", (e) => {
    if (e.target === $("gpaCustomCourseModal")) closeModal($("gpaCustomCourseModal"), true);
    const tcBtn = e.target.closest("[data-custom-tc]");
    if (tcBtn) {
      if ($("inpGpaCustomCredits")) $("inpGpaCustomCredits").value = String(tcBtn.dataset.customTc || 3);
      sfx()?.playTap();
      syncGpaCustomModalUi();
      return;
    }
    const presetBtn = e.target.closest("[data-custom-preset]");
    if (presetBtn) {
      gpaCustomPresetKey = String(presetBtn.dataset.customPreset || "20/30/50");
      sfx()?.playTap();
      syncGpaCustomModalUi();
    }
  });
  $("inpGpaCustomCredits")?.addEventListener("input", syncGpaCustomModalUi);
  $("chkGpaCustomRetake")?.addEventListener("change", () => {
    sfx()?.playToggle(Boolean($("chkGpaCustomRetake")?.checked));
    syncGpaCustomModalUi();
  });

  $("gpaCustomCourseForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const errEl = $("gpaCustomModalErr");
    const showErr = (msg) => {
      if (errEl) {
        errEl.hidden = false;
        errEl.textContent = msg;
      }
    };
    if (errEl) errEl.hidden = true;

    const customNum = state.gpa.activeCourses.filter((c) => c.is_custom).length + 1;
    const rawName = String($("inpGpaCustomName")?.value || "").trim();
    const name = rawName || `Môn tùy chỉnh ${customNum}`;
    const code = String($("inpGpaCustomCode")?.value || "").trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "");
    if (code) {
      const isNonGpaCustomCode =
        /^(?:PE|MI|SK|SA)\d{3}[0-9A-Z]?$/.test(code) ||
        code === "LA0017" ||
        code === "LA0019" ||
        /^SP104[13579]$|^SP105[13579]$/.test(code);
      if (isNonGpaCustomCode) {
        showErr(`Mã ${code} thuộc nhóm không tính vào GPA tích lũy (GDTC / GDQP / 0 TC / Tiếng Anh dự bị).`);
        $("inpGpaCustomCode")?.focus();
        return;
      }
      const dupActive = state.gpa.activeCourses.find(
        (c) => String(c.code || "").trim().toUpperCase() === code
      );
      if (dupActive) {
        showErr(`Môn ${code} đã có trong danh sách học kỳ hiện tại — hãy chỉnh trực tiếp thẻ môn đó.`);
        $("inpGpaCustomCode")?.focus();
        return;
      }
    }
    const credits = Math.round(Number($("inpGpaCustomCredits")?.value));
    if (!Number.isFinite(credits) || credits < 1 || credits > 12) {
      showErr("Số tín chỉ phải nằm trong khoảng 1 – 12 TC.");
      $("inpGpaCustomCredits")?.focus();
      return;
    }
    const targetLetter = String($("selGpaCustomTarget")?.value || "B+").trim();
    const rawScore = String($("inpGpaCustomScore10")?.value || "").trim();
    let manualScore = null;
    if (rawScore !== "") {
      const parsed = Number(rawScore);
      if (!Number.isFinite(parsed) || parsed < 0 || parsed > 10) {
        showErr("Điểm hệ 10 phải nằm trong khoảng 0 – 10.");
        $("inpGpaCustomScore10")?.focus();
        return;
      }
      manualScore = Math.round(parsed * 100) / 100;
    }
    const isRetake = Boolean($("chkGpaCustomRetake")?.checked);
    const priorLetter = String($("selGpaCustomPrior")?.value || "C").trim();
    const priorGpa4 = isRetake ? (GPA_LETTER_4[priorLetter] ?? 2.0) : null;
    const priorScore = isRetake ? (GPA_LETTER_REP10[priorLetter] ?? 6.0) : null;
    const presetDefs = GPA_WEIGHT_PRESETS[gpaCustomPresetKey] || GPA_WEIGHT_PRESETS["20/30/50"];

    const newCourse = {
      id: nextGpaUid("crs"),
      code,
      name,
      credits,
      catalog: "Tùy chỉnh",
      source: "custom",
      is_custom: true,
      is_user_added: true,
      is_retake: isRetake,
      prior_gpa4: priorGpa4,
      prior_score: priorScore,
      included: true,
      targetLetter,
      manualScore,
      components: cloneDefaultComponents(presetDefs),
    };
    state.gpa.activeCourses.push(newCourse);
    if (manualScore !== null && state.gpa.calcMode !== "manual") {
      state.gpa.calcMode = "manual";
      syncGpaCalcModeUi();
    }
    closeModal($("gpaCustomCourseModal"), false);
    renderGpaActiveCoursesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
    sfx()?.playPop("in");
    showToast(`Đã thêm ${name}${code ? ` (${code})` : ""} · ${credits} TC vào bảng tính GPA`);
    const insertedCard = document.querySelector(`[data-gpa-course-id="${newCourse.id}"]`);
    insertedCard?.scrollIntoView?.({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
  });

  $("btnResetGpaState")?.addEventListener("click", () => {
    const summary = getFallbackGpaSummary();
    const key = getGpaStorageKey(summary);
    try {
      localStorage.removeItem(key);
    } catch {
      // Ignore storage errors.
    }
    initGpaStateForWorkspace(key, summary, true);
    renderGpaFull();
    showToast("Đã đặt lại Công cụ Tính GPA về mặc định");
  });

  $("gpaCalcModeSwitch")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-gpa-calc-mode]");
    if (!btn) return;
    const nextMode = btn.dataset.gpaCalcMode === "manual" ? "manual" : "components";
    if (state.gpa.calcMode === nextMode) return;
    state.gpa.calcMode = nextMode;
    syncGpaCalcModeUi();
    for (const c of state.gpa.activeCourses) {
      updateGpaCourseCardInPlace(c.id);
    }
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnGpaCompactToggle")?.addEventListener("click", () => {
    state.gpa.compactCards = !state.gpa.compactCards;
    if (!(state.gpa.expandedCardIds instanceof Set)) {
      state.gpa.expandedCardIds = new Set();
    } else {
      state.gpa.expandedCardIds.clear();
    }
    syncGpaCalcModeUi();
    renderGpaActiveCoursesList();
    saveGpaStateToStorage();
    sfx()?.playToggle(state.gpa.compactCards);
  });

  $("gpaActiveList")?.addEventListener("input", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-manual-score]")) {
      const raw = e.target.value.trim();
      const parsed = raw === "" ? null : Number(raw);
      course.manualScore = parsed !== null && Number.isFinite(parsed) ? parsed : null;
      if (course.manualScore !== null && course.manualScore >= 0 && course.manualScore <= 10) {
        course.targetLetter = scoreToHcmutGrade(course.manualScore).letter;
      }
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const customField = e.target.dataset.customField;
    if (customField === "name") {
      course.name = e.target.value;
      saveGpaStateToStorage();
      return;
    }
    if (customField === "credits") {
      const n = Number(e.target.value);
      course.credits = Number.isFinite(n) && n >= 0 ? Math.min(12, n) : 0;
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const compField = e.target.dataset.compField;
    if (!compField) return;
    const row = e.target.closest("[data-comp-id]");
    if (!row) return;
    const comp = course.components.find((cm) => cm.id === row.dataset.compId);
    if (!comp) return;

    if (compField === "name") {
      comp.name = e.target.value;
    } else if (compField === "weight") {
      const raw = e.target.value;
      comp.weight = raw === "" ? 0 : Number.isFinite(Number(raw)) ? Math.max(0, Number(raw)) : 0;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
    } else if (compField === "score") {
      const raw = e.target.value.trim();
      comp.score = raw === "" ? null : Number.isFinite(Number(raw)) ? Number(raw) : null;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
    }

    // Focus-safe in-place update: NEVER rebuild <input> DOM nodes here!
    updateGpaCourseCardInPlace(courseId);
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaActiveList")?.addEventListener("change", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    if (e.target.matches("[data-course-include]")) {
      course.included = Boolean(e.target.checked);
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }
    if (e.target.matches("[data-course-target]")) {
      course.targetLetter = e.target.value;
      if (course.manualScore !== null) {
        course.manualScore = null;
        const mInp = card.querySelector("[data-manual-score]");
        if (mInp) mInp.value = "";
      }
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("gpaActiveList")?.addEventListener("click", (e) => {
    const card = e.target.closest("[data-gpa-course-id]");
    if (!card) return;
    const courseId = card.dataset.gpaCourseId;
    const course = state.gpa.activeCourses.find((c) => c.id === courseId);
    if (!course) return;

    const expandBtn = e.target.closest("[data-toggle-course-expand]");
    if (expandBtn) {
      if (!(state.gpa.expandedCardIds instanceof Set)) {
        state.gpa.expandedCardIds = new Set();
      }
      const nextExpanded = !state.gpa.expandedCardIds.has(courseId);
      if (nextExpanded) state.gpa.expandedCardIds.add(courseId);
      else state.gpa.expandedCardIds.delete(courseId);
      card.classList.toggle("is-card-expanded", nextExpanded);
      expandBtn.setAttribute("aria-expanded", String(nextExpanded));
      expandBtn.title = getGpaExpandTooltip(nextExpanded);
      expandBtn.setAttribute(
        "aria-label",
        `${nextExpanded ? "Thu gọn" : "Mở rộng"} chi tiết điểm môn ${course.name}`
      );
      sfx()?.playTap();
      return;
    }

    const bumpBtn = e.target.closest("[data-bump-grade]");
    if (bumpBtn && !bumpBtn.disabled) {
      const nextLetter = String(bumpBtn.dataset.bumpGrade || "").trim();
      if (nextLetter && GPA_TARGET_LETTERS.includes(nextLetter)) {
        course.targetLetter = nextLetter;
        const targetSel = card.querySelector("[data-course-target]");
        if (targetSel) targetSel.value = nextLetter;
        updateGpaCourseCardInPlace(courseId);
        updateGpaSummaryInPlace();
        saveGpaStateToStorage();
        sfx()?.playTap();
      }
      return;
    }

    const removeCourseBtn = e.target.closest("[data-remove-course]");
    if (removeCourseBtn) {
      state.gpa.activeCourses = state.gpa.activeCourses.filter((c) => c.id !== courseId);
      renderGpaAddCourseSelect();
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const presetBtn = e.target.closest("[data-weight-preset]");
    if (presetBtn) {
      const preset = GPA_WEIGHT_PRESETS[presetBtn.dataset.weightPreset];
      if (!preset) return;
      const oldScores = course.components.map((cm) => cm.score);
      course.components = preset.map((pItem, idx) => ({
        id: nextGpaUid("cmp"),
        name: pItem.name,
        weight: pItem.weight,
        score: idx < oldScores.length ? oldScores[idx] : null,
      }));
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const autoFillBtn = e.target.closest("[data-auto-fill-weight]");
    if (autoFillBtn) {
      const comps = course.components;
      if (!comps.length) return;
      const getW = (cm) => (Number.isFinite(Number(cm.weight)) ? Math.max(0, Number(cm.weight)) : 0);
      const lastIdx = comps.length - 1;
      const lastWeight = getW(comps[lastIdx]);
      const sumBeforeLast = comps.slice(0, lastIdx).reduce((acc, cm) => acc + getW(cm), 0);
      const total = sumBeforeLast + lastWeight;
      if (sumBeforeLast < 100) {
        comps[lastIdx].weight = Math.round((100 - sumBeforeLast) * 100) / 100;
      } else if (lastWeight > 0 && total > 100 && lastIdx > 0) {
        const excess = Math.round((total - 100) * 100) / 100;
        let largestIdx = 0;
        for (let i = 1; i < lastIdx; i++) {
          if (getW(comps[i]) > getW(comps[largestIdx])) largestIdx = i;
        }
        if (getW(comps[largestIdx]) >= excess) {
          comps[largestIdx].weight = Math.round((getW(comps[largestIdx]) - excess) * 100) / 100;
        } else if (total > 0) {
          let running = 0;
          for (let i = 0; i < lastIdx; i++) {
            const scaled = Math.round((getW(comps[i]) / total) * 100);
            comps[i].weight = scaled;
            running += scaled;
          }
          comps[lastIdx].weight = Math.max(0, 100 - running);
        }
      } else if (total > 0) {
        let running = 0;
        for (let i = 0; i < lastIdx; i++) {
          const scaled = Math.round((getW(comps[i]) / total) * 100);
          comps[i].weight = scaled;
          running += scaled;
        }
        comps[lastIdx].weight = Math.max(0, 100 - running);
      }
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const addCompBtn = e.target.closest("[data-add-comp]");
    if (addCompBtn) {
      if (course.components.length >= 10) return;
      const newComp = {
        id: nextGpaUid("cmp"),
        name: `Thành phần ${course.components.length + 1}`,
        weight: 0,
        score: null,
      };
      if (course.components.length >= 2) {
        course.components.splice(course.components.length - 1, 0, newComp);
      } else {
        course.components.push(newComp);
      }
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const removeCompBtn = e.target.closest("[data-remove-comp]");
    if (removeCompBtn) {
      if (course.components.length <= 1) return;
      const compId = removeCompBtn.dataset.removeComp;
      course.components = course.components.filter((cm) => cm.id !== compId);
      renderGpaActiveCoursesList();
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const clearManualBtn = e.target.closest("[data-clear-manual]");
    if (clearManualBtn) {
      course.manualScore = null;
      const mInp = card.querySelector("[data-manual-score]");
      if (mInp) mInp.value = "";
      updateGpaCourseCardInPlace(courseId);
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("chkGpaShowB")?.addEventListener("change", (e) => {
    state.gpa.showBRetakes = Boolean(e.target.checked);
    renderGpaRetakesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("btnClearGpaRetakes")?.addEventListener("click", () => {
    for (const sel of Object.values(state.gpa.retakeSelections)) {
      sel.selected = false;
    }
    renderGpaRetakesList();
    updateGpaSummaryInPlace();
    saveGpaStateToStorage();
  });

  $("gpaRetakeList")?.addEventListener("change", (e) => {
    const toggleCb = e.target.closest("[data-retake-toggle]");
    if (toggleCb) {
      const code = toggleCb.dataset.retakeToggle;
      const summary = getFallbackGpaSummary();
      const cand = (summary.retake_candidates || []).find(
        (c) => String(c.code || "").toUpperCase() === code
      );
      if (!state.gpa.retakeSelections[code]) {
        state.gpa.retakeSelections[code] = {
          selected: false,
          targetLetter: defaultRetakeTarget(cand?.current_letter),
        };
      }
      state.gpa.retakeSelections[code].selected = Boolean(toggleCb.checked);
      toggleCb.closest("[data-retake-code]")?.classList.toggle("is-selected", Boolean(toggleCb.checked));
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
      return;
    }

    const targetSel = e.target.closest("[data-retake-target]");
    if (targetSel) {
      const code = targetSel.dataset.retakeTarget;
      const summary = getFallbackGpaSummary();
      const cand = (summary.retake_candidates || []).find(
        (c) => String(c.code || "").toUpperCase() === code
      );
      if (!state.gpa.retakeSelections[code]) {
        state.gpa.retakeSelections[code] = {
          selected: false,
          targetLetter: targetSel.value,
        };
      } else {
        state.gpa.retakeSelections[code].targetLetter = targetSel.value;
      }
      const p = computeGpaProjection();
      const rowEl = targetSel.closest("[data-retake-code]");
      const impactEl = rowEl?.querySelector("[data-retake-impact]");
      if (impactEl && cand) {
        const info = formatRetakeImpactInfo(cand, targetSel.value, p.baseGpaCredits, p.curGpa4);
        impactEl.textContent = info.text;
        const helpBtn = rowEl?.querySelector(".inline-help-btn");
        if (helpBtn) {
          const termTag = state.workspaceMeta?.term || state.workspaceMeta?.dot_dk_name || "kỳ này";
          helpBtn.dataset.helpBody = [
            cand.priority_label || "",
            cand.catalog ? `Khối ${cand.catalog}` : "",
            cand.workload != null ? `Độ nặng ${cand.workload}/5` : "",
            cand.open_in_term ? `Đang mở lớp ${termTag}` : "",
            info.title || "",
          ]
            .filter(Boolean)
            .join(" · ");
        }
      }
      updateGpaSummaryInPlace();
      saveGpaStateToStorage();
    }
  });

  $("gpaRetakeList")?.addEventListener("click", (e) => {
    const pinBtn = e.target.closest("[data-pin-retake]");
    if (!pinBtn) return;
    const code = pinBtn.dataset.pinRetake;
    if (!code) return;
    const wasPinned = state.pinnedCodes.has(code);
    if (wasPinned) {
      captureEditStabilityAnchor({ excludeCodes: [code] });
      state.pinnedCodes.delete(code);
      sfx()?.playPop("out");
      showToast(`Đã bỏ ghim ${code}`);
    } else {
      captureEditStabilityAnchor();
      state.pinnedCodes.add(code);
      state.excludedCodes.delete(code);
      sfx()?.playPop("in");
      showToast(`Đã ghim ${code} vào lịch ĐKMH`);
    }
    resetVariantState();
    renderPinChips();
    syncGpaRetakeRowsInPlace(computeGpaProjection().activeCodeSet);
    runSolve();
  });

