const byId = (id) => document.getElementById(id);
const INDIA_TIME_ZONE = 'Asia/Kolkata';

function preference(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, value);
  } catch {
    return null;
  }
}

const languageNames = {en: 'en-IN', hi: 'hi-IN', hinglish: 'en-IN'};
const savedLanguage = preference('dukaan-language');
let language = Object.hasOwn(languageNames, savedLanguage) ? savedLanguage : 'en';
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const synthesizer = window.speechSynthesis;
let spokenReplies = Boolean(synthesizer) && preference('dukaan-voice') !== 'off';
let state = {user: null, metrics: {}, products: [], customers: [], transactions: [], recommendations: []};
let pending = null;
let working = false;
let recognition = null;
let micMessage = '';
let authMode = 'login';
let editTarget = null;
let undoTarget = null;
let toastTimer;
const conversation = [{role: 'assistant', key: 'welcome'}];

const errors = {
  auth_required: 'authRequired',
  invalid_credentials: 'invalidCredentials',
  email_in_use: 'emailInUse',
  stock_too_low: 'stockTooLow',
  credit_too_low: 'creditTooLow',
  confirmation_expired: 'confirmationExpired',
  transaction_not_found: 'transactionNotFound',
  unrecognized_command: 'unrecognizedCommand',
};

function t(key) {
  return dukaanTranslations[language][key] || dukaanTranslations.en[key] || key;
}

function sayIn(en, hi, hinglish) {
  return {en, hi, hinglish}[language];
}

function node(tag, className, content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (content != null) element.textContent = content;
  return element;
}

function money(amount) {
  return new Intl.NumberFormat(languageNames[language], {
    style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2,
  }).format(amount ?? 0);
}

function quantity(amount, unit) {
  const units = {kg: 'किलो', g: 'ग्राम', L: 'लीटर', l: 'लीटर', ml: 'मि.ली.', pcs: 'पीस', piece: 'पीस', pieces: 'पीस'};
  const count = new Intl.NumberFormat(languageNames[language], {maximumFractionDigits: 3}).format(amount ?? 0);
  return unit ? count + ' ' + (language === 'hi' ? units[unit] || unit : unit) : count;
}

function dateText(value, withTime) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const ist = {timeZone: INDIA_TIME_ZONE};
  if (!withTime) {
    return date.toLocaleDateString(languageNames[language], {...ist, weekday: 'long', day: 'numeric', month: 'long'});
  }
  const time = date.toLocaleTimeString(languageNames[language], {...ist, hour: 'numeric', minute: '2-digit'});
  const tag = date.toLocaleDateString('en-CA', ist) === businessDate().toLocaleDateString('en-CA', ist)
    ? t('today')
    : date.toLocaleDateString(languageNames[language], {...ist, day: 'numeric', month: 'short'});
  return tag + ' · ' + time;
}

function businessDate() {
  return state.date ? new Date(state.date + 'T12:00:00+05:30') : new Date();
}

async function api(path, data) {
  let response;
  try {
    response = await fetch('/api/' + path, data === undefined ? {} : {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(data),
    });
  } catch {
    throw new Error(t('connectionError'));
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const key = errors[body.code];
    const message = key && language !== 'en' ? t(key) : body.error || (key ? t(key) : t('genericError'));
    const error = new Error(message);
    error.code = body.code;
    throw error;
  }
  return body;
}

function empty(key) {
  return node('p', 'empty-state', t(key));
}

function toast(message, isError = false) {
  const region = byId('toast-region');
  window.clearTimeout(toastTimer);
  region.replaceChildren(node('div', isError ? 'toast toast-error' : 'toast', message));
  toastTimer = window.setTimeout(() => region.replaceChildren(), 5000);
}

function formError(id, message = '') {
  const error = byId(id);
  error.hidden = !message;
  error.textContent = message;
}

function speak(message) {
  if (!spokenReplies || !synthesizer || !window.SpeechSynthesisUtterance) return;
  const utterance = new SpeechSynthesisUtterance(message);
  utterance.lang = language === 'en' ? 'en-IN' : 'hi-IN';
  const voices = synthesizer.getVoices();
  const voice = voices.find((option) => option.lang.toLowerCase().replace('_', '-') === utterance.lang.toLowerCase());
  if (voice) utterance.voice = voice;
  synthesizer.cancel();
  synthesizer.speak(utterance);
}

