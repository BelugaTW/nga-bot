const token = document.querySelector('meta[name="dashboard-token"]').content;
const $ = id => document.getElementById(id);
let state = null;
let guildId = new URLSearchParams(location.search).get('guild');
let loading = null;
let noticeTimer;
function notice(message, error = false) {
  const box = $('notice'); box.textContent = message; box.hidden = false;
  box.classList.toggle('error', error); clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 5000);
}
async function api(path, data) {
  const options = {headers: {'X-Dashboard-Token': token}};
  if (data !== undefined) { options.method = 'POST'; options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(data); }
  const response = await fetch(path, options), result = await response.json();
  if (!response.ok) throw new Error(result.error || '操作失敗');
  return result;
}
function avatar(url, label, size = '') {
  const node = document.createElement('span'); node.className = 'avatar ' + size;
  node.textContent = Array.from((label || '').trim())[0] || '•'; node.title = label;
  if (url) { const img = document.createElement('img'); img.src = url; img.alt = label + ' 的圖示'; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer'; img.addEventListener('error', () => img.remove()); node.append(img); }
  return node;
}
function option(value, label) { const node = document.createElement('option'); node.value = value; node.textContent = label; return node; }
function guild() { return state && state.guilds.find(item => item.id === guildId) || null; }
function guildUrl(id, hash = location.hash) { const url = new URL(location.href); if (id) url.searchParams.set('guild', id); else url.searchParams.delete('guild'); url.hash = hash; return url.pathname + url.search + url.hash; }
function activateNav(hash) { document.querySelectorAll('.nav-link').forEach(node => node.classList.toggle('active', node.getAttribute('href') === hash)); }
function chooseGuild(id) { if (id === guildId) return; guildId = id; history.pushState({}, '', guildUrl(id, '#overview')); activateNav('#overview'); render(); window.scrollTo({top: 0, behavior: 'smooth'}); }
function renderRail() {
  const rail = $('guild-rail-list'); rail.replaceChildren();
  for (const item of state.guilds) {
    const button = document.createElement('button'); button.type = 'button';
    button.className = 'rail-server' + (item.id === guildId ? ' active' : '');
    button.title = item.name; button.setAttribute('aria-label', '切換至 ' + item.name);
    button.setAttribute('aria-pressed', item.id === guildId ? 'true' : 'false');
    button.append(avatar(item.avatar, item.name)); button.addEventListener('click', () => chooseGuild(item.id)); rail.append(button);
  }
}
function renderHeader(item) {
  const name = item ? item.name : '尚無伺服器';
  $('side-avatar').replaceChildren(avatar(item && item.avatar, name));
  $('header-avatar').replaceChildren(avatar(item && item.avatar, name, 'large'));
  $('side-name').textContent = name; $('side-id').textContent = item ? 'ID ' + item.id : '請先邀請 bot 加入伺服器';
  $('side-bot-status').textContent = state.ready ? 'Bot 已連線' : 'Bot 連線中';
  $('server-name').textContent = name; $('server-meta').textContent = item ? '伺服器 ID：' + item.id : '尚無可管理的伺服器';
  document.title = name + ' · Bot 控制台';
  $('updated').textContent = '上次更新：' + new Date().toLocaleTimeString('zh-TW');
}
function renderLeaderboard() {
  const list = $('leaderboard'); list.replaceChildren();
  if (!state.database) { list.textContent = '資料庫目前不可用。'; return; }
  if (!state.leaderboard.length) { list.textContent = '目前沒有計數資料。'; return; }
  const stale = !Object.hasOwn(state, 'bot_avatar') || state.leaderboard.some(row => !Object.hasOwn(row, 'username'));
  if (stale) { const hint = document.createElement('div'); hint.className = 'leaderboard-hint'; hint.textContent = '請完整重啟 bot，再重新整理網頁以載入名稱與頭貼。'; list.append(hint); }
  state.leaderboard.forEach((row, index) => {
    const item = document.createElement('div'); item.className = 'rank';
    const person = document.createElement('div'); person.className = 'rank-person';
    const rank = document.createElement('b'); rank.textContent = String(index + 1).padStart(2, '0');
    const info = document.createElement('div'); info.className = 'rank-info';
    const line = document.createElement('div'); line.className = 'identity-line'; line.title = 'Discord ID: ' + row.user_id;
    const nick = document.createElement('span'); nick.className = 'display-name'; nick.textContent = stale ? '等待 bot 重啟' : row.name || '未知使用者'; line.append(nick);
    if (!stale && row.username) { const user = document.createElement('span'); user.className = 'username'; user.textContent = '(' + row.username + ')'; line.append(user); }
    const id = document.createElement('small'); id.className = 'rank-id'; id.textContent = row.user_id;
    info.append(line, id); person.append(rank, avatar(row.avatar, row.name || '使用者', 'small'), info);
    const count = document.createElement('strong'); count.textContent = Number(row.count).toLocaleString('zh-TW');
    item.append(person, count); list.append(item);
  });
}
function renderOverview(item) {
  $('bot-avatar').replaceChildren(avatar(state.bot_avatar, state.bot, 'small'));
  $('bot-name').textContent = state.bot; $('bot-status').textContent = state.ready ? '已連線' : '連線中';
  $('db-status').textContent = state.database ? '已連線' : '未連線';
  const channels = item ? item.channels : [];
  $('enabled-count').textContent = channels.filter(c => c.enabled).length;
  $('channel-total').textContent = '共 ' + channels.length + ' 個文字頻道';
  $('queue-count').textContent = item ? item.music.queued : 0;
  $('queue-detail').textContent = item && item.music.playing || '目前未播放';
  renderLeaderboard();
  const music = $('music'); music.replaceChildren();
  if (!item) { music.textContent = '尚無伺服器。'; return; }
  const main = document.createElement('div'); main.className = 'music-main';
  const info = document.createElement('div');
  const song = document.createElement('strong'); song.textContent = item.music.playing || '目前未播放';
  const name = document.createElement('small'); name.textContent = item.name;
  info.append(song, name); main.append(avatar(item.avatar, item.name), info);
  const details = document.createElement('div'); details.className = 'music-detail';
  for (const entry of [['待播歌曲', item.music.queued + ' 首'], ['循環播放', item.music.loop ? '開啟' : '關閉']]) {
    const box = document.createElement('div'), label = document.createElement('span'), value = document.createElement('strong');
    label.textContent = entry[0]; value.textContent = entry[1]; box.append(label, value); details.append(box);
  }
  music.append(main, details);
}
function renderChannels(item) {
  const list = $('channel-list'); list.replaceChildren();
  const channels = item ? item.channels : []; $('channel-count').textContent = channels.length + ' 個頻道';
  if (!item) { list.textContent = '尚無伺服器。'; return; }
  if (!channels.length) { list.textContent = '沒有可用的文字頻道。'; return; }
  for (const channel of channels) {
    const row = document.createElement('div'); row.className = 'channel-row';
    const name = document.createElement('span'); name.textContent = '# ' + channel.name;
    const label = document.createElement('label'); label.className = 'toggle';
    const input = document.createElement('input'); input.type = 'checkbox'; input.checked = channel.enabled;
    input.setAttribute('aria-label', channel.name + ' 偵測');
    input.addEventListener('change', async () => {
      input.disabled = true;
      try { await api('/api/detection', {guild_id: item.id, channel_id: channel.id, enabled: input.checked}); channel.enabled = input.checked; renderOverview(item); notice('偵測頻道已更新'); }
      catch (error) { input.checked = !input.checked; notice(error.message, true); }
      finally { input.disabled = false; }
    });
    label.append(input, document.createElement('i')); row.append(name, label); list.append(row);
  }
}
function ruleButton(label, handler, danger = false) {
  const button = document.createElement('button'); button.type = 'button'; button.textContent = label;
  button.className = 'button ' + (danger ? 'danger' : 'subtle'); button.addEventListener('click', handler); return button;
}
async function changeRule(payload, confirmText = '') {
  if (confirmText && !confirm(confirmText)) return;
  try { await api('/api/rule', payload); await refresh(); notice('規則已儲存'); }
  catch (error) { notice(error.message, true); }
}
function renderRules() {
  for (const page of document.querySelectorAll('.rule-page')) {
    const kind = page.dataset.kind, data = state.rules && state.rules[kind];
    const selected = data && data.guilds[guildId] || {custom: {}, overrides: []};
    const search = page.querySelector('.rule-search').value.normalize('NFKC').toLocaleLowerCase();
    for (const block of page.querySelectorAll('.rule-block')) {
      block.querySelector('form')?.remove();
      const scope = block.querySelector('.rule-list').dataset.scope, list = block.querySelector('.rule-list');
      list.replaceChildren();
      const records = scope === 'global' ? Object.entries(data && data.global || {}).map(([keyword, value]) => ({keyword, value})) :
        scope === 'custom' ? Object.entries(selected.custom).map(([keyword, value]) => ({keyword, value})) : selected.overrides;
      for (const record of records.filter(row => row.keyword.normalize('NFKC').toLocaleLowerCase().includes(search))) {
        const row = document.createElement('div'); row.className = 'rule-row';
        const info = document.createElement('div'), title = document.createElement('strong'), detail = document.createElement('small');
        title.textContent = record.keyword;
        detail.textContent = scope === 'override' ? '原始：' + record.original + '　→　' + (record.value === null ? '已停用' : '覆寫：' + record.value) : String(record.value);
        info.append(title, detail); row.append(info);
        const actions = document.createElement('div'); actions.className = 'rule-actions';
        const target = {kind, scope, guild_id: guildId, keyword: record.keyword};
        actions.append(ruleButton('編輯', () => {
          const form = block.querySelector('form'); form.dataset.original = record.keyword; form.dataset.guild = guildId || '';
          form.querySelector('[name="keyword"]').value = record.keyword;
          form.querySelector('[name="value"]').value = record.value === null ? '' : record.value;
          form.querySelector('[name="keyword"]').disabled = scope === 'override';
          form.querySelector('[type="submit"]').textContent = '儲存編輯';
          form.querySelector('.cancel-edit').hidden = false; form.scrollIntoView({block: 'nearest'});
        }));
        if (scope === 'global') {
          if (guildId) {
            actions.append(ruleButton('覆寫', () => {
              const form = page.querySelector('[data-scope="override"]').closest('.rule-block').querySelector('form');
              form.dataset.original = ''; form.dataset.guild = guildId;
              form.querySelector('[name="keyword"]').value = record.keyword;
              form.querySelector('[name="value"]').value = record.value;
              form.querySelector('[name="keyword"]').disabled = false;
              form.scrollIntoView({block: 'nearest'});
            }));
            actions.append(ruleButton('停用', () => changeRule({...target, scope: 'override', operation: 'disable'})));
          }
          actions.append(ruleButton('刪除', () => changeRule({...target, operation: 'delete'}, '刪除全域「' + record.keyword + '」會移除所有伺服器的相關覆寫。確定嗎？'), true));
        } else if (scope === 'custom') {
          actions.append(ruleButton('刪除', () => changeRule({...target, operation: 'delete'}), true));
        } else {
          actions.append(ruleButton('恢復預設', () => changeRule({...target, operation: 'restore'})));
          actions.append(ruleButton('停用', () => changeRule({...target, operation: 'disable'})));
        }
        row.append(actions); list.append(row);
      }
      if (!list.childElementCount) list.textContent = '沒有符合的規則。';
      const form = document.createElement('form'); form.className = 'rule-form'; form.dataset.guild = guildId || '';
      const name = document.createElement('input'); name.name = 'keyword'; name.required = true; name.maxLength = 100; name.placeholder = scope === 'override' ? '輸入全域關鍵字' : '新關鍵字';
      const value = document.createElement(kind === 'response' ? 'textarea' : 'input'); value.name = 'value'; value.required = true;
      value.placeholder = kind === 'keyword' ? '權重 1～1000000' : '回覆內容，可用 | 分隔';
      if (kind === 'keyword') { value.type = 'number'; value.min = '1'; value.max = '1000000'; value.step = '1'; }
      else { value.maxLength = 2000; value.rows = 2; }
      const submit = document.createElement('button'); submit.className = 'button primary'; submit.type = 'submit'; submit.textContent = scope === 'override' ? '新增覆寫' : '新增規則';
      const cancel = ruleButton('取消編輯', () => { form.reset(); form.dataset.original = ''; name.disabled = false; submit.textContent = scope === 'override' ? '新增覆寫' : '新增規則'; cancel.hidden = true; });
      cancel.classList.add('cancel-edit'); cancel.hidden = true;
      form.append(name, value, submit, cancel); block.append(form);
      form.addEventListener('submit', async event => {
        event.preventDefault();
        if (scope !== 'global' && (!guildId || guildId !== form.dataset.guild)) { notice('伺服器已切換，請重新編輯', true); return; }
        const original = form.dataset.original, payload = {kind, scope, guild_id: form.dataset.guild,
          operation: original ? 'edit' : 'add', keyword: original || name.value,
          new_keyword: name.value, value: kind === 'keyword' ? Number(value.value) : value.value};
        submit.disabled = true;
        try { await api('/api/rule', payload); form.reset(); form.dataset.original = ''; await refresh(); notice('規則已儲存'); }
        catch (error) { notice(error.message, true); }
        finally { submit.disabled = false; }
      });
      if (scope !== 'global' && !guildId) { form.hidden = true; }
    }
  }
}
function renderMessage(item) {
  const select = $('message-channel'), previous = select.value;
  select.replaceChildren(...(item ? item.channels : []).map(c => option(c.id, '# ' + c.name)));
  if (item && item.channels.some(c => c.id === previous)) select.value = previous;
  $('message-target').textContent = item ? '目標伺服器：' + item.name : '請先邀請 bot 加入伺服器';
  $('message-form').querySelector('button[type="submit"]').disabled = !item || !item.channels.length;
}
function render() {
  if (!state) return;
  if (!state.guilds.some(item => item.id === guildId)) { guildId = state.guilds[0] && state.guilds[0].id || null; history.replaceState({}, '', guildUrl(guildId)); }
  const item = guild(); renderRail(); renderHeader(item); renderOverview(item); renderChannels(item); renderRules(); renderMessage(item);
}
async function refresh() {
  if (loading) return loading;
  loading = (async () => { state = await api('/api/state'); render(); })();
  try { await loading; } finally { loading = null; }
}
$('refresh').addEventListener('click', async () => { try { await refresh(); notice('狀態已更新'); } catch (error) { notice(error.message, true); } });
$('rail-refresh').addEventListener('click', () => $('refresh').click());
window.addEventListener('popstate', () => { guildId = new URLSearchParams(location.search).get('guild'); activateNav(location.hash || '#overview'); render(); });
for (const link of document.querySelectorAll('.nav-link')) link.addEventListener('click', () => activateNav(link.getAttribute('href')));
activateNav(location.hash || '#overview');
for (const input of document.querySelectorAll('.rule-search')) input.addEventListener('input', renderRules);
$('message-form').addEventListener('submit', async event => {
  event.preventDefault(); const item = guild(); if (!item) { notice('請先選擇伺服器', true); return; }
  const button = event.target.querySelector('button'); button.disabled = true;
  try { await api('/api/message', {guild_id: item.id, channel_id: $('message-channel').value, content: $('message-content').value}); $('message-content').value = ''; notice('訊息已發送'); }
  catch (error) { notice(error.message, true); } finally { button.disabled = false; }
});
for (const action of ['sync', 'reload']) $(action).addEventListener('click', async event => {
  if (action === 'reload' && !confirm('重新載入模組會中斷目前的音樂播放。確定繼續？')) return;
  const button = event.currentTarget; button.disabled = true;
  try { const result = await api('/api/' + action, {}); notice(result.message, !result.ok); await refresh(); }
  catch (error) { notice(error.message, true); } finally { button.disabled = false; }
});
async function waitForRestart() {
  await new Promise(resolve => setTimeout(resolve, 2000));
  for (let attempt = 0; attempt < 30; attempt++) {
    try { const response = await fetch('/', {cache: 'no-store'}); if (response.ok) { window.location.reload(); return; } }
    catch (_) { /* Server is restarting. */ }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  notice('尚未連上重新啟動的 bot，請檢查終端機日誌後重新整理。', true);
}
$('restart').addEventListener('click', async event => {
  if (!confirm('完整重啟會中斷目前播放。確定繼續？')) return;
  const button = event.currentTarget; button.disabled = true;
  try { const result = await api('/api/restart', {}); notice(result.message, !result.ok); if (result.ok) await waitForRestart(); }
  catch (error) { notice(error.message, true); } finally { button.disabled = false; }
});
setInterval(() => refresh().catch(error => notice(error.message, true)), 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh().catch(error => notice(error.message, true)); });
refresh().catch(error => notice(error.message, true));
