"""Build the "Satellites" dashboard view: pass cards with sky charts, from Satellite Tracker Local.

    python build_satellites_view.py > satellites-view.json

Prints JSON: {"button_card_templates": {...}, "view": {...}}. Merge the first into the top level
of a dashboard's raw configuration and add the second to its views (see README.md here).
The cards are custom:button-card with JavaScript templates; nothing else is needed.
"""
import json
import sys

CARD_SKY = 132      # size of the sky chart on a pass card, in pixels
HERO_SKY = 236      # size of the sky chart on the "next pass" card

# ---------------------------------------------------------------------------------------------
# Shared JavaScript, pasted into each template. `p` is a pass: the attributes of a
# "<satellite> Radio Pass N" sensor (start_unix, end_unix, max_elevation, *_azimuth, *_compass).
# ---------------------------------------------------------------------------------------------
JS_HELPERS = r"""
  const tone = (el) => el >= 45 ? '#3ddc97' : el >= 20 ? '#f5b041' : '#6f8fb3';
  // A small Home Assistant icon (Material Design Icons), sized to sit inside a line of text.
  const ico = (name, colour, size) => `<ha-icon icon="mdi:${name}" style="--mdc-icon-size:${size || 15}px;color:${colour};display:inline-flex;vertical-align:-3px;margin-right:4px"></ha-icon>`;
  // Every pass can be received by radio; some can also be seen by eye. Every card has both chips.
  // `vis` is the matching visual pass (see visualPass below) or null. The eye chip shows:
  //    a pass you can see:   how long, and the estimated brightness (a magnitude, where smaller
  //                          is brighter) or "brightness unknown" if the integration has no figure
  //    a pass you cannot:    "Not visible", greyed out. It is not given a brightness of 0, because
  //                          on the magnitude scale 0 is a bright star.
  // `pictures` is true for satellites that take pictures in visible light: those get a third chip
  // saying whether the pass is by day (Sun above the horizon at its peak) or by night.
  const fmtMag = (m) => (m < 0 ? '&minus;' : '') + Math.abs(m).toFixed(1);
  const kindChips = (p, vis, pictures) =>
    `<span class="chip radio" title="Radio pass: time above the horizon">${ico('radio-tower', '#7fd3ff')}${fmtSpan(p.end_unix - p.start_unix)}</span>`
    + (vis ? `<span class="chip eye" title="Visual pass: time visible by eye${vis.mag === null ? '. No brightness figure is known for this satellite; one can be entered in the integration options' : ', and brightest magnitude (smaller is brighter)'}">${ico('eye', '#b9c4ff')}${fmtSpan(vis.seconds)} &middot; ${vis.mag === null ? 'brightness unknown' : 'mag ' + fmtMag(vis.mag)}</span>`
           : `<span class="chip eye off" title="This pass cannot be seen by eye: ${p.sun_elevation > 0 ? 'the sky is in daylight' : 'the satellite is in the Earth\'s shadow, too low, or lit only briefly'}">${ico('eye-off', '#6b7a90')}Not visible</span>`)
    + (!pictures || p.sun_elevation === undefined ? ''
       : p.sun_elevation > 0 ? `<span class="chip day" title="Daylight at the peak of the pass: good for pictures">${ico('white-balance-sunny', '#ffd76a')}Day &middot; Sun ${Math.round(p.sun_elevation)}&deg;</span>`
       : `<span class="chip night" title="Dark at the peak of the pass: visible-light pictures will be black">${ico('weather-night', '#9fb2c8')}Night</span>`);
  const grade = (el) => el >= 45 ? 'High' : el >= 20 ? 'Fair' : 'Low';
  const fmtTime = (u) => new Date(u * 1000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
  const fmtDay = (u) => {
    const d = new Date(u * 1000), n = new Date();
    const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(n.getFullYear(), n.getMonth(), n.getDate())) / 864e5);
    return days === 0 ? 'Today' : days === 1 ? 'Tomorrow' : d.toLocaleDateString([], {weekday: 'short', day: 'numeric', month: 'short'});
  };
  const fmtSpan = (s) => {
    s = Math.max(0, Math.round(s));
    if (s < 90) return s + ' s';
    const m = Math.round(s / 60);
    if (m < 90) return m + ' min';
    const h = Math.floor(m / 60);
    return h < 48 ? h + ' h ' + (m % 60) + ' min' : Math.round(h / 24) + ' days';
  };
  // Sky chart: north up, east right, horizon is the outer ring, straight overhead is the centre.
  // Rings mark 30 and 60 degrees up. The path runs from the open dot (rise) to the arrowhead (set);
  // the solid dot is the highest point. While a pass is under way a pulsing dot shows where the
  // satellite is now.
  // Two round badges sit on the path: a radio tower where the satellite rises (every pass can be
  // received by radio), and an eye on the stretch that can be seen by eye, which is also drawn
  // brighter. `vis` is the matching visual pass ({start, end} in Unix time), or null.
  const sky = (p, size, vis) => {
    const c = tone(p.max_elevation), R = 41, big = size >= 110, id = Math.round(p.start_unix) + '' + size;
    const pt = (az, el) => { const r = R * (90 - el) / 90, t = (az - 90) * Math.PI / 180; return [50 + r * Math.cos(t), 50 + r * Math.sin(t)]; };
    const [x1, y1] = pt(p.start_azimuth, 0), [xm, ym] = pt(p.max_azimuth, p.max_elevation), [x2, y2] = pt(p.end_azimuth, 0);
    const qx = 2 * xm - (x1 + x2) / 2, qy = 2 * ym - (y1 + y2) / 2;   // curve passes through the peak
    const f = (n) => n.toFixed(1);
    // direction of travel at the end of the curve, for the arrowhead
    const ang = Math.atan2(y2 - qy, x2 - qx), ah = big ? 4.2 : 4.6;
    const arrow = `M${f(x2)},${f(y2)} L${f(x2 - ah * Math.cos(ang - 0.45))},${f(y2 - ah * Math.sin(ang - 0.45))} L${f(x2 - ah * Math.cos(ang + 0.45))},${f(y2 - ah * Math.sin(ang + 0.45))} Z`;
    // the peak label sits on the side of the peak that is away from the middle of the chart
    const lx = xm + (xm >= 50 ? 5 : -5), ly = ym + (ym >= 50 ? 7 : -3.5);
    const now = Date.now() / 1000;
    // a point on the curve; t runs from 0 (rise) to 1 (set), in step with the time elapsed
    const at = (t) => [(1 - t) * (1 - t) * x1 + 2 * (1 - t) * t * qx + t * t * x2, (1 - t) * (1 - t) * y1 + 2 * (1 - t) * t * qy + t * t * y2];
    const span = p.end_unix - p.start_unix, frac = (u) => Math.min(1, Math.max(0, (u - p.start_unix) / span));
    let dot = '';
    if (now >= p.start_unix && now < p.end_unix) {
      const [bx, by] = at(frac(now));
      dot = `<circle cx="${f(bx)}" cy="${f(by)}" r="3" fill="#ffffff"><animate attributeName="r" values="2.4;4.4;2.4" dur="1.4s" repeatCount="indefinite"/></circle>`;
    }
    // move a point `d` units towards the middle of the chart, so a badge sits inside the horizon ring
    const inward = (x, y, d) => { const n = Math.hypot(50 - x, 50 - y); return n < d + 2 ? [x + d, y] : [x + (50 - x) / n * d, y + (50 - y) / n * d]; };
    const bs = Math.min(26, Math.round(size * 0.13));          // badge diameter in pixels
    const badge = (x, y, icon, colour, fill, edge, tip) => `<div title="${tip}" style="position:absolute;left:${f(x)}%;top:${f(y)}%;transform:translate(-50%,-50%);width:${bs}px;height:${bs}px;border-radius:50%;background:${fill};border:1px solid ${edge};box-shadow:0 1px 4px rgba(0,0,0,0.55);display:flex;align-items:center;justify-content:center"><ha-icon icon="mdi:${icon}" style="--mdc-icon-size:${bs - 6}px;color:${colour};display:flex"></ha-icon></div>`;
    const [rx, ry] = inward(x1, y1, 7);
    let badges = big ? badge(rx, ry, 'radio-tower', '#7fd3ff', '#10283a', '#2f6f99', 'Radio pass') : '';
    let seenPath = '';
    if (vis && vis.end > vis.start) {
      // the visible stretch is a piece of the same curve, from t0 to t1
      const t0 = frac(vis.start), t1 = frac(vis.end), [sx, sy] = at(t0), [ex, ey] = at(t1);
      const cx = (1 - t0) * (1 - t1) * x1 + (t0 + t1 - 2 * t0 * t1) * qx + t0 * t1 * x2;
      const cy = (1 - t0) * (1 - t1) * y1 + (t0 + t1 - 2 * t0 * t1) * qy + t0 * t1 * y2;
      const d = `M${f(sx)},${f(sy)} Q${f(cx)},${f(cy)} ${f(ex)},${f(ey)}`;
      // a pale halo and a thin white line down the middle; the pass keeps its own colour in between
      seenPath = `<path d="${d}" fill="none" stroke="#b9c4ff" stroke-opacity="0.55" stroke-width="${big ? 7.5 : 8}" stroke-linecap="round"/>
                  <path d="${d}" fill="none" stroke="${c}" stroke-width="${big ? 2.6 : 3}" stroke-linecap="round"/>
                  <path d="${d}" fill="none" stroke="#ffffff" stroke-width="0.9" stroke-linecap="round"/>`;
      if (big) {
        // A spot `d` units to one side of the curve at t: inside the ring, and on the side away from the peak label.
        const beside = (t, d) => {
          const [x, y] = at(t), [xa, ya] = at(Math.max(0, t - 0.02)), [xb, yb] = at(Math.min(1, t + 0.02));
          const n = Math.hypot(xb - xa, yb - ya) || 1, nx = -(yb - ya) / n, ny = (xb - xa) / n;
          const spots = [[x + nx * d, y + ny * d], [x - nx * d, y - ny * d]].filter(([u, v]) => Math.hypot(u - 50, v - 50) < R - 5);
          spots.sort((a, b) => Math.hypot(b[0] - lx, b[1] - ly) - Math.hypot(a[0] - lx, a[1] - ly));
          return spots[0] || inward(x, y, d);
        };
        // put the eye beside the middle of that stretch, or beside its end if the radio badge is in the way
        const clash = bs / size * 100 + 1;
        let [vx, vy] = beside((t0 + t1) / 2, 9);
        if (Math.hypot(vx - rx, vy - ry) < clash) [vx, vy] = beside(t1, 9);
        badges += badge(vx, vy, 'eye', '#c9d1ff', '#1c2440', '#4a59a8', 'Visible by eye on the bright stretch');
      }
    }
    const lab = (x, y, t, col) => `<text x="${x}" y="${y}" text-anchor="middle" font-size="${big ? 5.6 : 7}" fill="${col}" font-family="sans-serif">${t}</text>`;
    const dash = big ? 'stroke-dasharray="1.2 1.6"' : '';
    const rings = big ? `<text x="${50 + R * 2 / 3 * 0.72}" y="${50 - R * 2 / 3 * 0.72 + 1}" font-size="3.6" fill="#4a5d75" font-family="sans-serif">30&#176;</text>
                         <text x="${50 + R / 3 * 0.72}" y="${50 - R / 3 * 0.72 + 1}" font-size="3.6" fill="#4a5d75" font-family="sans-serif">60&#176;</text>` : '';
    const peak = big ? `<text x="${f(lx)}" y="${f(ly)}" text-anchor="${xm >= 50 ? 'start' : 'end'}" font-size="6" font-weight="700" fill="${c}" font-family="sans-serif">${Math.round(p.max_elevation)}&#176;</text>` : '';
    return `<div style="position:relative;width:${size}px;height:${size}px"><svg viewBox="0 0 100 100" width="${size}" height="${size}" style="display:block">
      <defs><radialGradient id="g${id}" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#20324a"/><stop offset="100%" stop-color="#0a1018"/></radialGradient></defs>
      <circle cx="50" cy="50" r="${R}" fill="url(#g${id})" stroke="#3a4f6a" stroke-width="${big ? 0.8 : 1}"/>
      <circle cx="50" cy="50" r="${R * 2 / 3}" fill="none" stroke="#26364a" stroke-width="0.5" ${dash}/>
      <circle cx="50" cy="50" r="${R / 3}" fill="none" stroke="#26364a" stroke-width="0.5" ${dash}/>
      <line x1="50" y1="${50 - R}" x2="50" y2="${50 + R}" stroke="#1f2d3e" stroke-width="0.5"/>
      <line x1="${50 - R}" y1="50" x2="${50 + R}" y2="50" stroke="#1f2d3e" stroke-width="0.5"/>
      ${rings}
      ${lab(50, big ? 6.2 : 6.5, 'N', '#9fb2c8')}${lab(big ? 96.2 : 96.5, 52, 'E', '#5d6e84')}${lab(50, big ? 98.2 : 99, 'S', '#5d6e84')}${lab(big ? 3.8 : 3.5, 52, 'W', '#5d6e84')}
      <path d="M${f(x1)},${f(y1)} Q${f(qx)},${f(qy)} ${f(x2)},${f(y2)}" fill="none" stroke="${c}" stroke-opacity="0.22" stroke-width="${big ? 6 : 6.5}" stroke-linecap="round"/>
      <path d="M${f(x1)},${f(y1)} Q${f(qx)},${f(qy)} ${f(x2)},${f(y2)}" fill="none" stroke="${c}" stroke-width="${big ? 2 : 2.6}" stroke-linecap="round"/>
      ${seenPath}
      <circle cx="${f(x1)}" cy="${f(y1)}" r="${big ? 2.2 : 2.6}" fill="#0a1018" stroke="${c}" stroke-width="1.3"/>
      <path d="${arrow}" fill="${c}"/>
      <circle cx="${f(xm)}" cy="${f(ym)}" r="${big ? 1.9 : 2.2}" fill="${c}"/>
      ${peak}
      ${dot}
    </svg>${badges}</div>`;
  };
  // Is this radio pass also a visible one? Look for a visual-pass sensor that falls inside it.
  // Returns {start, end, seconds, mag} for the visible stretch, or null. `mag` is null when unknown.
  const visualPass = (p, radioId) => {
    const base = radioId.replace('_radio_pass_', '_visual_pass_').replace(/_\d+$/, '');
    for (let i = 0; i < 5; i++) {
      const v = states[`${base}_${i}`], a = v && v.attributes;
      if (a && a.pass_start_unix >= p.start_unix - 60 && a.pass_end_unix <= p.end_unix + 60)
        return {start: a.pass_start_unix, end: a.pass_end_unix, seconds: Number(v.state) || (a.pass_end_unix - a.pass_start_unix),
                mag: typeof a.magnitude === 'number' ? a.magnitude : null};
    }
    return null;
  };
  const visibleFor = (p, radioId) => { const v = visualPass(p, radioId); return v ? v.seconds : 0; };
"""