function showMicState() {
  const mic = byId('mic-button');
  mic.disabled = working || !Recognition;
  mic.setAttribute('aria-label', t(recognition ? 'stopMic' : 'startMic'));
  mic.setAttribute('aria-pressed', String(Boolean(recognition)));
  mic.classList.toggle('is-listening', Boolean(recognition));
  byId('mic-status').textContent = t(micMessage || (recognition ? 'listening' : Recognition ? 'micReady' : 'micUnsupported'));
  const voice = byId('voice-toggle');
  voice.disabled = !synthesizer;
  voice.setAttribute('aria-pressed', String(spokenReplies));
  voice.setAttribute('aria-label', t(spokenReplies ? 'voiceOn' : 'voiceOff'));
  voice.title = voice.getAttribute('aria-label');
  voice.classList.toggle('is-muted', !spokenReplies);
  const voiceLabel = byId('voice-toggle-label');
  if (voiceLabel) voiceLabel.textContent = voice.title;
}

function beginRecognition() {
  if (!Recognition) return;
  if (recognition) {
    recognition.stop();
    return;
  }
  if (synthesizer) synthesizer.cancel();
  micMessage = '';
  const session = new Recognition();
  recognition = session;
  session.lang = language === 'en' ? 'en-IN' : 'hi-IN';
  session.interimResults = false;
  session.continuous = false;
  session.onresult = (event) => {
    const input = byId('command-input');
    input.value = event.results[event.resultIndex][0].transcript;
    sendCommand(input.value);
  };
  session.onerror = (event) => {
    if (event.error === 'aborted') return;
    if (['not-allowed', 'service-not-allowed'].includes(event.error)) {
      micMessage = 'micDenied';
    } else {
      micMessage = event.error === 'no-speech' ? 'micNoSpeech' : 'micError';
    }
    byId('command-input').focus();
    showMicState();
  };
  session.onend = () => {
    if (recognition === session) recognition = null;
    showMicState();
  };
  try {
    session.start();
  } catch {
    recognition = null;
    micMessage = 'micError';
  }
  showMicState();
}

function transactionName(item) {
  const kind = t(item.kind === 'stock' ? 'stockEntry' : item.kind);
  const detail = item.product || item.customer || item.note;
  return detail ? kind + ' · ' + detail : kind;
}

function transactionValue(item) {
  if (item.kind === 'stock') return '+' + quantity(item.quantity, item.unit);
  return (item.kind === 'expense' ? '−' : '') + money(item.amount);
}

function transactionDescription(item) {
  const parts = [transactionName(item)];
  if (item.kind === 'sale' && item.quantity != null) parts.push(quantity(item.quantity, item.unit));
  if (item.kind === 'credit' && item.product) {
    if (item.quantity != null) parts.push(quantity(item.quantity, item.unit));
    if (item.customer) parts.push(item.customer);
  }
  parts.push(transactionValue(item));
  if (item.kind === 'stock') {
    if (item.cost_price != null) parts.push(t('costPrice') + ' ' + money(item.cost_price));
    if (item.threshold != null) parts.push(t('threshold') + ' ' + quantity(item.threshold, item.unit));
  }
  return parts.join(' · ');
}

function renderChat(keepScroll = false) {
  const log = byId('chat-log');
  const savedScroll = log.scrollTop;
  const messages = conversation.map((message) => {
    const row = node('div', 'chat-message chat-' + message.role);
    row.dataset.role = message.role;
    const bubble = node('div', 'chat-bubble');
    if (message.key) bubble.append(node('p', '', t(message.key)));
    if (message.text) bubble.append(node('p', '', message.text));
    if (message.proposal) {
      bubble.append(node('strong', 'proposal-detail', transactionDescription(message.proposal)));
      if (pending === message) {
        bubble.tabIndex = -1;
        const actions = node('div', 'chat-actions');
        const confirm = node('button', 'button button-primary confirm-button', t('confirm'));
        confirm.type = 'button';
        confirm.disabled = working;
        confirm.addEventListener('click', confirmPending);
        const cancel = node('button', 'button button-secondary cancel-button', t('cancel'));
        cancel.type = 'button';
        cancel.disabled = working;
        cancel.addEventListener('click', cancelPending);
        actions.append(confirm, cancel);
        bubble.append(actions);
      }
    }
    row.append(bubble);
    return row;
  });
  log.replaceChildren(...messages);
  log.scrollTop = keepScroll ? savedScroll : log.scrollHeight;
}

