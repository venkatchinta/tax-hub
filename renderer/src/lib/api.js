// All requests go to the local Python sidecar. Nothing leaves this machine.

let cachedBase = null;
let cachedToken = null;

async function baseUrl() {
  if (cachedBase) return cachedBase;
  const port = window.taxhub ? await window.taxhub.getPort() : 8756;
  cachedBase = `http://127.0.0.1:${port}`;
  return cachedBase;
}

async function sessionToken() {
  if (cachedToken !== null) return cachedToken;
  cachedToken = window.taxhub?.getToken ? await window.taxhub.getToken() : '';
  return cachedToken || '';
}

async function tokenizedUrl(path) {
  const base = await baseUrl();
  const tok = await sessionToken();
  if (!tok) return `${base}${path}`;
  const sep = path.includes('?') ? '&' : '?';
  return `${base}${path}${sep}token=${encodeURIComponent(tok)}`;
}

async function request(path, options = {}) {
  const [base, tok] = await Promise.all([baseUrl(), sessionToken()]);
  const isForm = options.body instanceof FormData;
  const headers = {
    ...(isForm ? {} : { 'Content-Type': 'application/json' }),
    ...(tok ? { Authorization: `Bearer ${tok}` } : {}),
    ...(options.headers || {}),
  };
  const res = await fetch(`${base}${path}`, {
    ...options,
    headers,
  });
  if (res.status === 423) {
    window.dispatchEvent(new CustomEvent('taxhub:locked'));
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail || detail;
    } catch (_) { /* non-JSON error body */ }
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  health: () => request('/health'),
  years: () => request('/years'),

  getProfile: (year) => request(`/years/${year}/profile`),
  saveProfile: (year, profile) =>
    request(`/years/${year}/profile`, { method: 'PUT', body: JSON.stringify({ profile }) }),

  dashboard: (year) => request(`/years/${year}/dashboard`),
  checklist: (year) => request(`/years/${year}/checklist`),

  documents: (year) => request(`/years/${year}/documents`),
  document: (id) => request(`/documents/${id}`),
  docTypes: () => request('/doc-types'),
  searchDocuments: (year, q) =>
    request(`/years/${year}/documents/search?q=${encodeURIComponent(q)}`),

  async uploadDocument(year, file, password = null) {
    const form = new FormData();
    form.append('file', file);
    if (password) form.append('password', password);
    return request(`/years/${year}/documents`, { method: 'POST', body: form });
  },

  saveFields: (id, payload) =>
    request(`/documents/${id}/fields`, { method: 'PUT', body: JSON.stringify(payload) }),
  reextract: (id, password = null) =>
    request(`/documents/${id}/reextract`, {
      method: 'POST',
      ...(password ? { body: JSON.stringify({ password }) } : {}),
    }),
  deleteDocument: (id) => request(`/documents/${id}`, { method: 'DELETE' }),
  reindex: (year) => request(`/embeddings/reindex${year ? `?year=${year}` : ''}`, { method: 'POST' }),

  // ---- Milestone 2: rental expenses ----

  categories: () => request('/categories'),
  properties: (year) => request(`/years/${year}/properties`),

  async previewExpenseCsv(year, file) {
    const form = new FormData();
    form.append('file', file);
    return request(`/years/${year}/expenses/preview`, { method: 'POST', body: form });
  },

  async importExpenseCsv(year, file, { propertyId, expensesArePositive } = {}) {
    const form = new FormData();
    form.append('file', file);
    const params = new URLSearchParams();
    if (propertyId != null) params.set('property_id', propertyId);
    if (expensesArePositive != null) params.set('expenses_are_positive', expensesArePositive);
    return request(`/years/${year}/expenses/import?${params}`, { method: 'POST', body: form });
  },

  categorize: (year) => request(`/years/${year}/expenses/categorize`, { method: 'POST' }),

  transactions: (year, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v !== null && v !== undefined && v !== '') params.set(k, v);
    });
    return request(`/years/${year}/transactions?${params}`);
  },

  addTransaction: (year, body) =>
    request(`/years/${year}/transactions`, { method: 'POST', body: JSON.stringify(body) }),

  verifyTransaction: (id, body) =>
    request(`/transactions/${id}/verify`, { method: 'PUT', body: JSON.stringify(body) }),

  verifyBulk: (ids, category, subLabel) =>
    request('/transactions/verify-bulk', {
      method: 'PUT',
      body: JSON.stringify({ ids, category, sub_label: subLabel ?? null }),
    }),

  similarTransactions: (id) => request(`/transactions/${id}/similar`),

  rules: (year) => request(`/years/${year}/rules`),
  createRule: (year, body) =>
    request(`/years/${year}/rules`, { method: 'POST', body: JSON.stringify(body) }),
  deleteRule: (id) => request(`/rules/${id}`, { method: 'DELETE' }),

  async uploadReceipt(year, file, propertyId) {
    const form = new FormData();
    form.append('file', file);
    const params = new URLSearchParams();
    if (propertyId != null) params.set('property_id', propertyId);
    return request(`/years/${year}/receipts?${params}`, { method: 'POST', body: form });
  },

  receipts: (year, unlinkedOnly = false) =>
    request(`/years/${year}/receipts?unlinked_only=${unlinkedOnly}`),
  receiptMatches: (id) => request(`/receipts/${id}/matches`),
  linkReceipt: (id, transactionId) =>
    request(`/receipts/${id}/link`, {
      method: 'PUT',
      body: JSON.stringify({ transaction_id: transactionId }),
    }),
  deleteReceipt: (id) => request(`/receipts/${id}`, { method: 'DELETE' }),

  scheduleE: (year, propertyId) =>
    request(`/years/${year}/schedule-e${propertyId != null ? `?property_id=${propertyId}` : ''}`),
  capitalImprovements: (year, propertyId) =>
    request(`/years/${year}/capital-improvements${propertyId != null ? `?property_id=${propertyId}` : ''}`),

  async receiptUrl(id) {
    return tokenizedUrl(`/receipts/${id}/file`);
  },

  // ---- Milestone 3: crypto ----

  cryptoAccounts: (year) => request(`/years/${year}/crypto/accounts`),
  createCryptoAccount: (year, label) =>
    request(`/years/${year}/crypto/accounts`, {
      method: 'POST',
      body: JSON.stringify({ label }),
    }),

  async cryptoPreview(year, file) {
    const form = new FormData();
    form.append('file', file);
    return request(`/years/${year}/crypto/preview`, { method: 'POST', body: form });
  },

  async cryptoImport(year, file, accountId, fmt) {
    const form = new FormData();
    form.append('file', file);
    const params = new URLSearchParams();
    if (accountId != null) params.set('account_id', accountId);
    if (fmt) params.set('fmt', fmt);
    return request(`/years/${year}/crypto/import?${params}`, { method: 'POST', body: form });
  },

  cryptoTransactions: (year, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v !== null && v !== undefined && v !== '') params.set(k, v);
    });
    return request(`/years/${year}/crypto/transactions?${params}`);
  },

  updateCryptoTransaction: (id, body) =>
    request(`/crypto/transactions/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  verifyCryptoTransaction: (id) =>
    request(`/crypto/transactions/${id}/verify`, { method: 'PUT' }),
  verifyCryptoBulk: (ids) =>
    request('/crypto/transactions/verify-bulk', { method: 'PUT', body: JSON.stringify({ ids }) }),

  unmatchedTransfers: (year) => request(`/years/${year}/crypto/unmatched-transfers`),
  matchTransfers: (year) => request(`/years/${year}/crypto/match-transfers`, { method: 'POST' }),
  linkTransfer: (outId, inId) =>
    request('/crypto/transfers/link', {
      method: 'POST',
      body: JSON.stringify({ out_id: outId, in_id: inId }),
    }),

  cryptoRecompute: (year, method = 'fifo') =>
    request(`/years/${year}/crypto/recompute?method=${method}`, { method: 'POST' }),
  cryptoSummary: (year) => request(`/years/${year}/crypto/summary`),
  cryptoDisposals: (year, term) =>
    request(`/years/${year}/crypto/disposals${term ? `?term=${term}` : ''}`),
  disposalDetail: (id) => request(`/crypto/disposals/${id}`),

  previewForm8949: (year) => request(`/years/${year}/crypto/form-8949/preview`),
  generateForm8949: (year) =>
    request(`/years/${year}/crypto/form-8949`, { method: 'POST' }),

  // ---- Milestone 4: issues and readiness ----

  evaluateIssues: (year) => request(`/years/${year}/issues/evaluate`, { method: 'POST' }),

  issues: (year, filters = {}) => {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v !== null && v !== undefined && v !== '') params.set(k, v);
    });
    return request(`/years/${year}/issues?${params}`);
  },

  readiness: (year) => request(`/years/${year}/readiness`),
  dismissIssue: (id, reason) =>
    request(`/issues/${id}/dismiss`, { method: 'PUT', body: JSON.stringify({ reason }) }),
  reopenIssue: (id) => request(`/issues/${id}/reopen`, { method: 'PUT' }),
  entityIssues: (type, id) => request(`/entities/${type}/${id}/issues`),
  takeSnapshot: (year) => request(`/years/${year}/snapshot`, { method: 'POST' }),

  // ---- Milestone 5: the return package ----

  packagePreview: (year) => request(`/years/${year}/package/preview`),
  buildPackage: (year, exportAnyway = false) =>
    request(`/years/${year}/package?export_anyway=${exportAnyway}`, { method: 'POST' }),
  packages: (year) => request(`/years/${year}/packages`),

  // ---- Track B: carryforwards & rental depreciation ----

  carryforwards: (year) => request(`/years/${year}/carryforwards`),
  saveCarryforward: (year, body) =>
    request(`/years/${year}/carryforwards`, { method: 'POST', body: JSON.stringify(body) }),
  deleteCarryforward: (id) => request(`/carryforwards/${id}`, { method: 'DELETE' }),
  rolloverCarryforwards: (year) =>
    request(`/years/${year}/carryforwards/rollover`, { method: 'POST' }),

  depreciation: (year, propertyId) =>
    request(`/years/${year}/depreciation${propertyId != null ? `?property_id=${propertyId}` : ''}`),
  addDepreciationAsset: (year, body) =>
    request(`/years/${year}/depreciation`, { method: 'POST', body: JSON.stringify(body) }),
  deleteDepreciationAsset: (id) => request(`/depreciation/${id}`, { method: 'DELETE' }),
  rolloverDepreciation: (year) =>
    request(`/years/${year}/depreciation/rollover`, { method: 'POST' }),

  // ---- Track E / Settings: pluggable LLM connector settings ----

  llmSettings: () => request('/settings/llm'),
  saveLlmSettings: (body) =>
    request('/settings/llm', { method: 'PUT', body: JSON.stringify(body) }),
  testLlmSettings: (body) =>
    request('/settings/llm/test', { method: 'POST', body: JSON.stringify(body) }),
  clearLlmApiKey: (provider) =>
    request(`/settings/llm/api-key/${encodeURIComponent(provider)}`, { method: 'DELETE' }),

  // ---- Security & Encrypted Vault Lock ----

  authStatus: () => request('/auth/status'),
  authSetup: (body) =>
    request('/auth/setup', { method: 'POST', body: JSON.stringify(body) }),
  authUnlock: (body) =>
    request('/auth/unlock', { method: 'POST', body: JSON.stringify(body) }),
  authLock: () => request('/auth/lock', { method: 'POST' }),
  authUpdateSettings: (body) =>
    request('/auth/settings', { method: 'PUT', body: JSON.stringify(body) }),

  // ---- Multi-country tax rules, YTD snapshots & Forecast ----

  taxCountries: (year) => request(`/tax-rules/countries${year ? `?year=${year}` : ''}`),
  ytdSnapshots: (year, country) =>
    request(`/years/${year}/ytd-snapshots${country ? `?country=${encodeURIComponent(country)}` : ''}`),
  saveYtdSnapshot: (year, body) =>
    request(`/years/${year}/ytd-snapshots`, { method: 'POST', body: JSON.stringify(body) }),
  deleteYtdSnapshot: (id) => request(`/ytd-snapshots/${id}`, { method: 'DELETE' }),
  async importYtdCsv(year, file, { sourceLabel, month, countryCode } = {}) {
    const form = new FormData();
    form.append('file', file);
    if (sourceLabel) form.append('source_label', sourceLabel);
    if (month) form.append('month', month);
    if (countryCode) form.append('country_code', countryCode);
    return request(`/years/${year}/ytd-snapshots/import-csv`, { method: 'POST', body: form });
  },
  syncYtdDocs: (year) => request(`/years/${year}/ytd-snapshots/sync-docs`, { method: 'POST' }),
  estimatedPayments: (year, country) =>
    request(`/years/${year}/estimated-payments${country ? `?country=${encodeURIComponent(country)}` : ''}`),
  addEstimatedPayment: (year, body) =>
    request(`/years/${year}/estimated-payments`, { method: 'POST', body: JSON.stringify(body) }),
  deleteEstimatedPayment: (id) => request(`/estimated-payments/${id}`, { method: 'DELETE' }),
  forecast: (year, { country, annualize = true } = {}) => {
    const params = new URLSearchParams();
    if (country) params.set('country', country);
    params.set('annualize', annualize ? 'true' : 'false');
    return request(`/years/${year}/forecast?${params}`);
  },

  // ---- MCP Connectors & Curated Marketplace ----

  mcpCatalog: () => request('/mcp/catalog'),
  mcpConnectors: () => request('/mcp/connectors'),
  saveMcpConnector: (body) =>
    request('/mcp/connectors', { method: 'POST', body: JSON.stringify(body) }),
  deleteMcpConnector: (id) =>
    request(`/mcp/connectors/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  testMcpConnector: (id) =>
    request(`/mcp/connectors/${encodeURIComponent(id)}/test`, { method: 'POST' }),
  previewMcpYtd: (id, body) =>
    request(`/mcp/connectors/${encodeURIComponent(id)}/preview-ytd`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  commitMcpYtd: (year, snapshot) =>
    request(`/years/${year}/mcp/import-ytd`, {
      method: 'POST',
      body: JSON.stringify({ snapshot }),
    }),

  async packageFileUrl(packageId, filename) {
    return tokenizedUrl(`/packages/${packageId}/files/${encodeURIComponent(filename)}`);
  },

  async fileUrl(id) {
    return tokenizedUrl(`/documents/${id}/file`);
  },
};