PASS_INFO = "[[[" + JS_HELPERS + r"""
  const p = entity && entity.attributes;
  if (!p || p.start_unix === undefined) return '';
  const now = Date.now() / 1000, c = tone(p.max_elevation);
  const live = now >= p.start_unix && now < p.end_unix, soon = !live && p.start_unix - now < 600;
  const when = live ? `<span class="chip live">NOW &middot; ${fmtSpan(p.end_unix - now)} left</span>`
             : `<span class="chip${soon ? ' soon' : ''}">in ${fmtSpan(p.start_unix - now)}</span>`;
  const vis = visualPass(p, entity.entity_id);
  return `<div class="row1"><span class="time">${fmtTime(p.start_unix)}</span><span class="day">${fmtDay(p.start_unix)}</span>${when}</div>
          <div class="row2">${kindChips(p, vis, variables.pictures)}</div>
          <div class="row3">Peak <b style="color:${c}">${Math.round(p.max_elevation)}&deg;</b> ${grade(p.max_elevation)}
             &nbsp;&middot;&nbsp; ${p.start_compass} &rarr; ${p.max_compass} &rarr; ${p.end_compass}</div>`;
]]]"""

PASS_SKY = "[[[" + JS_HELPERS + r"""
  const p = entity && entity.attributes;
  return (!p || p.start_unix === undefined) ? '' : sky(p, """ + str(CARD_SKY) + r""", visualPass(p, entity.entity_id));
]]]"""

