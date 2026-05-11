const chatHistory = document.getElementById('chatHistory');
const queryInput = document.getElementById('queryInput');
const sendBtn = document.getElementById('sendBtn');
const dropzone = document.getElementById('dropzone');
const fileInput = document.getElementById('fileInput');
const uploadStatus = document.getElementById('uploadStatus');
const rbiSearchInput = document.getElementById('rbiSearchInput');
const rbiSearchBtn = document.getElementById('rbiSearchBtn');
const rbiLatestBtn = document.getElementById('rbiLatestBtn');
const rbiReleaseList = document.getElementById('rbiReleaseList');
const rbiQueueBtn = document.getElementById('rbiQueueBtn');
const topRefreshBtn = document.getElementById('topRefreshBtn');
const topDateInput = document.getElementById('topDateInput');
const keywordAlertInput = document.getElementById('keywordAlertInput');
const keywordAlertBtn = document.getElementById('keywordAlertBtn');
const keywordAlertList = document.getElementById('keywordAlertList');
const topReleaseList = document.getElementById('topReleaseList');
const topQueueBtn = document.getElementById('topQueueBtn');
const clearSourcesBtn = document.getElementById('clearSourcesBtn');
const activeSources = document.getElementById('activeSources');
const topScopeChip = document.getElementById('topScopeChip');
const chatScopeLabel = document.getElementById('chatScopeLabel');
const urlInput = document.getElementById('urlInput');
const urlBtn = document.getElementById('urlBtn');

let historyData = [];
let rbiReleases = [];
let topReleases = [];
let selectedSearchIds = new Set();
let selectedTopIds = new Set();
let scopedSources = [];
let alertAudioContext = null;
let alertAudioReady = false;
let pendingReleaseBeep = false;
let releaseAlertBaselineReady = false;
let knownReleaseAlertIds = new Set();
let keywordAlertBaselineReady = false;
let knownKeywordMatchIds = new Set();

function releaseKey(release) {
    return release.id || release.pdf_url || release.source_name;
}

function releaseAlertKey(release) {
    return release.id || release.pdf_url || release.source_name || release.title;
}

function setStatus(message, color = '#607085') {
    uploadStatus.textContent = message;
    uploadStatus.style.color = color;
}

function responseErrorMessage(data, fallback) {
    if (data?.error) return data.error;
    if (typeof data?.detail === 'string') return data.detail;
    if (Array.isArray(data?.detail)) {
        return data.detail.map((item) => item.msg || item.message || String(item)).join('; ');
    }
    return fallback;
}

function getAlertAudioContext() {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return null;
    if (!alertAudioContext) alertAudioContext = new AudioContextClass();
    return alertAudioContext;
}

async function unlockAlertAudio() {
    const context = getAlertAudioContext();
    if (!context) return;

    if (context.state === 'suspended') {
        try {
            await context.resume();
        } catch (e) {
            return;
        }
    }

    alertAudioReady = context.state === 'running';
    if (alertAudioReady && pendingReleaseBeep) {
        pendingReleaseBeep = false;
        playReleaseBeep();
    }
}

function playReleaseBeep() {
    const context = getAlertAudioContext();
    if (!context || context.state !== 'running') {
        pendingReleaseBeep = true;
        return;
    }

    const now = context.currentTime;
    const pulses = [
        { start: 0, high: 1320, low: 980 },
        { start: 0.34, high: 1320, low: 980 },
        { start: 0.68, high: 1320, low: 980 }
    ];

    pulses.forEach((pulse) => {
        const start = now + pulse.start;
        const oscillator = context.createOscillator();
        const gain = context.createGain();

        oscillator.type = 'square';
        oscillator.frequency.setValueAtTime(pulse.high, start);
        oscillator.frequency.setValueAtTime(pulse.low, start + 0.14);
        gain.gain.setValueAtTime(0.0001, start);
        gain.gain.exponentialRampToValueAtTime(0.55, start + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.3);

        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(start);
        oscillator.stop(start + 0.32);
    });
}

