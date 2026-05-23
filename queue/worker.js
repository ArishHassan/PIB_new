const { Worker } = require("bullmq");
const IORedis = require("ioredis");
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const {
  JobType,
  JobStatus,
  SourceRegistry,
  QueueRouter,
  JobFactory,
  JobEventPublisher,
  BullMqQueuePublisher,
  defaultRetryOptions,
  bullQueueName,
  bullSafeId,
} = require("./job_contract");

const redisUrl = process.env.REDIS_URL || "redis://localhost:6379";
const pythonBin = process.env.PYTHON_BIN || "python3";
const workerModule = process.env.SCRAPER_CLI_MODULE || "rbi_rag.workers.scraper_cli";
const pythonPath = [path.join(process.cwd(), "src"), process.env.PYTHONPATH]
  .filter(Boolean)
  .join(path.delimiter);
const schedulerConfigPath = path.join(process.cwd(), "scheduler.config.json");
const defaultPollIntervalSeconds = 300;

const connection = new IORedis(redisUrl, { maxRetriesPerRequest: null });
const sourceRegistry = new SourceRegistry();
const queueRouter = new QueueRouter();
const jobFactory = new JobFactory({ sourceRegistry, queueRouter });
const eventPublisher = new JobEventPublisher({ connection });
const publisher = new BullMqQueuePublisher({
  connection,
  retryOptions: defaultRetryOptions,
  eventPublisher,
});

const sourceIds = (process.env.SOURCE_IDS || sourceRegistry.enabledSourceIds().join(","))
  .split(",")
  .map((sourceId) => sourceId.trim().toLowerCase())
  .filter((sourceId) => sourceId !== "none")
  .filter(Boolean);
const workers = [];

function envPollIntervalSeconds() {
  const envValue = Number(process.env.RSS_POLL_INTERVAL_MS);
  if (Number.isFinite(envValue) && envValue > 0) {
    return envValue / 1000;
  }
  return defaultPollIntervalSeconds;
}

function loadSchedulerConfig() {
  const fallbackIntervalSeconds = envPollIntervalSeconds();
  const fallback = {
    enabled: true,
    pollIntervalSeconds: fallbackIntervalSeconds,
    runImmediatelyOnStart: true,
  };

  if (!fs.existsSync(schedulerConfigPath)) {
    console.warn(
      `Scheduler config not found at ${schedulerConfigPath}; using ${fallbackIntervalSeconds} seconds.`
    );
    return fallback;
  }

  try {
    const rawConfig = JSON.parse(fs.readFileSync(schedulerConfigPath, "utf8"));
    const enabled = rawConfig.enabled !== false;
    const runImmediatelyOnStart = rawConfig.runImmediatelyOnStart !== false;
    const pollIntervalSeconds = Number(rawConfig.pollIntervalSeconds);
    if (!Number.isFinite(pollIntervalSeconds) || pollIntervalSeconds <= 0) {
      console.warn(
        "Invalid scheduler.config.json pollIntervalSeconds; using 300 seconds."
      );
      return {
        enabled,
        pollIntervalSeconds: defaultPollIntervalSeconds,
        runImmediatelyOnStart,
      };
    }

    return {
      enabled,
      pollIntervalSeconds,
      runImmediatelyOnStart,
    };
  } catch (error) {
    console.warn(
      `Failed to read scheduler.config.json (${error.message}); using 300 seconds.`
    );
    return { ...fallback, pollIntervalSeconds: defaultPollIntervalSeconds };
  }
}

function runPython(args) {
  return new Promise((resolve, reject) => {
    const child = spawn(pythonBin, ["-m", workerModule, ...args], {
      cwd: process.cwd(),
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1", PYTHONPATH: pythonPath },
      stdio: ["ignore", "pipe", "pipe"],
    });

    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (data) => {
      stdout += data.toString();
    });
    child.stderr.on("data", (data) => {
      stderr += data.toString();
      process.stderr.write(data);
    });

    child.on("error", reject);
    child.on("close", (code) => {
      const lines = stdout.trim().split(/\r?\n/).filter(Boolean);
      const lastLine = lines[lines.length - 1] || "{}";
      let payload;
      try {
        payload = JSON.parse(lastLine);
      } catch (error) {
        reject(new Error(`Invalid JSON from Python command: ${lastLine}`));
        return;
      }

      if (code !== 0 || payload.ok === false) {
        reject(new Error(payload.error || `Python command failed (${code}): ${stderr || stdout}`));
        return;
      }
      resolve(payload);
    });
  });
}