function respond(key, text, proposal) {
  const message = {role: 'assistant', key, text, proposal};
  conversation.push(message);
  renderChat();
  const parts = [key && t(key), text, proposal && transactionDescription(proposal)].filter(Boolean);
  speak(parts.join(' '));
  return message;
}

function setWorking(value) {
  working = value;
  byId('send-button').disabled = value;
  byId('account-button').disabled = value;
  byId('composer-form').setAttribute('aria-busy', String(value));
  document.querySelectorAll('[data-example]').forEach((button) => { button.disabled = value; });
  showMicState();
  renderChat(true);
}

function queryReply(result) {
  const {metrics, products, customers, recommendations} = result.state;
  switch (result.query) {
    case 'sales':
      return sayIn('Today’s sales were ', 'आज की बिक्री ', 'Aaj ki bikri ') + money(metrics.sales) + '.';
    case 'expenses':
      return sayIn('Today’s expenses were ', 'आज का खर्च ', 'Aaj ka kharch ') + money(metrics.expenses) + '.';
    case 'profit':
      return sayIn('Today’s estimated profit was ', 'आज का अनुमानित मुनाफ़ा ', 'Aaj ka andaazaa munafa ') + money(metrics.profit) + '.';
    case 'credit': {
      if (result.customer) {
        const search = result.customer.trim().toLocaleLowerCase();
        const customer = customers.find((entry) => entry.name.toLocaleLowerCase() === search);
        if (customer) return customer.name + ' · ' + t('outstandingCredit') + ' ' + money(customer.balance) + '.';
        return t('noCustomerMatch');
      }
      return t('outstandingCredit') + ' · ' + money(metrics.credit) + '.';
    }
    case 'stock': {
      const low = products.filter((product) => product.stock <= product.threshold);
      if (!low.length) return t(products.length ? 'noLowStock' : 'noStock');
      const details = low.slice(0, 5).map((product) => product.name + ' · ' + quantity(product.stock, product.unit));
      if (low.length > 5) details.push((low.length - 5) + ' ' + t('moreItems'));
      return t('lowStock') + ' · ' + details.join(', ') + '.';
    }
    case 'recommendations':
      return recommendations.length ? recommendations.map(recommendationText).join(' ') : t('noRecommendations');
    default:
      return [
        t('todaySales') + ' ' + money(metrics.sales),
        t('todayExpenses') + ' ' + money(metrics.expenses),
        t('estimatedProfit') + ' ' + money(metrics.profit),
        t('outstandingCredit') + ' ' + money(metrics.credit),
        t('lowStock') + ' ' + metrics.low_stock,
      ].join('. ') + '.';
  }
}

async function sendCommand(text) {
  const command = text.trim();
  if (!command || working) return;
  const input = byId('command-input');
  input.value = '';
  micMessage = '';
  if (!state.user) {
    respond('authRequired');
    showDialog(byId('account-dialog'));
    return;
  }

  const answer = command.toLocaleLowerCase().replace(/[.!?।]+$/u, '').trim();
  if (pending && ['confirm', 'yes confirm', 'confirm karo', 'pakka', 'pakka karein', 'haan', 'हाँ', 'हां', 'पक्का', 'पक्का करें', 'कन्फर्म करो'].includes(answer)) {
    await confirmPending();
    return;
  }
  if (pending && ['cancel', 'no cancel', 'cancel karo', 'radd karo', 'रद्द', 'रद्द करें', 'रद्द करो', 'कैंसल करो'].includes(answer)) {
    cancelPending();
    return;
  }

  dismissPending();
  conversation.push({role: 'user', text: command});
  setWorking(true);
  const waiting = node('div', 'chat-message chat-assistant');
  waiting.dataset.role = 'assistant';
  waiting.append(node('div', 'chat-bubble', t('commandWorking')));
  byId('chat-log').append(waiting);
  waiting.scrollIntoView({block: 'nearest'});
  try {
    const result = await api('interpret', {text: command, language});
    if (result.type === 'transaction') {
      pending = respond('review', '', result.proposal);
      pending.confirmationId = result.confirmation_id;
    } else if (result.type === 'query') {
      updateState(result.state);
      respond(null, queryReply(result));
    }
  } catch (error) {
    respond(null, error.message);
  } finally {
    setWorking(false);
    renderChat();
    if (pending) byId('chat-log').querySelector('[tabindex="-1"]')?.focus({preventScroll: true});
  }
}

