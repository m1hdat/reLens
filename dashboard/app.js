'use strict';
const $ = (q, root = document) => root.querySelector(q);
const $$ = (q, root = document) => [...root.querySelectorAll(q)];
const fmt = n => new Intl.NumberFormat('vi-VN').format(n);
const percent = n => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 1 }).format(n) + '%';
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const icon = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const SN = { Positive: 'Tích cực', Negative: 'Tiêu cực', Neutral: 'Trung tính' };
const SC = { Positive: 'positive', Negative: 'negative', Neutral: 'neutral' };
const COLORS = { Positive: 'var(--positive)', Negative: 'var(--negative)', Neutral: 'var(--neutral)' };
const routes = {
  overview: ['Tổng quan phản hồi', 'Từ một bình luận đến từng khía cạnh được nhắc đến.', 'Tổng quan'],
  reviews: ['Khám phá review', 'Đi từ một khía cạnh đến đúng bình luận làm bằng chứng.', 'Khám phá review'],
  quality: ['Chất lượng dữ liệu', 'Biết dữ liệu có gì, còn giới hạn gì và cần xem lại ở đâu.', 'Chất lượng dữ liệu'],
  source: ['Nguồn & phiên bản', 'Một corpus. Một phiên bản rõ ràng. Mọi con số đều có đường truy vết.', 'Nguồn & phiên bản']
};
let meta, qualityCache, sourceCache, requestNumber = 0, reviewRequest = 0, detailRequest = 0, searchTimer, opener, toastTimer;
let chartMode = 'count';
let state = readHash();
const content = $('#content');

function readHash() {
  const [name, query = ''] = location.hash.slice(1).split('?');
  const p = new URLSearchParams(query);
  return { route: routes[name] ? name : 'overview', split: p.get('split') || 'Train',
    q: p.get('q') || '', aspect: p.get('aspect') || 'All', sentiment: p.get('sentiment') || 'All',
    rating: p.get('rating') || 'All', sort: p.get('sort') || 'source', page: Math.max(1, Number(p.get('page')) || 1) };
}
function hashFor(route, values = state) {
  const p = new URLSearchParams({ split: values.split });
  if (route === 'reviews') for (const key of ['q', 'aspect', 'sentiment', 'rating', 'sort', 'page']) {
    const value = values[key];
    if (value && value !== 'All' && value !== 'source' && value !== 1) p.set(key, value);
  }
  return `#${route}?${p}`;
}
function replaceHash() { history.replaceState(null, '', hashFor(state.route)); }
function go(route, filters = {}) {
  const next = { ...state, q: '', aspect: 'All', sentiment: 'All', rating: 'All', sort: 'source', page: 1, ...filters, route };
  const hash = hashFor(route, next);
  if (location.hash === hash) { state = next; render(); } else location.hash = hash;
}
async function api(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Không đọc được dữ liệu.');
  return data;
}
function announce(text) { $('#live-status').textContent = text; }
function toast(text) {
  clearTimeout(toastTimer); $('#toast').textContent = text; $('#toast').hidden = false;
  toastTimer = setTimeout(() => { $('#toast').hidden = true; }, 3000);
}
function tag(a) {
  const cls = SC[a.sentiment] || 'other';
  return `<span class="tag ${cls}">${esc(meta.aspect_names[a.aspect])}<span aria-hidden="true">·</span>${a.sentiment ? SN[a.sentiment] : 'Không sentiment'}</span>`;
}
function tags(annotations, max = 99) {
  return annotations.slice(0, max).map(tag).join('') + (annotations.length > max ? `<span class="tag">+${annotations.length - max} nhãn</span>` : '');
}
function kpi(label, value, foot, glyph, cls = '', extra = '') {
  return `<article class="kpi-card ${cls}"><div class="kpi-top"><span>${label}</span><span class="kpi-icon">${icon(glyph)}</span></div><div class="kpi-value">${value}</div><p class="kpi-foot">${foot}${extra}</p></article>`;
}
function loading() {
  return '<div class="skeleton-grid">' + '<div class="skeleton"></div>'.repeat(4) + '</div><div class="skeleton skeleton-chart"></div>';
}
function empty(title, description, retry = false) {
  return `<div class="empty-state ${retry ? 'error-state' : ''}"><div class="empty-icon">${icon(retry ? 'alert' : 'search')}</div><h2>${esc(title)}</h2><p>${esc(description)}</p><button class="button secondary" data-action="${retry ? 'retry' : 'reset'}">${icon(retry ? 'refresh' : 'filter')}${retry ? 'Thử lại' : 'Xóa bộ lọc'}</button></div>`;
}
function pairTables(headers, rows) {
  return `<div class="table-wrap"><table class="data-table"><thead><tr>${headers.map(h => `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(row => `<tr>${row.map(v => `<td>${v}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}
function reviewPreview(r) {
  return `<article class="review-preview"><div class="review-top"><span class="source-code">${r.split} #${esc(r.source_index)}</span><span>${r.annotations.length} nhãn khía cạnh</span><span>${icon('star')} ${r.n_star}/5</span></div><p class="review-text clamp">${esc(r.comment)}</p><div class="tags">${tags(r.annotations, 4)}</div><button class="review-link" data-review="${r.review_id}">Đọc đầy đủ & xem nguồn ${icon('arrow')}</button></article>`;
}
async function render() {
  if (!meta) return;
  clearTimeout(searchTimer);
  const token = ++requestNumber;
  reviewRequest++;
  const [title, description, crumb] = routes[state.route];
  $('#page-title').textContent = title; $('#page-description').textContent = description; $('#breadcrumb-current').textContent = crumb;
  $('#page-eyebrow').textContent = state.route === 'quality' ? 'DATA QUALITY & TRUST' : state.route === 'source' ? 'DATA LINEAGE & PROVENANCE' : 'PHÂN TÍCH PHẢN HỒI TIẾNG VIỆT';
  $$('#navigation a').forEach(a => { if (a.dataset.route === state.route) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); a.href = hashFor(a.dataset.route); });
  $('#split-select').value = state.split;
  const global = ['quality', 'source'].includes(state.route);
  if (global) $('#split-select').value = 'All';
  $('#split-select').disabled = global;
  $('#scope-context').textContent = global ? 'Toàn corpus · số liệu chất lượng và phiên bản không theo bộ lọc split' : `${fmt(meta.split_counts[state.split] || Object.values(meta.split_counts).reduce((a, b) => a + b, 0))} review · giữ nguyên split nguồn`;
  $('#test-notice').hidden = global || !['All', 'Test'].includes(state.split);
  $('#export-button').setAttribute('aria-label', state.route === 'reviews' ? 'Xuất JSON tất cả review khớp bộ lọc' : 'Xuất JSON dữ liệu của màn hình hiện tại');
  $('#export-button').disabled = true;
  content.dataset.view = 'loading'; content.setAttribute('aria-busy', 'true'); content.innerHTML = loading();
  try {
    if (state.route === 'overview') await renderOverview(token);
    else if (state.route === 'reviews') { renderExplorer(); await loadReviews(); }
    else if (state.route === 'quality') { qualityCache ||= await api('/api/quality'); if (token !== requestNumber) return; renderQuality(qualityCache); }
    else { sourceCache ||= await api('/api/provenance'); if (token !== requestNumber) return; renderSource(sourceCache); await loadRuns(); }
    if (token !== requestNumber) return;
    content.dataset.view = state.route; content.setAttribute('aria-busy', 'false'); $('#export-button').disabled = false;
    announce(`${title}. Dữ liệu đã tải.`);
  } catch (error) {
    if (token !== requestNumber) return;
    content.innerHTML = empty('Chưa tải được dữ liệu', error.message, true); content.setAttribute('aria-busy', 'false'); announce(error.message);
  }
}