CSS = r"""
  .row1 { display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; }
  .row1 .chip { align-self:center; }
  .chip.radio { background:#10283a; color:#bfe6ff; border-color:#215273; }
  .hero-kinds { margin-top:10px; display:flex; gap:8px; flex-wrap:wrap; }
  .hero-kinds .chip { font-size:14px; padding:4px 12px; }
  .time { font-size:28px; font-weight:600; letter-spacing:-0.5px; color:#eef3f8; }
  .day  { font-size:13px; color:#8b9bb0; }
  .row2 { margin:6px 0 8px; display:flex; gap:6px; flex-wrap:wrap; }
  .row3 { font-size:13px; color:#a9b6c6; line-height:1.55; }
  .chip { font-size:12px; padding:2px 9px; border-radius:999px; background:#1b2634; color:#b9c6d6; border:1px solid #2a394b; }
  .chip.soon { background:#3a2a10; color:#ffd58a; border-color:#7a5a1e; }
  .chip.live { background:#0f3b2a; color:#7dffc4; border-color:#1f8f63; animation:pulse 1.6s ease-in-out infinite; }
  .chip.eye  { background:#1c2440; color:#aebcff; border-color:#34407a; }
  .chip.eye.off { background:#161d29; color:#7d8ba0; border-color:#2a394b; }
  .chip.day  { background:#33290c; color:#ffe39a; border-color:#6e5a1c; }
  .chip.night { background:#161d29; color:#9fb2c8; border-color:#2a394b; }
  @keyframes pulse { 50% { box-shadow:0 0 0 5px rgba(61,220,151,0.18); } }
  .hero-name { font-size:15px; letter-spacing:2px; text-transform:uppercase; color:#8b9bb0; }
  .hero-count { font-size:52px; font-weight:700; letter-spacing:-1.5px; line-height:1.05; color:#f3f7fb; margin:6px 0 4px; }
  .hero-sub { font-size:16px; color:#a9b6c6; }
  .hero-list { margin-top:16px; font-size:14px; color:#8b9bb0; line-height:1.8; }
  .hero-list b { color:#d6dee8; font-weight:600; }
"""

