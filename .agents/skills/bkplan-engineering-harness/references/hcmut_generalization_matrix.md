# HCMUT School-Wide Generalization Matrix

Authoritative reference for generalizing any feature, rule, or bug fix across all **13 HCMUT Faculties · 68 Majors · 318 Programs (`K2020–K2027`) · 8 Academic Tracks** in BK Plan.

---

## 1. 13 Faculties & Catalog Coverage (`src/hcmut_planner/curricula/index.json`)

| Faculty ID | Faculty Name | Majors | Programs | Representative Course Prefixes & Quirks |
|---|---|---:|---:|---|
| `ck` | Khoa Cơ khí | 6 | 36 | `ME*`, Thermal Engineering orientation blocks, Workshop/Lab half-term schedules |
| `ge` | Khoa Kỹ thuật Địa chất và Dầu khí | 3 | 14 | `GE*`, field trips & concentrated-week Labs |
| `ee` | Khoa Điện - Điện tử | 10 | 50 | `EE*`, heavy Lab/TN alternating weeks, CTQT NUT Japanese (`LA1021–LA3017`, max 2/term) |
| `gt` | Khoa Kỹ thuật Giao thông | 7 | 26 | `TR*`, `ME*`, aerospace/automotive/marine orientation tracks |
| `ch` | Khoa Kỹ thuật Hóa học | 3 | 18 | `CH*`, chemistry/biotech Labs often biweekly or split-term |
| `mt` | Khoa Môi trường và Tài nguyên | 3 | 14 | `EN*`, field/lab modules with sparse week masks |
| `cse` | Khoa Khoa học và Kỹ thuật Máy tính | 3 | 16 | `CO*`, alternating-week Lab subgroups (`A01_A01` vs `A01_A02`), ĐHNB KHMT JP `A01–A02` |
| `im` | Khoa Quản lý Công nghiệp | 4 | 20 | `IM*`, QLCN `IM2xxx–4xxx` are **major courses** (NOT general management B.2.3!) |
| `as` | Khoa Khoa học Ứng dụng | 5 | 16 | `AS*`, `PH*`, `MT*`, `as__vat_ly_ky_thuat__2020` block-quota edge case |
| `ma` | Khoa Công nghệ Vật liệu | 3 | 8 | `MA*`, materials testing Labs on alternating weeks |
| `xd` | Khoa Kỹ thuật Xây dựng | 9 | 50 | `CI*`, 4- and 5-year engineering tracks, structural/construction studio & Lab blocks |
| `vp` | Việt Pháp (PFIEV) | 8 | 34 | `VP*`, 5-year program, dual language (`ENG_GT_700 + FRA_GC`), HK4 & 3 internships |
| `tt` | Chương trình Tiên tiến | 4 | 16 | `TT*` + `CC*`, English-medium multi-prefix sections, CTTT 2024 coarse containers |

**Total**: **13 faculties, 68 majors, 318 programs**. Never assume CSE (`CO*`) or a 4-year `K2024` program is the norm.

---

## 2. 8 Academic Tracks & Class-Group Prefix Families

| Track ID | Program Family | Default Prefix(es) | Special Rules to Preserve |
|---|---|---|---|
| `CQ` | Chuẩn / Đại trà | `L` | Neutral fallback default; PE `L*` |
| `CTTA` | Chất lượng cao / Dạy-học tiếng Anh (OISP) | `CC` | PE `CC*`; K≤24 OISP `SP1041` + `1/9` social skills |
| `DHNB` | Định hướng Nhật Bản | `A` | KHMT JP `A01–A02` vs non-KHMT `A03–A04` (overflow `A05+`); K25+ `LA1049–LA4017` KT+KN pairs; `SP1043` |
| `CNTN` | Kỹ sư Tài năng | `TN`, `L` | Multi-prefix `TN+L`; 0-TC `D.3` seminar/research bucket |
| `CTTT` | Chương trình Tiên tiến | `TT`, `CC` | Multi-prefix `TT+CC`; OISP/English-medium rules |
| `CTQT` | Chương trình Quốc tế | `CN`, `DT`, `CC` | Multi-prefix `CN+DT+CC`; CTQT NUT EE Japanese (`LA1021–LA3017`, max 2/term) |
| `PFIEV` | Kỹ sư Việt - Pháp | `VP` | 5-year curriculum; dual language exit; HK4 + 3 internships |
| `SN` | Song ngành | `L`, `K` | Multi-prefix `L+K` |

