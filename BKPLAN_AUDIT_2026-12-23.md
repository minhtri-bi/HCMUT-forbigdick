# BK Plan — Báo cáo Audit Lỗi Mới & Đợt Deploy 2026-12-23

**Ngày:** 2026-12-23  
**Base commit:** `d069babb08ed620c4105604fec2a6ffb620a58ee` (`origin/main` trước khi deploy)  
**Trạng thái:** Đã sửa và xác minh cục bộ nhóm lỗi ưu tiên cao (`560ff04` → `8a2ebe3`); các lỗi còn lại bên dưới được ghi nhận để xử lý trong PR tiếp theo nhằm giữ nhánh deploy trong ngân sách `<= 32` file của `scripts/check_harness.py`.

---

## Phần 1: Các lỗi mới phát hiện CHƯA sửa (tách PR tiếp theo)

### 1.1. P1 — Tampermonkey Userscript (`1.2.7` → `1.2.8`)

Cần tách thành PR riêng vì việc nâng version userscript đòi hỏi đồng bộ 3 nơi (`@version`, `SCRIPT_VERSION`, `TM_EXPECTED_VERSION`), 7 file test gắn cứng `"1.2.7"`, và chạy `scripts/add_changelog.py --tm` theo hợp đồng `AGENTS.md`.

| Vị trí | Nguyên nhân gốc | Ảnh hưởng tới sinh viên | Hướng sửa đề xuất |
| --- | --- | --- | --- |
| `src/hcmut_planner/web/tm/01_readonly_guard.js:20-21` | `DOT_CODE_FIND_RE` và `DOT_CODE_TEST_RE` (`/\b((?:HK\|DT)\d{3}_[A-Z0-9]+)\b/gi`) thiếu ký tự `Đ` tiếng Việt và hậu tố ghép có dấu `_` (ví dụ `HK262_Đ2`, `HK262_D2_BS`). | Trợ lý có thể không nhận diện hoặc không tô sáng hàng đợt ĐKMH có chữ `Đ` tiếng Việt / đợt bổ sung ghép trên MyBK. | Mở rộng pattern cho `Đ` và hậu tố ghép (ví dụ `[A-ZĐ0-9]+(?:_[A-ZĐ0-9]+)*`), giữ nguyên chốt chỉ đọc 1 `.click(`. |
| `src/hcmut_planner/web/tm/02_schedule_and_codes.js:12,495-501` | `MAIN_DOT_RE` (`/^HK(\d{3})_(D(\d+)\|HC\|BS)$/i`) và `normalizeDotCode` chưa chấp nhận `Đ`, `DC`, `HC\d*`, `BS\d*` và chưa gấp `Đ` → `D`. | Khi đối chiếu mã đợt từ BK Plan với bảng DOM MyBK, mã `HK262_Đ2` và `HK262_D2` bị coi là khác nhau. | Mở rộng `MAIN_DOT_RE` và gấp `Đ` → `D` trong `normalizeDotCode`. |
| `src/hcmut_planner/web/tm/04_dom_scanners.js:500-515,615,660` | `scoreFallbackDotCode` xếp `HC (35) > BS (30)` (ngược với backend `BS > HC`), đồng thời đẩy mã khớp trực tiếp mà chưa qua `normalizeDotCode`. | Khi không có `dotCode` chính xác, trợ lý có thể chọn nhầm đợt Hiệu chỉnh thay vì đợt Bổ sung mới hơn. | Đổi điểm `BS (35) > HC (30)`, hỗ trợ `DC`/`D<n>_BS`/`D<n>_HC` đồng bộ với `mybk/dot_selection.py`, và gọi `normalizeDotCode` trước khi lưu/so khớp. |

**Checklist đồng bộ khi mở PR Tampermonkey `1.2.8`:**
- Bump `@version` (`src/hcmut_planner/web/tm/00_meta.js:4`), `SCRIPT_VERSION` (`src/hcmut_planner/web/tm/01_readonly_guard.js:2`), và `TM_EXPECTED_VERSION` (`src/hcmut_planner/web/js/04_planner_grid.js`).
- Cập nhật kỳ vọng `"1.2.7"` → `"1.2.8"` ở 7 file test: `tests/test_dkmh_highlighter.py`, `tests/test_ui_audit_fixes.py`, `tests/test_wave4_modular_tampermonkey.py`, `tests/test_five_year_curriculum_horizon.py`, `tests/test_updates_docs_and_copy.py`, `tests/test_share_modal_tm.py`, `tests/test_share_tm_live_reconciliation.py`.
- Rebuild bundle bằng `uv run python scripts/build_web_bundle.py`, thêm test `HK262_Đ2`/`HK262_Đ3` và `BS > HC > D3 > D2`, và chạy `uv run python scripts/add_changelog.py --tm ...`.

