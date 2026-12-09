(() => {
  let state = {
    me: null,
    settings: null,
    members: [],
    categories: [],
    items: [],
    unreadCount: 0,
    latestLogId: 0,
    unreadChatCount: 0,
    latestChatAt: '',
    recentLogs: [],
    viewMode: 'category', // 'category' | 'schedule'
    activeCommentItemId: null,
  };

  const fmtWon = (n) => '₩' + (Number(n) || 0).toLocaleString('ko-KR');

  const FIELD_LABELS = {
    category_id: '구분',
    schedule: '스케줄',
    name: '항목',
    vendor: '업체',
    budget: '예산(예상)',
    expected_budget: '예산(예상)',
    deposit: '예약금',
    interim: '중도금',
    interim_payment: '중도금',
    middle_payment: '중도금',
    balance: '최종잔금',
    final_payment: '최종잔금',
    groom_amount: '신랑',
    bride_amount: '신부',
    joint_amount: '공동',
    shared_amount: '공동',
    paid_amount: '실제 쓴금액',
    actual_spent: '실제 쓴금액',
    payment_method: '결제수단',
    status: '진행상황',
    memo: '자세히(메모)',
    sort_order: '정렬순서',
    updated_by: '수정자',
    updated_at: '수정일시',
  };

  function formatLogSummary(summary) {
    if (!summary) return '';
    return String(summary).replace(/\b([a-z_]+)\s*:/g, (match, key) => {
      return FIELD_LABELS[key] ? `${FIELD_LABELS[key]}:` : match;
    });
  }

  function showToast(msg, duration = 2800) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.add('hidden'), duration);
  }

  let lastSyncSignature = '';
  let pendingSync = false;
  let syncTimer = null;
  let isSyncChecking = false;

  function isUserEditing() {
    const ids = ['detail-drawer', 'settings-modal', 'manage-modal', 'item-modal', 'workspace-title-input'];
    for (const id of ids) {
      const el = document.getElementById(id);
      if (el && !el.classList.contains('hidden')) return true;
    }
    const active = document.activeElement;
    if (active && active.closest('#budget-container') && ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName)) {
      return true;
    }
    return false;
  }

  async function syncNow() {
    const sx = window.scrollX;
    const sy = window.scrollY;
    await loadBootstrap();
    window.scrollTo(sx, sy);
    const chatDrawer = document.getElementById('chat-drawer');
    if (chatDrawer && !chatDrawer.classList.contains('hidden')) {
      await loadChatMessages(false);
    }
  }

  function flushPendingSync() {
    if (pendingSync && !isUserEditing()) {
      pendingSync = false;
      syncNow();
    }
  }

  async function checkSyncState() {
    if (!state.me || document.visibilityState !== 'visible' || isSyncChecking) return;
    isSyncChecking = true;
    try {
      const res = await fetch('/api/sync-state', { cache: 'no-store' });
      if (res.status === 403) {
        await loadBootstrap();
        return;
      }
      if (!res.ok) return;
      const d = await res.json();
      const sig = `${d.latest_log_id}|${d.latest_chat_id}|${d.latest_item_ts}`;
      if (!lastSyncSignature) {
        lastSyncSignature = sig;
        return;
      }
      if (sig !== lastSyncSignature) {
        if (isUserEditing()) {
          pendingSync = true;
        } else {
          lastSyncSignature = sig;
          pendingSync = false;
          await syncNow();
        }
      }
    } catch (e) {
    } finally {
      isSyncChecking = false;
    }
  }

  function startAutoSync() {
    if (syncTimer) return;
    syncTimer = setInterval(checkSyncState, 4000);
  }

  window.closeModal = (id) => {
    document.getElementById(id).classList.add('hidden');
    flushPendingSync();
  };
  window.openModal = (id) => document.getElementById(id).classList.remove('hidden');

  // ==================== 초기 데이터 로드 ====================
  async function loadBootstrap() {
  const params = new URLSearchParams(window.location.search);
  if (params.get('error') === 'not_invited') {
    document.getElementById('login-error-banner').classList.remove('hidden');
  }

  try {
    const res = await fetch('/api/bootstrap', { cache: 'no-store' });
    if (!res.ok) {
      document.getElementById('login-view').classList.remove('hidden');
      if (res.status >= 500) {
        const banner = document.getElementById('login-error-banner');
        banner.textContent = `백엔드 서버 연결 오류 (${res.status}): 오라클 서버 상태를 확인하세요.`;
        banner.classList.remove('hidden');
      }
      if (window.lucide) lucide.createIcons();
      return;
    }

    const data = await res.json();
    state.me = data.me;
    if (data.needs_onboarding) {
      document.getElementById('login-view').classList.add('hidden');
      document.getElementById('app-view').classList.add('hidden');
      document.getElementById('onb-user-email').textContent = data.me.email || '';
      document.getElementById('onboarding-view').classList.remove('hidden');
      if (window.lucide) lucide.createIcons();
      return;
    }

    state.settings = data.settings;
    state.members = data.members;
    state.categories = data.categories;
    state.items = data.items;
    state.unreadCount = data.unread_notif_count ?? data.unread_count ?? 0;
    state.latestLogId = data.latest_log_id ?? (data.sync_state && data.sync_state.latest_log_id) ?? 0;
    state.unreadChatCount = data.unread_chat_count || 0;
    state.latestChatAt = data.latest_chat_at || '';
    state.recentLogs = data.recent_logs;
    if (data.sync_state) {
      lastSyncSignature = `${data.sync_state.latest_log_id}|${data.sync_state.latest_chat_id}|${data.sync_state.latest_item_ts}`;
    }

    document.getElementById('login-view').classList.add('hidden');
    document.getElementById('onboarding-view').classList.add('hidden');
    document.getElementById('app-view').classList.remove('hidden');
    renderAll();

    if (window.location.search && (new URLSearchParams(window.location.search).has('item_id') || new URLSearchParams(window.location.search).has('chat'))) {
      const targetUrl = window.location.href;
      window.history.replaceState({}, '', '/');
      await handleUrlTarget(targetUrl);
    }
  } catch (e) {
    document.getElementById('login-view').classList.remove('hidden');
    if (window.lucide) lucide.createIcons();
  }
}

  function renderAll() {
    renderHeader();
    renderKPIs();
    renderCategoryFilter();
    renderBudgetList();
    lucide.createIcons();
  }

  // ==================== 헤더 & D-Day & 알림 배지 ====================
  function renderHeader() {
    const { settings, me, unreadCount } = state;
    const title = (settings && settings.title) || '우리의 결혼 준비 가계부';
    const titleInput = document.getElementById('workspace-title-input');
    if (titleInput && titleInput.classList.contains('hidden')) {
      document.getElementById('workspace-title').textContent = title;
    }
    document.title = title;

    const roleLabel = me.role === 'groom' ? settings.groom_label : settings.bride_label;
    const meBadge = document.getElementById('me-badge');
    meBadge.textContent = `${roleLabel} (${me.name || me.email})`;

    // D-Day 계산 및 서브타이틀 표시
    const dateTextEl = document.getElementById('wedding-date-text');
    const ddayBadgeEl = document.getElementById('dday-badge');
    if (settings.wedding_date) {
      const today = new Date();
      today.setHours(0, 0, 0, 0);
      const wDate = new Date(settings.wedding_date + 'T00:00:00');
      const diff = Math.round((wDate - today) / (1000 * 60 * 60 * 24));
      const dText = diff > 0 ? `D-${diff}` : diff === 0 ? 'D-Day!' : `D+${Math.abs(diff)}`;
      if (dateTextEl) dateTextEl.textContent = settings.wedding_date.replace(/-/g, '. ');
      if (ddayBadgeEl) {
        ddayBadgeEl.textContent = dText;
        ddayBadgeEl.classList.remove('hidden');
      }
    } else {
      if (dateTextEl) dateTextEl.textContent = '예식일 설정하기';
      if (ddayBadgeEl) ddayBadgeEl.classList.add('hidden');
    }

    // 알림 배지
    const badge = document.getElementById('unread-badge');
    const localReadLogId = Number(localStorage.getItem(getLocalReadLogKey()) || 0);
    const showNotifBadge = unreadCount > 0 && (state.latestLogId === 0 || localReadLogId < state.latestLogId);
    if (showNotifBadge) {
      badge.textContent = unreadCount > 99 ? '99+' : unreadCount;
      badge.classList.remove('hidden');
    } else {
      badge.classList.add('hidden');
    }

    // 전체 채팅 미확인 빨간 점 배지
    const chatBadge = document.getElementById('unread-chat-badge');
    if (chatBadge) {
      const localChatSeen = localStorage.getItem('wb_chat_seen_at') || '';
      const hasUnreadChat = state.unreadChatCount > 0 && (!localChatSeen || state.latestChatAt > localChatSeen);
      if (hasUnreadChat) {
        chatBadge.classList.remove('hidden');
      } else {
        chatBadge.classList.add('hidden');
      }
    }
  }

  // ==================== KPI 카드 4개 계산 ====================
  function renderKPIs() {
    const { items, settings } = state;
    let sumBudget = 0, sumTotal = 0, sumPaid = 0, sumGroom = 0, sumBride = 0, sumJoint = 0;
    const statusCounts = { '미정': 0, '상담중': 0, '예약완료': 0, '완납': 0 };

    items.forEach((it) => {
      const total = (it.deposit || 0) + (it.interim || 0) + (it.balance || 0);
      sumBudget += it.budget || 0;
      sumTotal += total;
      sumPaid += it.paid_amount || 0;
      sumGroom += it.groom_amount || 0;
      sumBride += it.bride_amount || 0;
      sumJoint += it.joint_amount || 0;
      if (statusCounts[it.status] !== undefined) statusCounts[it.status]++;
    });

    const remaining = sumTotal - sumPaid;
    const pct = sumTotal > 0 ? Math.min(100, Math.round((sumPaid / sumTotal) * 100)) : 0;

    document.getElementById('kpi-total').textContent = fmtWon(sumTotal);
    document.getElementById('kpi-budget-sub').textContent =
      `예상 ${fmtWon(sumBudget)} · 목표 ${fmtWon(settings.target_budget || 0)}`;

    document.getElementById('kpi-paid').textContent = fmtWon(sumPaid);
    document.getElementById('kpi-paid-pct').textContent = `${pct}%`;
    document.getElementById('kpi-paid-bar').style.width = `${pct}%`;
    document.getElementById('kpi-remaining').textContent = `지출 예정 ${fmtWon(remaining)}`;

    document.getElementById('lbl-split-groom').textContent = settings.groom_label;
    document.getElementById('lbl-split-bride').textContent = settings.bride_label;
    document.getElementById('kpi-groom').textContent = fmtWon(sumGroom);
    document.getElementById('kpi-bride').textContent = fmtWon(sumBride);
    document.getElementById('kpi-joint').textContent = fmtWon(sumJoint);

    const statusGrid = document.getElementById('kpi-status-grid');
    statusGrid.innerHTML = Object.entries(statusCounts)
      .map(([k, v]) => `
        <div class="flex items-center justify-between px-2.5 py-1.5 rounded-lg bg-subtle">
          <span class="text-muted">${k}</span>
          <span class="font-bold text-ink">${v}건</span>
        </div>
      `).join('');
  }

  function renderCategoryFilter() {
    const sel = document.getElementById('filter-category');
    const prev = sel.value;
    sel.innerHTML = `<option value="">전체 카테고리</option>` +
      state.categories.map((c) => `<option value="${c.id}">${c.name}</option>`).join('');
    sel.value = prev;
  }

  // ==================== 메인 예산 리스트 (데스크톱 테이블 + 모바일 카드) ====================
  function getFilteredItems() {
    const q = document.getElementById('filter-search').value.trim().toLowerCase();
    const catId = document.getElementById('filter-category').value;
    const status = document.getElementById('filter-status').value;
    const onlyUnread = document.getElementById('filter-unread').checked;

    return state.items.filter((it) => {
      if (catId && String(it.category_id) !== catId) return false;
      if (status && it.status !== status) return false;
      if (onlyUnread && !it.has_unread) return false;
      if (q) {
        const hay = `${it.name} ${it.vendor} ${it.memo}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function statusBadgeClass(st) {
    switch (st) {
      case '완납': return 'bg-emerald-50 text-emerald-800 border-emerald-200';
      case '예약완료': return 'bg-sage-light text-sage-ink border-sage/30';
      case '상담중': return 'bg-sky-50 text-sky-800 border-sky-200';
      default: return 'bg-subtle text-muted border-line';
    }
  }

  function renderBudgetList() {
    const container = document.getElementById('budget-container');
    const filtered = getFilteredItems();
    const { settings } = state;

    if (state.viewMode === 'schedule') {
      const sorted = [...filtered].sort((a, b) => (a.schedule || '9999').localeCompare(b.schedule || '9999'));
      container.innerHTML = renderItemsBlock(sorted, '전체 일정순 보기', null);
      attachRowInteractions();
      return;
    }

    const catFilter = document.getElementById('filter-category').value;
    const targetCats = catFilter
      ? state.categories.filter((c) => String(c.id) === catFilter)
      : state.categories;

    container.innerHTML = targetCats.map((cat) => {
      const catItems = filtered.filter((it) => it.category_id === cat.id);
      return renderItemsBlock(catItems, cat.name, cat.id);
    }).join('');

    attachRowInteractions();
  }

  function renderItemsBlock(items, title, categoryId) {
    const { settings } = state;
    let subBudget = 0, subTotal = 0, subPaid = 0, subRem = 0;
    items.forEach((it) => {
      const tot = (it.deposit || 0) + (it.interim || 0) + (it.balance || 0);
      subBudget += it.budget || 0;
      subTotal += tot;
      subPaid += it.paid_amount || 0;
      subRem += tot - (it.paid_amount || 0);
    });

    const desktopRows = items.map((it) => {
      const total = (it.deposit || 0) + (it.interim || 0) + (it.balance || 0);
      const rem = total - (it.paid_amount || 0);
      return `
        <tr data-item-id="${it.id}" class="long-press-target border-b border-line hover:bg-subtle/40 transition group">
          <td class="px-2 py-2 w-28">
            <input type="date" data-field="schedule" value="${it.schedule || ''}" class="cell-input text-xs text-muted" />
          </td>
          <td class="px-2 py-2 min-w-[130px]">
            <div class="flex items-center gap-1.5">
              ${it.has_unread ? '<span title="상대방이 수정함" class="w-2 h-2 rounded-full bg-red-600 shrink-0"></span>' : ''}
              <input type="text" data-field="name" value="${escapeHtml(it.name)}" class="cell-input text-xs font-semibold text-ink" />
            </div>
          </td>
          <td class="px-2 py-2 min-w-[120px]">
            <input type="text" data-field="vendor" value="${escapeHtml(it.vendor || '')}" placeholder="-" class="cell-input text-xs" />
          </td>
          <td class="px-2 py-2 w-28">
            <input type="number" step="1000" data-field="budget" value="${it.budget || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-2 py-2 w-24">
            <input type="number" step="1000" data-field="deposit" value="${it.deposit || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-2 py-2 w-24">
            <input type="number" step="1000" data-field="interim" value="${it.interim || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-2 py-2 w-24">
            <input type="number" step="1000" data-field="balance" value="${it.balance || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-3 py-2 w-28 text-right text-xs font-bold text-sage-ink tabular-nums bg-subtle/30">
            ${fmtWon(total)}
          </td>
          <td class="px-2 py-2 w-24">
            <input type="number" step="1000" data-field="groom_amount" value="${it.groom_amount || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-2 py-2 w-24">
            <input type="number" step="1000" data-field="bride_amount" value="${it.bride_amount || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-2 py-2 w-24">
            <input type="number" step="1000" data-field="joint_amount" value="${it.joint_amount || 0}" class="cell-input text-xs text-right tabular-nums" />
          </td>
          <td class="px-2 py-2 w-28">
            <input type="number" step="1000" data-field="paid_amount" value="${it.paid_amount || 0}" class="cell-input text-xs text-right font-semibold tabular-nums" />
          </td>
          <td class="px-2 py-2 w-24">
            <select data-field="payment_method" class="cell-input text-xs">
              ${['미정', '신용카드', '체크카드', '계좌이체', '현금'].map((m) =>
                `<option value="${m}" ${it.payment_method === m ? 'selected' : ''}>${m}</option>`
              ).join('')}
            </select>
          </td>
          <td class="px-2 py-2 w-24">
            <select data-field="status" class="text-[11px] font-semibold px-2 py-1 rounded-lg border ${statusBadgeClass(it.status)}">
              ${['미정', '상담중', '예약완료', '완납'].map((s) =>
                `<option value="${s}" ${it.status === s ? 'selected' : ''}>${s}</option>`
              ).join('')}
            </select>
          </td>
          <td class="px-3 py-2 w-28 text-right text-xs text-muted tabular-nums">
            ${fmtWon(rem)}
          </td>
          <td class="px-2 py-2 w-24 text-center">
            <div class="inline-flex items-center gap-1">
              <button type="button" data-action="detail" title="상세 편집"
                      class="p-1.5 rounded-lg hover:bg-container text-muted hover:text-ink">
                <i data-lucide="sliders-horizontal" class="w-3.5 h-3.5"></i>
              </button>
              <button type="button" data-action="comment" title="댓글 (${it.comment_count || 0})"
                      class="inline-flex items-center gap-0.5 px-1.5 py-1 rounded-lg hover:bg-gold-light text-[11px] text-muted hover:text-gold-ink">
                <i data-lucide="message-circle" class="w-3.5 h-3.5"></i>
                <span>${it.comment_count || 0}</span>
                ${it.has_unread_comment ? '<span title="새 댓글" class="w-1.5 h-1.5 rounded-full bg-red-600 shrink-0"></span>' : ''}
              </button>
            </div>
          </td>
        </tr>
      `;
    }).join('');

    const mobileCards = items.map((it) => {
      const total = (it.deposit || 0) + (it.interim || 0) + (it.balance || 0);
      const rem = total - (it.paid_amount || 0);
      return `
        <div data-item-id="${it.id}" class="long-press-target p-4 border-b border-line last:border-b-0 flex items-center justify-between gap-3 active:bg-subtle">
          <div class="min-w-0 flex-1" data-action="detail">
            <div class="flex items-center gap-1.5">
              ${it.has_unread ? '<span class="w-2 h-2 rounded-full bg-red-600 shrink-0"></span>' : ''}
              <span class="text-sm font-bold text-ink truncate">${escapeHtml(it.name)}</span>
              <span class="text-[10px] font-semibold px-1.5 py-0.5 rounded border ${statusBadgeClass(it.status)}">${it.status}</span>
            </div>
            <div class="text-xs text-muted mt-1 truncate">
              ${it.vendor ? escapeHtml(it.vendor) : '업체 미정'} ${it.schedule ? `· ${it.schedule}` : ''}
            </div>
          </div>
          <div class="text-right shrink-0" data-action="detail">
            <div class="text-sm font-bold text-sage-ink tabular-nums">${fmtWon(total)}</div>
            <div class="text-[11px] text-muted tabular-nums">잔여 ${fmtWon(rem)}</div>
          </div>
          <button type="button" data-action="comment"
                  class="relative shrink-0 flex flex-col items-center justify-center w-10 h-10 rounded-xl bg-subtle text-muted">
            ${it.has_unread_comment ? '<span title="새 댓글" class="absolute top-1 right-1 w-2 h-2 rounded-full bg-red-600"></span>' : ''}
            <i data-lucide="message-circle" class="w-4 h-4"></i>
            <span class="text-[10px] font-semibold">${it.comment_count || 0}</span>
          </button>
        </div>
      `;
    }).join('');

    return `
      <div class="bg-card border border-line rounded-2xl overflow-hidden shadow-[0_1px_2px_rgba(0,0,0,0.02)]">
        <!-- 카테고리 헤더 (총 비용 요약 포함) -->
        <div class="px-4 sm:px-5 py-3.5 bg-subtle/80 border-b border-line flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="text-sm font-bold text-ink">${escapeHtml(title)}</span>
            <span class="text-xs text-muted">(${items.length}개)</span>
          </div>
          <div class="flex items-center gap-2 sm:gap-4 text-xs tabular-nums">
            <span class="hidden sm:inline text-muted">예산 ${fmtWon(subBudget)}</span>
            <span class="font-bold text-sage-ink">총금액 ${fmtWon(subTotal)}</span>
            <span class="text-muted">지출 ${fmtWon(subPaid)}</span>
            <span class="hidden md:inline text-muted">예정 ${fmtWon(subRem)}</span>
            ${categoryId ? `
              <div class="inline-flex items-center gap-0.5 pl-1.5 border-l border-line">
                <button type="button" data-cat-action="up" data-cat-id="${categoryId}" title="위로 이동"
                        class="p-1 rounded-md text-muted hover:text-ink hover:bg-container transition">
                  <i data-lucide="arrow-up" class="w-3.5 h-3.5"></i>
                </button>
                <button type="button" data-cat-action="down" data-cat-id="${categoryId}" title="아래로 이동"
                        class="p-1 rounded-md text-muted hover:text-ink hover:bg-container transition">
                  <i data-lucide="arrow-down" class="w-3.5 h-3.5"></i>
                </button>
                <button type="button" data-cat-action="rename" data-cat-id="${categoryId}" title="카테고리 이름 수정"
                        class="p-1 rounded-md text-muted hover:text-ink hover:bg-container transition">
                  <i data-lucide="pencil" class="w-3.5 h-3.5"></i>
                </button>
                <button type="button" data-cat-action="delete" data-cat-id="${categoryId}" title="카테고리 삭제"
                        class="p-1 rounded-md text-muted hover:text-red-600 hover:bg-red-50 transition">
                  <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                </button>
              </div>
            ` : ''}
          </div>
        </div>

        <!-- 데스크톱 테이블 -->
        <div class="hidden lg:block overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead>
              <tr class="border-b border-line bg-ivory/70 text-[11px] font-semibold text-muted">
                <th class="px-3 py-2.5">스케줄</th>
                <th class="px-3 py-2.5">항목</th>
                <th class="px-3 py-2.5">업체</th>
                <th class="px-3 py-2.5 text-right">예산(예상)</th>
                <th class="px-3 py-2.5 text-right">예약금</th>
                <th class="px-3 py-2.5 text-right">중도금</th>
                <th class="px-3 py-2.5 text-right">최종잔금</th>
                <th class="px-3 py-2.5 text-right bg-subtle/40">총금액</th>
                <th class="px-3 py-2.5 text-right">${escapeHtml(settings.groom_label)}</th>
                <th class="px-3 py-2.5 text-right">${escapeHtml(settings.bride_label)}</th>
                <th class="px-3 py-2.5 text-right">공동</th>
                <th class="px-3 py-2.5 text-right">실제 쓴금액</th>
                <th class="px-3 py-2.5">결제수단</th>
                <th class="px-3 py-2.5">진행상황</th>
                <th class="px-3 py-2.5 text-right">지출예정</th>
                <th class="px-3 py-2.5 text-center">자세히</th>
              </tr>
            </thead>
            <tbody>
              ${desktopRows || `<tr><td colspan="16" class="py-6 text-center text-xs text-muted">등록된 항목이 없습니다.</td></tr>`}
            </tbody>
          </table>
        </div>

        <!-- 모바일/태블릿 카드 뷰 -->
        <div class="lg:hidden">
          ${mobileCards || `<div class="py-6 text-center text-xs text-muted">등록된 항목이 없습니다.</div>`}
        </div>

        ${categoryId ? `
          <div class="px-4 py-2.5 bg-ivory/50 border-t border-line">
            <button type="button" data-add-item-cat="${categoryId}"
                    class="inline-flex items-center gap-1 text-xs font-semibold text-sage hover:text-sage-dark">
              <i data-lucide="plus-circle" class="w-3.5 h-3.5"></i>
              <span>항목 추가</span>
            </button>
          </div>
        ` : ''}
      </div>
    `;
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // ==================== 인라인 수정 · 롱프레스(1초) 댓글 · 상세 드로어 ====================
  function attachRowInteractions() {
    // 1. 인라인 필드 변경 저장
    document.querySelectorAll('[data-item-id] [data-field]').forEach((el) => {
      el.addEventListener('change', async (e) => {
        const row = e.target.closest('[data-item-id]');
        const itemId = Number(row.dataset.itemId);
        const field = e.target.dataset.field;
        const val = e.target.type === 'number' ? Number(e.target.value || 0) : e.target.value;
        await patchItem(itemId, { [field]: val });
      });
      el.addEventListener('blur', () => setTimeout(flushPendingSync, 50));
    });

    // 2. 버튼 액션 (상세 편집 / 댓글)
    document.querySelectorAll('[data-action="detail"]').forEach((el) => {
      el.addEventListener('click', (e) => {
        const itemId = Number(e.target.closest('[data-item-id]').dataset.itemId);
        openDetailDrawer(itemId);
      });
    });

    document.querySelectorAll('[data-action="comment"]').forEach((el) => {
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        const itemId = Number(e.target.closest('[data-item-id]').dataset.itemId);
        openCommentModal(itemId);
      });
    });

    // 3. 항목 추가 버튼
    document.querySelectorAll('[data-add-item-cat]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const catId = Number(btn.dataset.addItemCat);
        const res = await fetch(`/api/categories/${catId}/items`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: '새 항목' }),
        });
        if (res.ok) {
          await loadBootstrap();
          showToast('새 항목이 추가되었습니다.');
        }
      });
    });

    // 3-1. 카테고리 순서 이동 / 이름 수정 / 삭제
    document.querySelectorAll('[data-cat-action]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const catId = Number(btn.dataset.catId);
        const action = btn.dataset.catAction;
        const idx = state.categories.findIndex((c) => c.id === catId);
        if (idx === -1) return;
        const cat = state.categories[idx];

        if (action === 'up' || action === 'down') {
          const targetIdx = action === 'up' ? idx - 1 : idx + 1;
          if (targetIdx < 0 || targetIdx >= state.categories.length) return;
          const reordered = [...state.categories];
          [reordered[idx], reordered[targetIdx]] = [reordered[targetIdx], reordered[idx]];
          const res = await fetch('/api/categories/reorder', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ category_ids: reordered.map((c) => c.id) }),
          });
          if (res.ok) {
            await loadBootstrap();
            showToast('카테고리 순서가 변경되었습니다.');
          }
          return;
        }

        if (action === 'rename') {
          const newName = prompt('새 카테고리 이름을 입력하세요:', cat.name);
          if (!newName || !newName.trim() || newName.trim() === cat.name) return;
          const res = await fetch(`/api/categories/${catId}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: newName.trim() }),
          });
          if (res.ok) {
            await loadBootstrap();
            showToast(`카테고리 이름이 [${newName.trim()}]로 변경되었습니다.`);
          }
          return;
        }

        if (action === 'delete') {
          if (!confirm(`[${cat.name}] 카테고리와 하위 항목을 모두 삭제할까요?`)) return;
          const res = await fetch(`/api/categories/${catId}`, { method: 'DELETE' });
          if (res.ok) {
            await loadBootstrap();
            showToast(`[${cat.name}] 카테고리가 삭제되었습니다.`);
          }
        }
      });
    });

    // 4. 화면 1초 이상 꾹 누르기(Long-press) -> 바로 댓글 달기 모달 열기
    document.querySelectorAll('.long-press-target').forEach((target) => {
      let pressTimer = null;
      let startX = 0, startY = 0;

      const startPress = (e) => {
        if (['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(e.target.tagName)) return;
        startX = e.clientX || (e.touches && e.touches[0].clientX) || 0;
        startY = e.clientY || (e.touches && e.touches[0].clientY) || 0;
        target.classList.add('pressing');

        pressTimer = setTimeout(() => {
          target.classList.remove('pressing');
          if (navigator.vibrate) navigator.vibrate(35);
          const itemId = Number(target.dataset.itemId);
          openCommentModal(itemId);
        }, 1000);
      };

      const cancelPress = () => {
        clearTimeout(pressTimer);
        target.classList.remove('pressing');
      };

      const movePress = (e) => {
        const x = e.clientX || (e.touches && e.touches[0].clientX) || 0;
        const y = e.clientY || (e.touches && e.touches[0].clientY) || 0;
        if (Math.abs(x - startX) > 10 || Math.abs(y - startY) > 10) {
          cancelPress();
        }
      };

      target.addEventListener('pointerdown', startPress);
      target.addEventListener('pointermove', movePress);
      target.addEventListener('pointerup', cancelPress);
      target.addEventListener('pointerleave', cancelPress);
      target.addEventListener('pointercancel', cancelPress);
    });
  }

  // ==================== 낙관적 잠금(updated_at) 기반 수정 요청 ====================
  async function patchItem(itemId, payload) {
    const current = state.items.find((i) => i.id === itemId);
    if (!current) return false;

    const res = await fetch(`/api/items/${itemId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...payload, client_updated_at: current.updated_at }),
    });

    if (res.status === 409) {
      const err = await res.json();
      const latest = err.detail?.latest;
      if (latest) {
        const idx = state.items.findIndex((i) => i.id === itemId);
        if (idx !== -1) state.items[idx] = { ...state.items[idx], ...latest };
        renderAll();
      }
      showToast('⚠️ 상대방이 방금 수정한 항목입니다. 최신 내용으로 갱신했습니다.', 4000);
      return false;
    }

    if (res.ok) {
      const updated = await res.json();
      const idx = state.items.findIndex((i) => i.id === itemId);
      if (idx !== -1) state.items[idx] = { ...state.items[idx], ...updated };
      renderAll();
      showToast('저장되었습니다.');
      return true;
    }
    showToast('저장에 실패했습니다.');
    return false;
  }

  // ==================== 상세 편집 드로어 ====================
  function openDetailDrawer(itemId) {
    const it = state.items.find((i) => i.id === itemId);
    if (!it) return;
    const cat = state.categories.find((c) => c.id === it.category_id);

    document.getElementById('drawer-cat-label').textContent = cat ? cat.name : '카테고리';
    document.getElementById('drawer-title').textContent = it.name;
    document.getElementById('d-id').value = it.id;
    document.getElementById('d-updated-at').value = it.updated_at;
    document.getElementById('d-name').value = it.name;
    document.getElementById('d-vendor').value = it.vendor || '';
    document.getElementById('d-schedule').value = it.schedule || '';
    document.getElementById('d-status').value = it.status || '미정';
    document.getElementById('d-budget').value = it.budget || 0;
    document.getElementById('d-deposit').value = it.deposit || 0;
    document.getElementById('d-interim').value = it.interim || 0;
    document.getElementById('d-balance').value = it.balance || 0;
    document.getElementById('d-groom').value = it.groom_amount || 0;
    document.getElementById('d-bride').value = it.bride_amount || 0;
    document.getElementById('d-joint').value = it.joint_amount || 0;
    document.getElementById('d-paid').value = it.paid_amount || 0;
    document.getElementById('d-method').value = it.payment_method || '미정';
    document.getElementById('d-memo').value = it.memo || '';
    document.getElementById('d-lbl-groom').textContent = state.settings.groom_label;
    document.getElementById('d-lbl-bride').textContent = state.settings.bride_label;

    updateDrawerTotalPreview();
    document.getElementById('drawer-backdrop').classList.remove('hidden');
    document.getElementById('detail-drawer').classList.remove('hidden');
  }

  function updateDrawerTotalPreview() {
    const tot =
      Number(document.getElementById('d-deposit').value || 0) +
      Number(document.getElementById('d-interim').value || 0) +
      Number(document.getElementById('d-balance').value || 0);
    document.getElementById('d-total-calc').textContent = fmtWon(tot);
  }

  ['d-deposit', 'd-interim', 'd-balance'].forEach((id) => {
    document.getElementById(id).addEventListener('input', updateDrawerTotalPreview);
  });

  document.getElementById('btn-split-half').addEventListener('click', () => {
    const tot =
      Number(document.getElementById('d-deposit').value || 0) +
      Number(document.getElementById('d-interim').value || 0) +
      Number(document.getElementById('d-balance').value || 0);
    const half = Math.floor(tot / 2);
    document.getElementById('d-groom').value = half;
    document.getElementById('d-bride').value = tot - half;
    document.getElementById('d-joint').value = 0;
  });

  document.getElementById('drawer-save').addEventListener('click', async () => {
    const itemId = Number(document.getElementById('d-id').value);
    const ok = await patchItem(itemId, {
      name: document.getElementById('d-name').value.trim() || '항목',
      vendor: document.getElementById('d-vendor').value.trim(),
      schedule: document.getElementById('d-schedule').value,
      status: document.getElementById('d-status').value,
      budget: Number(document.getElementById('d-budget').value || 0),
      deposit: Number(document.getElementById('d-deposit').value || 0),
      interim: Number(document.getElementById('d-interim').value || 0),
      balance: Number(document.getElementById('d-balance').value || 0),
      groom_amount: Number(document.getElementById('d-groom').value || 0),
      bride_amount: Number(document.getElementById('d-bride').value || 0),
      joint_amount: Number(document.getElementById('d-joint').value || 0),
      paid_amount: Number(document.getElementById('d-paid').value || 0),
      payment_method: document.getElementById('d-method').value,
      memo: document.getElementById('d-memo').value,
    });
    if (ok) closeDrawers();
  });

  document.getElementById('drawer-delete').addEventListener('click', async () => {
    const itemId = Number(document.getElementById('d-id').value);
    if (!confirm('이 항목을 삭제할까요?')) return;
    const res = await fetch(`/api/items/${itemId}`, { method: 'DELETE' });
    if (res.ok) {
      closeDrawers();
      await loadBootstrap();
      showToast('항목이 삭제되었습니다.');
    }
  });

  document.getElementById('drawer-open-comments').addEventListener('click', () => {
    const itemId = Number(document.getElementById('d-id').value);
    closeDrawers();
    openCommentModal(itemId);
  });

  let chatPollTimer = null;

  function closeDrawers() {
    document.getElementById('drawer-backdrop').classList.add('hidden');
    document.getElementById('detail-drawer').classList.add('hidden');
    document.getElementById('notif-drawer').classList.add('hidden');
    document.getElementById('chat-drawer').classList.add('hidden');
    if (chatPollTimer) {
      clearInterval(chatPollTimer);
      chatPollTimer = null;
    }
    flushPendingSync();
  }
  document.getElementById('drawer-close').addEventListener('click', closeDrawers);
  document.getElementById('notif-close').addEventListener('click', closeDrawers);
  document.getElementById('chat-close').addEventListener('click', closeDrawers);
  document.getElementById('drawer-backdrop').addEventListener('click', closeDrawers);

  // ==================== 전체 커플 채팅방 드로어 ====================
  async function loadChatMessages(autoScroll = false) {
    const listEl = document.getElementById('chat-list');
    const wasNearBottom = listEl.scrollHeight - listEl.scrollTop - listEl.clientHeight < 60;
    const res = await fetch('/api/chat', { cache: 'no-store' });
    if (!res.ok) return;
    const messages = await res.json();

    if (!messages.length) {
      listEl.innerHTML = `<div class="text-center text-xs text-muted py-12">아직 대화가 없습니다. 첫 메시지를 보내보세요!</div>`;
      return;
    }

    const latest = messages[messages.length - 1];
    if (latest && latest.created_at) {
      localStorage.setItem('wb_chat_seen_at', latest.created_at);
    }
    const chatBadge = document.getElementById('unread-chat-badge');
    if (chatBadge) chatBadge.classList.add('hidden');

    listEl.innerHTML = messages.map((m) => {
      const isMe = m.actor_role === state.me.role;
      const roleName = m.actor_role === 'groom' ? state.settings.groom_label : state.settings.bride_label;
      const timeStr = new Date(m.created_at).toLocaleString('ko-KR', {
        month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
      });
      return `
        <div class="flex flex-col ${isMe ? 'items-end' : 'items-start'}">
          <span class="text-[10px] text-muted mb-1">${escapeHtml(roleName)} · ${timeStr}</span>
          <div class="max-w-[82%] px-3.5 py-2 rounded-2xl text-xs leading-relaxed break-words ${
            isMe ? 'bg-sage text-white rounded-br-sm' : 'bg-card border border-line text-ink rounded-bl-sm'
          }">
            ${escapeHtml(m.content)}
          </div>
        </div>
      `;
    }).join('');

    if (autoScroll || wasNearBottom) {
      listEl.scrollTop = listEl.scrollHeight;
    }
  }

  async function openChatDrawer() {
    closeDrawers();
    document.getElementById('drawer-backdrop').classList.remove('hidden');
    document.getElementById('chat-drawer').classList.remove('hidden');
    await loadChatMessages(true);
    chatPollTimer = setInterval(() => loadChatMessages(false), 5000);
    setTimeout(() => document.getElementById('chat-input').focus(), 100);
  }

  document.getElementById('btn-chat').addEventListener('click', openChatDrawer);

  async function focusNotificationTarget({ itemId = null, openComments = false, openChat = false } = {}) {
    closeDrawers();
    closeModal('comment-modal');

    if (openChat) {
      await openChatDrawer();
      return;
    }

    if (!itemId) return;
    const exists = state.items.some((i) => i.id === itemId);
    if (!exists) {
      showToast('삭제되었거나 찾을 수 없는 항목입니다.');
      return;
    }

    const isVisible = getFilteredItems().some((i) => i.id === itemId);
    if (!isVisible) {
      document.getElementById('filter-search').value = '';
      document.getElementById('filter-category').value = '';
      document.getElementById('filter-status').value = '';
      document.getElementById('filter-unread').checked = false;
      renderBudgetList();
      lucide.createIcons();
    }

    const candidates = Array.from(document.querySelectorAll(`[data-item-id="${itemId}"]`));
    const targetEl = candidates.find((el) => el.offsetParent !== null) || candidates[0];
    if (targetEl) {
      targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
      targetEl.classList.add('ring-2', 'ring-sage', 'bg-sage-light/80', 'transition');
      clearTimeout(targetEl._highlightTimer);
      targetEl._highlightTimer = setTimeout(() => {
        targetEl.classList.remove('ring-2', 'ring-sage', 'bg-sage-light/80');
      }, 2500);
    }

    if (openComments) {
      await openCommentModal(itemId);
    }
  }

  async function handleUrlTarget(urlStr) {
    try {
      const parsed = new URL(urlStr, window.location.origin);
      const params = parsed.searchParams;
      if (params.get('chat') === '1') {
        await focusNotificationTarget({ openChat: true });
        return;
      }
      const rawItemId = params.get('item_id');
      if (rawItemId) {
        const itemId = Number(rawItemId);
        const openComments = params.get('open') === 'comments';
        await focusNotificationTarget({ itemId, openComments });
      }
    } catch (e) {}
  }

  document.getElementById('chat-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = document.getElementById('chat-input');
    const content = input.value.trim();
    if (!content) return;
    input.value = '';
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    });
    if (res.ok) {
      await loadChatMessages(true);
    } else {
      showToast('메시지 전송에 실패했습니다.');
    }
  });

  // ==================== 댓글 / 채팅 모달 ====================
  async function openCommentModal(itemId) {
    const it = state.items.find((i) => i.id === itemId);
    if (!it) return;
    state.activeCommentItemId = itemId;
    document.getElementById('comment-item-title').textContent = `${it.name}${it.vendor ? ' · ' + it.vendor : ''}`;
    openModal('comment-modal');
    await loadComments(itemId);
    setTimeout(() => document.getElementById('comment-input').focus(), 100);
  }

  async function loadComments(itemId) {
    const listEl = document.getElementById('comment-list');
    listEl.innerHTML = `<div class="text-center text-xs text-muted py-6">불러오는 중...</div>`;
    const res = await fetch(`/api/items/${itemId}/comments`);
    const comments = await res.json();

    if (!comments.length) {
      listEl.innerHTML = `<div class="text-center text-xs text-muted py-10">아직 대화가 없습니다. 첫 댓글을 남겨보세요!</div>`;
      return;
    }

    listEl.innerHTML = comments.map((c) => {
      const isMe = c.actor_role === state.me.role;
      const roleName = c.actor_role === 'groom' ? state.settings.groom_label : state.settings.bride_label;
      const timeStr = new Date(c.created_at).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
      return `
        <div class="flex flex-col ${isMe ? 'items-end' : 'items-start'}">
          <span class="text-[10px] text-muted mb-1">${roleName} · ${timeStr}</span>
          <div class="max-w-[80%] px-3.5 py-2 rounded-2xl text-xs leading-relaxed ${
            isMe ? 'bg-sage text-white rounded-br-sm' : 'bg-card border border-line text-ink rounded-bl-sm'
          }">
            ${escapeHtml(c.content)}
          </div>
        </div>
      `;
    }).join('');
    listEl.scrollTop = listEl.scrollHeight;
  }

  document.getElementById('comment-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = document.getElementById('comment-input');
    const content = input.value.trim();
    if (!content || !state.activeCommentItemId) return;

    input.value = '';
    const res = await fetch(`/api/items/${state.activeCommentItemId}/comments`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    });
    if (res.ok) {
      await loadComments(state.activeCommentItemId);
      const it = state.items.find((i) => i.id === state.activeCommentItemId);
      if (it) {
        it.comment_count = (it.comment_count || 0) + 1;
        renderBudgetList();
        lucide.createIcons();
      }
    }
  });
  document.getElementById('comment-close').addEventListener('click', () => closeModal('comment-modal'));

  // ==================== 알림 피드 & 모두 읽음 & Web Push ====================
  function isPushSupported() {
    return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  }

  function urlBase64ToUint8Array(base64String) {
    const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
    const rawData = window.atob(base64);
    const outputArray = new Uint8Array(rawData.length);
    for (let i = 0; i < rawData.length; ++i) {
      outputArray[i] = rawData.charCodeAt(i);
    }
    return outputArray;
  }

  async function refreshPushUI() {
    const btn = document.getElementById('btn-push-toggle');
    const desc = document.getElementById('push-status-desc');
    if (!btn || !desc) return;

    if (!isPushSupported()) {
      btn.classList.add('hidden');
      desc.textContent = '아이폰은 공유 → 홈 화면에 추가 후 실행하면 푸시 알림을 켤 수 있습니다';
      return;
    }

    btn.classList.remove('hidden');
    if (Notification.permission === 'denied') {
      btn.textContent = '차단됨';
      btn.className = 'shrink-0 whitespace-nowrap px-3 py-1.5 rounded-xl border border-line bg-subtle text-xs font-semibold text-muted cursor-not-allowed';
      desc.textContent = '브라우저 설정에서 알림 권한을 허용해 주세요.';
      return;
    }

    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (sub && Notification.permission === 'granted') {
      btn.textContent = '켜짐';
      btn.className = 'shrink-0 whitespace-nowrap px-3 py-1.5 rounded-xl border border-sage/30 bg-sage-light text-xs font-semibold text-sage-ink transition';
      desc.textContent = '이 기기에서 실시간 푸시 알림을 받고 있습니다.';
    } else {
      btn.textContent = '기기 푸시 알림 켜기';
      btn.className = 'shrink-0 whitespace-nowrap px-3 py-1.5 rounded-xl border border-line bg-card hover:bg-subtle text-xs font-semibold text-ink transition';
      desc.textContent = '상대방이 수정·댓글·채팅을 남기면 알림을 받습니다.';
    }
  }

  async function enableWebPush() {
    if (!isPushSupported()) return false;
    if (Notification.permission === 'default') {
      await Notification.requestPermission();
    }
    if (Notification.permission !== 'granted') {
      await refreshPushUI();
      return false;
    }

    const reg = await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    if (!sub) {
      const keyRes = await fetch('/api/push/vapid-public-key', { cache: 'no-store' });
      if (!keyRes.ok) return false;
      const { publicKey } = await keyRes.json();
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(publicKey),
      });
    }

    const subJson = sub.toJSON();
    await fetch('/api/push/subscribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        endpoint: subJson.endpoint,
        keys: subJson.keys,
      }),
    });
    await refreshPushUI();
    return true;
  }

  async function disableWebPush() {
    if (!isPushSupported()) return;
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (sub) {
      const endpoint = sub.endpoint;
      await sub.unsubscribe();
      await fetch('/api/push/subscribe', {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ endpoint }),
      });
    }
    await refreshPushUI();
  }

  document.getElementById('btn-push-toggle').addEventListener('click', async () => {
    if (!isPushSupported() || Notification.permission === 'denied') return;
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (sub && Notification.permission === 'granted') {
      await disableWebPush();
      showToast('기기 푸시 알림을 껐습니다.');
    } else {
      const ok = await enableWebPush();
      if (ok) showToast('기기 푸시 알림이 켜졌습니다.');
    }
  });

  function getLocalReadLogKey() {
    return state.me && state.me.workspace_id ? `wb_last_read_log_${state.me.workspace_id}` : 'wb_last_read_log';
  }

  function markNotificationsAsRead() {
    const badge = document.getElementById('unread-badge');
    if (badge) badge.classList.add('hidden');
    state.unreadCount = 0;

    const targetId = Math.max(state.latestLogId || 0, (state.me && state.me.last_read_log_id) || 0);
    if (state.me) state.me.last_read_log_id = targetId;
    localStorage.setItem(getLocalReadLogKey(), String(targetId));

    fetch('/api/notifications/read', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ last_read_log_id: targetId }),
    }).catch(() => {});
  }

  document.getElementById('btn-notifications').addEventListener('click', async () => {
    const listEl = document.getElementById('notif-list');
    const effectiveReadLogId = Math.max((state.me && state.me.last_read_log_id) || 0, Number(localStorage.getItem(getLocalReadLogKey()) || 0));
    if (!state.recentLogs.length) {
      listEl.innerHTML = `<div class="py-12 text-center text-xs text-muted">최근 변경 내역이 없습니다.</div>`;
    } else {
      listEl.innerHTML = state.recentLogs.map((log) => {
        const isPartner = log.actor_role !== state.me.role;
        const isUnread = isPartner && log.id > effectiveReadLogId;
        const roleName = log.actor_role === 'groom' ? state.settings.groom_label : state.settings.bride_label;
        const timeStr = new Date(log.created_at).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
        const clickable = (log.target_type === 'ITEM' && log.target_id) || log.target_type === 'CHAT';
        return `
          <div ${clickable ? `data-target-type="${log.target_type}" data-target-id="${log.target_id || ''}" data-action-type="${log.action_type || ''}"` : ''}
               class="p-3 rounded-xl ${isUnread ? 'bg-red-50/60' : ''} ${clickable ? 'cursor-pointer hover:bg-subtle/80 transition' : ''} flex items-start gap-2.5">
            ${isUnread ? '<span class="w-2 h-2 rounded-full bg-red-600 mt-1.5 shrink-0"></span>' : '<span class="w-2 h-2 mt-1.5 shrink-0"></span>'}
            <div class="min-w-0 flex-1 text-xs">
              <div class="flex items-center justify-between text-[11px] text-muted">
                <span class="font-semibold text-ink">${roleName}</span>
                <span>${timeStr}</span>
              </div>
              <p class="text-ink mt-0.5 leading-snug break-words">${escapeHtml(formatLogSummary(log.summary))}</p>
            </div>
          </div>
        `;
      }).join('');
      listEl.querySelectorAll('[data-target-type]').forEach((el) => {
        el.addEventListener('click', () => {
          markNotificationsAsRead();
          const targetType = el.dataset.targetType;
          const targetId = Number(el.dataset.targetId || 0);
          const actionType = el.dataset.actionType;
          if (targetType === 'CHAT') {
            focusNotificationTarget({ openChat: true });
          } else if (targetType === 'ITEM' && targetId) {
            focusNotificationTarget({ itemId: targetId, openComments: actionType === 'COMMENT' });
          }
        });
      });
    }
    document.getElementById('drawer-backdrop').classList.remove('hidden');
    document.getElementById('notif-drawer').classList.remove('hidden');
    markNotificationsAsRead();
    await refreshPushUI();
    if (isPushSupported() && Notification.permission === 'default') {
      const ok = await enableWebPush();
      if (ok) showToast('기기 푸시 알림이 켜졌습니다.');
    }
  });

  document.getElementById('btn-read-all').addEventListener('click', async () => {
    const res = await fetch('/api/notifications/read-all', { method: 'POST' });
    if (res.ok) {
      await loadBootstrap();
      showToast('모든 변경 내역을 읽음 처리했습니다.');
      closeDrawers();
    }
  });

  // ==================== 상단 헤더 가계부 제목 인라인 수정 ====================
  (() => {
    const titleBtn = document.getElementById('workspace-title-btn');
    const titleEl = document.getElementById('workspace-title');
    const titleInput = document.getElementById('workspace-title-input');
    if (!titleBtn || !titleEl || !titleInput) return;

    let cancelled = false;
    let saving = false;

    const finishEdit = () => {
      titleInput.classList.add('hidden');
      titleBtn.classList.remove('hidden');
      flushPendingSync();
    };

    const commitTitle = async () => {
      if (saving) return;
      if (cancelled) {
        cancelled = false;
        finishEdit();
        return;
      }
      const nextTitle = titleInput.value.trim();
      const prevTitle = (state.settings && state.settings.title) || titleEl.textContent;
      if (!nextTitle || nextTitle === prevTitle) {
        finishEdit();
        return;
      }
      saving = true;
      try {
        const res = await fetch('/api/workspace', {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title: nextTitle }),
        });
        if (res.ok) {
          const data = await res.json();
          if (state.settings) state.settings.title = data.title;
          titleEl.textContent = data.title;
          document.title = data.title;
          showToast('가계부 제목이 변경되었습니다.');
        } else {
          const err = await res.json().catch(() => ({}));
          showToast(err.detail || '제목 변경에 실패했습니다.');
        }
      } finally {
        saving = false;
        finishEdit();
      }
    };

    titleBtn.addEventListener('click', () => {
      cancelled = false;
      titleInput.value = (state.settings && state.settings.title) || titleEl.textContent.trim();
      titleBtn.classList.add('hidden');
      titleInput.classList.remove('hidden');
      titleInput.focus();
      titleInput.select();
    });

    titleInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        titleInput.blur();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        cancelled = true;
        titleInput.blur();
      }
    });

    titleInput.addEventListener('blur', commitTitle);
  })();

  // ==================== 예식일/설정 모달 & 멤버 초대/백업 모달 ====================
  document.getElementById('btn-dday').addEventListener('click', () => {
    document.getElementById('s-date').value = state.settings.wedding_date || '';
    document.getElementById('s-groom-label').value = state.settings.groom_label || '신랑';
    document.getElementById('s-bride-label').value = state.settings.bride_label || '신부';
    document.getElementById('s-target-budget').value = state.settings.target_budget || 0;
    openModal('settings-modal');
  });

  document.getElementById('settings-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const res = await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        wedding_date: document.getElementById('s-date').value,
        groom_label: document.getElementById('s-groom-label').value.trim() || '신랑',
        bride_label: document.getElementById('s-bride-label').value.trim() || '신부',
        target_budget: Number(document.getElementById('s-target-budget').value || 0),
      }),
    });
    if (res.ok) {
      closeModal('settings-modal');
      await loadBootstrap();
      showToast('기본 설정이 저장되었습니다.');
    }
  });

  document.getElementById('btn-manage').addEventListener('click', () => {
    const codeEl = document.getElementById('workspace-invite-code');
    if (codeEl) codeEl.textContent = (state.settings && state.settings.invite_code) || '-';

    const mList = document.getElementById('member-list');
    mList.innerHTML = state.members.map((m) => {
      const rLabel = m.role === 'groom' ? state.settings.groom_label : state.settings.bride_label;
      const canRemove = state.me.is_host && !m.is_host && m.email !== state.me.email;
      return `
        <div class="flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-subtle">
          <div class="min-w-0 flex-1">
            <div class="font-semibold text-ink truncate">${escapeHtml(m.name || m.email)}</div>
            <div class="text-[11px] text-muted truncate">${escapeHtml(m.email)}</div>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <span class="px-2 py-0.5 rounded bg-card border border-line font-semibold whitespace-nowrap shrink-0">
              ${rLabel}${m.is_host ? ' · 호스트' : ''}
            </span>
            ${canRemove ? `
              <button type="button" data-remove-member="${escapeHtml(m.email)}" title="멤버 내보내기"
                      class="p-1 rounded-lg text-muted hover:text-red-600 hover:bg-red-50 transition shrink-0">
                <i data-lucide="x" class="w-3.5 h-3.5"></i>
              </button>
            ` : ''}
          </div>
        </div>
      `;
    }).join('');

    mList.querySelectorAll('[data-remove-member]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const email = btn.dataset.removeMember;
        if (!confirm(`[${email}] 멤버를 이 가계부에서 내보낼까요?`)) return;
        const res = await fetch(`/api/workspaces/members/${encodeURIComponent(email)}`, {
          method: 'DELETE',
        });
        if (res.ok) {
          await loadBootstrap();
          document.getElementById('btn-manage').click();
          showToast(`${email} 멤버를 내보냈습니다.`);
        } else {
          const err = await res.json().catch(() => ({}));
          showToast(err.detail || '멤버 내보내기에 실패했습니다.');
        }
      });
    });

    if (window.lucide) lucide.createIcons();

    const invForm = document.getElementById('invite-form');
    const btnDrive = document.getElementById('btn-reconnect-drive');
    if (state.me.is_host) {
      invForm.classList.remove('hidden');
      btnDrive.classList.remove('hidden');
      btnDrive.textContent = state.settings.has_drive_backup ? 'Drive 권한 다시 연결' : 'Google Drive 백업 연결';
    } else {
      invForm.classList.add('hidden');
      btnDrive.classList.add('hidden');
    }

    const bBadge = document.getElementById('backup-status-badge');
    if (state.settings.has_drive_backup) {
      bBadge.textContent = '연결됨';
      bBadge.className = 'px-2 py-0.5 rounded-full text-[11px] font-semibold bg-sage-light text-sage-ink';
    } else {
      bBadge.textContent = '미연결';
      bBadge.className = 'px-2 py-0.5 rounded-full text-[11px] font-semibold bg-red-100 text-red-700';
    }
    if (state.settings.last_backup_at) {
      document.getElementById('backup-last-time').textContent =
        `마지막 백업: ${new Date(state.settings.last_backup_at).toLocaleString('ko-KR')}`;
    }

    openModal('manage-modal');
  });

  const btnCopyCode = document.getElementById('btn-copy-invite-code');
  if (btnCopyCode) {
    btnCopyCode.addEventListener('click', async () => {
      const code = (state.settings && state.settings.invite_code) || '';
      if (!code) return;
      try {
        await navigator.clipboard.writeText(code);
        showToast(`초대 코드 [${code}]가 복사되었습니다.`);
      } catch (e) {
        showToast(`초대 코드: ${code}`);
      }
    });
  }

  document.getElementById('form-create-workspace').addEventListener('submit', async (e) => {
    e.preventDefault();
    const res = await fetch('/api/workspaces', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: document.getElementById('onb-title').value.trim() || '우리의 결혼 준비 가계부',
        wedding_date: document.getElementById('onb-wedding-date').value,
        role: document.getElementById('onb-create-role').value,
        target_budget: Number(document.getElementById('onb-target-budget').value || 0),
      }),
    });
    if (res.ok) {
      await loadBootstrap();
      showToast('새 가계부 공간이 생성되었습니다!');
    } else {
      const err = await res.json().catch(() => ({}));
      showToast(err.detail || '가계부 생성에 실패했습니다.');
    }
  });

  document.getElementById('form-join-workspace').addEventListener('submit', async (e) => {
    e.preventDefault();
    const res = await fetch('/api/workspaces/join', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        invite_code: document.getElementById('onb-invite-code').value.trim(),
        role: document.getElementById('onb-join-role').value,
      }),
    });
    if (res.ok) {
      await loadBootstrap();
      showToast('파트너 가계부에 합류했습니다!');
    } else {
      const err = await res.json().catch(() => ({}));
      showToast(err.detail || '초대 코드를 확인해 주세요.');
    }
  });

  document.getElementById('invite-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = document.getElementById('inv-email').value.trim();
    const role = document.getElementById('inv-role').value;
    const res = await fetch('/api/members/invite', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, role }),
    });
    if (res.ok) {
      document.getElementById('inv-email').value = '';
      await loadBootstrap();
      document.getElementById('btn-manage').click();
      showToast(`${email} 계정을 초대했습니다.`);
    }
  });

  document.getElementById('btn-backup-now').addEventListener('click', async () => {
    showToast('Google Drive로 백업 중...');
    const res = await fetch('/api/backup/now', { method: 'POST' });
    if (res.ok) {
      await loadBootstrap();
      showToast('Google Drive 백업이 완료되었습니다.');
    } else {
      showToast('호스트 Drive 권한 연결이 필요합니다.');
    }
  });

  // ==================== 엑셀(.xlsx) 가져오기 ====================
  document.getElementById('btn-import-excel').addEventListener('click', async () => {
    const fileInput = document.getElementById('import-excel-file');
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      showToast('가져올 .xlsx 파일을 먼저 선택하세요.');
      return;
    }
    if (!confirm('현재 등록된 카테고리와 항목이 선택한 엑셀 파일 내용으로 교체됩니다. 계속할까요?')) {
      return;
    }

    const formData = new FormData();
    formData.append('file', file);
    showToast('엑셀 파일을 가져오는 중...');

    const res = await fetch('/api/import/excel', {
      method: 'POST',
      body: formData,
    });
    if (res.ok) {
      const data = await res.json();
      fileInput.value = '';
      closeModal('manage-modal');
      await loadBootstrap();
      showToast(`가져오기 완료: 카테고리 ${data.categories}개, 항목 ${data.items}개`);
    } else {
      const err = await res.json().catch(() => ({}));
      showToast(err.detail || '엑셀 가져오기에 실패했습니다.', 4000);
    }
  });

  // ==================== 카테고리 추가 & 필터/뷰 전환 ====================
  document.getElementById('btn-add-category').addEventListener('click', async () => {
    const name = prompt('새 카테고리(구분) 이름을 입력하세요:');
    if (!name || !name.trim()) return;
    const res = await fetch('/api/categories', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim() }),
    });
    if (res.ok) {
      await loadBootstrap();
      showToast(`[${name.trim()}] 카테고리가 추가되었습니다.`);
    }
  });

  ['filter-search', 'filter-category', 'filter-status', 'filter-unread'].forEach((id) => {
    document.getElementById(id).addEventListener('input', () => {
      renderBudgetList();
      lucide.createIcons();
    });
  });

  document.getElementById('view-category').addEventListener('click', (e) => {
    state.viewMode = 'category';
    e.target.className = 'px-3 py-1 rounded-lg text-xs font-semibold bg-card text-ink shadow-sm';
    document.getElementById('view-schedule').className = 'px-3 py-1 rounded-lg text-xs font-medium text-muted hover:text-ink';
    renderBudgetList();
    lucide.createIcons();
  });

  document.getElementById('view-schedule').addEventListener('click', (e) => {
    state.viewMode = 'schedule';
    e.target.className = 'px-3 py-1 rounded-lg text-xs font-semibold bg-card text-ink shadow-sm';
    document.getElementById('view-category').className = 'px-3 py-1 rounded-lg text-xs font-medium text-muted hover:text-ink';
    renderBudgetList();
    lucide.createIcons();
  });

  // ==================== PWA 서비스 워커 및 설치 프롬프트 ====================
  if ('serviceWorker' in navigator) {
    let refreshing = false;
    const hadController = Boolean(navigator.serviceWorker.controller);

    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (!hadController || refreshing) return;
      refreshing = true;
      window.location.reload();
    });

    navigator.serviceWorker.register('/sw.js').then((reg) => {
      reg.update().catch(() => {});
    }).catch(() => {});

    navigator.serviceWorker.addEventListener('message', async (event) => {
      if (!event.data) return;
      if (event.data.type === 'NAVIGATE_TARGET' && event.data.url) {
        await loadBootstrap();
        await handleUrlTarget(event.data.url);
      } else if (event.data.type === 'PUSH_RECEIVED') {
        if (isUserEditing()) {
          pendingSync = true;
        } else {
          await syncNow();
        }
      }
    });
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      checkSyncState();
    }
  });

  let deferredInstallPrompt = null;
  const btnInstall = document.getElementById('btn-pwa-install');

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    if (btnInstall) btnInstall.classList.remove('hidden');
  });

  if (btnInstall) {
    btnInstall.addEventListener('click', async () => {
      if (!deferredInstallPrompt) return;
      deferredInstallPrompt.prompt();
      const { outcome } = await deferredInstallPrompt.userChoice;
      deferredInstallPrompt = null;
      if (outcome === 'accepted') {
        btnInstall.classList.add('hidden');
      }
    });
  }

  window.addEventListener('appinstalled', () => {
    deferredInstallPrompt = null;
    if (btnInstall) btnInstall.classList.add('hidden');
    showToast('홈 화면에 앱이 설치되었습니다.');
  });

  // 앱 시작
  loadBootstrap().then(() => startAutoSync());
})();