async function confirmPending() {
  if (!pending || working) return;
  const proposal = pending;
  setWorking(true);
  try {
    const result = await api('transactions', {confirmation_id: proposal.confirmationId});
    pending = null;
    updateState(result);
    respond('recorded');
    toast(t('recorded'));
  } catch (error) {
    pending = null;
    respond(null, error.message);
  } finally {
    setWorking(false);
    byId('command-input').focus({preventScroll: true});
  }
}

function cancelPending() {
  if (!pending) return;
  dismissPending();
  respond('transactionCanceled');
  byId('command-input').focus({preventScroll: true});
}

function dismissPending() {
  if (!pending) return;
  const confirmationId = pending.confirmationId;
  pending = null;
  api('cancel', {confirmation_id: confirmationId}).catch(() => {});
}

const kindIcons = {sale: 'trend', expense: 'wallet', credit: 'credits', repayment: 'check', stock: 'box'};

function iconFor(name) {
  const namespace = 'http://www.w3.org/2000/svg';
  const icon = document.createElementNS(namespace, 'svg');
  icon.setAttribute('class', 'icon');
  const use = document.createElementNS(namespace, 'use');
  use.setAttribute('href', '#icon-' + name);
  icon.append(use);
  return icon;
}

function activityRow(item, withActions) {
  const row = node('div', 'activity-row');
  const icon = node('span', 'activity-icon');
  icon.append(iconFor(kindIcons[item.kind] || 'coins'));
  icon.dataset.tone = item.kind;
  icon.setAttribute('aria-hidden', 'true');
  const copy = node('div', 'activity-copy');
  const details = [dateText(item.created_at, true)];
  if (item.kind === 'sale' && item.quantity != null) details.push(quantity(item.quantity, item.unit));
  if (item.kind === 'credit' && item.product && item.customer) details.push(item.customer);
  copy.append(node('strong', '', transactionName(item)), node('span', 'activity-meta', details.filter(Boolean).join(' · ')));
  const value = node('strong', 'activity-amount', transactionValue(item));
  value.dataset.tone = item.kind;
  row.append(icon, copy, value);
  if (withActions) {
    const actions = node('div', 'table-actions');
    const edit = node('button', 'button button-secondary', t('edit'));
    edit.type = 'button';
    edit.setAttribute('aria-label', t('editTransaction') + ' · ' + transactionName(item));
    edit.addEventListener('click', () => openEdit(item));
    const undo = node('button', 'button button-secondary', t('undo'));
    undo.type = 'button';
    undo.setAttribute('aria-label', t('undoTransaction') + ' · ' + transactionName(item));
    undo.addEventListener('click', () => openUndo(item));
    actions.append(edit, undo);
    row.append(actions);
  }
  return row;
}

function stockRow(product) {
  const row = node('div', 'stock-row');
  const icon = node('span', 'stock-icon');
  icon.append(iconFor('box'));
  icon.setAttribute('aria-hidden', 'true');
  const badge = product.stock === 0 ? 'outOfStock' : product.stock <= product.threshold ? 'restock' : 'inStock';
  const status = node('span', 'stock-status', t(badge));
  status.dataset.tone = badge === 'inStock' ? 'stock' : 'warning';
  const copy = node('div', 'stock-copy');
  copy.append(node('strong', '', product.name), node('span', 'stock-quantity', quantity(product.stock, product.unit)));
  row.append(icon, copy, status);
  return row;
}

function recommendationText(item) {
  if (item.key === 'restock') {
    return sayIn(
      'Restock ' + item.product + '. Only ' + quantity(item.stock, item.unit) + ' left.',
      item.product + ' का स्टॉक भरें। सिर्फ़ ' + quantity(item.stock, item.unit) + ' बाकी है।',
      item.product + ' ka stock bharein. Sirf ' + quantity(item.stock, item.unit) + ' baaki hai.',
    );
  }
  if (item.key === 'collect_credit') {
    return sayIn(
      item.customer + ' has ' + money(item.amount) + ' outstanding.',
      item.customer + ' का ' + money(item.amount) + ' उधार बाकी है।',
      item.customer + ' ka ' + money(item.amount) + ' udhaar baaki hai.',
    );
  }
  return sayIn(
    'Review today’s expenses of ' + money(item.amount) + '.',
    'आज का ' + money(item.amount) + ' का खर्च देखें।',
    'Aaj ka ' + money(item.amount) + ' kharch dekhein.',
  );
}