function updateReleaseAlertIds(releases, allowBeep = false) {
    const ids = releases.map(releaseAlertKey).filter(Boolean);

    if (!releaseAlertBaselineReady) {
        knownReleaseAlertIds = new Set(ids);
        releaseAlertBaselineReady = true;
        return;
    }

    const newIds = ids.filter((id) => !knownReleaseAlertIds.has(id));
    ids.forEach((id) => knownReleaseAlertIds.add(id));

    if (allowBeep && newIds.length) {
        playReleaseBeep();
    }
}

async function checkReleaseWatcherAlerts() {
    try {
        const res = await fetch('/api/rbi-press-releases/status');
        if (!res.ok) return;

        const status = await res.json();
        const newIds = Array.isArray(status.latest_new_ids) ? status.latest_new_ids : [];
        const unseenIds = newIds.filter((id) => id && !knownReleaseAlertIds.has(id));
        unseenIds.forEach((id) => knownReleaseAlertIds.add(id));

        if (releaseAlertBaselineReady && unseenIds.length) {
            playReleaseBeep();
        }
    } catch (e) {
        // Alert polling is best-effort; release loading still handles visible updates.
    }
}

function keywordMatchKey(match) {
    return `${match.id || match.pdf_url || match.title}:${match.keyword}:${match.location}`;
}

function parseKeywordAlerts() {
    return keywordAlertInput.value
        .split(/[,\n]/)
        .map((item) => item.trim())
        .filter(Boolean);
}

function renderKeywordAlerts(matches = []) {
    keywordAlertList.innerHTML = '';

    if (!matches.length) return;

    matches.slice(0, 3).forEach((match) => {
        const item = document.createElement('div');
        item.className = 'keyword-alert-item';

        const title = document.createElement('div');
        title.className = 'keyword-alert-title';
        title.textContent = match.title || 'RBI press release';

        const meta = document.createElement('div');
        meta.className = 'keyword-alert-meta';
        const location = match.location === 'pdf' ? 'PDF text' : 'heading';
        meta.textContent = `${match.keyword} found in ${location}${match.published_date ? ' | ' + match.published_date : ''}`;

        item.appendChild(title);
        item.appendChild(meta);
        keywordAlertList.appendChild(item);
    });
}

function handleKeywordAlertStatus(status, allowBeep = false) {
    const matches = Array.isArray(status.matches) ? status.matches : [];
    const keywords = Array.isArray(status.keywords) ? status.keywords : [];

    if (document.activeElement !== keywordAlertInput) {
        keywordAlertInput.value = keywords.join(', ');
    }

    renderKeywordAlerts(matches);

    const matchIds = matches.map(keywordMatchKey).filter(Boolean);
    if (!keywordAlertBaselineReady) {
        knownKeywordMatchIds = new Set(matchIds);
        keywordAlertBaselineReady = true;
        return;
    }

    const newMatches = matches.filter((match) => !knownKeywordMatchIds.has(keywordMatchKey(match)));
    matchIds.forEach((id) => knownKeywordMatchIds.add(id));

    if (allowBeep && newMatches.length) {
        playReleaseBeep();
        const first = newMatches[0];
        const location = first.location === 'pdf' ? 'PDF text' : 'heading';
        setStatus(`Keyword alert: "${first.keyword}" found in ${location}.`, '#147d52');
    }
}

async function loadKeywordAlertStatus() {
    try {
        const res = await fetch('/api/rbi-press-releases/alerts');
        if (!res.ok) return;
        handleKeywordAlertStatus(await res.json(), true);
    } catch (e) {
        // Keyword alert polling is best-effort.
    }
}