# A pass that peaks at 45 degrees or more is a "best" pass: it gets a golden outline and a warm tint.
# A fair pass (20 degrees or more) gets a much fainter tint. Low passes stay plain.
GOLD = "#e3b341"
PEAK = "const p = entity && entity.attributes; const el = (p && p.max_elevation !== undefined) ? p.max_elevation : 0;"
STYLE_BORDER = "[[[ %s return el >= 45 ? '1.5px solid %s' : '1px solid #1f2b3a'; ]]]"
STYLE_BACKGROUND = ("[[[ %s return el >= 45 ? 'linear-gradient(135deg, rgba(227,179,65,0.16) 0%%, #172231 50%%, #121a25 100%%)'"
                    " : el >= 20 ? 'linear-gradient(135deg, rgba(245,176,65,0.06) 0%%, #151f2c 60%%)'"
                    " : 'linear-gradient(135deg, #0f161f 0%%, #151f2c 100%%)'; ]]]")
STYLE_SHADOW = ("[[[ %s return el >= 45 ? '0 0 0 1px rgba(227,179,65,0.22), 0 8px 28px rgba(227,179,65,0.16)'"
                " : '0 6px 18px rgba(0,0,0,0.28)'; ]]]")

TEMPLATES = {
    "sat_pass": {
        "show_name": False, "show_icon": False, "show_state": False, "show_label": False,
        "update_timer": "30s",
        "variables": {"pictures": False},        # set to True on a card to show the day/night chip
        "tap_action": {"action": "more-info"},
        "extra_styles": CSS,
        "styles": {
            "card": [
                {"padding": "12px 16px 12px 12px"},
                {"border-radius": "18px"},
                {"border": STYLE_BORDER % (PEAK, GOLD)},
                {"background": STYLE_BACKGROUND % PEAK},
                {"box-shadow": STYLE_SHADOW % PEAK},
                {"display": "[[[ return (entity && entity.attributes && entity.attributes.start_unix !== undefined) ? 'block' : 'none' ]]]"},
            ],
            "grid": [
                {"grid-template-areas": "\"sky info\""},
                {"grid-template-columns": f"{CARD_SKY}px 1fr"},
                {"column-gap": "16px"},
                {"align-items": "center"},
            ],
            "custom_fields": {
                "sky": [{"justify-self": "start"}],
                "info": [{"justify-self": "start"}, {"text-align": "left"}, {"min-width": "0"}, {"width": "100%"}],
            },
        },
        "custom_fields": {"sky": PASS_SKY, "info": PASS_INFO},
    },
}


