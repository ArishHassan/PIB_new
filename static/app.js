const chatHistory = document.getElementById('chatHistory');
const queryInput = document.getElementById('queryInput');
const sendBtn = document.getElementById('sendBtn');
const healthBtn = document.getElementById('healthBtn');
const healthChip = document.getElementById('healthChip');
const sourceList = document.getElementById('sourceList');
const refreshReleasesBtn = document.getElementById('refreshReleasesBtn');
const ingestSelectedBtn = document.getElementById('ingestSelectedBtn');
const ingestStatus = document.getElementById('ingestStatus');
const latestReleaseList = document.getElementById('latestReleaseList');
const selectedReleasePrids = new Set();
let jobEventSource = null;

function addMessage(text, sender) {
    const msg = document.createElement('div');
    msg.className = `message ${sender}`;
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;
    msg.appendChild(bubble);
    chatHistory.appendChild(msg);
    chatHistory.scrollTop = chatHistory.scrollHeight;
}

function renderSources(sources) {
    sourceList.innerHTML = '';
    if (!sources.length) {
        sourceList.textContent = 'No PIB sources returned.';
        return;
    }

    const label = document.createElement('div');
    label.className = 'scope-label';
    label.textContent = 'Sources';
    sourceList.appendChild(label);

    sources.forEach((source) => {
        const item = document.createElement('a');
        item.className = 'source-pill';
        item.href = source.url;
        item.target = '_blank';
        item.rel = 'noopener noreferrer';
        item.textContent = `${source.prid}: ${source.headline}`;
        sourceList.appendChild(item);
    });
}

async function askQuestion() {
    const question = queryInput.value.trim();
    if (!question) return;

    queryInput.value = '';
    queryInput.style.height = 'auto';
    sendBtn.disabled = true;
    addMessage(question, 'user');
    addMessage('Thinking...', 'bot');

    try {
        const response = await fetch('/ask', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ question })
        });
        const data = await response.json();
        chatHistory.lastElementChild.remove();

        if (!response.ok) {
            addMessage(data.error || 'Request failed.', 'bot');
            renderSources([]);
            return;
        }

        addMessage(data.answer, 'bot');
        renderSources(data.sources || []);
    } catch (error) {
        chatHistory.lastElementChild.remove();
        addMessage('Network error. Start the FastAPI server and try again.', 'bot');
    } finally {
        sendBtn.disabled = false;
    }
}

async function loadHealth() {
    try {
        const response = await fetch('/health');
        const data = await response.json();
        const redis = data.redis && data.redis.ok ? 'Redis ok' : 'Redis offline';
        const releases = data.metadata ? data.metadata.releases : 0;
        healthChip.textContent = `${redis} | ${releases} releases`;
    } catch (error) {
        healthChip.textContent = 'Health unavailable';
    }
}

function formatReleaseDate(value) {
    if (!value) return 'Date unavailable';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString(undefined, {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
    });
}

function renderLatestReleases(releases) {
    latestReleaseList.innerHTML = '';
    selectedReleasePrids.forEach((prid) => {
        const release = releases.find((item) => item.prid === prid);
        if (!release || release.ingested_at) selectedReleasePrids.delete(prid);
    });
    updateIngestButton();

    if (!releases.length) {
        const empty = document.createElement('div');
        empty.className = 'release-empty';
        empty.textContent = 'No releases discovered yet. Start the BullMQ worker to fetch PIB releases.';
        latestReleaseList.appendChild(empty);
        return;
    }

    releases.forEach((release) => {
        const item = document.createElement('div');
        item.className = 'latest-release-item';

        const checkbox = document.createElement('input');
        checkbox.className = 'release-select';
        checkbox.type = 'checkbox';
        checkbox.value = release.prid;
        checkbox.checked = selectedReleasePrids.has(release.prid);
        checkbox.disabled = Boolean(release.ingested_at);
        checkbox.setAttribute('aria-label', `Select PRID ${release.prid} for ingestion`);
        checkbox.addEventListener('change', () => {
            if (checkbox.checked) {
                selectedReleasePrids.add(release.prid);
            } else {
                selectedReleasePrids.delete(release.prid);
            }
            updateIngestButton();
        });

        const content = document.createElement('div');
        content.className = 'latest-release-content';

        const title = document.createElement('a');
        title.className = 'latest-release-title';
        title.href = release.url;
        title.target = '_blank';
        title.rel = 'noopener noreferrer';
        title.textContent = release.headline || `PIB release ${release.prid}`;

        const meta = document.createElement('div');
        meta.className = 'latest-release-meta';
        const status = release.ingested_at ? 'Ingested' : 'Fetched';
        const attachments = release.attachment_count ? ` | ${release.attachment_count} attachment${release.attachment_count === 1 ? '' : 's'}` : '';
        meta.textContent = `PRID ${release.prid} | ${status} | ${formatReleaseDate(release.fetched_at)}${attachments}`;

        content.appendChild(title);
        content.appendChild(meta);
        item.appendChild(checkbox);
        item.appendChild(content);
        latestReleaseList.appendChild(item);
    });
}