async function saveKeywordAlerts() {
    const keywords = parseKeywordAlerts();
    keywordAlertBtn.disabled = true;
    setStatus(keywords.length ? 'Saving keyword alerts...' : 'Clearing keyword alerts...', '#607085');

    try {
        const res = await fetch('/api/rbi-press-releases/alerts', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ keywords })
        });
        const data = await res.json();

        if (!res.ok) {
            setStatus(`Failed to save keyword alerts: ${responseErrorMessage(data, 'Request failed')}`, '#b42318');
            return;
        }

        knownKeywordMatchIds = new Set();
        keywordAlertBaselineReady = true;
        handleKeywordAlertStatus(data, true);
        setStatus(
            keywords.length ? `Watching ${keywords.length} keyword alert${keywords.length === 1 ? '' : 's'}.` : 'Keyword alerts cleared.',
            '#147d52'
        );
    } catch (e) {
        setStatus('Failed to save keyword alerts.', '#b42318');
    } finally {
        keywordAlertBtn.disabled = false;
    }
}

function addMessage(text, sender) {
    const msgDiv = document.createElement('div');
    msgDiv.className = `message ${sender}`;

    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;

    msgDiv.appendChild(bubble);
    chatHistory.appendChild(msgDiv);
    chatHistory.scrollTop = chatHistory.scrollHeight;
}

function addTypingIndicator() {
    const msgDiv = document.createElement('div');
    msgDiv.className = 'message bot typing';
    msgDiv.id = 'typingIndicator';

    const indicator = document.createElement('div');
    indicator.className = 'typing-indicator';
    for (let i = 0; i < 3; i++) {
        const dot = document.createElement('div');
        dot.className = 'typing-dot';
        indicator.appendChild(dot);
    }

    msgDiv.appendChild(indicator);
    chatHistory.appendChild(msgDiv);
    chatHistory.scrollTop = chatHistory.scrollHeight;
}

function removeTypingIndicator() {
    const indicator = document.getElementById('typingIndicator');
    if (indicator) indicator.remove();
}

function renderReleaseList(container, releases, selectedIds, onToggle, emptyText) {
    container.innerHTML = '';

    if (!releases.length) {
        const empty = document.createElement('div');
        empty.className = 'release-empty';
        empty.textContent = emptyText;
        container.appendChild(empty);
        return;
    }

    releases.forEach((release, index) => {
        const key = releaseKey(release);
        const row = document.createElement('label');
        row.className = 'release-item';

        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = selectedIds.has(key);
        checkbox.addEventListener('change', () => onToggle(key, checkbox.checked));

        const meta = document.createElement('div');
        meta.className = 'release-meta';

        const title = document.createElement('div');
        title.className = 'release-title';
        title.textContent = release.title;

        const details = document.createElement('div');
        details.className = 'release-date';
        const date = release.published_date || 'Date not shown';
        details.textContent = `${index + 1}. ${date}${release.size ? ' | ' + release.size : ''}`;

        meta.appendChild(title);
        meta.appendChild(details);
        row.appendChild(checkbox);
        row.appendChild(meta);
        container.appendChild(row);
    });
}

function updateQueueButtons() {
    rbiQueueBtn.disabled = selectedSearchIds.size === 0;
    topQueueBtn.disabled = selectedTopIds.size === 0;
}

function renderSearchReleases() {
    renderReleaseList(
        rbiReleaseList,
        rbiReleases,
        selectedSearchIds,
        (key, checked) => {
            if (checked) selectedSearchIds.add(key);
            else selectedSearchIds.delete(key);
            updateQueueButtons();
        },
        'Search or load latest releases.'
    );
    updateQueueButtons();
}

function renderTopReleases() {
    renderReleaseList(
        topReleaseList,
        topReleases,
        selectedTopIds,
        (key, checked) => {
            if (checked) selectedTopIds.add(key);
            else selectedTopIds.delete(key);
            updateQueueButtons();
        },
        'Latest releases will appear here.'
    );
    updateQueueButtons();
}