async function renderOverview(token) {
  const [s, examples] = await Promise.all([api(`/api/summary?split=${state.split}`), api(`/api/reviews?split=${state.split}&sort=most_aspects&page_size=2`)]);
  if (token !== requestNumber) return;
  const denom = s.sentiment_annotations;
  const positive = denom ? 100 * s.sentiments.Positive / denom : 0;
  const negative = denom ? 100 * s.sentiments.Negative / denom : 0;
  const ordinary = s.aspects.filter(a => a.aspect !== 'OTHERS').sort((a, b) => b.count - a.count);
  const max = Math.max(...ordinary.map(a => a.count), 1);
  let offset = 0;
  const circles = ['Positive', 'Negative', 'Neutral'].map(name => {
    const p = denom ? 100 * s.sentiments[name] / denom : 0;
    const part = `<circle cx="110" cy="110" r="83" pathLength="100" stroke="${COLORS[name]}" stroke-dasharray="${p} ${100 - p}" stroke-dashoffset="${-offset}"/>`;
    offset += p; return part;
  }).join('');
  const allCount = Object.values(meta.split_counts).reduce((a, b) => a + b, 0);
  const splitTiles = ['Train', 'Dev', 'Test'].map(name => `<button class="split-card" data-split="${name}">${name}<strong>${fmt(meta.split_counts[name])}</strong><span>${percent(100 * meta.split_counts[name] / allCount)} corpus</span><div class="mini-track"><span style="width:${100 * meta.split_counts[name] / allCount}%"></span></div></button>`).join('');
  content.innerHTML = `
  <div class="kpi-grid">
    ${kpi('Review đang xem', fmt(s.reviews), `trong tập <strong>${s.split === 'All' ? 'Toàn corpus' : s.split}</strong>`, 'message')}
    ${kpi('Nhãn khía cạnh', fmt(s.annotations), `<strong>${fmt(s.multi_aspect_reviews)}</strong> review có nhiều nhãn`, 'tag')}
    ${kpi('Annotation tích cực', percent(positive), `<strong>${fmt(s.sentiments.Positive)}</strong> / ${fmt(denom)} nhãn có sentiment`, 'positive', 'positive')}
    ${kpi('Annotation tiêu cực', percent(negative), `<strong>${fmt(s.sentiments.Negative)}</strong> / ${fmt(denom)} nhãn có sentiment`, 'negative', 'negative')}
  </div>
  <div class="overview-grid">
    <section class="panel"><div class="panel-header"><div><h2>Khía cạnh được nhắc đến</h2><p class="panel-description">Bấm vào nhãn hoặc đoạn màu để mở review làm bằng chứng.</p></div><div class="chart-controls"><div class="segmented" aria-label="Cách hiển thị biểu đồ"><button data-chart-mode="count" aria-pressed="${chartMode === 'count'}">Số lượng</button><button data-chart-mode="ratio" aria-pressed="${chartMode === 'ratio'}">Tỷ lệ</button></div></div></div><div class="panel-body"><div class="legend-inline"><span><i class="dot positive-dot"></i>Tích cực</span><span><i class="dot negative-dot"></i>Tiêu cực</span><span><i class="dot neutral-dot"></i>Trung tính</span></div>
    ${ordinary.map(a => {
      const width = chartMode === 'ratio' ? 100 : 100 * a.count / max;
      return `<div class="aspect-row"><button class="aspect-label" data-aspect="${a.aspect}">${esc(a.name)}<small>${esc(a.aspect)}</small></button><div class="bar-track"><div class="bar-stack" style="width:${width}%">${['Positive', 'Negative', 'Neutral'].map(name => {
        const count = a.sentiments[name]; if (!count) return '';
        return `<button class="bar-segment ${SC[name]}" style="width:${100 * count / a.count}%" data-aspect="${a.aspect}" data-sentiment="${name}" data-tip="${SN[name]}: ${fmt(count)} · ${percent(100 * count / a.count)}" aria-label="${esc(a.name)} · ${SN[name]}: ${fmt(count)} nhãn. Xem review."></button>`;
      }).join('')}</div></div><span class="bar-value" title="${percent(a.review_percentage)} review trong split">${fmt(a.count)}</span></div>`;
    }).join('')}
    <div class="chart-axis"><span>0</span><span>${chartMode === 'ratio' ? 'Tỷ trọng sentiment trong mỗi aspect' : `Tần suất aspect · tối đa ${fmt(max)}`}</span><span>${chartMode === 'ratio' ? '100%' : fmt(max)}</span></div>
    <div class="others-note">${icon('info')}<span><strong>OTHERS · ${fmt(s.others)}</strong> review<br>Không gán sentiment cho nội dung khác.</span><button class="button ghost" data-aspect="OTHERS">Xem review ${icon('arrow')}</button></div>
    <details class="data-table-disclosure"><summary>Xem bảng số liệu và tỷ lệ theo review</summary>${pairTables(['Aspect', 'Có mặt', '% review', 'Tích cực', 'Trung tính', 'Tiêu cực'], ordinary.map(a => [esc(a.name), fmt(a.count), percent(a.review_percentage), fmt(a.sentiments.Positive), fmt(a.sentiments.Neutral), fmt(a.sentiments.Negative)]))}<p class="note-text">Một review có nhiều aspect nên tổng tỷ lệ có thể vượt 100%. Tỷ lệ trong các thanh chuẩn hóa dùng mẫu số nhãn của từng aspect.</p></details>
    </div></section>
    <section class="panel"><div class="panel-header"><div><h2>Phân bố cảm xúc</h2><p class="panel-description">Tính trên annotation có sentiment, không phải rating.</p></div></div><div class="panel-body donut-content"><div class="donut-wrap"><svg class="donut" viewBox="0 0 220 220" role="img" aria-label="${fmt(denom)} annotation có sentiment: tích cực ${fmt(s.sentiments.Positive)}, tiêu cực ${fmt(s.sentiments.Negative)}, trung tính ${fmt(s.sentiments.Neutral)}"><circle cx="110" cy="110" r="83" stroke="var(--line)"/>${circles}</svg><div class="donut-center"><strong>${fmt(denom)}</strong><span>nhãn có sentiment</span></div></div><div class="donut-side"><div class="sentiment-legend">${['Positive', 'Negative', 'Neutral'].map(name => `<button class="sentiment-entry" data-filter-sentiment="${name}"><span class="dot ${SC[name]}-dot"></span><span>${SN[name]}</span><strong>${fmt(s.sentiments[name])}</strong><small>${percent(100 * s.sentiments[name] / (denom || 1))}</small></button>`).join('')}</div><p class="annotation-note"><strong>Đây là nhãn được cung cấp trong dataset.</strong><br>${fmt(s.others)} nhãn OTHERS không tham gia phân bố này. Chưa có dự đoán của model.</p></div></div></section>
  </div>
  <div class="callout">${icon('shield')}<p><strong>Đọc số liệu cùng chất lượng nguồn.</strong> Corpus hiện có ${meta.audit_summary.warn_checks} nhóm cảnh báo, ${meta.audit_summary.fail_checks} lỗi chặn. Các cảnh báo được giữ lại để xem xét.</p><button class="button ghost" data-go="quality">Xem chất lượng ${icon('arrow')}</button></div>
  <div class="lower-grid"><section class="panel"><div class="panel-header"><div><h2>Một review, nhiều góc nhìn</h2><p class="panel-description">Ví dụ có nhiều nhãn trong split đang chọn. Mở để đọc toàn bộ ngữ cảnh.</p></div><button class="button ghost" data-go="reviews">Khám phá ${icon('arrow')}</button></div><div class="panel-body">${examples.reviews.map(reviewPreview).join('')}</div></section>
  <div><section class="panel"><div class="panel-header"><div><h2>Rating trong dữ liệu gốc</h2><p class="panel-description">Rating không thay thế cảm xúc theo aspect.</p></div></div><div class="panel-body">${[5, 4, 3, 2, 1].map(n => `<button class="rating-row" data-rating="${n}" aria-label="${n} sao, ${fmt(s.rating_counts[n])} review. Mở danh sách."><span class="rating-label">${n}${icon('star')}</span><span class="rating-track"><span style="width:${100 * s.rating_counts[n] / Math.max(...Object.values(s.rating_counts), 1)}%"></span></span><span class="rating-value">${fmt(s.rating_counts[n])}</span></button>`).join('')}</div></section>
  <section class="panel panel-spacer"><div class="panel-header"><div><h2>Giữ nguyên split nguồn</h2><p class="panel-description">Tổng ${fmt(allCount)} review · không chia lại dữ liệu.</p></div></div><div class="panel-body"><div class="split-grid">${splitTiles}</div></div></section></div></div>`;
}