def hero(sensors: list) -> dict:
    """One wide card: the soonest pass among several satellites, then what follows."""
    # Peak height of the pass the hero is showing, for its outline and tint (same rule as the cards).
    hero_peak = r"""
      const src = """ + json.dumps(sensors) + r""";
      const now = Date.now() / 1000; let best = null;
      for (const [name, prefix] of src) for (let i = 0; i < 5; i++) {
        const s = states[prefix.replace('{n}', i)];
        if (s && s.attributes && s.attributes.end_unix > now && (!best || s.attributes.start_unix < best.start_unix)) best = s.attributes;
      }
      const el = best ? best.max_elevation : 0;"""
    hero_border = "[[[" + hero_peak + " return el >= 45 ? '1.5px solid " + GOLD + "' : '1px solid #223247'; ]]]"
    hero_background = ("[[[" + hero_peak + " return el >= 45"
                       " ? 'radial-gradient(120% 140% at 0% 0%, rgba(227,179,65,0.20) 0%, #142033 45%, #0d141d 80%)'"
                       " : 'radial-gradient(120% 140% at 0% 0%, #17263a 0%, #0d141d 60%)'; ]]]")
    hero_shadow = ("[[[" + hero_peak + " return el >= 45 ? '0 0 0 1px rgba(227,179,65,0.22), 0 12px 36px rgba(227,179,65,0.16)'"
                   " : '0 10px 30px rgba(0,0,0,0.35)'; ]]]")
    body = "[[[" + JS_HELPERS + r"""
      const src = """ + json.dumps(sensors) + r""";
      const now = Date.now() / 1000, all = [];
      for (const [name, prefix, pictures] of src) for (let i = 0; i < 5; i++) {
        const s = states[prefix.replace('{n}', i)];
        if (s && s.attributes && s.attributes.end_unix > now) all.push({name, pictures, id: s.entity_id, ...s.attributes});
      }
      all.sort((a, b) => a.start_unix - b.start_unix);
      if (!all.length) return '<div class="hero-sub">No passes are known yet.</div>';
      const p = all[0], live = now >= p.start_unix, c = tone(p.max_elevation);
      const next = all.slice(1, 6).map(q => `<div><b>${fmtTime(q.start_unix)}</b> ${fmtDay(q.start_unix)} &nbsp;${q.name}
          &nbsp;<span style="color:${tone(q.max_elevation)}">${Math.round(q.max_elevation)}&deg;</span>
          &nbsp;${ico('radio-tower', '#5fa9d1', 13)}${visibleFor(q, q.id) ? ico('eye', '#9aa8f0', 13) : ''}</div>`).join('');
      const vis = visualPass(p, p.id);
      return `<div style="display:flex;gap:30px;align-items:center;flex-wrap:wrap">
        <div>${sky(p, """ + str(HERO_SKY) + r""", vis)}</div>
        <div style="flex:1;min-width:240px;text-align:left">
          <div class="hero-name">${live ? 'Overhead now' : 'Next pass'} &middot; ${p.name}</div>
          <div class="hero-count" style="color:${live ? '#7dffc4' : '#f3f7fb'}">${live ? fmtSpan(p.end_unix - now) + ' left' : 'in ' + fmtSpan(p.start_unix - now)}</div>
          <div class="hero-sub">${fmtTime(p.start_unix)} ${fmtDay(p.start_unix)} &nbsp;&middot;&nbsp;
            peak <b style="color:${c}">${Math.round(p.max_elevation)}&deg;</b> ${grade(p.max_elevation)}
            &nbsp;&middot;&nbsp; ${p.start_compass} &rarr; ${p.max_compass} &rarr; ${p.end_compass}</div>
          <div class="hero-kinds">${kindChips(p, vis, p.pictures)}</div>
          <div class="hero-list">${next}</div>
        </div></div>`;
    ]]]"""
    return {
        "type": "custom:button-card",
        "show_name": False, "show_icon": False, "show_state": False,
        "update_timer": "10s",
        "tap_action": {"action": "none"},
        "extra_styles": CSS,
        "styles": {
            "card": [
                {"padding": "22px 28px"}, {"border-radius": "24px"}, {"border": hero_border},
                {"background": hero_background},
                {"box-shadow": hero_shadow},
            ],
            "grid": [{"grid-template-areas": "\"body\""}, {"grid-template-columns": "1fr"}],
            "custom_fields": {"body": [{"width": "100%"}]},
        },
        "custom_fields": {"body": body},
        "grid_options": {"columns": "full"},
    }