function updateIngestButton() {
    if (!ingestSelectedBtn) return;
    const count = selectedReleasePrids.size;
    ingestSelectedBtn.disabled = count === 0;
    ingestSelectedBtn.textContent = count ? `Ingest ${count}` : 'Ingest';
}

async function ingestSelectedReleases() {
    const prids = Array.from(selectedReleasePrids);
    if (!prids.length) return;

    ingestSelectedBtn.disabled = true;
    ingestSelectedBtn.textContent = 'Queueing...';
    ingestStatus.textContent = '';

    try {
        const response = await fetch('/releases/ingest', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ prids })
        });
        const data = await response.json();
        if (!response.ok) {
            ingestStatus.textContent = data.error || 'Failed to queue ingestion.';
            return;
        }
        selectedReleasePrids.clear();
        const count = data.selected ? data.selected.length : prids.length;
        ingestStatus.textContent = `Queued ${count} release${count === 1 ? '' : 's'} for ingestion.`;
        await loadLatestReleases();
        await loadHealth();
    } catch (error) {
        ingestStatus.textContent = 'Failed to queue ingestion.';
    } finally {
        updateIngestButton();
    }
}

async function loadLatestReleases() {
    if (refreshReleasesBtn) refreshReleasesBtn.disabled = true;
    try {
        const response = await fetch('/releases/latest?limit=50');
        const data = await response.json();
        renderLatestReleases(data.releases || []);
    } catch (error) {
        latestReleaseList.innerHTML = '';
        const item = document.createElement('div');
        item.className = 'release-empty';
        item.textContent = 'Failed to load latest releases.';
        latestReleaseList.appendChild(item);
    } finally {
        if (refreshReleasesBtn) refreshReleasesBtn.disabled = false;
    }
}

function describeJobEvent(event) {
    const source = (event.sourceId || 'source').toUpperCase();
    const type = event.jobType || 'job';
    const status = event.status || 'updated';
    const result = event.payload && event.payload.result ? event.payload.result : {};
    const prid = result.prid || (event.payload && event.payload.prid);
    const suffix = prid ? ` PRID ${prid}` : '';
    return `${source} ${type}${suffix}: ${status}`;
}

function connectJobEvents() {
    if (!window.EventSource || jobEventSource) return;
    jobEventSource = new EventSource('/events/jobs');
    jobEventSource.addEventListener('job', (message) => {
        try {
            const event = JSON.parse(message.data);
            if (ingestStatus) ingestStatus.textContent = describeJobEvent(event);
            if (event.status === 'completed' || event.status === 'failed') {
                loadHealth();
                loadLatestReleases();
            }
        } catch (error) {
            if (ingestStatus) ingestStatus.textContent = 'Received an unreadable job event.';
        }
    });
    jobEventSource.onerror = () => {
        if (ingestStatus && !ingestStatus.textContent) {
            ingestStatus.textContent = 'Job event stream reconnecting...';
        }
    };
}

queryInput.addEventListener('input', function() {
    this.style.height = 'auto';
    this.style.height = `${this.scrollHeight}px`;
});

queryInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        askQuestion();
    }
});

sendBtn.addEventListener('click', askQuestion);
healthBtn.addEventListener('click', loadHealth);
refreshReleasesBtn.addEventListener('click', loadLatestReleases);
ingestSelectedBtn.addEventListener('click', ingestSelectedReleases);

loadHealth();
loadLatestReleases();
connectJobEvents();
setInterval(loadLatestReleases, 30000);