---

### 1.2. P2 — Backend / Domain / Rules / Public Routes

| Vị trí | Nguyên nhân gốc | Ảnh hưởng | Hướng sửa đề xuất |
| --- | --- | --- | --- |
| `src/hcmut_planner/domain/text.py:49-82` | `is_summer_term` (dòng 65) khớp mọi cụm 3 chữ số kết thúc bằng `3` (ví dụ `HK_713`, `Phòng 203`) do thiếu giới hạn năm học `18..39` và biên `_`; `canonical_term` (dòng 70-81) chưa chuẩn hóa mã 5 chữ số `20262` hay chuỗi dài `Học kỳ X Năm học YYYY-YYYY`. | Chuỗi chứa mã phòng hoặc `hocKyId` kết thúc bằng `3` có thể bị nhận nhầm là học kỳ hè (HK3); chuỗi học kỳ dài chưa được quy về `HKxxx`. | Dùng chung logic biên năm `18..39` và chặn `HK_\d+` (đồng bộ với `domain/calendar_math.py`), bổ sung nhánh `Học kỳ X Năm học YYYY-YYYY` và `20\d{2}[123]` cho `canonical_term`. |
| `src/hcmut_planner/rules/registration_profile.py:24-36` | `_parse_term_pair` dùng `re.search(r"(?:HK)?(\d{2})([123])", compact)` sau khi xóa `_`, khiến chuỗi `HK_712` bị parse thành `(2071, 2)` và bỏ sót dạng dài tiếng Việt (`Học kỳ 1/2/3 Năm học ...`). | Nếu dữ liệu đầu vào là mã nội bộ `HK_712` hoặc tiêu đề tiếng Việt đầy đủ, `_term_step_ahead` tính sai bước nhảy học kỳ. | Tái sử dụng `parse_semester_number(..., default=0)` từ `domain/calendar_math.py` thay vì tự parse regex cục bộ. |
| `src/hcmut_planner/app/routes_public.py:75-86` | Nhánh `/static/` gọi `handler._send_bytes(...)` mà không gửi `Cache-Control: no-cache` (khác với `/docs`, `/api/updates`, `/api/campus-news`). | Trình duyệt/CDN có thể giữ cache cũ của các file không gắn `?v=` như `/static/bkplan-dkmh-highlighter.user.js`, làm chậm việc phát hiện bản cập nhật userscript. | Gửi `Cache-Control: no-cache` cho `/static/*.user.js` (hoặc toàn bộ `/static/` khi không dùng filename hash). |
| `src/hcmut_planner/catalog/demo.py:416-421` | Default tĩnh `term="HK262"`, `dot_dk_name="HK262 · Demo CTĐT ..."`, `available_dots=("HK262 · Đợt 2 (Demo)",)`, `active_term="HK261"`. | Dữ liệu demo sẽ lỗi thời khi sang học kỳ mới (`HK263`, `HK271`). | Suy diễn từ `format_semester_label(parse_semester_number(None))` và học kỳ liền trước thay vì hardcode. |
| `src/hcmut_planner/planner/eligibility.py:1698-1700,1779` | Default tĩnh `term="HK262"`, `dot_dk_name="HK262_D2"`, `active_term="HK261"`, và ghi chú `"Nạp từ dữ liệu HK262_D2 đã quét chỉ đọc trước đó."`. | Khi gọi hàm không truyền `term`/`dot_dk_name`, metadata fallback hiển thị sai học kỳ/đợt cũ. | Dùng học kỳ hiện hành động và sinh ghi chú từ biến `dot_dk_name`/`term` thực tế. |

---

### 1.3. P2 — Frontend MyBK Monitor & Seat Radar

