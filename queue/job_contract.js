const crypto = require("crypto");
const { Queue } = require("bullmq");

const JobType = Object.freeze({
  SCRAPE: "scrape",
  PARSE: "parse",
  INGEST: "ingest",
});

const JobStatus = Object.freeze({
  QUEUED: "queued",
  ACTIVE: "active",
  COMPLETED: "completed",
  FAILED: "failed",
});

const defaultRetryOptions = Object.freeze({
  attempts: 5,
  backoff: { type: "exponential", delay: 5000 },
  removeOnComplete: 500,
  removeOnFail: 1000,
});

const defaultSources = Object.freeze({
  pib: Object.freeze({
    sourceId: "pib",
    name: "Press Information Bureau",
    baseUrl: "https://pib.gov.in",
    discoveryUrl: process.env.PIB_ALL_RELEASES_URL || "https://www.pib.gov.in/allRel.aspx?reg=3&lang=1",
    releaseUrlTemplate:
      process.env.PIB_RELEASE_URL_TEMPLATE || "https://pib.gov.in/PressReleasePage.aspx?PRID={prid}",
    enabled: true,
    scraperId: "pib-release-scraper",
    parserId: "pib-release-parser",
  }),
  nse: Object.freeze({
    sourceId: "nse",
    name: "National Stock Exchange",
    baseUrl: "https://www.nseindia.com",
    discoveryUrl: "https://www.nseindia.com/resources/exchange-communication-circulars",
    enabled: false,
    scraperId: "nse-scraper",
    parserId: "nse-parser",
  }),
  rbi: Object.freeze({
    sourceId: "rbi",
    name: "Reserve Bank of India",
    baseUrl: "https://www.rbi.org.in",
    discoveryUrl: "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx",
    enabled: false,
    scraperId: "rbi-scraper",
    parserId: "rbi-parser",
  }),
});

function nowIso() {
  return new Date().toISOString();
}

function shortHash(value) {
  return crypto.createHash("sha1").update(String(value)).digest("hex").slice(0, 12);
}