function renderActiveSources() {
    activeSources.innerHTML = '';

    if (!scopedSources.length) {
        activeSources.textContent = 'Chat scope: all indexed documents';
        topScopeChip.textContent = 'All indexed documents';
        chatScopeLabel.textContent = 'Using all indexed documents';
        clearSourcesBtn.disabled = true;
        return;
    }

    topScopeChip.textContent = `${scopedSources.length} selected source${scopedSources.length === 1 ? '' : 's'}`;
    chatScopeLabel.textContent = `Using ${scopedSources.length} selected RBI release${scopedSources.length === 1 ? '' : 's'}`;

    const label = document.createElement('div');
    label.className = 'scope-label';
    label.textContent = 'Selected sources';
    activeSources.appendChild(label);

    scopedSources.slice(0, 5).forEach((source) => {
        const pill = document.createElement('div');
        pill.className = 'source-pill';
        pill.textContent = source;
        activeSources.appendChild(pill);
    });

    if (scopedSources.length > 5) {
        const more = document.createElement('div');
        more.className = 'source-more';
        more.textContent = `+ ${scopedSources.length - 5} more`;
        activeSources.appendChild(more);
    }

    clearSourcesBtn.disabled = false;
}

async function loadRbiReleases(search = '', limit = 60, date = '', refresh = false, silent = false) {
    if (!silent) setStatus('Loading RBI press releases...', '#607085');

    try {
        const url = new URL('/api/rbi-press-releases', window.location.origin);
        if (limit !== null) url.searchParams.set('limit', String(limit));
        if (search) url.searchParams.set('search', search);
        if (date) url.searchParams.set('date', date);
        if (refresh) url.searchParams.set('refresh', 'true');

        const res = await fetch(url);
        const data = await res.json();

        if (!res.ok) {
            if (!silent) setStatus(`Failed to load RBI releases: ${responseErrorMessage(data, 'Request failed')}`, '#b42318');
            return [];
        }

        if (!silent) setStatus(`Loaded ${data.releases.length} RBI release(s).`, '#147d52');
        return data.releases || [];
    } catch (e) {
        if (!silent) setStatus('Failed to reach RBI release service. Open the app through the local server.', '#b42318');
        return [];
    }
}

async function loadSearchResults(search = '') {
    rbiReleaseList.innerHTML = '';
    rbiReleases = await loadRbiReleases(search, 60);
    selectedSearchIds = new Set();
    renderSearchReleases();
}

async function loadDailyReleases(options = {}) {
    const { preserveSelection = false, refresh = false, silent = false } = options;
    if (!silent) topReleaseList.innerHTML = '';
    const date = topDateInput.value || 'latest';
    const nextReleases = await loadRbiReleases('', null, date, refresh, silent);
    if (silent && !nextReleases.length && topReleases.length) return;

    topReleases = nextReleases;
    if (!topDateInput.value && topReleases[0]?.published_date_iso) {
        topDateInput.value = topReleases[0].published_date_iso;
    }
    if (preserveSelection) {
        const availableIds = new Set(topReleases.map(releaseKey));
        selectedTopIds = new Set([...selectedTopIds].filter((key) => availableIds.has(key)));
    } else {
        selectedTopIds = new Set();
    }
    updateReleaseAlertIds(topReleases, silent);
    renderTopReleases();
}

async function queueReleases(releases) {
    if (!releases.length) return;

    setStatus('Queueing selected RBI releases...', '#607085');

    try {
        const res = await fetch('/api/rbi-press-releases/queue', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ releases })
        });
        const data = await res.json();

        if (!res.ok) {
            setStatus(`Failed to queue releases: ${responseErrorMessage(data, 'Request failed')}`, '#b42318');
            return;
        }

        scopedSources = data.sources || [];
        historyData = [];
        renderActiveSources();
        setStatus(`${data.message} Chat is scoped after indexing completes.`, '#147d52');
    } catch (e) {
        setStatus('Failed to queue selected RBI releases.', '#b42318');
    }
}

async function handleSend() {
    const query = queryInput.value.trim();
    if (!query) return;

    queryInput.value = '';
    queryInput.style.height = 'auto';

    addMessage(query, 'user');
    addTypingIndicator();

    try {
        const response = await fetch('/api/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ query, history: historyData, sources: scopedSources })
        });

        const data = await response.json();
        removeTypingIndicator();

        if (response.ok) {
            addMessage(data.answer, 'bot');
            historyData.push({ role: 'user', content: query });
            historyData.push({ role: 'assistant', content: data.answer });
        } else {
            addMessage(`Error: ${data.error}`, 'bot');
        }
    } catch (e) {
        removeTypingIndicator();
        addMessage('Network error. Open the app through the local server.', 'bot');
    }
}