function boolParam(value) {
  return value === true || value === "true" || value === "1" || value === 1;
}

function envelopeParams(envelope) {
  return (envelope.data.scrapeDetails && envelope.data.scrapeDetails.params) || {};
}

function requiredPrid(envelope) {
  const params = envelopeParams(envelope);
  const prid = String(params.prid || "").trim();
  if (!prid) {
    throw new Error(`${envelope.jobType}:${envelope.sourceId} job requires params.prid`);
  }
  return prid;
}

function releaseUrl(source, prid) {
  if (source.releaseUrlTemplate) {
    return source.releaseUrlTemplate.replace("{prid}", encodeURIComponent(prid));
  }
  return source.baseUrl;
}

async function handleScrapeJob(job) {
  const envelope = job.data;
  const params = envelopeParams(envelope);
  if (envelope.sourceId !== "pib") {
    throw new Error(`${envelope.sourceId} scrape worker is registered but not implemented`);
  }

  if (params.action === "discover") {
    const result = await runPython(["discover", "--source-id", envelope.sourceId]);
    const items = result.items || [];
    let queued = 0;
    for (const item of items) {
      const prid = String(item.prid || "").trim();
      if (!prid) continue;
      const source = sourceRegistry.get(envelope.sourceId);
      const scrapeEnvelope = jobFactory.create({
        jobType: JobType.SCRAPE,
        sourceId: envelope.sourceId,
        traceId: envelope.traceId,
        scrapeDetails: {
          url: item.link || releaseUrl(source, prid),
          method: "GET",
          params: {
            action: "fetch",
            prid,
            jobKey: prid,
            autoParse: true,
            autoIngest: boolParam(params.autoIngest),
          },
        },
      });
      await publisher.publish(scrapeEnvelope);
      queued += 1;
    }
    return { ...result, queued_scrape_jobs: queued };
  }

  const prid = requiredPrid(envelope);
  const result = await runPython([
    "scrape",
    "--source-id",
    envelope.sourceId,
    "--prid",
    prid,
  ]);

  if (params.autoParse !== false && params.autoParse !== "false") {
    const parseEnvelope = jobFactory.createNextJob(envelope, JobType.PARSE, {
      params: {
        action: "parse-release",
        jobKey: prid,
      },
    });
    await publisher.publish(parseEnvelope);
    return { ...result, next_job_id: parseEnvelope.jobId };
  }

  return result;
}

async function handleParseJob(job) {
  const envelope = job.data;
  const params = envelopeParams(envelope);
  if (envelope.sourceId !== "pib") {
    throw new Error(`${envelope.sourceId} parse worker is registered but not implemented`);
  }

  const prid = requiredPrid(envelope);
  const result = await runPython([
    "parse",
    "--source-id",
    envelope.sourceId,
    "--prid",
    prid,
  ]);

  if (!boolParam(params.autoIngest)) {
    return { ...result, next_step: "manual_ingest" };
  }

  const ingestEnvelope = jobFactory.createNextJob(envelope, JobType.INGEST, {
    params: {
      action: "ingest-release",
      jobKey: prid,
    },
  });
  await publisher.publish(ingestEnvelope);

  const attachments = result.attachments || [];
  for (let index = 0; index < attachments.length; index += 1) {
    const attachmentEnvelope = jobFactory.createNextJob(envelope, JobType.INGEST, {
      params: {
        action: "ingest-attachment",
        prid,
        index,
        jobKey: `${prid}:attachment:${index}`,
      },
    });
    await publisher.publish(attachmentEnvelope);
  }

  return {
    ...result,
    queued_ingest_jobs: attachments.length + 1,
  };
}

async function handleIngestJob(job) {
  const envelope = job.data;
  const params = envelopeParams(envelope);
  if (envelope.sourceId !== "pib") {
    throw new Error(`${envelope.sourceId} ingest worker is registered but not implemented`);
  }

  const prid = requiredPrid(envelope);
  const args = [
    "ingest",
    "--source-id",
    envelope.sourceId,
    "--prid",
    prid,
  ];
  if (params.action === "ingest-attachment" || params.index !== undefined) {
    args.push("--attachment-index", String(params.index));
  }
  return runPython(args);
}