function renderExplorer() {
  const options = (values, selected) => values.map(([value, text]) => `<option value="${esc(value)}" ${value === selected ? 'selected' : ''}>${esc(text)}</option>`).join('');
  content.innerHTML = `<section class="panel filter-panel" aria-label="Bộ lọc review"><div class="filter-top"><div class="search-box">${icon('search')}<label class="sr-only" for="review-search">Tìm kiếm nội dung review</label><input id="review-search" type="search" maxlength="200" placeholder="Tìm trong bình luận, ví dụ: pin, camera, nóng…" value="${esc(state.q)}" autocomplete="off"></div><button class="button secondary" data-action="reset">${icon('refresh')}Đặt lại</button></div><div class="filter-grid">
  <div class="field"><label for="aspect-filter">Khía cạnh</label><select id="aspect-filter">${options([['All', 'Tất cả khía cạnh'], ...Object.entries(meta.aspect_names).map(([k, v]) => [k, v])], state.aspect)}</select></div>
  <div class="field"><label for="sentiment-filter">Sentiment của aspect</label><select id="sentiment-filter" ${state.aspect === 'OTHERS' ? 'disabled' : ''}>${options([['All', 'Tất cả sentiment'], ...Object.entries(SN)], state.sentiment)}</select></div>
  <div class="field"><label for="rating-filter">Rating gốc</label><select id="rating-filter">${options([['All', 'Tất cả rating'], ...[5, 4, 3, 2, 1].map(n => [String(n), `${n} sao`])], state.rating)}</select></div>
  <div class="field"><label for="sort-filter">Sắp xếp</label><select id="sort-filter">${options([['source', 'Thứ tự nguồn'], ['most_aspects', 'Nhiều khía cạnh'], ['longest', 'Review dài nhất'], ['rating_desc', 'Rating cao trước'], ['rating_asc', 'Rating thấp trước']], state.sort)}</select></div></div>
  <p class="filter-helper">${icon('info')}Tìm kiếm không phân biệt hoa/thường, có phân biệt dấu. Aspect và sentiment phải thuộc cùng một annotation.</p></section><div id="review-results"><div class="loading-inline">Đang tìm review…</div></div>`;
}
function reviewParams() {
  return new URLSearchParams({ split: state.split, aspect: state.aspect, sentiment: state.sentiment, rating: state.rating, q: state.q, sort: state.sort, page: state.page, page_size: 10 });
}
async function loadReviews() {
  const token = ++reviewRequest;
  const holder = $('#review-results'); if (!holder) return;
  holder.setAttribute('aria-busy', 'true');
  try {
    const data = await api(`/api/reviews?${reviewParams()}`);
    if (token !== reviewRequest || state.route !== 'reviews') return;
    state.page = data.page; replaceHash();
    const filters = [];
    if (state.aspect !== 'All') filters.push(meta.aspect_names[state.aspect]);
    if (state.sentiment !== 'All') filters.push(SN[state.sentiment]);
    if (state.rating !== 'All') filters.push(`${state.rating} sao`);
    if (state.q) filters.push(`“${state.q}”`);
    const start = data.total ? (data.page - 1) * data.page_size + 1 : 0;
    const end = Math.min(data.page * data.page_size, data.total);
    holder.innerHTML = `<div class="results-header"><span><strong>${fmt(data.total)} review</strong> khớp bộ lọc <span class="badge">ANNOTATION</span></span><div class="active-filters">${filters.map(f => `<span class="active-filter">${esc(f)}</span>`).join('')}</div></div>` + (data.reviews.length ? data.reviews.map(r => `<article class="panel review-card"><div class="review-top"><span><span class="source-code">${r.split} #${esc(r.source_index)}</span><span>${r.annotations.length} nhãn</span><span>${fmt(r.character_count)} ký tự</span></span><span class="rating-label">${icon('star')} ${r.n_star}/5</span></div><p class="review-text clamp">${esc(r.comment)}</p><div class="review-card-footer"><div class="tags">${tags(r.annotations)}</div><button class="review-link" data-review="${r.review_id}">Xem chi tiết ${icon('arrow')}</button></div></article>`).join('') : empty('Không có review khớp bộ lọc', 'Thử rút gọn từ khóa hoặc bỏ bớt aspect, sentiment và rating. Không có dữ liệu cũng là một kết quả; không suy diễn thêm nhãn.')) + `<div class="pagination"><span>Hiển thị ${fmt(start)}–${fmt(end)} / ${fmt(data.total)} review</span><div class="pagination-controls"><button class="button secondary" data-page="${data.page - 1}" ${data.page <= 1 ? 'disabled' : ''}>Trước</button><span class="pagination-info">Trang ${fmt(data.page)} / ${fmt(data.pages)}</span><button class="button secondary" data-page="${data.page + 1}" ${data.page >= data.pages ? 'disabled' : ''}>Tiếp ${icon('chevron')}</button></div></div>`;
    holder.setAttribute('aria-busy', 'false'); announce(`Tìm thấy ${fmt(data.total)} review. Trang ${data.page} trên ${data.pages}.`);
  } catch (error) {
    if (token !== reviewRequest) return;
    holder.innerHTML = empty('Chưa tìm được review', error.message, true); holder.setAttribute('aria-busy', 'false'); announce(error.message);
  }
}