**Extended & Dynamic MyBK Prefixes**: Always preserve support for `DTQ`, `CCQ`, `VL`, `TX`, `TC`, `QT`, `AP`, `B`, `C`, `D`, `P` and workspace-discovered prefixes (`[A-Za-z]{1,4}`) with exact prefix-boundary matching (never let `DT` match `DTQ` or `C` match `CC`).

---

## 3. Course Types, Constraints & Time/Week Dimensions

### 3.1. Credit-Bearing Knowledge Blocks
- Mandatory blocks: `general_science`, `general_politics`, `major_foundation`, `major_core`, `internship_thesis`.
- Elective blocks: `management` (B.2.3 max 1 course, protecting QLCN `IM2xxx–4xxx` and exempt TCTD like `IM1021`), `major_elective` (TCCN, respecting OR-branch quotas), `free_elective` (TCTD under QĐ 2928 + HĐHV, pairwise content-conflict guards).
- 11-credit floor warning excludes 0-TC courses and `LA0017`/`LA0019`.

### 3.2. 9 Zero-Credit Buckets (`rules/zero_credit.py`)
`pe` (`PE1003/1005/1007` etc.), `defense` (`MI1003`), `cntn_d3`, `jp_lang`, `jp_culture` (`SP1043`), `sk_skills` (`SK1001–SK4003` for K25+), `sp_oisp` (`SP1041` + 9 social skills for K≤24 OISP), `shcd` (`SA0001–SA0009`, distinct from non-schedulable `SA4001` CTXH), `remedial_en` (`LA0017`/`LA0019`).

### 3.3. 4 Prerequisite Rule Kinds
- `TQ` (`prerequisite`): must be effectively passed (grade >= D / MT / DT, or active when `assume_current_term_passed=True`).
- `HT` (`prior`): satisfied by prior attendance/attempt (even grade `F` counts as attempted!).
- `SH` (`corequisite`): hard coupling — taking course A requires B passed/D1 or co-scheduled in the same term.
- `KN` (`recommended`): soft warning / optional filter for specialty courses; never hard-blocks non-specialty required courses.

### 3.4. Week Dimension (`weeks` / `weeks_raw`) — School-Wide Patterns
All scheduling conflict, deduplication, campus-switch, lunch-break, and diagnostic code must reason over `(day, period, week)` via `domain/schedule.py`:
1. **Alternating-week Labs (even/odd weeks)**: CSE (`CO2039` + `CO2017`), EE, CK, CH, XD, MA, GE, MT, VP, TT (e.g., `A01_A01` even weeks vs `A01_A02` odd weeks). Must NEVER be deduplicated away as identical sections, and two courses on disjoint weeks must be co-schedulable.
2. **Half-semester split courses**: First-half vs second-half terms (e.g., `MI1003` GDQP, political courses, workshop practice, seminars, `SA000x` SHCD, `SK*`/`SP*`).
3. **Cross-campus CS1 ↔ CS2 travel**: Two slots on the same weekday at CS1 and CS2 conflict on `min_gap_periods` / `forbid_same_day_switch` and increment `campus_switches` **only when they share at least one week**.
4. **Lunch break (`P6–P7`)**: Flagged only when a course occupying `P6` and a course occupying `P7` actually co-occur in at least one common week.
5. **Conservative safety fallback**: If **either** slot has empty/unparsed `weeks` (`()`), `slots_share_week` MUST return `True` so missing data never silently produces an illegal overlap on MyBK.

---

## 4. Regression Testing Checklist Before Sign-Off

When fixing any planner/rules/catalog/UI bug:
- [ ] Tested the user's reported case **and** at least 2–3 other faculties/tracks/course classes.
- [ ] Tested empty/missing/malformed inputs (e.g., `weeks=()`, `weeks_raw="Chưa xếp"`, unknown campus, partial workspace).
- [ ] Verified no duplicate rule logic across `domain`, `rules`, `catalog`, `planner`, `mybk`, `app`.
- [ ] Checked `tests/test_web_bundle_sync.py` (6-layer DAG + 16-module JS bundle sync) and full `pytest`.
