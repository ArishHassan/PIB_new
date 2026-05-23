const IORedis = require("ioredis");
const {
  JobType,
  SourceRegistry,
  QueueRouter,
  JobFactory,
  JobEventPublisher,
  BullMqQueuePublisher,
  defaultRetryOptions,
} = require("./job_contract");

const redisUrl = process.env.REDIS_URL || "redis://localhost:6379";

function readStdinJson() {
  return new Promise((resolve, reject) => {
    let raw = "";
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => {
      raw += chunk;
    });
    process.stdin.on("error", reject);
    process.stdin.on("end", () => {
      try {
        resolve(raw.trim() ? JSON.parse(raw) : {});
      } catch (error) {
        reject(new Error(`Invalid JSON input: ${error.message}`));
      }
    });
  });
}

async function main() {
  const request = await readStdinJson();
  const sourceId = String(request.sourceId || "pib").toLowerCase();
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

  try {
    const source = sourceRegistry.get(sourceId);
    const prid = request.prid ? String(request.prid).trim() : "";
    const action = request.action || (prid || request.url ? "fetch" : "discover");
    const defaultUrl =
      prid && source.releaseUrlTemplate
        ? source.releaseUrlTemplate.replace("{prid}", encodeURIComponent(prid))
        : source.discoveryUrl || source.baseUrl;
    const envelope = jobFactory.create({
      jobType: JobType.SCRAPE,
      sourceId,
      scrapeConfiguration: request.scrapeConfiguration,
      sessionId: request.sessionId,
      headers: request.headers,
      cookies: request.cookies,
      scrapeDetails: {
        url: request.url || defaultUrl,
        method: request.method || "GET",
        params: {
          action,
          prid,
          jobKey: request.jobKey || prid || action,
          autoParse: request.autoParse !== false,
          autoIngest: request.autoIngest === true,
          ...(request.params || {}),
        },
        selectors: request.selectors,
        attachmentRules: request.attachmentRules,
      },
    });
    await publisher.publish(envelope);
    console.log(JSON.stringify({ ok: true, queued: envelope }));
  } finally {
    await publisher.close();
    await connection.quit();
  }
}

main().catch((error) => {
  console.error(error);
  console.log(JSON.stringify({ ok: false, error: error.message }));
  process.exit(1);
});