function renderList(id, items, render, emptyKey) {
  const region = byId(id);
  if (!region) return;
  region.replaceChildren(...(items.length ? items.map(render) : [empty(emptyKey)]));
}

function renderDashboard() {
  const {metrics, products, transactions, customers, recommendations, user} = state;
  byId('summary-sales').textContent = money(metrics.sales);
  byId('summary-profit').textContent = money(metrics.profit);
  byId('summary-credit').textContent = money(metrics.credit);
  byId('summary-low-stock').textContent = metrics.low_stock ?? 0;
  byId('today-label').textContent = dateText(businessDate(), false);
  const summaryExpenses = byId('summary-expenses');
  if (summaryExpenses) summaryExpenses.textContent = money(metrics.expenses);
  const lowStock = products.filter((product) => product.stock <= product.threshold);
  renderList('recent-activity', transactions.slice(0, 5), (item) => activityRow(item, false), 'noActivity');
  renderList('low-stock-list', lowStock.slice(0, 4), stockRow, products.length ? 'noLowStock' : 'noStock');
  renderList('stock-list', products, stockRow, 'noStock');
  renderList('ledger-list', transactions, (item) => activityRow(item, true), 'noActivity');
  renderList('ledger-balances', customers, (customer) => {
    const row = node('div', 'activity-row');
    const icon = node('span', 'activity-icon', customer.name.slice(0, 1).toUpperCase());
    icon.dataset.tone = 'credit';
    icon.setAttribute('aria-hidden', 'true');
    row.append(icon, node('strong', 'activity-copy', customer.name), node('strong', 'activity-amount', money(customer.balance)));
    return row;
  }, 'noCustomers');
  renderList('report-activity', transactions, (item) => activityRow(item, true), 'noActivity');
  const tiles = [['todaySales', metrics.sales], ['todayExpenses', metrics.expenses], ['estimatedProfit', metrics.profit], ['outstandingCredit', metrics.credit]];
  renderList('report-tiles', tiles, ([key, value]) => {
    const tile = node('div', 'report-tile');
    tile.append(node('span', '', t(key)), node('strong', '', money(value)));
    return tile;
  }, 'noActivity');
  for (const id of ['recommendations-list', 'report-recommendations']) {
    renderList(id, recommendations, (item) => node('p', 'recommendation-row', recommendationText(item)), 'noRecommendations');
  }
  byId('undo-button').disabled = !transactions.length;
  byId('demo-indicator').textContent = user?.demo ? t('demoShop') : user?.name || t('guestName');
  byId('logout-button').hidden = !user;
  byId('demo-button').hidden = Boolean(user);
  const resetDemo = byId('reset-demo-button');
  if (resetDemo) resetDemo.hidden = !user?.demo;
  const name = user?.demo ? t('demoShop') : user?.name || t('account');
  byId('account-label').textContent = name;
  const account = byId('account-button');
  account.setAttribute('aria-label', t('account') + ' · ' + name);
}

function updateState(next) {
  state = next;
  renderDashboard();
  loadAuthMode(authMode);
}

function showDialog(dialog) {
  if (!dialog.open) dialog.showModal();
}

function loadAuthMode(mode) {
  authMode = mode;
  const register = mode === 'register';
  const form = byId('auth-form');
  const signedIn = Boolean(state.user && !state.user.demo);
  form.hidden = signedIn;
  byId('auth-toggle').hidden = signedIn;
  form.elements.name.required = register;
  form.elements.name.disabled = !register;
  form.elements.password.autocomplete = register ? 'new-password' : 'current-password';
  form.elements.password.minLength = register ? 8 : 0;
  byId('auth-name-field').hidden = !register;
  byId('auth-title').textContent = signedIn ? state.user.name : t(register ? 'createAccount' : 'signIn');
  byId('auth-submit').textContent = t(register ? 'createAccount' : 'signIn');
  byId('auth-toggle').textContent = t(register ? 'signInPrompt' : 'authPrompt');
  formError('auth-error');
}

