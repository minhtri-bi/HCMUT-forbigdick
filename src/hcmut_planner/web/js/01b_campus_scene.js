/* Campus clock, atlas renderer and hidden interaction targets. */

  // Each atlas contains three panoramic views of the same campus: day, dusk, night.
  // Map the Vietnam clock to adjacent views, including sunrise in reverse order.
  const campusLightStops = [
    [0, 2], [300, 2], [360, 1], [420, 0], [990, 0], [1065, 1], [1140, 2], [1320, 2], [1440, 2],
  ];

  function campusLight(now) {
    const minute = (Math.floor(now / 60000) + 7 * 60) % 1440;
    const next = campusLightStops.findIndex(([at]) => at > minute);
    const [from, base] = campusLightStops[next - 1];
    const [to, overlay] = campusLightStops[next];
    const blend = (minute - from) / (to - from);
    const wait = base === overlay ? to - minute : 1;
    return { base, overlay, blend, minute, delay: wait * 60000 - now % 60000 };
  }

  // All moving art shares the existing 120-row foreground and its pause lifecycle.
  function drawCampusRush(ctx, t, center, scale, cs1) {
    const lamps = cs1 ? [348, 396, 498, 598] : [270, 343, 436, 527, 592];
    for (const col of lamps) {
      const x = Math.round(center + (col - 448) * scale);
      const y = cs1 ? 54 : 70;
      ctx.fillStyle = "#ffc45440";
      ctx.fillRect(x - 8, y - 5, 16, 10);
      ctx.fillRect(x - 5, y - 8, 10, 16);
      ctx.fillStyle = "#ffdc68";
      ctx.fillRect(x - 4, y - 2, 8, 4);
      ctx.fillStyle = "#fffbd4";
      ctx.fillRect(x - 2, y - 1, 4, 3);
    }
    for (let i = 0; i < 8; i++) {
      const distance = (t * (18 + i % 3) + i * 37) % 225;
      const direction = i % 2 ? 1 : -1;
      const start = cs1 ? direction * 23 : -58;
      const x = Math.round(center + (start + direction * distance) * scale);
      const y = Math.round((cs1 ? 76 : 90) + Math.min(distance / 6, 15) + i % 3);
      const stride = Math.floor(t * 6 + i) % 2;
      ctx.fillStyle = "#15254d";
      ctx.fillRect(x - 2, y - 12 + stride, 5, 4);
      ctx.fillRect(x - 2 - stride, y - 3, 2, 3);
      ctx.fillRect(x + stride, y - 3, 2, 3 - stride);
      ctx.fillStyle = "#ffcd95";
      ctx.fillRect(x - 1 + direction, y - 10 + stride, 3, 3);
      ctx.fillStyle = i % 3 ? "#fff9e6" : "#59caff";
      ctx.fillRect(x - 2, y - 7 + stride, 5, 5);
      ctx.fillStyle = i % 2 ? "#e85a44" : "#3053b5";
      ctx.fillRect(x - 1 - direction * 3, y - 7 + stride, 3, 4);
    }
  }

  function drawCampusWeather(ctx, t, w, night, rain) {
    if (night) {
      for (let i = 0; i < 26; i++) {
        const inset = 12 + (i * 71 % (w * 0.32)) + Math.sin(t + i) * 9;
        const x = Math.round(i % 2 ? inset : w - inset);
        const y = Math.round(55 + 37 * Math.sin(i * 17 + t * 0.5));
        ctx.fillStyle = "#bfff5c55";
        ctx.fillRect(x - 3, y - 3, 8, 8);
        ctx.fillStyle = Math.sin(t * 2 + i) > 0 ? "#ffff92" : "#b4ef63";
        ctx.fillRect(x, y, 2, 2);
      }
    }
    if (rain) {
      ctx.fillStyle = "#bdebffb0";
      for (let i = 0; i < w / 10; i++) {
        const y = Math.floor((i * 47 + t * (72 + i % 5 * 9)) % 128);
        const x = (i * 173 + w - Math.floor(y / 4)) % w;
        ctx.fillRect(x, y, 1, 4);
        ctx.fillRect(x - 1, y + 4, 1, 3);
      }
    }
  }

  function drawCampusSplash(ctx, x, age) {
    const lift = Math.sin(Math.PI * age / 1.6);
    for (let ray = -1; ray <= 1; ray++) {
      ctx.fillStyle = "#fff69a";
      for (let j = 0; j < 14 * lift; j++) {
        ctx.fillRect(x + ray * (j + 6), 65 - j * 2, 2, 3);
      }
    }
    for (let i = 0; i < 22; i++) {
      const p = (age - i % 4 * 0.1) / 1.3;
      if (p < 0) continue;
      const dx = (i % 2 ? 1 : -1) * (22 + i * 13 % 55) * p;
      const dy = (i % 5 + 4) * 27 * p * (1 - p);
      ctx.fillStyle = i % 3 ? "#71eeff" : "#ffffff";
      ctx.fillRect(Math.round(x + dx), Math.round(90 - dy + p * 14), 3, 3);
    }
    ctx.fillStyle = "#d9fbff";
    ctx.fillRect(x - Math.round(43 * lift), 100, Math.round(86 * lift), 2);
  }

  // A ginger campus cat with a blue scarf, drawn once at the first unlock.
  function campusCat() {
    const cat = document.createElement("canvas");
    cat.width = 20;
    cat.height = 18;
    const ctx = cat.getContext("2d");
    const colors = { k: "#282445", o: "#ff963c", w: "#fff2ce", b: "#2483fc", p: "#ff8781" };
    const rows = [
      "      kk        kk",
      "      kok      kok",
      "      kpokkkkkkopk",
      "      kooooowooook",
      "     kooooowwwooook",
      "     kookoowwwokook",
      "     kookwwpwwwkook",
      " kk  kowwwwwwwwwwok",
      "kwk   kwwwwwwwwwwk",
      "kokkkkbbbbbbbbbbk",
      " kokbbbkkoowwwwok",
      "  kkkbkoooowwwwwok",
      "    kkooookwwwwkok",
      "     kooookwwwwkok",
      "      kwwwkkkkwwwk",
      "      kkkk    kkkk",
    ];
    rows.forEach((row, y) => {
      for (let x = 0; x < row.length; x++) {
        if (row[x] === " ") continue;
        ctx.fillStyle = colors[row[x]];
        ctx.fillRect(x, y, 1, 1);
      }
    });
    return cat;
  }

  function initCampusScene() {
    const scene = document.querySelector(".campus-scene");
    const landscape = scene.querySelector(".campus-landscape");
    const life = scene.querySelector(".campus-life");
    const mode = document.getElementById("campusMode");
    const hint = document.getElementById("campusHint");
    const glass = document.getElementById("campusGlass");
    const glassRow = document.getElementById("campusGlassRow");
    const glassValue = document.getElementById("campusGlassValue");
    const ctx = landscape.getContext("2d");
    const sprites = life.getContext("2d");
    if (!ctx || !sprites) {
      mode.disabled = true;
      hint.textContent = "Trình duyệt không hỗ trợ nền";
      return;
    }
    mode.disabled = true;

    const root = document.documentElement;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    const plain = window.matchMedia("(forced-colors: active), (prefers-reduced-transparency: reduce), print");
    const sources = { timetable: "Lịch hiện tại", registration: "Đăng ký đợt 1", default: "Mặc định" };
    const atlas = new Image();
    const shuttle = new Image();
    const brand = document.querySelector(".brand");
    const hit = document.querySelector(".campus-hit");
    const message = document.querySelector(".campus-message");
    const rain = Math.random() < 0.02;
    const secret = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"];
    let minute, cat, neonTimer;
    let taps = 0, lastTap = 0, presses = 0, lastPress = 0, matched = 0, lastKey = 0;
    let splash = -Infinity, boost = -Infinity, jump = -Infinity, shuttleOffset = 0;
    const ambientStops = {
      day: {
        body: "#b9e2ec", recessed: "#d2edf2", pane: "#edf8fa", card: "#fbfeff",
        hover: "#ffffff", float: "#ffffff", control: "#e4f3f6", table: "#dff1f4",
        head: "#c9e8ed", ink: "#17313c", phase: "#5caec1",
      },
      dusk: {
        body: "#75483d", recessed: "#2c2023", pane: "#3c292b", card: "#4d3030",
        hover: "#5b3936", float: "#624039", control: "#352629", table: "#281d23",
        head: "#54352f", ink: "#ffe0bd", phase: "#e29a57",
      },
      night: {
        body: "#081723", recessed: "#0a1521", pane: "#102131", card: "#172b3d",
        hover: "#203950", float: "#28445b", control: "#112337", table: "#091724",
        head: "#162a3e", ink: "#eaf6ff", phase: "#82caff",
      },
    };
    const ambientSurfaceNames = [
      ["recessed", "--glass-recessed"],
      ["pane", "--glass-pane"],
      ["card", "--card-bg"],
      ["hover", "--card-bg-hover"],
      ["float", "--surface-float"],
      ["control", "--control-bg"],
      ["table", "--table-bg"],
      ["head", "--table-head-bg"],
    ];
    function setCampusAmbient(light) {
      const shade = light.base + (light.overlay - light.base) * light.blend;
      const phase = shade < 0.5 ? "day" : shade < 1.5 ? "dusk" : "night";
      const from = shade < 1 ? ambientStops.day : ambientStops.dusk;
      const to = shade < 1 ? ambientStops.dusk : ambientStops.night;
      const step = shade < 1 ? shade : shade - 1;
      const palette = Object.fromEntries(
        Object.keys(from).map((key) => [
          key,
          rgbToHex(mixRgb(hexToRgb(from[key]), hexToRgb(to[key]), step)),
        ])
      );
      const isDark = root.dataset.scheme !== "light";
      const unit = Math.max(0, Math.min(1, shade / 2));
      const bodyMix = isDark ? 0.72 - unit * 0.26 : 0.02 + unit * 0.82;
      const paneMix = isDark ? 0.56 - unit * 0.20 : 0.02 + unit * 0.78;
      const cardMix = isDark ? 0.44 - unit * 0.14 : 0.01 + unit * 0.70;
      const inkMix = isDark ? 0.72 - unit * 0.50 : unit * 0.84;
      const rootStyle = getComputedStyle(root);
      const base = (name) => rootStyle.getPropertyValue(name).trim();
      const mix = (color, amount, original) =>
        `color-mix(in srgb, ${color} ${Math.round(amount * 100)}%, ${base(original)})`;
      root.style.setProperty("--campus-canvas", palette.body);
      root.style.setProperty("--campus-mesh", "none");
      root.style.setProperty("--campus-phase-color", palette.phase);
      root.style.setProperty("--campus-ink", mix(palette.ink, inkMix, "--ink"));
      root.style.setProperty("--campus-ink-secondary", mix(palette.ink, Math.max(0.15, inkMix * 0.82), "--ink-secondary"));
      root.style.setProperty("--campus-ink-muted", mix(palette.ink, Math.max(0.12, inkMix * 0.70), "--ink-muted"));
      ambientSurfaceNames.forEach(([key, original]) => {
        const amount = key === "recessed" || key === "pane" ? paneMix : key === "card" || key === "hover" ? cardMix : bodyMix;
        root.style.setProperty(`--campus-${key}`, mix(palette[key], amount, original));
      });
      const ink = hexToRgb(palette.ink);
      root.style.setProperty("--campus-border", rgbaStr(ink, isDark ? 0.22 : 0.20));
      root.style.setProperty("--campus-border-strong", rgbaStr(ink, isDark ? 0.36 : 0.30));
      root.style.setProperty("--campus-hairline", rgbaStr(ink, isDark ? 0.16 : 0.13));
      root.style.setProperty("--campus-rim", rgbaStr(ink, isDark ? 0.24 : 0.18));
      root.style.setProperty("--campus-rim-soft", rgbaStr(ink, isDark ? 0.12 : 0.08));
      root.dataset.campusLight = phase;
    }


    let selectedSite, preferenceKey, automaticSite, source;
    let clockTimer, motionTimer;

    // Keep the bottom 120 pixels aligned with the sprite layer on every screen.
    function paintView(frame) {
      const sourceWidth = Math.min(
        atlas.naturalWidth,
        Math.max(512, Math.round(life.clientWidth * 100 / life.clientHeight))
      );
      const x = (atlas.naturalWidth - sourceWidth) / 2;
      const frameHeight = atlas.naturalHeight / 3;
      const y = frame * frameHeight;
      const sky = frameHeight - 120;
      const destWidth = landscape.width;
      ctx.drawImage(atlas, x, y, sourceWidth, sky, 0, 0, destWidth, landscape.height - 120);
      ctx.drawImage(atlas, x, y + sky, sourceWidth, 120, 0, landscape.height - 120, destWidth, 120);
    }

    function paintSky() {
      const light = campusLight(Date.now());
      minute = light.minute;
      setCampusAmbient(light);
      syncCampusExamNote();
      ctx.imageSmoothingEnabled = false;
      paintView(light.base);
      if (light.overlay !== light.base && light.blend) {
        ctx.globalAlpha = light.blend;
        paintView(light.overlay);
        ctx.globalAlpha = 1;
      }
      const shade = light.base + (light.overlay - light.base) * light.blend;
      sprites.globalAlpha = 1 - shade * 0.16;
      clockTimer = setTimeout(paintSky, light.delay);
    }

    function resetSecrets() {
      clearTimeout(neonTimer);
      scene.removeAttribute("data-bk-mode");
      root.removeAttribute("data-campus-light");
      message.textContent = "";
      taps = presses = matched = shuttleOffset = 0;
      splash = boost = jump = -Infinity;
      hit.hidden = true;
      brand.disabled = true;
    }

    brand.addEventListener("click", () => {
      if (scene.hasAttribute("data-bk-mode")) return;
      const now = performance.now();
      presses = now - lastPress < 900 ? presses + 1 : 1;
      lastPress = now;
      if (presses !== 5) return;
      presses = 0;
      scene.setAttribute("data-bk-mode", "");
      neonTimer = setTimeout(() => scene.removeAttribute("data-bk-mode"), 5000);
    });

    hit.addEventListener("click", () => {
      const t = performance.now() / 1000;
      if (selectedSite === "CS2") {
        if (t - boost < 4) return;
        boost = t;
        shuttleOffset += 1.8 * 3;
        return;
      }
      if (t - splash < 3) return;
      taps = t - lastTap < 1 ? taps + 1 : 1;
      lastTap = t;
      if (taps !== 3) return;
      taps = 0;
      splash = t;
      message.textContent = "BK đang online";
    });

    function handleCampusKey(e) {
      if (brand.disabled || still.matches || e.isComposing || e.shiftKey ||
          e.altKey || e.metaKey || e.ctrlKey || e.defaultPrevented) return false;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      if (e.repeat) return secret.includes(key);
      const now = performance.now();
      if (now - lastKey > 1600) matched = 0;
      lastKey = now;
      matched = key === secret[matched] ? matched + 1 : Number(key === secret[0]);
      if (matched === secret.length) {
        matched = 0;
        if (now / 1000 - jump >= 6) {
          cat ||= campusCat();
          jump = now / 1000;
        }
      }
      return secret.includes(key);
    }

    function drawShuttle(t, w) {
      // Earn the extra route time over 1.8s at 4x speed, then keep the lead.
      const age = t - boost;
      const elapsed = t + shuttleOffset - 3 * Math.max(0, 1.8 - age);
      const x = Math.round((elapsed / 32 + 0.2) % 1 * (w + 130)) - 64;
      if (age < 1.8) {
        for (let i = 0; i < 14; i++) {
          const p = (age * 2 + i / 14) % 1;
          sprites.fillStyle = i % 2 ? "#ffe192" : "#fff4d4aa";
          sprites.fillRect(x - Math.floor(p * 45), 113 - Math.floor(p * (i % 6 + 3)), 4, 3);
        }
      }
      sprites.drawImage(shuttle, x, 96);
      hit.style.left = `${(x + shuttle.naturalWidth / 2) / w * 100}%`;
      hit.hidden = x + shuttle.naturalWidth <= 0 || x >= w;
    }

    function animate() {
      const t = performance.now() / 1000;
      const w = life.width;
      sprites.clearRect(0, 0, w, 120);
      const cs1 = selectedSite === "CS1";
      const scale = w / Math.min(w, atlas.naturalWidth);
      if (minute >= 1020 && minute < 1035) drawCampusRush(sprites, t, w / 2, scale, cs1);
      if (cs1) {
        // Small, staggered reflections around the sphere in Hồ Chìa Khóa.
        sprites.fillStyle = "#fff3b6";
        for (let i = 0; i < 12; i++) {
          if (Math.sin(t * 2 + i * 7) > 0.45) {
            sprites.fillRect(Math.round(w / 2 + (i * 9 - 49) * scale), 92 + i * 7 % 5, 2 + i % 3, 1);
          }
        }
        if (t - splash < 1.6) drawCampusSplash(sprites, Math.round(w / 2), t - splash);
        if (t - splash >= 2.2 && message.textContent) message.textContent = "";
      } else if (shuttle.naturalWidth) {
        drawShuttle(t, w);
      }
      drawCampusWeather(sprites, t, w, minute >= 1320 || minute < 300, rain);
      sprites.fillStyle = cs1 ? "#ff8975" : "#c4e38c";
      for (let i = 0; i < 16; i++) {
        const y = (t * (5 + i % 4) + i * 23) % 119;
        const inset = (i * 31) % (w * 0.18) + 5 * Math.sin(t + i) + y / 5;
        sprites.fillRect(Math.round(i % 2 ? inset : w - inset), Math.floor(y), 2, 1 + i % 2);
      }
      const age = t - jump;
      if (age < 4) {
        const x = Math.round(w / 2 - 100 + age * 40);
        const lift = Math.round(43 * Math.abs(Math.sin(Math.PI * age)));
        sprites.fillStyle = "#13204288";
        sprites.fillRect(x + 6, 110, 29, 4);
        sprites.drawImage(cat, x, 80 - lift, 40, 36);
      }
      const active = age < 4 || t - splash < 1.6 || t - boost < 1.8;
      motionTimer = setTimeout(animate, active ? 40 : 100);
    }

    function applyGlass() {
      const percent = `${glass.value}%`;
      glassValue.value = percent;
      glass.setAttribute("aria-valuetext", percent);
      root.style.setProperty("--campus-clear", percent);
      scene.toggleAttribute("data-glass", !glassRow.hidden && glass.valueAsNumber > 0);
    }

    function refresh() {
      if (!preferenceKey) return;
      clearTimeout(clockTimer);
      clearTimeout(motionTimer);
      const blocked = plain.matches || root.dataset.effects === "minimal" ||
        root.dataset.material === "contrast" ||
        (root.dataset.theme === CUSTOM_THEME_ID && customThemeConfig.atmosphere === "clean");
      glassRow.hidden = blocked || mode.value === "off" || root.dataset.material === "solid";
      applyGlass();
      if (blocked || mode.value === "off" || document.hidden || still.matches) resetSecrets();
      if (blocked || mode.value === "off") {
        scene.hidden = true;
        hint.textContent = mode.value === "off" ? "Đã tắt" : "Ẩn theo thiết lập hiển thị";
        return;
      }
      if (document.hidden) return;
      const site = mode.value === "auto" ? automaticSite : mode.value;
      hint.textContent = mode.value === "auto" ? `${site} · ${sources[source]}` : "Chọn thủ công";
      if (selectedSite !== site) {
        resetSecrets();
        selectedSite = site;
        atlas.src = site === "CS2" ? "/static/campus-cs2.png?v=3" : "/static/campus-cs1.png?v=3";
      }
      if (!atlas.complete || !atlas.naturalWidth) {
        scene.hidden = true;
        if (atlas.complete) hint.textContent = "Không tải được nền";
        return;
      }
      scene.hidden = false;
      const height = life.clientHeight;
      if (!height) return;
      const width = Math.max(512, Math.min(1200, Math.round(life.clientWidth * 100 / height)));
      const rows = Math.round(scene.clientHeight * 120 / height);
      if (landscape.width !== width) landscape.width = width;
      if (landscape.height !== rows) landscape.height = rows;
      life.width = width;
      life.height = 120;
      sprites.imageSmoothingEnabled = false;
      brand.disabled = false;
      paintSky();
      if (!still.matches) {
        const cs1 = site === "CS1";
        hit.setAttribute("aria-label", cs1 ? "Quả cầu Hồ Chìa Khóa · nhấn 3 lần" : "Tăng tốc xe buýt CS2");
        hit.style.width = `${cs1 ? 12800 / Math.min(width, atlas.naturalWidth) : 5400 / width}%`;
        hit.style.top = cs1 ? "76%" : "86%";
        hit.hidden = !cs1;
        if (cs1) hit.style.left = "50%";
        if (site === "CS2" && !shuttle.src) shuttle.src = "/static/campus-shuttle.png";
        animate();
      }
    }

    function readChoice() {
      glass.value = glass.defaultValue;
      let saved;
      try {
        saved = localStorage.getItem(preferenceKey);
        const opacity = localStorage.getItem(`${preferenceKey}.glass`);
        if (opacity !== null) glass.value = opacity;
      } catch {
        // Storage may be disabled by browser policy.
      }
      mode.value = ["CS1", "CS2", "off"].includes(saved) ? saved : "auto";
    }

    glass.addEventListener("input", applyGlass);
    glass.addEventListener("change", () => {
      try {
        localStorage.setItem(`${preferenceKey}.glass`, glass.value);
      } catch {
        // The live preview still works when storage is blocked.
      }
    });
    mode.addEventListener("change", () => {
      try {
        if (mode.value === "auto") localStorage.removeItem(preferenceKey);
        else localStorage.setItem(preferenceKey, mode.value);
      } catch {
        // Keep the choice for this page if persistence is unavailable.
      }
      refresh();
    });
    window.addEventListener("storage", (event) => {
      if (event.key === preferenceKey || event.key === `${preferenceKey}.glass` || event.key === null) {
        readChoice();
        refresh();
      }
    });
    atlas.onload = atlas.onerror = refresh;
    const size = new ResizeObserver(refresh);
    size.observe(life);
    size.observe(scene);
    new MutationObserver(refresh).observe(root, { attributes: true, attributeFilter: ["data-effects"] });
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("bkplan:themechange", refresh);
    plain.addEventListener("change", refresh);
    still.addEventListener("change", refresh);

    function syncCampusScene(meta) {
      const key = `bkplan.campus.${meta?.scope || "guest"}`;
      const site = meta?.campus === "CS2" ? "CS2" : "CS1";
      const nextSource = meta?.source || "default";
      if (key === preferenceKey && automaticSite === site && source === nextSource) return;
      if (key !== preferenceKey) {
        resetSecrets();
        preferenceKey = key;
        mode.disabled = false;
        readChoice();
      }
      automaticSite = site;
      source = nextSource;
      refresh();
    }
    return { syncCampusScene, handleCampusKey };
  }

  const { syncCampusScene, handleCampusKey } = initCampusScene() || {};