function renderQuality(q) {
  const splitRows = ['Train', 'Dev', 'Test'].map(s => {
    const v = q.splits[s]; return [s, fmt(v.rows), fmt(v.text_profile.flag_counts.non_nfc), fmt(v.date_counts.relative_unresolved || 0), String(v.errors.length)];
  });
  const nfc = Object.values(q.splits).reduce((n, v) => n + v.text_profile.flag_counts.non_nfc, 0);
  const relative = Object.values(q.splits).reduce((n, v) => n + (v.date_counts.relative_unresolved || 0), 0);
  const duplicates = q.duplicates.counts;
  const cross = Object.values(duplicates).reduce((n, v) => n + v.cross_split_pairs, 0);
  const issue = (title, value, note, action = '') => `<article class="panel issue-card"><div class="issue-top"><h3>${title}</h3><span class="badge WARN">XEM LẠI</span></div><div class="issue-number">${fmt(value)}</div><p>${note}</p>${action}</article>`;
  content.innerHTML = `<div class="status-banner">${icon('shield')}<div><h2>Đạt kiểm tra cấu trúc. Còn cảnh báo cần xem xét.</h2><p>Toàn corpus có ${fmt(q.summary.rows_read)} review được chấp nhận, ${q.validation.quarantined_records} record trong quarantine. WARN không đồng nghĩa review sai; không tự xóa, đổi nhãn hoặc chuẩn hóa văn bản.</p></div></div>
  <div class="quality-stat-grid">${[['PASS', q.summary.pass_checks, 'Quy tắc đạt', 'check'], ['WARN', q.summary.warn_checks, 'Nhóm cảnh báo', 'alert'], ['FAIL', q.summary.fail_checks, 'Lỗi chặn', 'shield']].map(([status, count, label, glyph]) => `<article class="panel quality-stat"><span class="stat-disc ${status}">${icon(glyph)}</span><div><strong>${count}</strong><p>${label} · ${status}</p></div></article>`).join('')}</div>
  <div class="issue-grid">
  ${issue('Ứng viên giữa các split', cross, 'Đơn vị là cặp review, chưa phải kết luận cùng nguồn. Giữ nguyên split benchmark.', '<button class="review-link" data-open-details="duplicate-details">Xem từng cặp bằng chứng '+icon('arrow')+'</button>')}
  ${issue('Review có Unicode non-NFC', nfc, 'Khác dạng biểu diễn Unicode có thể vẫn hợp lệ. Chưa phải bằng chứng encoding hỏng.')}
  ${issue('Thời gian tương đối', relative, 'Thiếu ngày thu thập để quy đổi “2 tuần trước” thành một ngày cụ thể. Giữ chuỗi gốc.')}
  ${issue('Trường thống kê khác paper', q.paper_differences.length, 'Có thể do bảng paper, phiên bản hoặc nguồn dữ liệu; chưa xác định nguyên nhân.', '<button class="review-link" data-open-details="paper-details">Đối chiếu hai nguồn '+icon('arrow')+'</button>')}
  ${issue('Tổng trong paper tự lệch', q.paper_internal_issues.length, 'Tổng in trong Table 3 khác phép cộng các ô của chính bảng. Kiểm tra độc lập với CSV.')}
  ${issue('Nhãn Train có ít mẫu', Object.keys(q.low_train_support).length, Object.entries(q.low_train_support).map(([key, n]) => `${esc(key)}: ${n} mẫu`).join('<br>') + '<br>Ngưỡng xem lại: dưới 30 mẫu; không phải luật loại bỏ.')}
  </div>
  <section class="panel section-gap"><div class="panel-header"><div><h2>Cảnh báo theo từng split</h2><p class="panel-description">Không có lỗi quy tắc record hiện tại. Các cột non-NFC và thời gian tương đối là quan sát, không phải record bị loại.</p></div></div><div class="panel-body">${pairTables(['Split', 'Review', 'Non-NFC', 'Thời gian tương đối', 'Lỗi record'], splitRows)}<p class="note-text">Không phát hiện U+FFFD, control character hoặc chuỗi mojibake theo bộ dò hạn chế hiện dùng. Điều này không chứng minh mọi văn bản/annotation đều đúng.</p></div></section>
  <details class="disclosure" id="duplicate-details"><summary>Trùng & gần trùng: xem từng cặp<small>${q.duplicates.pairs.length} cặp · ${cross} giữa split</small>${icon('chevron')}</summary><div class="disclosure-body"><p class="note-text">Nguyên văn: ${duplicates.exact.pairs} cặp. Sau NFC/casefold/gộp khoảng trắng: ${duplicates.normalized_only.pairs} cặp. Gần trùng bổ sung: ${duplicates.token_jaccard_only.pairs} cặp. Jaccard tập token ≥ 0,90, tối thiểu 5 token khác nhau; bỏ qua thứ tự/tần suất từ, không đo tương đồng ngữ nghĩa. Không tự loại review.</p>${q.duplicates.pairs.map((p, i) => `<article class="pair-card"><div class="pair-top"><span><strong>Cặp ${i + 1}</strong> · ${p.kind === 'normalized_only' ? 'Giống sau chuẩn hóa so sánh' : p.kind === 'exact' ? 'Nguyên văn' : 'Gần trùng theo token'}</span><span>${p.cross_split ? '<span class="badge WARN">GIỮA SPLIT</span>' : '<span class="badge">TRONG SPLIT</span>'}${p.jaccard !== null ? ` · Jaccard ${p.jaccard.toFixed(3)}` : ''}</span></div><div class="pair-sides">${['left', 'right'].map(side => `<div class="pair-side"><div class="review-top"><span class="source-code">${p[side].split} #${esc(p[side].source_index)}</span></div><p class="review-text clamp">${esc(p[side].comment)}</p><button class="review-link" data-review="${p[side].review_id}">Mở review gốc ${icon('arrow')}</button></div>`).join('')}</div></article>`).join('')}</div></details>
  <details class="disclosure" id="paper-details"><summary>Đối chiếu CSV với paper<small>${q.paper_differences.length} trường khác</small>${icon('chevron')}</summary><div class="disclosure-body"><p class="note-text">Tham chiếu chép và đối chiếu trực quan trang 6, Table 2–3 của arXiv:2105.15079v2. Không sửa dữ liệu để ép khớp paper.</p>${pairTables(['Split', 'Trường', 'Paper', 'CSV'], q.paper_differences.map(d => [d.split, `<code>${esc(d.field)}</code>`, fmt(d.paper), fmt(d.csv)]))}<h3 class="detail-section-title">Sai khác số học trong chính Table 3</h3>${pairTables(['Trường', 'Tổng in', 'Cộng các ô'], q.paper_internal_issues.map(d => [`<code>${esc(d.field)}</code>`, fmt(d.printed), fmt(d.sum_of_cells)]))}</div></details>
  <details class="disclosure"><summary>Toàn bộ quy tắc kiểm tra<small>${q.checks.length} quy tắc</small>${icon('chevron')}</summary><div class="disclosure-body"><p class="note-text">Số vấn đề có đơn vị riêng theo quy tắc. Không cộng các cột này thành “số review lỗi”. Một review có thể tạo nhiều tín hiệu.</p>${pairTables(['Quy tắc', 'Kết quả', 'Số vấn đề', 'Giải thích'], q.checks.map(c => [`<code>${esc(c.rule)}</code>`, `<span class="badge ${c.status}">${c.status}</span>`, fmt(c.issue_count), esc(c.message)]))}</div></details>
  <div class="quality-linkbox"><strong>Phân biệt kết quả thật và demo test.</strong> Sáu record quarantine nằm trong nguồn giả của bộ test, không phải sáu review UIT-ViSFD bị loại. Dữ liệu thật hiện có 0 quarantine.<button class="review-link" data-go="source">Xem phiên bản và giới hạn nguồn ${icon('arrow')}</button></div>`;
}