async function changeAccount(path, values, successKey) {
  if (working) return;
  setWorking(true);
  const dialog = byId('account-dialog');
  const controls = [byId('auth-submit'), byId('logout-button'), byId('demo-button'), byId('auth-toggle')];
  controls.forEach((control) => { control.disabled = true; });
  formError('auth-error');
  try {
    const next = await api(path, values);
    preference('dukaan-visited', 'yes');
    pending = null;
    conversation.splice(1);
    if (synthesizer) synthesizer.cancel();
    updateState(next);
    renderChat();
    dialog.close();
    byId('auth-form').reset();
    loadAuthMode('login');
    if (successKey) toast(t(successKey));
  } catch (error) {
    if (byId('auth-form').hidden) toast(error.message, true);
    else formError('auth-error', error.message);
  } finally {
    setWorking(false);
    controls.forEach((control) => { control.disabled = false; });
  }
}

function editField(key, label, value, type = 'text', minimum = 0) {
  const wrapper = node('label', 'field edit-field');
  wrapper.append(node('span', '', t(label)));
  const input = node('input', '');
  input.type = type;
  input.name = key;
  input.value = value ?? '';
  if (type === 'number') {
    input.step = ['amount', 'cost_price'].includes(key) ? '0.01' : '0.001';
    input.min = minimum;
  }
  input.required = ['amount', 'quantity', 'customer'].includes(key);
  if (type === 'text') input.maxLength = key === 'note' ? 160 : 80;
  wrapper.append(input);
  return wrapper;
}

function openEdit(item) {
  editTarget = item;
  const fields = [];
  if (item.product) {
    const product = node('p', 'muted', t('product') + ' · ' + item.product);
    fields.push(product);
  }
  if (item.quantity != null) fields.push(editField('quantity', 'quantity', item.quantity, 'number', 0.001));
  if (item.kind !== 'stock') fields.push(editField('amount', 'amount', item.amount, 'number', 0.01));
  if (['credit', 'repayment'].includes(item.kind)) fields.push(editField('customer', 'customer', item.customer));
  if (item.kind === 'stock') {
    fields.push(editField('cost_price', 'costPrice', item.cost_price, 'number'));
    fields.push(editField('threshold', 'threshold', item.threshold, 'number'));
  }
  fields.push(editField('note', 'note', item.note));
  byId('edit-fields').replaceChildren(...fields);
  formError('edit-error');
  showDialog(byId('edit-dialog'));
}

function openUndo(item) {
  if (!item) return;
  undoTarget = item;
  byId('undo-message').textContent = t('undoQuestion') + ' ' + transactionDescription(item);
  formError('undo-error');
  showDialog(byId('undo-dialog'));
}