def column(heading: str, prefix: str, pictures: bool) -> dict:
    """A dashboard section: a heading, then the next five passes of one satellite."""
    cards = [{"type": "heading", "heading": heading, "heading_style": "title", "icon": "mdi:satellite-variant"}]
    for n in range(5):
        cards.append({"type": "custom:button-card", "template": "sat_pass", "entity": prefix.replace("{n}", str(n)),
                      "variables": {"pictures": pictures}, "grid_options": {"columns": "full"}})
    # If there is no data at all, say so instead of leaving an empty column.
    cards.append({
        "type": "conditional",
        "conditions": [{"condition": "state", "entity": prefix.replace("{n}", "0"), "state": "unavailable"}],
        "card": {"type": "markdown", "content": "*No pass data right now.*"},
        "grid_options": {"columns": "full"},
    })
    return {"type": "grid", "cards": cards}


# name shown on the dashboard, the entity ID pattern of its radio-pass sensors, and whether it
# takes pictures in visible light (those satellites get the day/night chip)
SATELLITES = [("ISS", "sensor.iss_zarya_radio_pass_{n}", False),
              ("Meteor-M2 3", "sensor.meteor_m2_3_radio_pass_{n}", True),
              ("Meteor-M2 4", "sensor.meteor_m2_4_radio_pass_{n}", True)]

sections = [{"type": "grid", "column_span": 3, "cards": [hero(SATELLITES)]}]
for name, prefix, pictures in SATELLITES:
    sections.append(column(name, prefix, pictures))

view = {
    "title": "Satellites", "path": "satellites", "icon": "mdi:space-station",
    "type": "sections", "max_columns": 3, "dense_section_placement": False,
    "sections": sections,
}
json.dump({"button_card_templates": TEMPLATES, "view": view}, sys.stdout)