| Vị trí | Nguyên nhân gốc | Ảnh hưởng tới sinh viên | Hướng sửa đề xuất |
| --- | --- | --- | --- |
| `src/hcmut_planner/web/js/15_mybk_monitor.js:66-71` | `formatPeakStartShort(isoStr)` trả về chuỗi cứng `"09:00 08/12"` khi thiếu dữ liệu hoặc sai định dạng ISO. | Hiển thị sai mốc giờ cao điểm thực tế, gây hiểu nhầm rằng MyBK từng cao điểm ngày `08/12`. | Trả về `"--"` hoặc `""` khi không parse được ISO thay vì mốc ngày giả. |
| `src/hcmut_planner/web/js/15_mybk_monitor.js:749-768` | Handler `#btnMonitorCheckNow` đặt `btn.disabled = true; btn.textContent = "Đang đo..."` nhưng không có khối `finally` gọi `syncMonitorCheckButtonUi()` (chỉ gọi trong `catch`). | Nếu API trả HTTP 200 nhưng thiếu `res.monitor` và không có `retry_after_s > 0`, nút kiểm tra bị kẹt ở trạng thái `"Đang đo..."` vô hạn. | Thêm `finally { syncMonitorCheckButtonUi(); }` (tránh ghi đè khi cooldown ticker vừa bật). |
| `src/hcmut_planner/web/js/16_seat_radar.js:826-832` | `discoverSig` chỉ ghép `${state.selectedRank \|\| 1}\|${state.result?.clusters?.[0]?.rubric_score ?? ""}`, thiếu `state.workspaceEpoch`. | Khi đổi sang workspace/tài khoản khác có cùng `selectedRank` và `rubric_score`, Radar Slot không tự discover lại danh sách môn cần theo dõi. | Đưa `state.workspaceEpoch` (và `state.workspaceMeta?.term \|\| ""`) vào `discoverSig`. |
| `src/hcmut_planner/web/js/16_seat_radar.js:996-1003` | `#btnRadarOpenLogin` gọi thẳng `openModal($("loginModal"))`, bỏ qua `resetLoginModalTransientState()` và `applyDeploymentModeUi()`. | Có thể giữ lại banner/hint/ngữ cảnh quét nhanh cũ từ lần mở modal trước thay vì khởi tạo sạch như nút `#btnOpenLogin`. | Chuyển sang gọi `$("btnOpenLogin")?.click()` (hoặc gọi `resetLoginModalTransientState()` + `applyDeploymentModeUi()` trước khi `openModal`). |

---

## Phần 2: Các lỗi đã phát hiện & ĐÃ SỬA trong đợt deploy 2026-12-23

Nhánh `main` gồm 5 commit trước khi thêm file báo cáo này:

1. **`560ff04` — Giao diện nền khuôn viên, bo góc & độ tương phản**
   - Sửa lỗi user báo #1 (nền sau mờ đục): bỏ `opacity: 0.3` trên canvas trong workspace (`01_campus_scene.css`), khôi phục blur nhẹ cho lớp kính nền.
   - Sửa lỗi user báo #2 (góc bo lệch & ô đen vuông quanh slot): đồng bộ bán kính `.stage-bar`/`.stage` (`20px`) và `.calendar-foot-bar`/`.calendar-card` (`14px`), làm trong suốt `td:has(.slot-block)` và `.bkal-week-grid-wrap`, bổ sung bo góc cho ô góc bảng và gradient fill cho `.slot-block`/`.bkal-grid-card`.
   - Sửa lỗi tương phản chữ đảo ngược sáng/tối ở `day`/`dusk`/`night` (`01b_campus_scene.js`), sửa token `"hover"` → `"card-hover"`, guard null cho `.campus-wish` (`10_bkalendar.js`), bỏ `padding: 2.5px` lẻ (`06_bkalendar.css`), đồng bộ `.filter-bar::before` desktop (`10_responsive.css`).

2. **`5c9f17c` — Tự động nhận đợt ĐKMH mới nhất & chuẩn hóa học kỳ/tuần**
   - Sửa lỗi user báo #3 (`HK262 Đ2` không tự cập nhật): tách logic thuần sang `src/hcmut_planner/mybk/dot_selection.py` (L4, giảm `mybk/parsers.py` xuống 1956 dòng), hỗ trợ tên đợt tiếng Việt & đợt ghép (`Đợt N`, `Đăng ký đợt N`, `Hiệu chỉnh`, `Điều chỉnh`, `Bổ sung`, `Nhu cầu`, `_D2_BS`, `_Đ2`, `Học kỳ X Năm học YYYY-YYYY`), thứ tự `NC < D1 < D1_HC < D2 < D2_HC < D3 < HC/DC < BS < D2_BS`, không ưu tiên `hocKyId` cũ hoặc ghim `fallback_dot_hint` khi không truyền `explicit_dot_hint`.
   - Sửa lỗi audit mới phát hiện: `parse_week_mask` cho mặt nạ tuần ISO 2 chữ số (`--02--04--`, `----38----`), rollover năm **52 tuần (2025)** và **53 tuần (2026)** trong `parse_week_pipe_string`, không lùi buổi tháng 1 của HK1 về tháng 9 khi bundle có tuần ISO `>= 30`, TKB `(Hiện hành)` không cần dấu `-`, `_exam_rows` nhận `namHoc="2025-2026"` & thời lượng float nguyên `90.0`, `exam_events_locked` chuẩn hóa `HKxxx`, `fetch_extra_courses` truyền `ws.term` thay vì `ws.dot_dk_name`, và `SeatFeedHub._latest_numeric_dot` tiến đơn điệu theo `(term, dot_id)`.