function showView(view) {
  const section = byId('view-' + view) || byId('view-home');
  const activeView = section.id.slice('view-'.length);
  document.querySelectorAll('[data-view-panel], #view-home, #view-stock, #view-ledger, #view-reports').forEach((panel) => {
    panel.hidden = panel !== section;
  });
  document.querySelectorAll('[data-view-link]').forEach((link) => {
    const selected = link.dataset.viewLink === activeView;
    link.classList.toggle('is-active', selected);
    if (selected) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
}

function applyLanguage() {
  document.documentElement.lang = language === 'hi' ? 'hi' : language === 'hinglish' ? 'hi-Latn' : 'en';
  byId('locale-select').value = language;
  byId('locale-select').setAttribute('aria-label', t('language'));
  document.querySelectorAll('[data-i18n]').forEach((element) => {
    const key = element.dataset.i18n;
    if (Object.hasOwn(dukaanTranslations.en, key)) element.textContent = t(key);
  });
  document.querySelectorAll('[data-i18n-title]').forEach((element) => {
    const label = t(element.dataset.i18nTitle);
    element.title = label;
    element.setAttribute('aria-label', label);
  });
  byId('command-input').placeholder = t('commandPlaceholder');
  byId('command-input').setAttribute('aria-label', t('commandPlaceholder'));
  byId('send-button').setAttribute('aria-label', t('send'));
  byId('send-button').title = t('send');
  byId('chat-log').setAttribute('aria-label', t('conversation'));
  document.querySelectorAll('.dialog-close').forEach((button) => button.setAttribute('aria-label', t('close')));
  showMicState();
  renderChat(true);
  renderDashboard();
  loadAuthMode(authMode);
}

byId('locale-select').addEventListener('change', (event) => {
  language = event.currentTarget.value;
  preference('dukaan-language', language);
  micMessage = '';
  if (recognition) recognition.abort();
  if (synthesizer) synthesizer.cancel();
  applyLanguage();
});

byId('mic-button').addEventListener('click', beginRecognition);
byId('voice-toggle').addEventListener('click', () => {
  spokenReplies = !spokenReplies;
  preference('dukaan-voice', spokenReplies ? 'on' : 'off');
  if (!spokenReplies) synthesizer.cancel();
  showMicState();
});

byId('composer-form').addEventListener('submit', (event) => {
  event.preventDefault();
  sendCommand(byId('command-input').value);
});
document.querySelectorAll('[data-example]').forEach((button) => {
  button.addEventListener('click', () => {
    const command = dukaanExamples[button.dataset.example]?.[language];
    if (command) sendCommand(command);
  });
});

document.querySelectorAll('[data-dialog-close]').forEach((button) => {
  button.addEventListener('click', () => button.closest('dialog').close());
});
byId('account-button').addEventListener('click', () => showDialog(byId('account-dialog')));
byId('auth-toggle').addEventListener('click', () => loadAuthMode(authMode === 'login' ? 'register' : 'login'));
byId('auth-form').addEventListener('submit', (event) => {
  event.preventDefault();
  changeAccount(authMode, Object.fromEntries(new FormData(event.currentTarget)));
});
byId('logout-button').addEventListener('click', () => changeAccount('logout', {}, 'signedOut'));
byId('demo-button').addEventListener('click', () => changeAccount('demo', {}, 'demoReady'));
byId('reset-demo-button')?.addEventListener('click', () => {
  byId('account-dialog').close();
  formError('reset-demo-error');
  showDialog(byId('reset-demo-dialog'));
});
byId('reset-demo-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (working) return;
  const submit = event.currentTarget.querySelector('[type=submit]');
  submit.disabled = true;
  setWorking(true);
  formError('reset-demo-error');
  try {
    const next = await api('demo/reset', {confirm: true});
    pending = null;
    conversation.splice(1);
    if (synthesizer) synthesizer.cancel();
    updateState(next);
    byId('reset-demo-dialog').close();
    toast(t('demoReset'));
  } catch (error) {
    formError('reset-demo-error', error.message);
  } finally {
    setWorking(false);
    submit.disabled = false;
  }
});
byId('undo-button').addEventListener('click', () => openUndo(state.transactions[0]));

byId('edit-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!editTarget) return;
  const form = event.currentTarget;
  const submit = byId('edit-submit');
  if (submit.disabled) return;
  const changes = {confirm: true};
  for (const [key, value] of new FormData(form)) {
    if (['amount', 'quantity', 'cost_price', 'threshold'].includes(key)) {
      if (value !== '') changes[key] = Number(value);
    } else {
      changes[key] = value.trim();
    }
  }
  submit.disabled = true;
  formError('edit-error');
  try {
    updateState(await api('transactions/' + editTarget.id + '/edit', changes));
    byId('edit-dialog').close();
    toast(t('edited'));
  } catch (error) {
    formError('edit-error', error.message);
  } finally {
    submit.disabled = false;
  }
});

byId('undo-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!undoTarget) return;
  const submit = event.currentTarget.querySelector('[type=submit]');
  if (submit.disabled) return;
  submit.disabled = true;
  formError('undo-error');
  try {
    updateState(await api('transactions/' + undoTarget.id + '/undo', {confirm: true}));
    byId('undo-dialog').close();
    toast(t('undone'));
  } catch (error) {
    formError('undo-error', error.message);
  } finally {
    submit.disabled = false;
  }
});

document.querySelectorAll('[data-view-link]').forEach((link) => {
  link.addEventListener('click', (event) => {
    event.preventDefault();
    const view = link.dataset.viewLink;
    const hash = '#' + view;
    if (window.location.hash !== hash) history.pushState(null, '', hash);
    showView(view);
    window.scrollTo(0, 0);
  });
});
window.addEventListener('popstate', () => showView(window.location.hash.slice(1) || 'home'));
showView(window.location.hash.slice(1) || 'home');
applyLanguage();

async function start() {
  setWorking(true);
  try {
    let next = await api('state');
    if (!next.user && !preference('dukaan-visited')) {
      next = await api('demo', {});
      preference('dukaan-visited', 'yes');
    }
    updateState(next);
  } catch (error) {
    toast(error.message, true);
  } finally {
    setWorking(false);
  }
}

start();
