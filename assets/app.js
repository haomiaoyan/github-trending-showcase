(function () {
  'use strict';

  var state = {
    data: { projects: [] },
    query: '',
    category: '全部',
    imageOnly: false,
    view: 'grid',
    selected: [],
    date: null,
    snapshots: [],
    newRepos: []
  };

  var $ = function (id) { return document.getElementById(id); };

  function fetchJSON(url) {
    var sep = url.indexOf('?') === -1 ? '?' : '&';
    return fetch(url + sep + '_=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); });
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  var LANG_COLORS = {
    Rust: '#dea584', TypeScript: '#3178c6', Python: '#3572A5', JavaScript: '#f1e05a',
    Cpp: '#f34b7d', 'C++': '#f34b7d', HTML: '#e34c26', Shell: '#89e051', Go: '#00ADD8'
  };

  function langColor(lang) { return LANG_COLORS[lang] || '#8b93a7'; }

  function firstImage(p) {
    if (!p.images || !p.images.length) return null;
    return p.images[0].local || p.images[0].url;
  }

  function initTheme() {
    var saved = localStorage.getItem('gt-theme');
    var theme = saved || ((window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light');
    document.documentElement.setAttribute('data-theme', theme);
    var toggle = $('themeToggle');
    // 月牙态（未选中）= 深色主题；太阳态（选中）= 浅色主题
    toggle.checked = theme === 'light';
    toggle.addEventListener('change', function () {
      var next = toggle.checked ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('gt-theme', next);
    });
  }

  function renderHeader() {
    var d = state.data;
    var latest = state.snapshots.length ? state.snapshots[0].date : d.source_date;
    var isHistory = latest && d.source_date && d.source_date !== latest;
    $('sourceLine').textContent = '榜单日期 ' + (d.source_date || '—') +
      (isHistory ? ' · 历史快照' : '') + ' · 口径：' + (d.source_metric || '本周真实新增 star');
    $('genLine').textContent = '数据生成 ' + (d.generated_at || '—');
    var total = d.projects.length;
    var imgCount = d.projects.filter(function (p) { return p.images && p.images.length; }).length;
    var cats = {};
    d.projects.forEach(function (p) { cats[p.category] = (cats[p.category] || 0) + 1; });
    $('stats').innerHTML =
      '<div class="stat"><div class="num">' + total + '</div><div class="label">精选项目</div></div>' +
      '<div class="stat"><div class="num">' + Object.keys(cats).length + '</div><div class="label">领域分类</div></div>' +
      '<div class="stat"><div class="num">' + imgCount + '</div><div class="label">含效果预览</div></div>';

    var names = ['全部'].concat(Object.keys(cats).sort());
    $('categoryFilters').innerHTML = names.map(function (n) {
      return '<button type="button" class="chip' + (n === state.category ? ' active' : '') +
        '" data-cat="' + esc(n) + '">' + esc(n) +
        '<span class="chip-cnt">' + (n === '全部' ? total : cats[n]) + '</span></button>';
    }).join('');
    $('categoryFilters').querySelectorAll('.chip').forEach(function (b) {
      b.addEventListener('click', function () {
        state.category = b.getAttribute('data-cat');
        renderHeader(); renderCards();
      });
    });
  }

  function closePeriodMenu() {
    $('periodMenu').hidden = true;
    $('periodTrigger').setAttribute('aria-expanded', 'false');
  }

  function renderPeriodTabs() {
    var snaps = state.snapshots;
    if (!snaps.length) { $('periodSelect').hidden = true; return; }
    var idx = -1;
    snaps.forEach(function (s, i) { if (s.date === state.date) idx = i; });
    var count = state.data.projects.length || (idx >= 0 ? snaps[idx].count : 0);
    $('periodLabel').innerHTML = esc(state.date || snaps[0].date) +
      '<span class="badge">' + count + ' 个</span>';
    $('periodCount').textContent = '共 ' + snaps.length + ' 期可回看';
    $('prevPeriod').disabled = idx >= snaps.length - 1;
    $('nextPeriod').disabled = idx <= 0;
    var menu = $('periodMenu');
    menu.innerHTML = snaps.map(function (s) {
      var active = s.date === state.date;
      return '<button type="button" role="option" aria-selected="' + active +
        '" class="period-option' + (active ? ' active' : '') +
        '" data-date="' + esc(s.date) + '">' +
        '<span class="op-date">' + esc(s.date) + '</span>' +
        '<span class="op-meta">' + esc(s.top || '') + '</span>' +
        '<span class="op-count">' + s.count + ' 个</span></button>';
    }).join('');
    menu.querySelectorAll('.period-option').forEach(function (b) {
      b.addEventListener('click', function () {
        closePeriodMenu();
        loadSnapshot(b.getAttribute('data-date'));
      });
    });
  }

  function loadSnapshot(date) {
    var url = date ? 'data/snapshots/' + date + '.json' : 'data/projects.json';
    var idx = -1;
    state.snapshots.forEach(function (s, i) { if (s.date === date) idx = i; });
    var prev = idx >= 0 ? state.snapshots[idx + 1] : null;
    var prevReq = prev
      ? fetchJSON('data/snapshots/' + prev.date + '.json').catch(function () { return null; })
      : Promise.resolve(null);
    return Promise.all([fetchJSON(url), prevReq]).then(function (res) {
      var d = res[0], pd = res[1];
      state.data = d;
      state.date = d.source_date || date;
      var prevRepos = pd ? (pd.projects || []).map(function (p) { return p.repo; }) : [];
      state.newRepos = (d.projects || []).map(function (p) { return p.repo; })
        .filter(function (r) { return prevRepos.indexOf(r) === -1; });
      state.selected = [];
        updateCompareBtn();
        renderPeriodTabs();
        renderHeader();
        renderCards();
        var hint = $('periodHint');
        var latest = state.snapshots.length ? state.snapshots[0].date : null;
        var isHistory = latest && state.date && state.date !== latest;
        hint.hidden = !isHistory;
        if (isHistory) {
          hint.textContent = '正在查看 ' + state.date +
            ' 的历史榜单快照。早期项目尚未全部补充中文结构化解读与预览图，点击卡片可查看详情与 GitHub 链接。';
        }
      });
  }

  function filtered() {
    var q = state.query.trim().toLowerCase();
    return state.data.projects.filter(function (p) {
      if (state.category !== '全部' && p.category !== state.category) return false;
      if (state.imageOnly && !(p.images && p.images.length)) return false;
      if (!q) return true;
      var hay = [p.repo, p.category, p.language, p.tagline, p.details]
        .concat(p.features || [], p.use_cases || [], p.highlights || []).join(' ').toLowerCase();
      return hay.indexOf(q) !== -1;
    });
  }

  function fallbackHeight(p) {
    var h = 0;
    for (var i = 0; i < p.id.length; i++) h = (h * 31 + p.id.charCodeAt(i)) % 1000;
    return 180 + (h % 5) * 26;
  }

  function previewHTML(p, img, idx) {
    var fbStyle = ' style="--fb-h:' + fallbackHeight(p) + 'px' + (img ? ';display:none' : '') + '"';
    var fb = '<div class="preview-fallback"' + fbStyle + '><div class="glyph">' + esc(p.category.slice(0, 1)) +
      '</div><div class="cap">' + (img ? '预览图暂时无法加载' : esc(p.category) + ' · 暂无 README 截图') + '</div></div>';
    if (img) {
      var eager = idx < 8;
      return '<img class="preview-img" src="' + esc(img) + '" alt="' + esc(p.repo) + ' 效果预览"' +
        ' loading="' + (eager ? 'eager' : 'lazy') + '"' +
        (eager ? ' fetchpriority="high"' : '') +
        ' decoding="async" referrerpolicy="no-referrer"' +
        ' onload="this.classList.add(\'loaded\')"' +
        ' onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'flex\'">' + fb;
    }
    return fb;
  }

  function columnCount() {
    if (state.view === 'list') return 1;
    var w = window.innerWidth;
    return w >= 1280 ? 4 : (w >= 860 ? 3 : 2);
  }

  function cardHTML(p, idx) {
    var img = firstImage(p);
    var checked = state.selected.indexOf(p.id) !== -1;
    var owner = (p.repo || '').split('/')[0];
    var textCard = !img;
    var isNew = state.newRepos.indexOf(p.repo) !== -1;
    var overlay = '<span class="preview-badge">#' + p.rank + '</span>' +
      '<button type="button" class="card-pick' + (checked ? ' on' : '') + '" data-id="' + esc(p.id) +
      '" title="' + (checked ? '取消对比' : '加入对比') + '" aria-label="加入对比">' + (checked ? '✓' : '+') + '</button>';
    return '<article class="card' + (textCard ? ' text-card' : '') + '" data-id="' + esc(p.id) +
      '" style="--i:' + idx + ';--fb-h:' + fallbackHeight(p) + 'px">' +
      (textCard ? overlay : '<div class="card-preview">' + previewHTML(p, img, idx) + overlay + '</div>') +
      '<div class="card-body">' +
        '<h3 class="card-title"><a href="' + esc(p.url) + '" target="_blank" rel="noopener">' + esc(p.repo) + ' ↗</a></h3>' +
        '<p class="card-tagline">' + esc(p.tagline) + '</p>' +
        '<div class="card-foot">' +
          '<span class="owner">' + esc(owner) +
            (isNew ? ' <span class="new-tag">新进</span>' : '') +
            (p.needs_curation ? ' <span class="pending-tag">待补充</span>' : '') + '</span>' +
          '<div class="foot-right">' +
            (p.language ? '<span><span class="lang-dot" style="background:' + langColor(p.language) + '"></span> ' + esc(p.language) + '</span>' : '') +
            '<span class="gain">★ ' + esc((p.gain || '').replace('+', '')) + '</span>' +
          '</div>' +
        '</div>' +
      '</div></article>';
  }

  function renderCards() {
    var list = filtered();
    var gallery = $('gallery');
    gallery.className = 'gallery' + (state.view === 'list' ? ' list-view' : '');
    $('emptyState').hidden = list.length > 0;
    var cols = columnCount();
    var buckets = [];
    for (var c = 0; c < cols; c++) buckets.push([]);
    list.forEach(function (p, idx) { buckets[idx % cols].push(cardHTML(p, idx)); });
    gallery.innerHTML = buckets.map(function (b) {
      return '<div class="masonry-col">' + b.join('') + '</div>';
    }).join('');

    gallery.querySelectorAll('.card').forEach(function (card) {
      card.addEventListener('click', function (e) {
        if (e.target.closest('a') || e.target.closest('.card-pick')) return;
        openDetail(card.getAttribute('data-id'));
      });
    });
    gallery.querySelectorAll('.card-pick').forEach(function (b) {
      b.addEventListener('click', function (e) {
        e.stopPropagation();
        var id = b.getAttribute('data-id');
        if (state.selected.indexOf(id) !== -1) {
          state.selected = state.selected.filter(function (x) { return x !== id; });
        } else {
          if (state.selected.length >= 4) return;
          state.selected.push(id);
        }
        var checked = state.selected.indexOf(id) !== -1;
        b.classList.toggle('on', checked);
        b.textContent = checked ? '✓' : '+';
        b.title = checked ? '取消对比' : '加入对比';
        updateCompareBtn();
      });
    });
    gallery.querySelectorAll('.preview-img').forEach(function (im) {
      if (im.complete && im.naturalWidth > 0) im.classList.add('loaded');
    });
  }

  function updateCompareBtn() {
    $('compareCount').textContent = state.selected.length;
    $('compareBtn').disabled = state.selected.length < 2;
  }

  function ul(items, cls) {
    return '<ul' + (cls ? ' class="' + cls + '"' : '') + '>' + (items || []).map(function (x) {
      return '<li>' + esc(x) + '</li>';
    }).join('') + '</ul>';
  }

  function openDetail(id) {
    var p = state.data.projects.filter(function (x) { return x.id === id; })[0];
    if (!p) return;
    var imgs = (p.images || []).map(function (im) {
      var src = im.local || im.url;
      return '<figure><img src="' + esc(src) + '" alt="' + esc(im.alt || p.repo) + '" loading="lazy" referrerpolicy="no-referrer"' +
        ' onerror="this.parentElement.style.display=\'none\'">' +
        (im.caption ? '<figcaption>' + esc(im.caption) + '</figcaption>' : '') + '</figure>';
    }).join('');
    var excerpt = (p.readme_excerpt || '').trim();
    var hasExcerpt = excerpt.length > 0;
    var details = (p.details || '').trim();
    var showDetails = details && details !== (p.tagline || '').trim() &&
      !/^[\d,.]+[kKmM]?$/.test(details) && details.indexOf('尚未补充中文结构化解读') === -1;
    $('modalBody').innerHTML =
      '<h2 id="modalTitle">' + esc(p.repo) + '</h2>' +
      '<p class="modal-sub">#' + p.rank + ' · ' + esc(p.gain) + ' · ' + esc(p.language || '—') +
      ' · ⭐ ' + esc(p.stars) + ' · ' + esc(p.category) +
      (state.newRepos.indexOf(p.repo) !== -1 ? ' · <span class="new-tag">新进</span>' : '') + '</p>' +
      '<p class="tagline-box">' + esc(p.tagline) + '</p>' +
      (imgs ? '<div class="section"><h3>效果预览</h3><div class="gallery-grid">' + imgs + '</div></div>' : '') +
      (p.needs_curation ? '<p class="pending-note">' +
        (hasExcerpt ? '该项目由每日自动任务抓取，中文结构化解读待补充。以下为 README 原文摘录。'
                    : '该项目为历史榜单归档，中文结构化解读与 README 摘录待补充。可点击上方按钮查看项目主页。') +
        '</p>' : '') +
      (p.features && p.features.length ? '<div class="section"><h3>核心功能</h3>' + ul(p.features) + '</div>' : '') +
      (p.use_cases && p.use_cases.length ? '<div class="section"><h3>适用场景</h3>' + ul(p.use_cases) + '</div>' : '') +
      (showDetails ? '<div class="section"><h3>详细介绍</h3><p>' + esc(details) + '</p></div>' : '') +
      (hasExcerpt ? '<div class="section"><h3>README 摘录</h3><pre class="readme-excerpt">' + esc(excerpt.slice(0, 1200)) + '</pre></div>' : '') +
      (p.highlights && p.highlights.length ? '<div class="section"><h3>主要特点</h3>' + ul(p.highlights) + '</div>' : '') +
      (p.how_to_use && p.how_to_use.length ? '<div class="section"><h3>使用方法</h3>' + ul(p.how_to_use, 'steps') + '</div>' : '') +
      '<div class="modal-links">' +
        '<a class="btn btn-primary" href="' + esc(p.url) + '" target="_blank" rel="noopener">打开项目主页 ↗</a>' +
        '<a class="btn btn-outline" href="' + esc(p.readme_url) + '" target="_blank" rel="noopener">阅读 README ↗</a>' +
      '</div>';
    $('detailModal').hidden = false;
    $('detailModal').querySelector('.modal').scrollTop = 0;
    document.body.style.overflow = 'hidden';
    document.body.classList.add('modal-open');
  }

  function openCompare() {
    var items = state.selected.map(function (id) {
      return state.data.projects.filter(function (p) { return p.id === id; })[0];
    }).filter(Boolean);
    if (items.length < 2) return;
    var rows = [
      ['一句话定位', function (p) { return '<p>' + esc(p.tagline) + '</p>'; }],
      ['分类 / 语言', function (p) { return esc(p.category) + ' · ' + esc(p.language || '—'); }],
      ['本周新增', function (p) { return '<span class="gain">' + esc(p.gain) + '</span> · ⭐ ' + esc(p.stars); }],
      ['核心功能', function (p) { return ul(p.features); }],
      ['适用场景', function (p) { return ul(p.use_cases); }],
      ['主要特点', function (p) { return ul(p.highlights); }],
      ['上手步骤', function (p) { return ul(p.how_to_use, 'steps'); }],
      ['项目地址', function (p) { return '<a href="' + esc(p.url) + '" target="_blank" rel="noopener">' + esc(p.repo) + ' ↗</a>'; }]
    ];
    var html = '<table class="compare-table"><thead><tr><th>对比维度</th>' +
      items.map(function (p) { return '<th><a href="' + esc(p.url) + '" target="_blank" rel="noopener">' + esc(p.repo) + ' ↗</a></th>'; }).join('') +
      '</tr></thead><tbody>' + rows.map(function (r) {
        return '<tr><th>' + r[0] + '</th>' + items.map(function (p) { return '<td>' + r[1](p) + '</td>'; }).join('') + '</tr>';
      }).join('') + '</tbody></table>';
    $('compareBody').innerHTML = html;
    $('compareModal').hidden = false;
    document.body.style.overflow = 'hidden';
    document.body.classList.add('modal-open');
  }

  function closeModals() {
    $('detailModal').hidden = true;
    $('compareModal').hidden = true;
    document.body.style.overflow = '';
    document.body.classList.remove('modal-open');
  }

  function stepPeriod(dir) {
    var idx = -1;
    state.snapshots.forEach(function (s, i) { if (s.date === state.date) idx = i; });
    var next = idx + dir;
    if (next >= 0 && next < state.snapshots.length) loadSnapshot(state.snapshots[next].date);
  }

  function bindEvents() {
    $('periodTrigger').addEventListener('click', function (e) {
      e.stopPropagation();
      var menu = $('periodMenu');
      var open = menu.hidden;
      menu.hidden = !open;
      $('periodTrigger').setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('click', function (e) {
      if (!e.target.closest || !e.target.closest('#periodSelect')) closePeriodMenu();
    });
    $('prevPeriod').addEventListener('click', function () { stepPeriod(1); });
    $('nextPeriod').addEventListener('click', function () { stepPeriod(-1); });
    $('searchInput').addEventListener('input', function (e) { state.query = e.target.value; renderCards(); });
    $('imageOnly').addEventListener('change', function (e) { state.imageOnly = e.target.checked; renderCards(); });
    $('gallery').addEventListener('mousemove', function (e) {
      var card = e.target.closest ? e.target.closest('.card') : null;
      if (!card) return;
      var rect = card.getBoundingClientRect();
      card.style.setProperty('--mx', (e.clientX - rect.left) + 'px');
      card.style.setProperty('--my', (e.clientY - rect.top) + 'px');
    });
    document.querySelectorAll('.view-switch button').forEach(function (b) {
      b.addEventListener('click', function () {
        state.view = b.getAttribute('data-view');
        document.querySelectorAll('.view-switch button').forEach(function (x) { x.classList.toggle('active', x === b); });
        renderCards();
      });
    });
    $('compareBtn').addEventListener('click', openCompare);
    $('modalClose').addEventListener('click', closeModals);
    $('compareClose').addEventListener('click', closeModals);
    [$('detailModal'), $('compareModal')].forEach(function (m) {
      m.addEventListener('click', function (e) { if (e.target === m) closeModals(); });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { closePeriodMenu(); closeModals(); }
      if (e.key === '/' && document.activeElement !== $('searchInput') &&
          !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) {
        e.preventDefault();
        $('searchInput').focus();
      }
    });
    var lastCols = 0, resizeTimer = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        var c = columnCount();
        if (c !== lastCols) { lastCols = c; renderCards(); }
      }, 140);
    });
    lastCols = columnCount();
  }

  function boot() {
    initTheme();
    bindEvents();
    fetchJSON('data/index.json')
      .catch(function () { return { snapshots: [] }; })
      .then(function (idx) {
        state.snapshots = (idx.snapshots || []).slice().sort(function (a, b) {
          return b.date.localeCompare(a.date);
        });
        renderPeriodTabs();
        return loadSnapshot(state.snapshots.length ? state.snapshots[0].date : null);
      })
      .catch(function (err) {
        $('gallery').innerHTML = '<p class="empty">数据加载失败：' + esc(err.message) + '<br>请通过 HTTP 服务打开此页面，而不是直接双击 index.html。</p>';
      });
  }

  boot();
})();