3. **`a07a348` — Xuất lịch nhanh, Share→TM `week_list`, chống dính mã đợt cũ & reset trạng thái**
   - `#btnQuickExportIcs` / `#btnQuickExportGcal` tự đặt `source="plan"`, thu gọn paste và `await refreshCalendarPreview("plan")` trước khi xuất; toast lỗi/thông tin khi gọi ngoài tab BKalendar.
   - `loadGoogleGsiScript` dọn `gsiLoadPromise` và xóa `<script>` lỗi trên mọi nhánh reject để thử lại được; đóng paste toggle tự refresh preview.
   - Share→TM (`05_dkmh_guide_and_excluded.js`) đọc `s.week_list` (fallback `s.weeks`) thay vì làm rớt toàn bộ tuần học.
   - Dùng `state.quickRefreshDotHint` + `resetLoginModalTransientState()` / `resolveLoginModalDotHint()` / `resetWorkspaceTransientUiState()` để không dính mã đợt cũ vào `#inpDotHint`, chỉ fallback `dot_dk_name` khi retry `onlyCodes`, xóa `HK262`/`HK262_D2` tĩnh khỏi `#headerTermPill` & `#calDkmhTitle`, bump `?v=20261223auditfix` đồng bộ cả 3 asset.
   - Xóa `document.body.dataset.feesPending` khi budget không hợp lệ hoặc `/api/solve` lỗi; tự kiểm tra lại SAT 1 lần cho mỗi `(satSig, category)` khi khối Roadmap đang mở; guard `origin?.isConnected`, `#inpMaxD1Edits` rỗng, `#btnCloseCoursePop` trả focus (`true`), và reset `examSchedule` khi mất phiên MyBK.
   - Bổ sung mock thiếu từ `d069bab` trong `tests/test_wave4_frontend_ssot.py`.

4. **`7388756` — Changelog triển khai**
   - Thêm entry tiếng Việt (không dùng `--tm` do chưa sửa userscript) vào `src/hcmut_planner/web/changelog.json`.

5. **`8a2ebe3` — Rejection ViewTransition & đồng bộ test cũ**
   - Bắt rejection `.ready`/`.finished`/`.updateCallbackDone` của `document.startViewTransition` trong `01_theme_studio.js`.
   - Cập nhật `tests/test_phase2_mybk_runtime.py` khớp hợp đồng chọn đợt đóng mới nhất khi không truyền hint (và giữ ghim khi có hint).
   - Lọc `page.expect_response` theo đúng mã môn của block đích trong `tests/test_workspace_concurrency.py`.

---

## Bằng chứng xác minh local (trước khi push)

- `uv run python scripts/build_web_bundle.py --check`: `OK` (`app.js` 19 module, `styles.css` 16 partial, `bkplan-dkmh-highlighter.user.js` 7 source; TM giữ nguyên 1 `.click(` / 3-way version `1.2.7`).
- `BKPLAN_BASE=origin/main uv run python scripts/check_harness.py`: `errors: []`, `warnings: []` (`changed_paths: 30/32`, `added_lines: 1354`, `removed_lines: 553`, `net_lines: 801/1000`, `new_source_files: 1`, `refactor_move: true`).
- `ruff format --check` (`166 files already formatted`), `ruff check`, `ty check src`, `node --check` trên `app.js`, `sfx.js`, `bkplan-dkmh-highlighter.user.js`: pass 100%.
- `BKPLAN_BASE=origin/main uv run pytest -q`: **`900 passed in 500.29s (0:08:20)`** (0 failed, 0 skipped).
- Lưu ý quy trình: CLI `research` không có sẵn trong VM (`no-research-cli`).
