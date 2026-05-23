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

function parseArgs(argv) {
  const jobs = [];
  for (const arg of argv) {
    const [prid, attachmentCountValue = "0"] = arg.split(":");
    const attachmentCount = Number(attachmentCountValue);
    if (!/^\d+$/.test(prid) || !Number.isInteger(attachmentCount) || attachmentCount < 0) {
      throw new Error(`Invalid ingest job argument: ${arg}`);
    }
    jobs.push({ prid, attachmentCount });
  }
  return jobs;
}

async function main() {
  const jobs = parseArgs(process.argv.slice(2));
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
  const queued = [];

  try {
    for (const job of jobs) {
      const releaseEnvelope = jobFactory.create({
        jobType: JobType.INGEST,
        sourceId: "pib",
        scrapeDetails: {
          url: `pib://release/${job.prid}`,
          method: "GET",
          params: {
            action: "ingest-release",
            prid: job.prid,
            jobKey: job.prid,
          },
        },
      });
      await publisher.publish(releaseEnvelope);
      queued.push({ prid: job.prid, jobId: releaseEnvelope.jobId, type: "release" });

      for (let index = 0; index < job.attachmentCount; index += 1) {
        const attachmentEnvelope = jobFactory.create({
          jobType: JobType.INGEST,
          sourceId: "pib",
          scrapeDetails: {
            url: `pib://release/${job.prid}/attachment/${index}`,
            method: "GET",
            params: {
              action: "ingest-attachment",
              prid: job.prid,
              index,
              jobKey: `${job.prid}:attachment:${index}`,
            },
          },
        });
        await publisher.publish(attachmentEnvelope);
        queued.push({
          prid: job.prid,
          jobId: attachmentEnvelope.jobId,
          type: "attachment",
          index,
        });
      }
    }
    console.log(JSON.stringify({ ok: true, queued }));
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
