/**
 * phoenixNAP の在庫を5分ごとに記録する（Google スプレッドシートの Apps Script 用）
 *
 * 読み取り専用の API キー（bmc.read）で在庫を見るだけ。サーバーの作成・削除・支払いは一切しない。
 *   checks  ：確認した時刻と結果（確認が抜けた時間もここで分かる）
 *   events  ：型×場所ごとに、空きが出た／なくなった／台数が変わった時刻
 *   summary ：型×場所ごとの、空きが出た回数・続いた時間・最後に空きが出た時刻
 * TDX 試験の対象の型に空きが出たら、自分宛てにメールする（MAIL_ALERTS を false にすると止まる）。
 *
 * 準備：プロジェクトの設定 → スクリプト プロパティに PNAP_CLIENT_ID と PNAP_CLIENT_SECRET を追加し、
 *       エディタで setup を選んで「実行」（初回だけ Google の許可画面が出る）。止めるときは stop を実行。
 */

const TOKEN_URL = 'https://auth.phoenixnap.com/auth/realms/BMC/protocol/openid-connect/token';
const BILLING = 'https://api.phoenixnap.com/billing/v1';
const TARGETS = ['s4.x6.c6.large', 's4.x6.m6.xlarge'];                        // ポータルで TDX 表示のある型
const UPCOMING = ['s5.x6.c8.medium', 's5.x6.c5.medium', 's5.x6.c3.medium'];   // 1月下旬に入る予定の型
const FIFTH_GEN = /\b[568]5\d{2}[A-Z]{0,2}\+?(?![0-9])/;                     // 第5世代 Xeon の型番
const XEON6 = /\b6\d{3}[EP]\b/;                                               // Xeon 6 の型番
const EVERY_MINUTES = 5;
const MAIL_ALERTS = true;
const DATE_FORMAT = 'yyyy-mm-dd hh:mm';

function setup() {
  const props = PropertiesService.getScriptProperties();
  if (!props.getProperty('PNAP_CLIENT_ID') || !props.getProperty('PNAP_CLIENT_SECRET')) {
    throw new Error('先にスクリプト プロパティへ PNAP_CLIENT_ID と PNAP_CLIENT_SECRET を入れてください');
  }
  SpreadsheetApp.getActive().setSpreadsheetTimeZone('Asia/Tokyo');
  sheet_('checks', ['確認時刻', '結果', '空きのある型×場所の数', 'TDX関連で空きのある型×場所（台数）']);
  sheet_('events', ['時刻', '型', '場所', 'CPU', '前の台数', '今の台数', '変化']);
  sheet_('summary', ['型', '場所', 'CPU', '区分', '空きが出た回数', '空きの合計（時間）',
                     '1回の平均（分）', '最後に空きが出た時刻', '今']);
  sheet_('state', ['前回の在庫']).hideSheet();
  stop();
  ScriptApp.newTrigger('check').timeBased().everyMinutes(EVERY_MINUTES).create();
  props.deleteProperty('NEXT_TRY');
  check();
}

function stop() {
  ScriptApp.getProjectTriggers()
    .filter(function (t) { return t.getHandlerFunction() === 'check'; })
    .forEach(function (t) { ScriptApp.deleteTrigger(t); });
}

