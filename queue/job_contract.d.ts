export enum JobType {
  SCRAPE = "scrape",
  PARSE = "parse",
  INGEST = "ingest",
}

export enum JobStatus {
  QUEUED = "queued",
  ACTIVE = "active",
  COMPLETED = "completed",
  FAILED = "failed",
}

export type ScrapeSource = {
  sourceId: "pib" | "nse" | "rbi" | string;
  name: string;
  baseUrl: string;
  discoveryUrl?: string;
  releaseUrlTemplate?: string;
  enabled: boolean;
  scraperId: string;
  parserId?: string;
};

export type ScrapeConfiguration = {
  timeoutSeconds: number;
  retries: number;
  userAgent: string;
  headers?: Record<string, string>;
  cookies?: Record<string, string>;
  concurrency: number;
  schedule?: { enabled: boolean; intervalSeconds: number };
};

export type ScrapeDetails = {
  url: string;
  method: "GET" | "POST";
  params?: Record<string, unknown>;
  selectors?: Record<string, string>;
  attachmentRules?: { includePdf: boolean };
};

export type ScrapeJobData = {
  scrapeSource: ScrapeSource;
  scrapeConfiguration: ScrapeConfiguration;
  scrapeDetails: ScrapeDetails;
  sessionId?: string;
  headers?: Record<string, string>;
  cookies?: Record<string, string>;
};

export type QueueJobEnvelope = {
  jobId: string;
  jobType: JobType;
  sourceId: string;
  scraperId: string;
  queueName: string;
  pushedAtQueue: string;
  traceId: string;
  data: ScrapeJobData;
};
