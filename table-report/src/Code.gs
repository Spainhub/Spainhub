/**
 * WINSCOMS — Interactive Reports (P&L for 4 marketplaces)
 * Серверная часть Google Apps Script.
 *
 * Структура КАЖДОГО листа:
 *   строка 1      — заголовок
 *   строка 2      — подзаголовок
 *   строки 3–5    — дополнительная информация (выводится «как в таблице»)
 *   строка 6      — шапка таблицы
 *   строка 7      — (OZ_UNIT*, WB_UNIT*) фиксированная итоговая строка
 *   строка 7/8+   — данные
 *   OZPL1/OZPL2   — шапка в строке 5, «Итого» в строке 6, данные с 7
 *   LINK          — текст и ссылки A1:J30 с исходным форматированием
 */

const HEADER_ROWS = 5;   // строки 1–5: информационный блок
const TABLE_HEAD_ROW = 6; // строка шапки таблицы

/**
 * Порядок ключей = порядок вкладок.
 *   infoRows  — сколько верхних строк выводится блоком «как в таблице» (по умолчанию 5)
 *   headRow   — строка шапки таблицы (по умолчанию 6)
 *   stickyTotal — следующая за шапкой строка — фиксированный «Итого»
 *   view      — лист показывается «как есть» (текст, ссылки, форматирование) в диапазоне range
 */
const SHEETS_CONFIG = {
  // «Report» — помесячный P&L: шапка в строке 5.
  //   No. | Parameter | <Месяц> | 4 магазина | <Месяц> | 4 магазина | …   (группа из monthGroup столбцов, месяц — каждый 5-й столбец, начиная с 3-го)
  //   Строки: 1 Revenue, 2 Marketplace expenses, 3 COGS, 4 Gross profit, 5 Margin %, 6 Office expenses, 6.1–6.4 (ручной ввод), 7 Balance-sheet profit, 8 Profitability %
  //   Столбец месяца = сумма значений 4 магазинов (если ячейка в таблице пуста — считается автоматически).
  //   editRowRe — строки, которые можно править из веб-интерфейса (значения записываются в таблицу)
  //   monthCharts — диаграммы по месяцам: выручка и прибыль (строки находятся по названию параметра)
  'Report': {
    title: 'REPORT', infoRows: 4, headRow: 5, sortable: false, freezeCols: 2,
    monthGroup: 5, monthFirstCol: 3, rowLabelIdx: 1, editRowRe: '^6\\.\\d+$',
    chartsLayout: 'pair', doughnut: false,
    monthCharts: [
      { title: 'Выручка и валовая прибыль по месяцам', revenue: '^(revenue|выручка)', profit: '^(gross profit|валов)',
        profitLabel: 'Валовая прибыль', marginName: 'Маржа' },
      { title: 'Выручка и балансовая прибыль по месяцам', revenue: '^(revenue|выручка)', profit: '^(balance|баланс)',
        profitLabel: 'Балансовая прибыль', marginName: 'Рентабельность' }
    ]
  },
  // freezeCols — сколько первых столбцов закрепить при горизонтальной прокрутке
  //   noSpark — без мини-графика в конце строки (клик по строке по-прежнему открывает график)
  'OZ_UNIT1': { title: 'ABC OZ-1', stickyTotal: true, marketplace: true, freezeCols: 2 },
  'OZ_UNIT2': { title: 'ABC OZ-2', stickyTotal: true, marketplace: true, freezeCols: 2 },
  'WB_UNIT1': { title: 'ABC WB-1', stickyTotal: true, dateColumns: true, noSpark: true, marketplace: true, freezeCols: 2 },
  'WB_UNIT2': { title: 'ABC WB-2', stickyTotal: true, dateColumns: true, noSpark: true, marketplace: true, freezeCols: 2 },
  // FBO и STOCK: шапка в строке 5, строка 6 — «Итого», но она НЕ закреплена (прокручивается вместе с таблицей)
  'FBO':      { title: 'FBO', infoRows: 4, headRow: 5, plainTotal: true, freezeCols: 2 },
  'STOCK':    { title: 'STOCK', infoRows: 4, headRow: 5, plainTotal: true, freezeCols: 2 },
  // Заказы / продажи: шапка в строке 5, строка 6 — закреплённый «Итого», с 4-го столбца в шапке — даты.
  // Сверху общий график (сумма по датам), клик по строке — график этой строки.
  //   showDates — столбцы-даты остаются видимыми в таблице
  'OZS1':     { title: 'ORDERS OZ-1', infoRows: 4, headRow: 5, stickyTotal: true, dateColumns: true, showDates: true,
                overallChart: true, overallTitle: 'Заказы по дням', freezeCols: 2 },
  'OZS2':     { title: 'ORDERS OZ-2', infoRows: 4, headRow: 5, stickyTotal: true, dateColumns: true, showDates: true,
                overallChart: true, overallTitle: 'Заказы по дням', freezeCols: 2 },
  // SALES WB1/2 — продажи WB по датам (названия листов WBS1/WBS2 — при другом имени листа измените ключ)
  'WBS1':     { title: 'SALES WB1', infoRows: 4, headRow: 5, stickyTotal: true, dateColumns: true, showDates: true,
                overallChart: true, overallTitle: 'Продажи по дням', freezeCols: 2 },
  'WBS2':     { title: 'SALES WB2', infoRows: 4, headRow: 5, stickyTotal: true, dateColumns: true, showDates: true,
                overallChart: true, overallTitle: 'Продажи по дням', freezeCols: 2 },
  // PLAN (планирование закупок): шапка в строке 5, «Итого» в строке 6.
  //   nameCols   — столбцы с названиями: строки, где все они пусты, исключаются; по ним есть быстрые фильтры «есть в …»
  //   accentCols — столбцы, текст которых выводится оранжевым («Total for procurement per month»)
  //   focusOnNames — клик по заголовку столбца-названия оставляет только этот столбец (focusKeep — номера столбцов, которые остаются всегда)
  //   statusCol — столбец «Product Status» (D): выбор значения из выпадающего списка в веб-интерфейсе (запись в таблицу).
  //               Столбец ищется по заголовку «Product Status / Статус», иначе берётся номер из statusCol.
  //               Варианты — из проверки данных ячейки Google Sheets, иначе statusOptions.
  //   nameCols / accentCols — запасные номера столбцов; основной способ — по заголовкам («Name …», «Total for procurement …»)
  'STOCKUP':  { title: 'PLAN', infoRows: 4, headRow: 5, stickyTotal: true, freezeCols: 2,
                nameCols: [3, 4, 5, 6], accentCols: [12], focusOnNames: true, focusKeep: [],
                statusCol: 4,
                statusOptions: ['Slow-moving (Non-liquid)', 'For sale', 'Delete', 'Discontinued', 'Top performer (Leader)'] },
  'LINK':     { title: 'LINK', view: true, range: 'A1:J30' }
};