function hashBlock(value) {
  return `<div class="hash-block"><code>${esc(value)}</code><button class="icon-button" data-copy="${esc(value)}" aria-label="Sao chép mã định danh">${icon('copy')}</button></div>`;
}
function renderSource(p) {
  const corpus = Object.values(meta.split_counts).reduce((a, b) => a + b, 0);
  const qa = meta.audit_summary;
  const pipeline = [['01', 'Nguồn CSV', 'SNAPSHOT', `${fmt(corpus)} review · 3 split`, 'Giữ nguyên file và hash đã đăng ký.'], ['02', 'Audit & validation', qa.status, `${qa.pass_checks} PASS · ${qa.warn_checks} WARN · ${qa.fail_checks} FAIL`, 'Cảnh báo nguồn vẫn chưa được coi là đã xử lý.'], ['03', 'Ingestion v2', 'SUCCESS', `${fmt(corpus)} accepted · 0 quarantine`, 'Hai bảng review/nhãn cùng bản kiểm tra.'], ['04', 'Serving v1', 'SUCCESS', 'Model views + dashboard views', 'Features/targets riêng; nhãn dataset có bằng chứng.']];
  const prettyBytes = n => n >= 1048576 ? (n / 1048576).toFixed(2) + ' MB' : (n / 1024).toFixed(1) + ' KB';
  const artifactRows = Object.entries(p.serving_files).map(([path, m]) => [`<code>${esc(path)}</code>`, prettyBytes(m.bytes), `<code>${esc(m.sha256)}</code>`]);
  content.innerHTML = `<div class="pipeline">${pipeline.map(([n, title, status, metric, note]) => `<article class="panel pipeline-step"><div class="step-num">${n} / PIPELINE</div><h3>${title}</h3><span class="badge ${status === 'WARN' ? 'WARN' : status === 'SNAPSHOT' ? '' : 'success'}">${status}</span><p><strong>${metric}</strong><br>${note}</p></article>`).join('')}</div>
  <div class="source-grid"><section class="panel"><div class="panel-header"><div><h2>Danh tính bản dữ liệu</h2><p class="panel-description">Các ID liên kết trực tiếp về artifact local đã kiểm tra.</p></div></div><div class="panel-body"><h3 class="detail-section-title">Serving build đang hiển thị</h3>${hashBlock(p.serving_id)}<h3 class="detail-section-title">Ingestion build</h3>${hashBlock(p.ingestion_build_id)}<h3 class="detail-section-title">Snapshot nguồn</h3>${hashBlock(p.snapshot_id)}<h3 class="detail-section-title">Audit report</h3>${hashBlock(p.audit_report_id)}</div></section>
  <section class="panel"><div class="panel-header"><div><h2>Phạm vi & nguồn nhãn</h2><p class="panel-description">Điều đã biết và điều chưa có bằng chứng xác minh.</p></div></div><div class="panel-body"><dl class="source-meta"><div><dt>Dataset</dt><dd>UIT-ViSFD · smartphone feedback</dd></div><div><dt>Nguồn nhãn</dt><dd><span class="badge">DATASET ANNOTATION</span></dd></div><div><dt>Model</dt><dd>Chưa huấn luyện · không có prediction</dd></div><div><dt>Upstream release</dt><dd><span class="status-unknown">Chưa xác minh</span></dd></div><div><dt>URL nguồn tải</dt><dd><span class="status-unknown">Chưa được cung cấp</span></dd></div><div><dt>Giấy phép chi tiết</dt><dd><span class="status-unknown">Chưa xác minh</span></dd></div><div><dt>Ngày thu thập</dt><dd><span class="status-unknown">Chưa được cung cấp</span></dd></div><div><dt>Metadata sản phẩm</dt><dd>Không có cột model / brand / store</dd></div><div><dt>Thời gian</dt><dd>Chuỗi gốc; chưa dùng để dựng time series</dd></div></dl><p class="annotation-note">Paper nói sử dụng miễn phí cho nghiên cứu; chưa xác minh quyền phân phối lại. Snapshot local và hash khớp không chứng minh đúng release benchmark chính thức.</p></div></section></div>
  <section class="panel section-gap"><div class="panel-header"><div><h2>File nguồn được giữ nguyên</h2><p class="panel-description">Hash đã được kiểm tra khi khởi động dashboard. Không có thao tác ghi vào dataset từ giao diện.</p></div></div><div class="panel-body">${pairTables(['File', 'Split / số review', 'Dung lượng', 'SHA-256'], p.source_files.map(f => [`<code>${esc(f.path)}</code>`, f.rows ? `${f.split} · ${fmt(f.rows)}` : 'Paper tham chiếu', prettyBytes(f.bytes), `<code>${esc(f.sha256)}</code>`]))}</div></section>
  <section class="panel section-gap"><div class="panel-header"><div><h2>Hợp đồng features & targets</h2><p class="panel-description">Danh sách nhãn cố định theo contract, không học từ Test.</p></div></div><div class="panel-body"><div class="schema-grid"><div class="schema-card"><h3>Features</h3><code>review_id · comment</code><p class="note-text">Model chỉ dùng comment. ID chỉ làm khóa join; rating/date/label_raw không nằm trong features.</p></div><div class="schema-card"><h3>Targets</h3><code>aspect_presence · sentiments · sentiment_mask</code><p class="note-text">11 cột detection; 10 sentiment + mask. OTHERS không có sentiment.</p></div></div>${pairTables(['Trường hợp', 'Presence', 'Sentiment', 'Mask'], [['Aspect vắng mặt', '0', 'null', '0'], ['Aspect có Neutral', '1', 'Neutral', '1'], ['OTHERS có mặt', '1', 'Không có cột', 'Không có cột']])}<p class="note-text">Mask mô tả nhãn đích, chưa phải giao thức chấm end-to-end ABSA. Chưa chạy evaluator hoặc báo cáo kết quả model.</p></div></section>
  <details class="disclosure"><summary>Artifact serving và dấu vân tay<small>${Object.keys(p.serving_files).length} file dữ liệu / schema</small>${icon('chevron')}</summary><div class="disclosure-body">${pairTables(['Artifact', 'Dung lượng', 'SHA-256'], artifactRows)}</div></details>
  <section class="panel section-gap"><div class="panel-header"><div><h2>Lịch sử chạy pipeline</h2><p class="panel-description">Thời gian thực thi local · UTC+7. Mỗi lần chạy có trạng thái và artifact riêng.</p></div><button class="button ghost" data-refresh-runs>${icon('refresh')}Làm mới</button></div><div class="panel-body" id="runs-history"><p class="note-text">Đang đọc lịch sử chạy…</p></div></section>
  <div class="quality-linkbox"><strong>Trạng thái triển khai:</strong> dashboard local chỉ đọc một serving build đã kiểm tra. Chưa có đồng bộ nguồn mới, lịch chạy tự động hoặc người dùng production. Số liệu dashboard mô tả corpus annotation, không phải KPI kinh doanh hiện tại.</div>`;
}

