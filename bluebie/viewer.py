"""Side-by-side original/detection viewer with in-browser zoom (HTML + JS).

The zoom slider lives INSIDE the viewer (below the images), so moving it
is instant and never reruns the Streamlit app.
"""

import streamlit.components.v1 as components

VIEWER_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  html, body { margin: 0; padding: 0; background: transparent;
               font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
               color: #8a8a8a; }
  .row   { display: flex; gap: 14px; }
  .panel { flex: 1 1 0; min-width: 0; text-align: center; }
  .title { font-weight: 700; font-size: 18px; margin: 2px 0 8px; }
  .clip  { overflow: hidden; margin: 0 auto; line-height: 0;
           box-shadow: 0 0 0 1px #c8c8c8; border-radius: 4px;
           touch-action: none; background: #000; cursor: default; }
  .pan   { transform-origin: 0 0; will-change: transform; }
  .pan img { display: block; width: 100%; height: 100%;
             user-select: none; -webkit-user-drag: none; }
  .legend { margin-top: 10px; text-align: center; font-size: 14px; }
  .legend span.sw { display: inline-block; width: 14px; height: 14px;
                    border: 3px solid; box-sizing: border-box;
                    vertical-align: -2px; margin: 0 6px 0 16px; }
  .zoombar { margin: 16px auto 0; max-width: 620px; text-align: center;
             font-size: 15px; }
  .zoombar input[type=range] { width: 100%; margin: 8px 0 2px; }
  .zoombar .val { font-weight: 700; }
</style>
</head>
<body>
  <div class="row">
    <div class="panel">
      <div class="title">1. Original Image</div>
      <div class="clip"><div class="pan"><img src="data:image/jpeg;base64,__ORIG__"></div></div>
    </div>
    <div class="panel">
      <div class="title">2. Detected Blueberries (confidence &ge; __CONF__)</div>
      <div class="clip"><div class="pan"><img src="data:image/jpeg;base64,__DET__"></div></div>
    </div>
  </div>
  <div class="legend">
    <span class="sw" style="border-color:#00e000"></span>Immature blueberries
    <span class="sw" style="border-color:#ff0000"></span>Mature blueberries
  </div>

  <div class="zoombar">
    <div>Adjust slide bar to zoom in and out in an image</div>
    <input id="zoom" type="range" min="1" max="10" step="0.05" value="1">
    <div>Zoom: <span class="val" id="zval">1.0x</span>
      &nbsp;(drag an image to move around when zoomed in)</div>
  </div>

<script>
(function () {
  const H = __H__, MAXZ = 10;

  const panels = Array.from(document.querySelectorAll('.panel')).map(el => ({
    col: el,
    clip: el.querySelector('.clip'),
    pan: el.querySelector('.pan'),
    img: el.querySelector('img'),
    cw: 1, ch: 1
  }));

  // shared view state (both images always zoom/pan together).
  // tx, ty are fractions of the displayed image width/height.
  let s = 1, tx = 0, ty = 0;

  const slider = document.getElementById('zoom');
  const zval = document.getElementById('zval');

  function layout() {
    panels.forEach(p => {
      const nw = p.img.naturalWidth, nh = p.img.naturalHeight;
      if (!nw) return;
      const colW = p.col.clientWidth;
      const fit = Math.min(colW / nw, H / nh);
      p.cw = Math.floor(nw * fit);
      p.ch = Math.floor(nh * fit);
      p.clip.style.width = p.cw + 'px';
      p.clip.style.height = p.ch + 'px';
    });
    apply();
  }

  function clampView() {
    tx = Math.min(0, Math.max(1 - s, tx));
    ty = Math.min(0, Math.max(1 - s, ty));
  }

  function apply() {
    clampView();
    panels.forEach(p => {
      p.pan.style.transform =
        'translate(' + (tx * p.cw) + 'px,' + (ty * p.ch) + 'px) scale(' + s + ')';
      p.clip.style.cursor = s > 1 ? 'grab' : 'default';
    });
    zval.textContent = s.toFixed(1) + 'x';
  }

  // slider: zoom around the centre of the current view
  slider.addEventListener('input', () => {
    const ns = Math.min(MAXZ, Math.max(1, parseFloat(slider.value)));
    const cx = (0.5 - tx) / s, cy = (0.5 - ty) / s;
    tx = 0.5 - cx * ns;
    ty = 0.5 - cy * ns;
    s = ns;
    apply();
  });

  // drag to pan (mouse / touch / pen)
  let drag = null;

  panels.forEach(p => {
    p.clip.addEventListener('pointerdown', e => {
      if (s <= 1) return;
      drag = { x: e.clientX, y: e.clientY, p: p };
      p.clip.setPointerCapture(e.pointerId);
      p.clip.style.cursor = 'grabbing';
      e.preventDefault();
    });

    p.clip.addEventListener('pointermove', e => {
      if (!drag || drag.p !== p) return;
      tx += (e.clientX - drag.x) / p.cw;
      ty += (e.clientY - drag.y) / p.ch;
      drag.x = e.clientX; drag.y = e.clientY;
      apply();
    });

    const end = () => { drag = null; apply(); };
    p.clip.addEventListener('pointerup', end);
    p.clip.addEventListener('pointercancel', end);

    // double click resets the view
    p.clip.addEventListener('dblclick', () => {
      s = 1; tx = 0; ty = 0; slider.value = 1; apply();
    });

    if (p.img.complete) layout();
    else p.img.addEventListener('load', layout);
  });

  window.addEventListener('resize', layout);
  layout();
})();
</script>
</body>
</html>
"""

def render_viewer(orig_b64, det_b64, disp_h, disp_w, conf):

    viewer_h = int(min(720, max(380, 620 * disp_h / disp_w)))

    html = (
        VIEWER_TEMPLATE
        .replace("__ORIG__", orig_b64)
        .replace("__DET__", det_b64)
        .replace("__CONF__", f"{conf:.2f}")
        .replace("__H__", str(viewer_h))
    )

    components.html(html, height=viewer_h + 190, scrolling=False)