/** Если проект НЕ привязан к Google-таблице, укажите её ID. */
const SPREADSHEET_ID = '';

/**
 * 'integer' — суммы всегда целые (1 207 845);
 * 'sheet'   — брать количество знаков из формата ячейки в Google Sheets.
 * Проценты всегда берут знаки из формата ячейки (0.92%, 16%).
 */
const NUMBER_DECIMALS = 'integer';

/** Столбцы-идентификаторы: НИКОГДА не форматируются как числа (без пробелов-разделителей). */
const ID_HEADER_RE = /^(№|no\.?|id)$|sku|артикул|баркод|barcode|nm\s?id/i;

/** Столбцы/строки, значения которых — проценты, даже если формат ячейки «Общий». */
const PERCENT_LABEL_RE = /%|процент|выкуп|доля|share|rate/i;

/** Столбцы с дробными значениями (месяцы, недели, продажи в день): знаки после запятой не отбрасываются. */
const FRACTION_LABEL_RE = /\((months?|weeks?)\)|daily|per day|\(мес|\(нед|в день|оборач/i;

// ───────────────────────── Веб-приложение ─────────────────────────

function doGet() {
  return HtmlService.createTemplateFromFile('Index')
    .evaluate()
    .setTitle('REPORT · P&L 4')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}

function include(filename) {
  return HtmlService.createHtmlOutputFromFile(filename).getContent();
}

function getSpreadsheet() {
  const ss = SPREADSHEET_ID
    ? SpreadsheetApp.openById(SPREADSHEET_ID)
    : SpreadsheetApp.getActiveSpreadsheet();
  if (!ss) {
    throw new Error('Не удалось определить Google-таблицу. Привяжите Apps Script к таблице или укажите SPREADSHEET_ID.');
  }
  return ss;
}

/** Ключ для сравнения имён листов: регистр, пробелы, «_»/«-» и русские буквы-двойники (О, С, А …) не мешают. */
function normSheetName(name) {
  const twin = { 'А': 'A', 'В': 'B', 'Е': 'E', 'К': 'K', 'М': 'M', 'Н': 'H', 'О': 'O', 'Р': 'P', 'С': 'C', 'Т': 'T', 'Х': 'X', 'У': 'Y' };
  return String(name).toUpperCase().replace(/[АВЕКМНОРСТХУ]/g, ch => twin[ch]).replace(/[^A-Z0-9\u0400-\u04FF]/g, '');
}

/** Лист по имени: сначала точное совпадение, затем — «похожее» (FBO ≈ «fbo », «OZS 1» ≈ OZS1). */
function findSheet(ss, name) {
  const exact = ss.getSheetByName(name);
  if (exact) return exact;
  if (typeof ss.getSheets !== 'function') return null;
  const key = normSheetName(name);
  const sheets = ss.getSheets();
  for (let i = 0; i < sheets.length; i++) {
    if (normSheetName(sheets[i].getName()) === key) return sheets[i];
  }
  return null;
}

function getSheetsList() {
  const ss = getSpreadsheet();
  return Object.keys(SHEETS_CONFIG)
    .filter(name => findSheet(ss, name))
    .map(name => ({
      name,
      title: SHEETS_CONFIG[name].title,
      marketplace: !!SHEETS_CONFIG[name].marketplace,
      view: !!SHEETS_CONFIG[name].view
    }));
}

// ───────────────────────── Вспомогательное ─────────────────────────

/** Один вызов при старте: список листов + данные первой вкладки (быстрее, чем два вызова подряд). */
function getBootstrap() {
  const sheets = getSheetsList();
  return { sheets, first: sheets.length ? getSheetData(sheets[0].name) : null };
}

function isBlank(v) { return v === '' || v === null || v === undefined; }

function isDateHeader(value) {
  if (value instanceof Date) return true;
  return /^\d{1,2}\.\d{1,2}\.\d{4}$/.test(String(value || '').trim());
}

function serializeValue(value, tz) {
  if (value instanceof Date) {
    return isNaN(value.getTime()) ? '' : Utilities.formatDate(value, tz, 'dd.MM.yyyy');
  }
  if (isBlank(value)) return '';
  if (typeof value === 'number' && !isFinite(value)) return '';
  return value;
}

/** Количество знаков после запятой в числовом формате Google Sheets. */
function formatDecimals(fmt) {
  const m = String(fmt || '').match(/\.([0#]+)/);
  return m ? m[1].length : 0;
}

/**
 * Код формата ячейки для клиента:
 *   -1       — показывать как есть (текст, идентификаторы, даты)
 *   0..9     — число с N знаками
 *   100..109 — процент с (код-100) знаками (значение приходит ДОЛЕЙ: 0.5 → 50%)
 * Возвращает {v, f} — нормализованное значение и код.
 */
function classifyCell(value, fmt, colLabel, rowLabel, isIdCol) {
  if (isIdCol || typeof value !== 'number') {
    // «0.92%» строкой → превращаем в долю
    if (!isIdCol && typeof value === 'string' && /^-?\d+([.,]\d+)?\s*%$/.test(value.trim())) {
      return { v: parseFloat(value.replace(',', '.')) / 100, f: 100 + 2 };
    }
    return { v: value, f: -1 };
  }
  const f = String(fmt || '');
  if (f.indexOf('%') !== -1) {
    return { v: value, f: 100 + formatDecimals(f) };
  }
  if (FRACTION_LABEL_RE.test(String(colLabel || ''))) {
    return { v: value, f: Math.min(formatDecimals(f), 9) || (Number.isInteger(value) ? 0 : 1) };
  }
  const byLabel = PERCENT_LABEL_RE.test(String(colLabel || '')) || PERCENT_LABEL_RE.test(String(rowLabel || ''));
  if (byLabel && Math.abs(value) <= 100) {
    const frac = Math.abs(value) <= 1 ? value : value / 100;
    const pct = frac * 100;
    return { v: frac, f: 100 + (Math.abs(pct - Math.round(pct)) < 0.005 ? 0 : 2) };
  }
  return { v: value, f: NUMBER_DECIMALS === 'sheet' ? Math.min(formatDecimals(f), 9) : 0 };
}

function buildMatrix(values, formats, tz, colLabels, rowLabelCol, idCols, firstRow, lastRow, colIdxList) {
  const v = [], f = [];
  for (let r = firstRow; r < lastRow; r++) {
    const rowLabel = rowLabelCol >= 0 ? values[r][rowLabelCol] : '';
    const rv = [], rf = [];
    colIdxList.forEach(c => {
      const raw = values[r][c];
      const ser = serializeValue(raw, tz);
      const cl = classifyCell(ser, formats[r][c], colLabels[c], rowLabel, !!idCols[c]);
      rv.push(cl.v); rf.push(cl.f);
    });
    v.push(rv); f.push(rf);
  }
  return { v, f };
}

function rowHasData(vals) { return vals.some(x => !isBlank(x)); }

// ───────────────────────── Данные листа ─────────────────────────

function getSheetData(sheetName) {
  const cfg = SHEETS_CONFIG[sheetName];
  if (!cfg) throw new Error('Неизвестный лист: ' + sheetName);

  const ss = getSpreadsheet();
  const sheet = findSheet(ss, sheetName);
  if (!sheet) throw new Error('Лист не найден: ' + sheetName);

  const tz = ss.getSpreadsheetTimeZone();
  if (cfg.view) return { name: sheetName, view: buildSheetView(ss, sheet, cfg) };

  const head = cfg.headRow || TABLE_HEAD_ROW;
  const infoRows = cfg.infoRows || HEADER_ROWS;
  const headRows = cfg.tables ? cfg.tables.map(t => t.headRow) : [head];
  const maxHead = Math.max.apply(null, headRows);
  let lastRow = Math.max(sheet.getLastRow(), maxHead);
  let lastCol = Math.max(sheet.getLastColumn(), 1);
  if (cfg.endRow) lastRow = Math.max(Math.min(lastRow, cfg.endRow), maxHead);
  if (cfg.lastCol) lastCol = Math.max(Math.min(lastCol, cfg.lastCol), 1);

  const range = sheet.getRange(1, 1, lastRow, lastCol);
  const raw = range.getValues();
  const fmts = range.getNumberFormats();
  if (cfg.monthGroup) fillMonthTotals(cfg, raw, head);
  const labels = (raw[head - 1] || []).map(v => String(serializeValue(v, tz)));

  // Реальная ширина: последний непустой столбец среди строк 1–6
  let width = 0;
  for (let r = 0; r < maxHead; r++) {
    for (let c = lastCol - 1; c >= width; c--) {
      if (!isBlank(raw[r][c])) { width = c + 1; break; }
    }
  }
  width = Math.max(width, 1);

  const info = buildInfoBlock(sheet, raw, fmts, tz, width, infoRows);
  const base = { name: sheetName, info, sortable: cfg.sortable !== false };

  if (cfg.monthCharts) {
    base.charts = buildMonthCharts(cfg, raw, head, tz);
    base.chartsLayout = cfg.chartsLayout || '';
    base.doughnut = cfg.doughnut !== false;
  }
  if (cfg.charts) {
    base.charts = buildCharts(sheet, cfg);
    base.chartsLayout = cfg.chartsLayout || '';
    base.doughnut = cfg.doughnut !== false;
  }
  if (cfg.tables) return Object.assign(base, buildStackedTables(cfg, raw, fmts, tz, width));
  const res = buildUnitTable(cfg, raw, fmts, tz, labels, width, head);
  if (cfg.editRowRe) {
    // ячейки, доступные для правки: строки по маске номера, без формул; столбец месяца — только если у магазинов пусто
    const re = new RegExp(cfg.editRowRe);
    const fm = range.getFormulas();
    const monthCols = getMonthCols(cfg, raw[head - 1]);
    res.editable = res.rowNums.map(rn => {
      const r = rn - 1;
      if (!re.test(String(raw[r][0]).trim())) return null;
      return res.columns.map(c => {
        if (c.idx < 1 || fm[r][c.idx]) return 0;
        if (monthCols.indexOf(c.idx) !== -1) {
          for (let k = 1; k < cfg.monthGroup; k++) if (!isBlank(raw[r][c.idx + k])) return 0;
        }
        return 1;
      });
    });
  }
  if (cfg.statusCol) {
    const stPos = res.columns.findIndex(c => /product\s*status|статус/i.test(c.label));
    const pos = stPos >= 0 ? stPos : res.columns.findIndex(c => c.idx === cfg.statusCol - 1);
    if (pos >= 0) {
      res.meta.statusIdx = pos;
      res.meta.statusOptions = readStatusOptions(sheet, res, pos, head, cfg);
    }
  }
  return Object.assign(base, res);
}

/** Варианты выпадающего списка: из проверки данных ячейки (Google Sheets), иначе из настроек. */
function readStatusOptions(sheet, res, pos, head, cfg) {
  let list = [];
  try {
    const rn = res.rowNums.length ? res.rowNums[0] : head + 1;
    const rule = sheet.getRange(rn, res.columns[pos].idx + 1).getDataValidation();
    if (rule && rule.getCriteriaType() === SpreadsheetApp.DataValidationCriteria.VALUE_IN_LIST) {
      list = (rule.getCriteriaValues()[0] || []).map(String);
    }
  } catch (e) { list = []; }
  return list.length ? list : (cfg.statusOptions || []);
}

/** Номера столбцов (0-based) с названиями месяцев: 3-й, 8-й, 13-й … */
function getMonthCols(cfg, headerRow) {
  const cols = [];
  for (let c = (cfg.monthFirstCol || 3) - 1; c < headerRow.length; c += cfg.monthGroup) {
    if (isBlank(headerRow[c])) break;
    cols.push(c);
  }
  return cols;
}

/** Находит номер строки (0-based) по названию параметра (столбец B). */
function findParamRow(cfg, raw, head, reSrc) {
  const re = new RegExp(reSrc, 'i');
  for (let r = head; r < raw.length; r++) {
    if (re.test(String(raw[r][cfg.rowLabelIdx]).trim())) return r;
  }
  return -1;
}

const numOrNull = v => (typeof v === 'number' && isFinite(v) ? v : null);

/** Столбец месяца = сумма 4 магазинов, если ячейка пуста; пустые Margin % / Profitability % считаются из строк. */
function fillMonthTotals(cfg, raw, head) {
  const monthCols = getMonthCols(cfg, raw[head - 1]);
  const rev = findParamRow(cfg, raw, head, '^(revenue|выручка)');
  const gross = findParamRow(cfg, raw, head, '^(gross profit|валов)');
  const bal = findParamRow(cfg, raw, head, '^(balance|баланс)');
  const margin = findParamRow(cfg, raw, head, '%.*|margin|маржа');
  for (let r = head; r < raw.length; r++) {
    const label = String(raw[r][cfg.rowLabelIdx]);
    if (label.trim() === '' || /%/.test(label)) continue;
    monthCols.forEach(c => {
      if (!isBlank(raw[r][c])) return;
      let sum = 0, any = false;
      for (let k = 1; k < cfg.monthGroup; k++) {
        const n = numOrNull(raw[r][c + k]);
        if (n !== null) { sum += n; any = true; }
      }
      if (any) raw[r][c] = sum;
    });
  }
  // проценты: Margin % = Gross profit / Revenue; Profitability % = Balance-sheet profit / Revenue
  for (let r = head; r < raw.length; r++) {
    const label = String(raw[r][cfg.rowLabelIdx]);
    let num = -1;
    if (/margin|маржа/i.test(label) && /%/.test(label)) num = gross;
    else if (/profitab|рентабел/i.test(label)) num = bal;
    if (num < 0 || rev < 0) continue;
    for (let c = 2; c < raw[r].length; c++) {
      if (!isBlank(raw[r][c])) continue;
      const a = numOrNull(raw[num][c]), b = numOrNull(raw[rev][c]);
      if (a !== null && b) raw[r][c] = a / b;
    }
  }
}

/** Диаграммы по месяцам из столбцов-месяцев (слева направо — от новых к старым, на диаграмме — по хронологии). */
function buildMonthCharts(cfg, raw, head, tz) {
  const monthCols = getMonthCols(cfg, raw[head - 1]);
  const labels = monthCols.map(c => String(serializeValue(raw[head - 1][c], tz)));
  return cfg.monthCharts.map(ch => {
    const rr = findParamRow(cfg, raw, head, ch.revenue);
    const pr = findParamRow(cfg, raw, head, ch.profit);
    const pick = r => monthCols.map(c => (r < 0 ? null : numOrNull(raw[r][c])));
    return {
      title: ch.title, color: '#7b61a5',
      labels: labels.slice().reverse(),
      revenue: pick(rr).reverse(), profit: pick(pr).reverse(),
      marginText: [], profitLabel: ch.profitLabel || '', marginName: ch.marginName || '',
      period: { from: [], to: [], days: [] }
    };
  });
}

/** Запись значения из веб-интерфейса в таблицу (только разрешённые ячейки). */
function saveCell(sheetName, row, col, value) {
  const cfg = SHEETS_CONFIG[sheetName];
  if (!cfg) throw new Error('Неизвестный лист: ' + sheetName);
  row = Number(row); col = Number(col);
  if (!isFinite(row) || !isFinite(col) || row < 1 || col < 1 || row !== Math.floor(row) || col !== Math.floor(col)) {
    throw new Error('Некорректная ячейка');
  }
  const sheet = findSheet(getSpreadsheet(), sheetName);
  if (!sheet) throw new Error('Лист не найден: ' + sheetName);
  const cell = sheet.getRange(row, col);
  const head = cfg.headRow || TABLE_HEAD_ROW;
  if (row <= head) throw new Error('Шапку менять нельзя');

  if (cfg.editRowRe) {
    if (!new RegExp(cfg.editRowRe).test(String(sheet.getRange(row, 1).getValue()).trim())) throw new Error('Эта строка не редактируется');
    if (col < 2) throw new Error('Этот столбец не редактируется');
    if (cell.getFormula()) throw new Error('В ячейке формула — правьте её в таблице');
    const monthCols = getMonthCols(cfg, sheet.getRange(head, 1, 1, Math.max(sheet.getLastColumn(), 1)).getValues()[0]);
    if (monthCols.indexOf(col - 1) !== -1) {
      const stores = sheet.getRange(row, col + 1, 1, cfg.monthGroup - 1).getValues()[0];
      if (stores.some(x => !isBlank(x))) throw new Error('Месяц считается по магазинам — правьте значения магазинов');
    }
    if (col === 2) { cell.setValue(String(value == null ? '' : value)); SpreadsheetApp.flush(); return { ok: true }; }
    const text = String(value == null ? '' : value).replace(/[\s\u00a0]/g, '').replace(',', '.');
    if (text === '') { cell.clearContent(); SpreadsheetApp.flush(); return { ok: true }; }
    const pct = /%$/.test(text);
    const n = parseFloat(text.replace('%', ''));
    if (!isFinite(n) || !/^-?\d+(\.\d+)?%?$/.test(text)) throw new Error('Введите число');
    cell.setValue(pct ? n / 100 : n);
    SpreadsheetApp.flush();
    return { ok: true };
  }

  if (cfg.statusCol) {
    const labels = sheet.getRange(head, 1, 1, Math.max(sheet.getLastColumn(), 1)).getValues()[0].map(String);
    let stIdx = labels.findIndex(l => /product\s*status|статус/i.test(l));
    if (stIdx < 0) stIdx = cfg.statusCol - 1;
    if (col - 1 !== stIdx) throw new Error('Этот столбец не редактируется');
    const allowed = (function () {
      const fake = { rowNums: [row], columns: [{ idx: stIdx }] };
      return readStatusOptions(sheet, fake, 0, head, cfg);
    })();
    const v = String(value == null ? '' : value);
    if (v !== '' && allowed.indexOf(v) === -1) throw new Error('Недопустимое значение');
    if (v === '') cell.clearContent(); else cell.setValue(v);
    SpreadsheetApp.flush();
    return { ok: true };
  }
  throw new Error('Редактирование этого листа не включено');
}

/** Строки 1–5 «как в Google Sheets»: значения, форматы и объединённые ячейки. */
function buildInfoBlock(sheet, raw, fmts, tz, width, infoRows) {
  const rows = [], f = [];
  for (let r = 0; r < infoRows; r++) {
    const rv = [], rf = [];
    for (let c = 0; c < width; c++) {
      const cl = classifyCell(serializeValue(raw[r][c], tz), fmts[r][c], '', '', false);
      // в информационном блоке проценты только по формату ячейки
      rv.push(cl.v); rf.push(cl.f);
    }
    rows.push(rv); f.push(rf);
  }
  const merges = [];
  sheet.getRange(1, 1, infoRows, width).getMergedRanges().forEach(m => {
    merges.push({
      r: m.getRow() - 1, c: m.getColumn() - 1,
      rs: m.getNumRows(), cs: m.getNumColumns()
    });
  });
  return { width, rows, fmts: f, merges };
}

/** Строка после шапки — «Итого»: первые два столбца пусты или содержат итог/total/всего, и в строке есть числа. */
function detectTotalRow(row, tz) {
  if (!row) return false;
  const a = row[0], b = row[1];
  const isLabel = x => isBlank(x) || /^(итого|итог|всего|total|sum)\s*:?$/i.test(String(x).trim());
  const hasNumbers = row.slice(2).some(x => typeof x === 'number');
  const hasWord = [a, b].some(x => !isBlank(x) && /^(итого|итог|всего|total|sum)\s*:?$/i.test(String(x).trim()));
  return hasNumbers && isLabel(a) && isLabel(b) && (hasWord || (isBlank(a) && isBlank(b)));
}

function buildUnitTable(cfg, raw, fmts, tz, labels, width, head) {
  // Столбцы: до последнего непустого заголовка шапки
  let colCount = 0;
  for (let c = 0; c < width; c++) if (!isBlank(labels[c])) colCount = c + 1;

  const rowLabelIdx = cfg.rowLabelIdx != null ? cfg.rowLabelIdx : -1;
  const hasTotal = cfg.stickyTotal === 'auto' ? detectTotalRow(raw[head], tz) : !!(cfg.stickyTotal || cfg.plainTotal);
  const firstDataRow = head + (hasTotal ? 1 : 0); // индекс (0-based): строка после шапки / после «Итого»
  const columnHasData = c => {
    for (let r = firstDataRow; r < raw.length; r++) if (!isBlank(raw[r][c])) return true;
    return false;
  };

  const columns = [];
  const idCols = {};
  for (let c = 0; c < colCount; c++) {
    const label = isBlank(labels[c]) ? '' : labels[c];
    // пустой столбец-разделитель (без заголовка и без данных) не выводим
    if (label === '' && !columnHasData(c)) continue;
    columns.push({ idx: c, label });
    if (ID_HEADER_RE.test(label.trim())) idCols[c] = true;
  }

  // Столбцы-даты (графики) — только для WB
  const dateSeries = [];
  if (cfg.dateColumns) {
    columns.forEach(col => {
      if (isDateHeader(raw[head - 1][col.idx])) {
        dateSeries.push({ idx: col.idx, label: col.label });
        idCols[col.idx] = false;
      }
    });
  }

  const colIdx = columns.map(c => c.idx);
  const abcIdx = columns.findIndex(c => /^abc$/i.test(c.label.trim()));
  const posOf = n => columns.findIndex(c => c.idx === n - 1); // номер столбца листа (1-based) → позиция
  // столбцы-названия и акцентный столбец ищем по заголовкам (устойчиво к вставке столбцов), иначе — по номерам из настроек
  const byHead = re => columns.map((c, p) => (re.test(c.label.trim()) ? p : -1)).filter(p => p >= 0);
  let nameColIdx = (cfg.nameCols || []).length ? byHead(/^(name\b|назван|наимен)/i) : [];
  if (!nameColIdx.length) nameColIdx = (cfg.nameCols || []).map(posOf).filter(p => p >= 0);
  let accentIdx = (cfg.accentCols || []).length ? byHead(/total for procurement|итого.*закуп/i) : [];
  if (!accentIdx.length) accentIdx = (cfg.accentCols || []).map(posOf).filter(p => p >= 0);

  let totalRow = null;
  if (hasTotal && raw.length > head) {
    const t = buildMatrix(raw, fmts, tz, labels, rowLabelIdx, idCols, head, head + 1, colIdx);
    totalRow = { v: t.v[0], f: t.f[0] };
  }

  // Подписи строк для эвристики процентов не нужны: берём заголовок столбца.
  const data = buildMatrix(raw, fmts, tz, labels, rowLabelIdx, idCols, firstDataRow, raw.length, colIdx);
  const rows = [], rowFmts = [], rowNums = [];
  data.v.forEach((vals, i) => {
    if (!rowHasData(vals)) return;
    // строки, где ВСЕ столбцы-названия пусты одновременно, не допускаются
    if (nameColIdx.length && nameColIdx.every(p => isBlank(vals[p]))) return;
    rows.push(vals); rowFmts.push(data.f[i]); rowNums.push(firstDataRow + i + 1); // номер строки на листе (1-based)
  });

  return {
    meta: {
      dateColumns: !!cfg.dateColumns, showDates: !!cfg.showDates, overallChart: !!cfg.overallChart,
      stickyTotal: hasTotal, totalScroll: !!cfg.plainTotal, noSpark: !!cfg.noSpark, overallTitle: cfg.overallTitle || '', abcIdx, monthCols: cfg.monthGroup ? getMonthCols(cfg, raw[head - 1]).map(posOfIdx => posOfIdx).map(c => columns.findIndex(x => x.idx === c)).filter(p => p >= 0) : [],
      freezeCols: cfg.freezeCols || 0, accentIdx, nameColIdx,
      focusCols: cfg.focusOnNames ? nameColIdx : [],
      focusKeep: (cfg.focusKeep || []).map(posOf).filter(p => p >= 0)
    },
    columns, rows, rowNums, fmts: rowFmts, totalRow, dateSeries
  };
}

/** Несколько таблиц на одном листе, расположенных друг под другом. */
function buildStackedTables(cfg, raw, fmts, tz, width) {
  const heads = cfg.tables.map(t => t.headRow - 1); // 0-based индексы строк шапок

  const tables = cfg.tables.map((t, n) => {
    const h = t.headRow - 1;
    const nextHead = n + 1 < heads.length ? heads[n + 1] : raw.length;
    const end = t.endRow ? Math.min(t.endRow, nextHead) : nextHead;
    const labels = (raw[h] || []).map(v => String(serializeValue(v, tz)));

    const columns = [];
    for (let c = 0; c < width; c++) {
      if (!isBlank(labels[c])) columns.push({ idx: c, label: String(labels[c]) });
    }
    const idCols = {};
    columns.forEach(col => { if (ID_HEADER_RE.test(col.label.trim())) idCols[col.idx] = true; });
    const colIdx = columns.map(c => c.idx);
    const abcIdx = columns.findIndex(c => /^abc$/i.test(c.label.trim()));

    const m = buildMatrix(raw, fmts, tz, labels, -1, idCols, h + 1, end, colIdx);
    const rows = [], rowFmts = [];
    m.v.forEach((vals, i) => {
      if (rowHasData(vals)) { rows.push(vals); rowFmts.push(m.f[i]); }
    });
    return { key: t.key, title: t.title, units: t.units || [], abcIdx, columns, rows, fmts: rowFmts, totalRow: null };
  });

  return { meta: { twoTables: true }, tables };
}

/** Данные диаграмм берутся напрямую из указанных диапазонов (например B7:B8, C7:C8, O7:O8). */
function buildCharts(sheet, cfg) {
  const flat = arr => [].concat.apply([], arr);
  const num = v => {
    if (typeof v === 'number') return isFinite(v) ? v : null;
    const n = parseFloat(String(v).replace(/\s/g, '').replace(',', '.'));
    return isFinite(n) ? n : null;
  };
  const list = spec => (spec ? [].concat(spec) : []);
  const display = spec => flat(list(spec).map(r => flat(sheet.getRange(r).getDisplayValues()))).map(String);
  return cfg.charts.map(ch => ({
    title: ch.title,
    labels: display(ch.store),
    revenue: flat(sheet.getRange(ch.revenue).getValues()).map(num),
    profit: flat(sheet.getRange(ch.profit).getValues()).map(num),
    marginText: ch.margin ? display(ch.margin) : [], // Margin % как показано в таблице
    color: ch.color || '',
    period: { from: display(ch.from), to: display(ch.to), days: display(ch.days) }
  }));
}

// ───────────────────────── Лист «как есть» (LINK) ─────────────────────────

/** Ссылки допускаются только безопасных схем; внутренние (#gid=…) превращаем в полный адрес таблицы. */
function safeUrl(url, ss) {
  if (!url) return '';
  url = String(url);
  if (url.charAt(0) === '#') return ss.getUrl() + url;
  return /^(https?:\/\/|mailto:|tel:)/i.test(url) ? url : '';
}

function buildSheetView(ss, sheet, cfg) {
  const rng = sheet.getRange(cfg.range);
  const R = rng.getNumRows(), C = rng.getNumColumns(), r0 = rng.getRow(), c0 = rng.getColumn();
  const rich = rng.getRichTextValues(), disp = rng.getDisplayValues(), formulas = rng.getFormulas();
  const bg = rng.getBackgrounds(), fc = rng.getFontColors(), fs = rng.getFontSizes();
  const fw = rng.getFontWeights(), fst = rng.getFontStyles(), fl = rng.getFontLines();
  const ha = rng.getHorizontalAlignments(), va = rng.getVerticalAlignments(), ws = rng.getWrapStrategies();

  const cells = [];
  for (let r = 0; r < R; r++) {
    const row = [];
    for (let c = 0; c < C; c++) {
      const cell = {};
      const text = disp[r][c];
      const rv = rich[r][c];
      let runs = null;

      if (rv && rv.getText() !== '') {
        const list = rv.getRuns();
        const hasStyleOrLink = list.some(run => run.getLinkUrl() || list.length > 1);
        if (hasStyleOrLink) {
          runs = list.map(run => {
            const st = run.getTextStyle();
            const o = { t: run.getText() };
            const url = safeUrl(run.getLinkUrl(), ss);
            if (url) o.url = url;
            if (st.isBold()) o.b = 1;
            if (st.isItalic()) o.i = 1;
            if (st.isUnderline() && !url) o.u = 1;
            const col = st.getForegroundColor();
            if (col && !url) o.fg = col;
            return o;
          });
        }
      }
      const m = String(formulas[r][c] || '').match(/^=HYPERLINK\(\s*"([^"]+)"/i);
      if (m && safeUrl(m[1], ss)) runs = [{ t: text, url: safeUrl(m[1], ss) }];

      if (runs) cell.runs = runs; else if (text !== '') cell.t = text;
      if (bg[r][c] && bg[r][c].toLowerCase() !== '#ffffff') cell.bg = bg[r][c];
      if (fc[r][c] && fc[r][c].toLowerCase() !== '#000000') cell.fg = fc[r][c];
      if (fs[r][c] && fs[r][c] !== 10) cell.fs = fs[r][c];
      if (fw[r][c] === 'bold') cell.b = 1;
      if (fst[r][c] === 'italic') cell.i = 1;
      if (fl[r][c] === 'underline') cell.u = 1;
      if (fl[r][c] === 'line-through') cell.s = 1;
      if (ha[r][c] && ha[r][c] !== 'general-left' && ha[r][c] !== 'general') cell.ha = ha[r][c];
      if (va[r][c] && va[r][c] !== 'bottom') cell.va = va[r][c];
      if (String(ws[r][c]) === 'WRAP') cell.w = 1;
      row.push(cell);
    }
    cells.push(row);
  }

  const merges = [];
  rng.getMergedRanges().forEach(mr => {
    merges.push({ r: mr.getRow() - r0, c: mr.getColumn() - c0, rs: mr.getNumRows(), cs: mr.getNumColumns() });
  });

  const colWidths = [], rowHeights = [];
  for (let c = 0; c < C; c++) colWidths.push(sheet.isColumnHiddenByUser(c0 + c) ? 0 : sheet.getColumnWidth(c0 + c));
  for (let r = 0; r < R; r++) rowHeights.push(sheet.isRowHiddenByUser(r0 + r) ? 0 : sheet.getRowHeight(r0 + r));

  return { rows: R, cols: C, cells, merges, colWidths, rowHeights };
}

function testConnection() {
  const ss = getSpreadsheet();
  const shown = getSheetsList().map(x => x.name);
  return {
    success: true, spreadsheet: ss.getName(), sheets: getSheetsList(),
    allSheetsInFile: ss.getSheets().map(x => x.getName()),            // реальные имена листов в файле
    configuredButNotFound: Object.keys(SHEETS_CONFIG).filter(n => shown.indexOf(n) === -1),
    timestamp: new Date().toISOString()
  };
}