function localTime(value) {
  if (!value) return '—';
  return new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date(value));
}
function runBadge(status) {
  const names = { SUCCESS: 'Thành công', SUCCESS_WITH_WARNINGS: 'Xong · có cảnh báo', FAILED: 'Thất bại', PARTIAL: 'Chỉ một phần', INTERRUPTED: 'Bị ngắt', BLOCKED: 'Bị chặn', RUNNING: 'Đang chạy', SUCCEEDED: 'Đã xong', SKIPPED: 'Bỏ qua', PENDING: 'Đang chờ' };
  const cls = status === 'SUCCESS' || status === 'SUCCEEDED' ? 'success' : status === 'FAILED' ? 'FAIL' : 'WARN';
  return `<span class="badge ${cls}">${esc(names[status] || status)}</span>`;
}
async function loadRuns() {
  const holder = $('#runs-history'); if (!holder) return;
  try {
    const data = await api('/api/runs'); if (!holder.isConnected) return;
    if (!data.runs.length) { holder.innerHTML = '<p class="note-text">Chưa có lịch sử orchestration. Chạy <code>python -X utf8 scripts/run_pipeline.py</code> để tạo lần chạy đầu tiên.</p>'; return; }
    holder.innerHTML = pairTables(['Bắt đầu · UTC+7', 'Lần chạy', 'Kết quả', 'Thời lượng', 'Các bước'], data.runs.map(r => [esc(localTime(r.started_at)), `<button class="review-link" data-run="${esc(r.run_id)}">${esc(r.run_id.slice(-12))}${icon('arrow')}</button>`, runBadge(r.status), r.duration_ms == null ? '—' : (r.duration_ms / 1000).toFixed(2) + ' s', r.stages.map(s => `${esc(s.name)}: ${esc(s.action || s.status)}`).join('<br>')]));
  } catch (error) { if (holder.isConnected) holder.innerHTML = `<p class="note-text">Chưa đọc được lịch sử: ${esc(error.message)}</p>`; }
}
async function openRun(runId, trigger) {
  const token = ++detailRequest;
  openDialog('Chi tiết lần chạy', 'PIPELINE RUN HISTORY', '<div class="loading-inline">Đang đọc log…</div>', trigger);
  try {
    const r = await api('/api/run/' + encodeURIComponent(runId));
    if (!$('#detail-dialog').open || token !== detailRequest) return;
    $('#dialog-body').innerHTML = `<div class="detail-meta">${runBadge(r.status)}<span>Bắt đầu ${esc(localTime(r.started_at))} · UTC+7</span></div><div class="hash-block"><code>${esc(r.run_id)}</code></div>${r.error ? `<div class="detail-warning">${esc(r.error)}</div>` : ''}${pairTables(['Bước', 'Trạng thái', 'Artifact', 'Thời lượng'], r.stages.map(s => [esc(s.name), runBadge(s.status), esc(s.result?.action || s.reason || '—'), s.duration_ms == null ? '—' : (s.duration_ms / 1000).toFixed(2) + ' s']))}<h3 class="detail-section-title">Artifact được ghi nhận trong lần chạy này</h3>${Object.entries(r.outputs).map(([key, value]) => `<p class="note-text">${esc(key)}</p>${hashBlock(value)}`).join('') || '<p class="note-text">Chưa có artifact đầu ra trong lần chạy này; không dùng đầu ra cũ để giả làm thành công.</p>'}<p class="annotation-note">Log đầy đủ: ${esc(r.report_directory)}/run.json và events.jsonl. Trạng thái bước là trạng thái thực thi; audit nguồn vẫn có WARN/FAIL riêng. Thời gian ở đây là thời gian chạy pipeline, không phải ngày đăng review.</p>`;
  } catch (error) { if ($('#detail-dialog').open && token === detailRequest) $('#dialog-body').innerHTML = `<p class="note-text">${esc(error.message)}</p>`; }
}