function check() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(20000)) return;
  const now = new Date();
  const props = PropertiesService.getScriptProperties();
  try {
    if (now.getTime() < Number(props.getProperty('NEXT_TRY') || 0)) return;
    var tok;
    try {
      tok = token_(props);
    } catch (e) {
      // 認証に失敗したら1時間あける（失敗を繰り返して締め出されないように）
      props.setProperty('NEXT_TRY', String(now.getTime() + 60 * 60 * 1000));
      append_('checks', [[now, '認証エラー（1時間後に再開）：' + short_(e), '', '']]);
      return;
    }
    const cpu = cpus_(tok);
    const avail = get_('/product-availability?productCategory=SERVER&showOnlyMinQuantityAvailable=true', tok);
    const current = {};
    (avail || []).forEach(function (a) {
      (a.locationAvailabilityDetails || []).forEach(function (d) {
        const qty = Number(d.availableQuantity || 0);
        if (d.minQuantityAvailable && qty > 0) current[a.productCode + '@' + d.location] = qty;
      });
    });

    const state = sheet_('state', ['前回の在庫']);
    const raw = state.getRange(2, 1).getValue();
    const first = !raw;
    const last = first ? {} : JSON.parse(raw);
    const rows = [];
    const alerts = [];
    Object.keys(Object.assign({}, last, current)).sort().forEach(function (key) {
      const before = last[key] || 0;
      const after = current[key] || 0;
      if (before === after) return;
      const code = key.split('@')[0];
      const loc = key.split('@')[1];
      const change = first ? '記録開始の時点で空きあり'
        : before === 0 ? '空きが出た'
        : after === 0 ? '空きがなくなった'
        : '台数が変わった';
      rows.push([now, code, loc, cpu[code] || '', before, after, change]);
      if (!first && before === 0 && (TARGETS.indexOf(code) >= 0 || UPCOMING.indexOf(code) >= 0)) {
        alerts.push(code + '（' + (cpu[code] || 'CPU不明') + '）が ' + loc + ' に ' + after + ' 台');
      }
    });
    if (rows.length) append_('events', rows);
    state.getRange(2, 1).setValue(JSON.stringify(current));

    const tdx = Object.keys(current).sort().filter(function (key) {
      return kind_(key.split('@')[0], cpu) !== '';
    }).map(function (key) { return key + '（' + current[key] + '）'; });
    append_('checks', [[now, 'OK', Object.keys(current).length, tdx.join(', ')]]);
    summarize_(cpu, current, now);
    if (MAIL_ALERTS && alerts.length) mail_(alerts, now);
  } catch (e) {
    append_('checks', [[now, 'エラー：' + short_(e), '', '']]);
  } finally {
    lock.releaseLock();
  }
}

// 型×場所ごとに、空きが出てからなくなるまでを1回として数える。
// 記録開始の時点ですでに空いていた分は、いつ空いたか分からないので回数と時間に入れない。
function summarize_(cpu, current, now) {
  const events = sheet_('events', []);
  const n = events.getLastRow() - 1;
  const data = n > 0 ? events.getRange(2, 1, n, 7).getValues() : [];
  const stats = {};
  data.forEach(function (r) {
    const key = r[1] + '@' + r[2];
    const s = stats[key] || (stats[key] = { count: 0, ms: 0, open: null, lastSeen: null, closed: 0 });
    const t = new Date(r[0]).getTime();
    if (r[6] === '空きが出た') {
      s.count += 1;
      s.open = t;
      s.lastSeen = r[0];
    } else if (r[6] === '空きがなくなった') {
      if (s.open !== null) {
        s.ms += t - s.open;
        s.closed += 1;
      }
      s.open = null;
    }
  });
  const rows = Object.keys(stats).filter(function (key) {
    return stats[key].count > 0;
  }).map(function (key) {
    const s = stats[key];
    const code = key.split('@')[0];
    const ongoing = s.open !== null ? now.getTime() - s.open : 0;
    const total = s.ms + ongoing;
    const average = s.closed > 0 ? Math.round(s.ms / s.closed / 60000) : '';
    return [code, key.split('@')[1], cpu[code] || '', kind_(code, cpu), s.count,
            Math.round(total / 360000) / 10, average, s.lastSeen,
            current[key] ? '空きあり（' + current[key] + '台）' : ''];
  });
  const rank = { 'TDX表示あり': 0, '1月下旬予定': 1, 'TDX世代のCPU': 2, '': 3 };
  rows.sort(function (a, b) { return rank[a[3]] - rank[b[3]] || b[4] - a[4] || (a[0] < b[0] ? -1 : 1); });
  const summary = sheet_('summary', []);
  if (summary.getLastRow() > 1) summary.getRange(2, 1, summary.getLastRow() - 1, 9).clearContent();
  if (rows.length) {
    summary.getRange(2, 1, rows.length, 9).setValues(rows);
    summary.getRange(2, 8, rows.length, 1).setNumberFormat(DATE_FORMAT);
  }
}