function concurrencyFor(jobType) {
  if (jobType === JobType.SCRAPE) {
    return Number(process.env.SCRAPE_CONCURRENCY || process.env.FETCH_CONCURRENCY || "4");
  }
  if (jobType === JobType.PARSE) {
    return Number(process.env.PARSE_CONCURRENCY || "2");
  }
  return Number(process.env.INGEST_CONCURRENCY || "2");
}

function bindWorkerEvents(worker) {
  worker.on("active", (job) => {
    eventPublisher
      .publish(JobStatus.ACTIVE, job.data, { bull_job_id: job.id })
      .catch((error) => console.error("Failed to publish active event:", error));
  });
  worker.on("completed", (job, result) => {
    eventPublisher
      .publish(JobStatus.COMPLETED, job.data, { bull_job_id: job.id, result })
      .catch((error) => console.error("Failed to publish completed event:", error));
  });
  worker.on("failed", (job, err) => {
    const envelope = job && job.data;
    console.error(`${worker.name} job failed ${job && job.id}:`, err);
    if (!envelope) return;
    eventPublisher
      .publish(JobStatus.FAILED, envelope, {
        bull_job_id: job.id,
        error: err.message,
      })
      .catch((error) => console.error("Failed to publish failed event:", error));
  });
}

function createWorkers() {
  for (const sourceId of sourceIds) {
    const handlers = {
      [JobType.SCRAPE]: handleScrapeJob,
      [JobType.PARSE]: handleParseJob,
      [JobType.INGEST]: handleIngestJob,
    };

    for (const [jobType, handler] of Object.entries(handlers)) {
      const queueName = queueRouter.queueName(jobType, sourceId);
      const worker = new Worker(bullQueueName(queueName), handler, {
        connection,
        concurrency: concurrencyFor(jobType),
      });
      bindWorkerEvents(worker);
      workers.push(worker);
    }
  }
}

async function clearExistingPollSchedule() {
  const queue = publisher.queue(queueRouter.queueName(JobType.SCRAPE, "pib"));
  const repeatableJobs = await queue.getRepeatableJobs();
  const stalePollSchedules = repeatableJobs.filter(
    (job) =>
      job.name === JobType.SCRAPE &&
      (job.id === bullSafeId("scrape:pib:discover") || job.id === "poll-rss")
  );
  for (const job of stalePollSchedules) {
    await queue.removeRepeatableByKey(job.key);
  }
}

async function start() {
  const schedulerConfig = loadSchedulerConfig();
  const pollIntervalMs = Math.round(schedulerConfig.pollIntervalSeconds * 1000);

  await runPython(["init-db"]);
  createWorkers();
  await clearExistingPollSchedule();

  if (schedulerConfig.enabled && sourceIds.includes("pib")) {
    await publisher.publish(jobFactory.createDiscoverJob("pib", {
      jobId: "scrape:pib:discover",
    }), {
      options: { repeat: { every: pollIntervalMs } },
    });
    console.log(
      `PIB scraper scheduler enabled on scrape-pib every ${schedulerConfig.pollIntervalSeconds} seconds.`
    );
  } else {
    console.log("PIB scraper scheduler disabled by scheduler.config.json or SOURCE_IDS.");
  }

  if (schedulerConfig.runImmediatelyOnStart && sourceIds.includes("pib")) {
    await publisher.publish(jobFactory.createDiscoverJob("pib", {
      jobId: `scrape:pib:discover:now:${Date.now()}`,
    }));
    console.log("Queued immediate PIB source discovery.");
  }

  const queueNames = sourceIds.flatMap((sourceId) =>
    queueRouter.queueNamesForSource(sourceId).map(bullQueueName)
  );
  console.log(
    queueNames.length
      ? `BullMQ source workers running: ${queueNames.join(", ")}`
      : "BullMQ source workers running: none"
  );
}

async function shutdown() {
  console.log("Stopping BullMQ source workers...");
  await Promise.all(workers.map((worker) => worker.close()));
  await publisher.close();
  await connection.quit();
  process.exit(0);
}

process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

start().catch((error) => {
  console.error(error);
  process.exit(1);
});