function openDialog(title, eyebrow, html, trigger) {
  opener = trigger || document.activeElement;
  $('#dialog-title').textContent = title; $('#dialog-eyebrow').textContent = eyebrow;
  $('#dialog-body').innerHTML = html;
  if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
  $('#dialog-close').focus();
}
async function openReview(rid, trigger) {
  const token = ++detailRequest;
  openDialog('Chi tiết review', 'REVIEW LÀM BẰNG CHỨNG', '<div class="loading-inline">Đang đọc review và vị trí nguồn…</div>', trigger);
  try {
    const r = await api(`/api/review/${encodeURIComponent(rid)}`);
    if (!$('#detail-dialog').open || token !== detailRequest) return;
    const rows = r.annotations.map(a => [esc(meta.aspect_names[a.aspect]), `<code>${esc(a.aspect)}</code>`, `<span class="tag ${SC[a.sentiment] || 'other'}">${a.sentiment ? SN[a.sentiment] : 'Không áp dụng'}</span>`]);
    $('#dialog-title').textContent = `${r.split} · Review #${r.source_index}`;
    $('#dialog-body').innerHTML = `<div class="detail-meta"><span class="badge">DATASET ANNOTATION</span><span class="rating-label">${icon('star')}${r.n_star}/5</span><span>${fmt(r.character_count)} ký tự</span><span>${r.annotations.length} nhãn</span></div><blockquote class="detail-quote">${esc(r.comment)}</blockquote><h3 class="detail-section-title">Các nhãn được cung cấp trong dataset</h3>${pairTables(['Khía cạnh', 'Mã nhãn', 'Sentiment'], rows)}<p class="annotation-note">Nhãn ở cấp toàn review, không có vị trí span. Giữ nguyên câu chữ nguồn; không tô sáng một đoạn như thể đã có annotation vị trí. Rating gốc không thay thế sentiment theo aspect.</p>
    ${r.flags.non_nfc ? '<div class="detail-warning">Review có biểu diễn Unicode non-NFC. Đây có thể là văn bản hợp lệ; nội dung đang được giữ nguyên.</div>' : ''}
    ${r.split === 'Test' ? '<div class="detail-warning">Đây là Test. Không dùng review/nhãn này để chọn preprocessing, model hoặc hyperparameter.</div>' : ''}
    <h3 class="detail-section-title">Truy ngược về nguồn</h3><div class="detail-lineage"><dl><dt>File</dt><dd>${esc(r.lineage.source_file)}</dd><dt>Index / record</dt><dd>${esc(r.source_index)} / ${r.lineage.source_record_number}</dd><dt>Thời gian gốc</dt><dd>${esc(r.date_time_raw)}</dd><dt>Review ID</dt><dd>${esc(r.review_id)}</dd><dt>SHA-256 file</dt><dd>${esc(r.lineage.source_file_sha256)}</dd><dt>Snapshot</dt><dd>${esc(r.lineage.source_snapshot_id)}</dd></dl></div><p class="annotation-note">Record được đánh số sau header, không phải số dòng vật lý của file CSV nhiều dòng.</p><button class="button secondary section-gap" data-copy="${r.review_id}">${icon('copy')}Sao chép review ID</button>`;
  } catch (error) { if (token === detailRequest && $('#detail-dialog').open) $('#dialog-body').innerHTML = `<p class="note-text">${esc(error.message)}</p>`; }
}
function showHelp() {
  const definitions = { SCREEN: 'Chất lượng, kích thước, màu sắc và công nghệ hiển thị.', CAMERA: 'Chất lượng ảnh, lấy nét và hoạt động camera.', FEATURES: 'Tính năng như vân tay, Wi-Fi, nhận diện khuôn mặt.', BATTERY: 'Dung lượng và chất lượng pin.', PERFORMANCE: 'Chip, RAM, độ mượt và hiệu năng sử dụng.', STORAGE: 'Dung lượng lưu trữ và mở rộng bộ nhớ.', DESIGN: 'Kiểu dáng, thiết kế và vỏ máy.', PRICE: 'Giá và nhận xét về giá của điện thoại.', GENERAL: 'Nhận xét tổng quát về điện thoại; không tự suy ra các bộ phận.', 'SER&ACC': 'Dịch vụ bán hàng, bảo hành và phụ kiện.', OTHERS: 'Nội dung khác theo annotation; không có sentiment, có thể đồng xuất hiện nhãn khác.' };
  openDialog('Đọc đúng nhãn khía cạnh', 'ANNOTATION GUIDE', `<p class="help-intro">Một review có thể mang nhiều nhãn. Positive / Neutral / Negative gắn với từng aspect, không phải cảm xúc chung của cả câu. Aspect vắng mặt khác Neutral. OTHERS không có sentiment; bộ nhãn không có nhiệt độ riêng.</p><div class="help-grid">${Object.entries(definitions).map(([key, text]) => `<div class="help-item"><strong>${esc(meta.aspect_names[key])}</strong><code>${esc(key)}</code><p>${text}</p></div>`).join('')}</div><p class="annotation-note">Theo paper UIT-ViSFD, annotation ở cấp review. Dashboard hiển thị đúng nhãn nguồn, không tự bổ sung nhãn khi cảm thấy câu có thể thuộc một aspect khác.</p>`, $('#help-button'));
}
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('reviewlens-theme', theme); } catch (_) { /* optional preference */ }
  $('#theme-button').innerHTML = icon(theme === 'dark' ? 'sun' : 'moon');
  $('#theme-button').setAttribute('aria-label', `Chuyển sang giao diện ${theme === 'dark' ? 'sáng' : 'tối'}`);
}
function closeNav(returnFocus = true) {
  $('#sidebar').classList.remove('is-open'); $('#nav-backdrop').hidden = true;
  $('.app-shell').inert = false; $('#sidebar').removeAttribute('role'); $('#sidebar').removeAttribute('aria-modal');
  document.body.style.overflow = '';
  $('#menu-button').setAttribute('aria-expanded', 'false');
  if (returnFocus) $('#menu-button').focus();
}
async function exportData() {
  $('#export-button').disabled = true;
  try {
    let path;
    if (state.route === 'reviews') path = `/api/export?${reviewParams()}`;
    else if (state.route === 'overview') path = `/api/summary?split=${state.split}`;
    else path = state.route === 'quality' ? '/api/quality' : '/api/provenance';
    const result = await api(path);
    const payload = { serving_id: meta.serving_id, label_origin: 'dataset_annotation', view: state.route, data: result };
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' }));
    const a = document.createElement('a'); a.href = url; a.download = `reviewlens-${state.route}-${state.split.toLowerCase()}.json`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000); toast('Đã xuất JSON của phạm vi đang xem.');
  } catch (error) { toast(error.message); }
  finally { $('#export-button').disabled = false; }
}
document.addEventListener('click', event => {
  const run = event.target.closest('[data-run]'); if (run) { openRun(run.dataset.run, run); return; }
  if (event.target.closest('[data-refresh-runs]')) { loadRuns(); return; }
  const review = event.target.closest('[data-review]'); if (review) { openReview(review.dataset.review, review); return; }
  const aspect = event.target.closest('[data-aspect]'); if (aspect) { go('reviews', { aspect: aspect.dataset.aspect, sentiment: aspect.dataset.sentiment || 'All' }); return; }
  const sent = event.target.closest('[data-filter-sentiment]'); if (sent) { go('reviews', { sentiment: sent.dataset.filterSentiment }); return; }
  const rating = event.target.closest('[data-rating]'); if (rating) { go('reviews', { rating: rating.dataset.rating }); return; }
  const split = event.target.closest('[data-split]'); if (split) { state.split = split.dataset.split; replaceHash(); render(); return; }
  const route = event.target.closest('[data-go]'); if (route) { go(route.dataset.go); return; }
  const mode = event.target.closest('[data-chart-mode]'); if (mode) { chartMode = mode.dataset.chartMode; render(); return; }
  const page = event.target.closest('[data-page]'); if (page && !page.disabled) { state.page = Number(page.dataset.page); replaceHash(); loadReviews(); $('#review-results').scrollIntoView({ block: 'start' }); return; }
  const action = event.target.closest('[data-action]'); if (action) {
    if (action.dataset.action === 'reset') { state = { ...state, q: '', aspect: 'All', sentiment: 'All', rating: 'All', sort: 'source', page: 1 }; replaceHash(); render(); }
    else if (meta) render(); else boot(); return;
  }
  const details = event.target.closest('[data-open-details]'); if (details) { const target = document.getElementById(details.dataset.openDetails); target.open = true; target.scrollIntoView({ block: 'start' }); $('summary', target).focus({ preventScroll: true }); return; }
  const copy = event.target.closest('[data-copy]'); if (copy) {
    if (!navigator.clipboard) { toast('Bạn có thể chọn mã và sao chép thủ công.'); return; }
    navigator.clipboard.writeText(copy.dataset.copy).then(() => toast('Đã sao chép mã định danh.')).catch(() => toast('Trình duyệt chưa cho phép sao chép. Bạn có thể chọn mã và sao chép thủ công.'));
  }
});
document.addEventListener('change', event => {
  const fields = { 'aspect-filter': 'aspect', 'sentiment-filter': 'sentiment', 'rating-filter': 'rating', 'sort-filter': 'sort' };
  if (!fields[event.target.id]) return;
  state[fields[event.target.id]] = event.target.value; state.page = 1;
  if (state.aspect === 'OTHERS') state.sentiment = 'All';
  $('#sentiment-filter').disabled = state.aspect === 'OTHERS'; $('#sentiment-filter').value = state.sentiment;
  replaceHash(); loadReviews();
});
document.addEventListener('input', event => {
  if (event.target.id !== 'review-search') return;
  state.q = event.target.value; state.page = 1; clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { replaceHash(); loadReviews(); }, 250);
});
$('#split-select').addEventListener('change', event => { state.split = event.target.value; state.page = 1; replaceHash(); render(); });
$('.skip-link').addEventListener('click', event => { event.preventDefault(); $('#main').focus(); $('#main').scrollIntoView({ block: 'start' }); });
$('#theme-button').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
$('#help-button').addEventListener('click', showHelp);
$('#export-button').addEventListener('click', exportData);
$('#dialog-close').addEventListener('click', () => $('#detail-dialog').close());
$('#detail-dialog').addEventListener('close', () => { detailRequest++; if (opener?.isConnected) opener.focus(); });
$('#detail-dialog').addEventListener('click', event => { if (event.target === $('#detail-dialog')) { const r = event.target.getBoundingClientRect(); if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) event.target.close(); } });
$('#menu-button').addEventListener('click', () => { const open = $('#sidebar').classList.toggle('is-open'); $('#nav-backdrop').hidden = !open; $('#menu-button').setAttribute('aria-expanded', String(open)); $('.app-shell').inert = open; if (open) { $('#sidebar').setAttribute('role', 'dialog'); $('#sidebar').setAttribute('aria-modal', 'true'); document.body.style.overflow = 'hidden'; $('#navigation a').focus(); } });
$('#nav-close').addEventListener('click', () => closeNav());
$('#nav-backdrop').addEventListener('click', () => closeNav());
$('#navigation').addEventListener('click', event => { if (event.target.closest('a') && $('#sidebar').classList.contains('is-open')) closeNav(false); });
document.addEventListener('keydown', event => {
  if (!$('#sidebar').classList.contains('is-open')) return;
  if (event.key === 'Escape') closeNav();
  if (event.key === 'Tab') {
    const items = $$('a,button', $('#sidebar')).filter(x => !x.disabled);
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }
});
window.addEventListener('hashchange', () => { state = readHash(); render(); window.scrollTo(0, 0); $('#page-title').focus({ preventScroll: true }); });
window.addEventListener('resize', () => { if (innerWidth > 760 && $('#sidebar').classList.contains('is-open')) closeNav(false); });
async function boot() {
  let theme = 'light'; try { theme = localStorage.getItem('reviewlens-theme') || 'light'; } catch (_) { /* optional */ }
  setTheme(theme === 'dark' ? 'dark' : 'light');
  try {
    meta = await api('/api/meta');
    $('#nav-warnings').textContent = meta.audit_summary.warn_checks;
    $('#corpus-total').textContent = fmt(Object.values(meta.split_counts).reduce((a, b) => a + b, 0));
    $$('#split-select option').forEach(option => { option.textContent = option.value === 'All' ? 'Toàn corpus · ' + fmt(Object.values(meta.split_counts).reduce((a, b) => a + b, 0)) : `${option.value} · ${fmt(meta.split_counts[option.value])}`; });
    await render();
  } catch (error) { content.innerHTML = empty('Không kết nối được dashboard', error.message, true); content.setAttribute('aria-busy', 'false'); }
}
$$('svg.icon').forEach(svg => svg.setAttribute('aria-hidden', 'true'));
boot();