function kind_(code, cpu) {
  if (TARGETS.indexOf(code) >= 0) return 'TDX表示あり';
  if (UPCOMING.indexOf(code) >= 0) return '1月下旬予定';
  const name = cpu[code] || '';
  return FIFTH_GEN.test(name) || XEON6.test(name) ? 'TDX世代のCPU' : '';
}

function token_(props) {
  const cache = CacheService.getScriptCache();
  const cached = cache.get('token');
  if (cached) return cached;
  const response = UrlFetchApp.fetch(TOKEN_URL, {
    method: 'post',
    payload: {
      grant_type: 'client_credentials',
      client_id: props.getProperty('PNAP_CLIENT_ID'),
      client_secret: props.getProperty('PNAP_CLIENT_SECRET'),
    },
    muteHttpExceptions: true,
  });
  if (response.getResponseCode() !== 200) {
    throw new Error('HTTP ' + response.getResponseCode() + ' ' + response.getContentText().slice(0, 120));
  }
  const tok = JSON.parse(response.getContentText()).access_token;
  cache.put('token', tok, 600); // 有効期限は15分なので10分だけ使い回す
  return tok;
}

function get_(path, tok) {
  const response = UrlFetchApp.fetch(BILLING + path, {
    headers: { Authorization: 'Bearer ' + tok, Accept: 'application/json' },
    muteHttpExceptions: true,
  });
  if (response.getResponseCode() === 401) CacheService.getScriptCache().remove('token');
  if (response.getResponseCode() !== 200) {
    throw new Error('HTTP ' + response.getResponseCode() + ' ' + response.getContentText().slice(0, 120));
  }
  return JSON.parse(response.getContentText());
}

function cpus_(tok) {
  const cache = CacheService.getScriptCache();
  const cached = cache.get('cpu');
  if (cached) return JSON.parse(cached);
  const map = {};
  (get_('/products?productCategory=SERVER', tok) || []).forEach(function (p) {
    if (p.productCode) map[p.productCode] = ((p.metadata || {}).cpu || '');
  });
  cache.put('cpu', JSON.stringify(map), 6 * 60 * 60);
  return map;
}

function mail_(alerts, now) {
  const to = Session.getEffectiveUser().getEmail();
  if (!to) return;
  MailApp.sendEmail({
    to: to,
    subject: 'phoenixNAP：TDX試験の対象の型に空き（' + alerts.length + '件）',
    body: Utilities.formatDate(now, 'Asia/Tokyo', 'yyyy-MM-dd HH:mm') + '（日本時間）の確認で空きが出ました。\n\n'
      + alerts.join('\n') + '\n\n作るかどうかは任意です（作ると最低1時間分の料金）。\n'
      + 'このメールは在庫を見るスクリプトからの自動通知です。',
  });
}

function sheet_(name, header) {
  const book = SpreadsheetApp.getActive();
  var sheet = book.getSheetByName(name);
  if (!sheet) sheet = book.insertSheet(name);
  if (header.length && sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, header.length).setValues([header]).setFontWeight('bold');
    sheet.setFrozenRows(1);
    if (name === 'checks' || name === 'events') sheet.getRange('A:A').setNumberFormat(DATE_FORMAT);
  }
  return sheet;
}

function append_(name, rows) {
  const sheet = sheet_(name, []);
  sheet.getRange(sheet.getLastRow() + 1, 1, rows.length, rows[0].length).setValues(rows);
}

function short_(e) {
  return String((e && e.message) || e).slice(0, 200);
}