async function handleFiles(files) {
    for (const file of files) {
        if (!file.name.toLowerCase().endsWith('.pdf') && !file.name.toLowerCase().endsWith('.json')) {
            setStatus('Only PDF and JSON files are allowed.', '#b42318');
            continue;
        }

        setStatus(`Uploading ${file.name}...`, '#607085');

        const formData = new FormData();
        formData.append('file', file);

        try {
            const res = await fetch('/api/upload', {
                method: 'POST',
                body: formData
            });
            const data = await res.json();

            if (res.ok) setStatus(`${file.name} queued.`, '#147d52');
            else setStatus(data.error, '#b42318');
        } catch (e) {
            setStatus('Upload failed.', '#b42318');
        }
    }
}

queryInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        handleSend();
    }
});

queryInput.addEventListener('input', function() {
    this.style.height = 'auto';
    this.style.height = `${this.scrollHeight}px`;
});

sendBtn.addEventListener('click', handleSend);

dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropzone.classList.add('dragover');
});

dropzone.addEventListener('dragleave', () => {
    dropzone.classList.remove('dragover');
});

dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropzone.classList.remove('dragover');
    if (e.dataTransfer.files.length > 0) handleFiles(e.dataTransfer.files);
});

fileInput.addEventListener('change', () => {
    if (fileInput.files.length > 0) handleFiles(fileInput.files);
});

urlBtn.addEventListener('click', async () => {
    const url = urlInput.value.trim();
    if (!url) return;

    if (!url.startsWith('http')) {
        setStatus('Enter a valid http or https URL.', '#b42318');
        return;
    }

    setStatus('Queueing URL...', '#607085');

    try {
        const res = await fetch('/api/upload-url', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url })
        });
        const data = await res.json();

        if (res.ok) {
            setStatus('URL queued for ingestion.', '#147d52');
            urlInput.value = '';
        } else {
            setStatus(data.error, '#b42318');
        }
    } catch (e) {
        setStatus('Failed to submit URL.', '#b42318');
    }
});

rbiLatestBtn.addEventListener('click', () => loadSearchResults());
rbiSearchBtn.addEventListener('click', () => loadSearchResults(rbiSearchInput.value.trim()));
rbiSearchInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
        e.preventDefault();
        loadSearchResults(rbiSearchInput.value.trim());
    }
});

rbiQueueBtn.addEventListener('click', () => {
    const selected = rbiReleases.filter((release) => selectedSearchIds.has(releaseKey(release)));
    queueReleases(selected);
});

topRefreshBtn.addEventListener('click', () => loadDailyReleases({ refresh: true }));
topDateInput.addEventListener('change', loadDailyReleases);
keywordAlertBtn.addEventListener('click', saveKeywordAlerts);
keywordAlertInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
        e.preventDefault();
        saveKeywordAlerts();
    }
});
topQueueBtn.addEventListener('click', () => {
    const selected = topReleases.filter((release) => selectedTopIds.has(releaseKey(release)));
    queueReleases(selected);
});

clearSourcesBtn.addEventListener('click', () => {
    scopedSources = [];
    historyData = [];
    renderActiveSources();
    setStatus('Chat scope reset to all indexed documents.', '#607085');
});

document.addEventListener('pointerdown', unlockAlertAudio);
document.addEventListener('keydown', unlockAlertAudio);

renderSearchReleases();
renderTopReleases();
renderActiveSources();
loadDailyReleases();
loadKeywordAlertStatus();
setInterval(() => loadDailyReleases({ preserveSelection: true, silent: true }), 5000);
setInterval(checkReleaseWatcherAlerts, 2000);
setInterval(loadKeywordAlertStatus, 2000);