function randomTraceId() {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${crypto.randomBytes(8).toString("hex")}`;
}

function sanitizeSegment(value) {
  return String(value || "")
    .trim()
    .replace(/[^a-zA-Z0-9_.:-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 120);
}

function bullSafeId(value) {
  return String(value || "").replace(/:/g, "-");
}

function bullQueueName(logicalQueueName) {
  return bullSafeId(logicalQueueName);
}

function stableKeyFromDetails(scrapeDetails) {
  const details = scrapeDetails || {};
  const params = details.params || {};
  if (params.jobKey) return sanitizeSegment(params.jobKey);
  if (params.prid) return sanitizeSegment(params.prid);
  if (params.id) return sanitizeSegment(params.id);
  if (params.action) return sanitizeSegment(params.action);
  if (details.url) return shortHash(details.url);
  return shortHash(JSON.stringify(details));
}

function defaultScrapeConfiguration(overrides = {}) {
  return {
    timeoutSeconds: Number(process.env.REQUEST_TIMEOUT_SECONDS || "30"),
    retries: Number(process.env.REQUEST_RETRIES || "3"),
    userAgent: process.env.USER_AGENT || "Mozilla/5.0 PIB-RAG/1.0",
    headers: {},
    cookies: {},
    concurrency: 1,
    ...overrides,
  };
}

class SourceRegistry {
  constructor(sources = defaultSources) {
    this.sources = new Map(Object.entries(sources));
  }

  get(sourceId) {
    const source = this.sources.get(String(sourceId || "").toLowerCase());
    if (!source) {
      throw new Error(`Unknown scrape source: ${sourceId}`);
    }
    return { ...source };
  }

  list({ includeDisabled = true } = {}) {
    return Array.from(this.sources.values())
      .filter((source) => includeDisabled || source.enabled)
      .map((source) => ({ ...source }));
  }

  enabledSourceIds() {
    return this.list({ includeDisabled: false }).map((source) => source.sourceId);
  }
}

class QueueRouter {
  constructor({
    scrapePrefix = process.env.SCRAPE_QUEUE_PREFIX || "scrape",
    parsePrefix = process.env.PARSE_QUEUE_PREFIX || "parse",
    ingestPrefix = process.env.INGEST_QUEUE_PREFIX || "ingest",
  } = {}) {
    this.prefixes = {
      [JobType.SCRAPE]: scrapePrefix,
      [JobType.PARSE]: parsePrefix,
      [JobType.INGEST]: ingestPrefix,
    };
  }

  queueName(jobType, sourceId) {
    const prefix = this.prefixes[jobType];
    if (!prefix) {
      throw new Error(`Unknown job type: ${jobType}`);
    }
    return `${prefix}:${String(sourceId || "").toLowerCase()}`;
  }

  queueNamesForSource(sourceId) {
    return Object.values(JobType).map((jobType) => this.queueName(jobType, sourceId));
  }
}

class JobFactory {
  constructor({ sourceRegistry = new SourceRegistry(), queueRouter = new QueueRouter() } = {}) {
    this.sourceRegistry = sourceRegistry;
    this.queueRouter = queueRouter;
  }

  create({
    jobType,
    sourceId,
    scraperId,
    scrapeSource,
    scrapeConfiguration,
    scrapeDetails,
    sessionId,
    headers,
    cookies,
    traceId,
    jobId,
    pushedAtQueue,
  }) {
    const source = scrapeSource || this.sourceRegistry.get(sourceId);
    const resolvedJobType = String(jobType || "").toLowerCase();
    const queueName = this.queueRouter.queueName(resolvedJobType, source.sourceId);
    const details = {
      method: "GET",
      ...(scrapeDetails || {}),
    };
    const stableKey = stableKeyFromDetails(details);

    return {
      jobId: jobId || `${resolvedJobType}:${source.sourceId}:${stableKey}`,
      jobType: resolvedJobType,
      sourceId: source.sourceId,
      scraperId: scraperId || source.scraperId,
      queueName,
      pushedAtQueue: pushedAtQueue || nowIso(),
      traceId: traceId || randomTraceId(),
      data: {
        scrapeSource: source,
        scrapeConfiguration: defaultScrapeConfiguration(scrapeConfiguration),
        scrapeDetails: details,
        sessionId,
        headers: headers || {},
        cookies: cookies || {},
      },
    };
  }

  createDiscoverJob(sourceId, options = {}) {
    const source = this.sourceRegistry.get(sourceId);
    return this.create({
      jobType: JobType.SCRAPE,
      sourceId,
      traceId: options.traceId,
      jobId: options.jobId,
      scrapeDetails: {
        url: source.discoveryUrl || source.baseUrl,
        method: "GET",
        params: {
          action: "discover",
          jobKey: "discover",
          autoParse: true,
          autoIngest: options.autoIngest === true,
        },
      },
      scrapeConfiguration: options.scrapeConfiguration,
    });
  }

  createNextJob(previousEnvelope, jobType, detailPatch = {}) {
    const previousDetails = previousEnvelope.data.scrapeDetails || {};
    const previousParams = previousDetails.params || {};
    return this.create({
      jobType,
      sourceId: previousEnvelope.sourceId,
      scraperId: previousEnvelope.scraperId,
      traceId: previousEnvelope.traceId,
      scrapeSource: previousEnvelope.data.scrapeSource,
      scrapeConfiguration: previousEnvelope.data.scrapeConfiguration,
      sessionId: previousEnvelope.data.sessionId,
      headers: previousEnvelope.data.headers,
      cookies: previousEnvelope.data.cookies,
      scrapeDetails: {
        ...previousDetails,
        ...detailPatch,
        params: {
          ...previousParams,
          ...(detailPatch.params || {}),
        },
      },
    });
  }
}

function assertEnvelope(envelope) {
  if (!envelope || typeof envelope !== "object") {
    throw new Error("Queue job envelope is required");
  }
  for (const key of ["jobId", "jobType", "sourceId", "queueName", "traceId", "data"]) {
    if (!envelope[key]) {
      throw new Error(`Queue job envelope is missing ${key}`);
    }
  }
  if (!Object.values(JobType).includes(envelope.jobType)) {
    throw new Error(`Unsupported job type: ${envelope.jobType}`);
  }
  return envelope;
}

class JobEventPublisher {
  constructor({ connection, channel = process.env.JOB_EVENTS_CHANNEL || "scraper:job-events" }) {
    this.connection = connection;
    this.channel = channel;
  }

  async publish(status, envelope, payload = {}) {
    if (!this.connection || !envelope) return;
    const event = {
      status,
      jobId: envelope.jobId,
      jobType: envelope.jobType,
      sourceId: envelope.sourceId,
      queueName: envelope.queueName,
      traceId: envelope.traceId,
      emittedAt: nowIso(),
      payload,
    };
    await this.connection.publish(this.channel, JSON.stringify(event));
  }
}

class BullMqQueuePublisher {
  constructor({
    connection,
    retryOptions = defaultRetryOptions,
    eventPublisher,
  }) {
    this.connection = connection;
    this.retryOptions = retryOptions;
    this.eventPublisher = eventPublisher;
    this.queues = new Map();
  }

  queue(queueName) {
    const safeQueueName = bullQueueName(queueName);
    if (!this.queues.has(safeQueueName)) {
      this.queues.set(safeQueueName, new Queue(safeQueueName, { connection: this.connection }));
    }
    return this.queues.get(safeQueueName);
  }

  async publish(envelope, { jobName, options } = {}) {
    assertEnvelope(envelope);
    const queue = this.queue(envelope.queueName);
    await queue.add(jobName || envelope.jobType, envelope, {
      ...this.retryOptions,
      ...(options || {}),
      jobId: bullSafeId(envelope.jobId),
    });
    if (this.eventPublisher) {
      await this.eventPublisher.publish(JobStatus.QUEUED, envelope);
    }
    return envelope;
  }

  async close() {
    for (const queue of this.queues.values()) {
      await queue.close();
    }
  }
}

module.exports = {
  JobType,
  JobStatus,
  SourceRegistry,
  QueueRouter,
  JobFactory,
  JobEventPublisher,
  BullMqQueuePublisher,
  assertEnvelope,
  defaultRetryOptions,
  defaultScrapeConfiguration,
  bullQueueName,
  bullSafeId,
};
