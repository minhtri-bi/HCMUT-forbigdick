# HCMUT DKMH Planner — Calendar-First Student UX Architecture (`DESIGN.md`)

## 1. Core UX Paradigm — Calendar Front-and-Center
- **Live Weekly Timetable as Hero Canvas**: The right ~70% stage immediately renders the merged `rowspan` weekly schedule (`Thứ 2 – Thứ 6/7`) on load. Selecting any suggested plan on the left updates the calendar instantaneously without tab switching or scrolling.
- **Direct Manipulation on Calendar Blocks**: Clicking any class block directly on the weekly grid opens a contextual course card showing room, campus, clock range, role (`Đ1 giữ nguyên`, `Đ1 đổi nhóm`, `Đăng ký mới Đ2`, `Học cải thiện`), and 1-click `★ Ghim bắt buộc` / `✕ Bỏ môn này` controls that automatically re-solve schedules.
- **Zero Sidebar Form Wall**:
  - `Hồ sơ học vụ` (credits earned, active term, projected TCTL, GPA, Đợt 1 courses) lives in a compact clickable header pill (`SV Năm 3 · 57 TC · Đ1: 5 môn ▾`) opening an on-demand popover.
  - Primary constraints live in a single clean **Quick Filter Bar** (`Hướng học`, `Tín chỉ`, `Độ nặng`, `Lớp`, plus 1-click toggle pills `Bỏ Đồ án 1 TC`, `Học cải thiện`, `Giữ nguyên Đ1`, `Bỏ Giải tích 2`) that **auto-solve on change**.
  - Secondary HCMUT rules (`Đổi Đ1 tối đa`, `Nghỉ chuyển CS`, cổng TCTL, ẩn hổng nền tảng, chuỗi Chính trị, cấm chuyển CS) reside cleanly in the **Slide-Over Settings Drawer** (`Tùy chỉnh`).
- **Dual-Mode Left Rail (`340px`)**:
  - `Gợi ý lịch (N)`: clean ranked plan cards with credit filters and keyword search.
  - `Chọn môn (N)`: card-based interactive course picker right next to the live calendar with instant pin/exclude buttons.
- **Friendly Stage Views**:
  - `Lịch tuần` (default), `Cách bấm Đ2` (interactive step-by-step Đợt 2 checklist persisted in `localStorage` + Excel CSV export), and `Môn bị loại` (plain-Vietnamese conflict & exclusion explanations).

## 2. Visual Tokens & Accessibility
- **Bright Modern Consumer Calendar Palette**: canvas `#F6F8FB`, white surfaces `#FFFFFF`, muted wells `#F1F5F9`, borders `#E2E8F0` / `#CBD5E1`, primary ink `#0F172A`, primary action `#2563EB`.
- **Distinct Pastel Timetable Roles**: `d1_keep` (`#F1F5F9`), `d1_swap` (`#FEF3C7`), `focus` (`#DCFCE7`), `retake` (`#DBEAFE`), `light` (`#F3E8FF`).
- **Ergonomics & Hard Rules**: 100% offline local system font stack, zero `font-style: italic`, zero `transition: all`, `:focus-visible` outlines, `scroll-padding-top: 72px`, `prefers-reduced-motion`, modal focus trap + `Esc` focus return, URL hash state sync (`#view=&rank=&tc=&q=`), and full single-scroll mobile reflow (`<= 980px`) with `0px` horizontal overflow.
