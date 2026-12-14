CREATE TABLE "ai_jobs" (
    "id" UUID NOT NULL,
    "post_id" UUID NOT NULL,
    "reference_post_id" UUID,
    "external_job_id" VARCHAR,
    "idempotency_key" VARCHAR NOT NULL,
    "job_type" VARCHAR NOT NULL,
    "status" VARCHAR NOT NULL DEFAULT 'queued',
    "stage" VARCHAR NOT NULL DEFAULT 'queued',
    "progress" INTEGER NOT NULL DEFAULT 0,
    "request_payload" JSONB NOT NULL,
    "result_payload" JSONB,
    "error_payload" JSONB,
    "pose3d_path" VARCHAR,
    "report_html_path" VARCHAR,
    "report_zip_path" VARCHAR,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL,
    "started_at" TIMESTAMPTZ,
    "completed_at" TIMESTAMPTZ,

    CONSTRAINT "ai_jobs_pkey" PRIMARY KEY ("id")
);

CREATE TABLE "reference_artifacts" (
    "id" UUID NOT NULL,
    "post_id" UUID NOT NULL,
    "ai_job_id" UUID NOT NULL,
    "source_job_id" VARCHAR NOT NULL,
    "pose3d_path" VARCHAR NOT NULL,
    "report_html_path" VARCHAR,
    "report_zip_path" VARCHAR,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL,

    CONSTRAINT "reference_artifacts_pkey" PRIMARY KEY ("id")
);

CREATE UNIQUE INDEX "ai_jobs_external_job_id_key" ON "ai_jobs"("external_job_id");
CREATE UNIQUE INDEX "ai_jobs_idempotency_key_key" ON "ai_jobs"("idempotency_key");
CREATE INDEX "ai_jobs_post_id_created_at_idx" ON "ai_jobs"("post_id", "created_at");
CREATE INDEX "ai_jobs_reference_post_id_idx" ON "ai_jobs"("reference_post_id");
CREATE UNIQUE INDEX "reference_artifacts_post_id_key" ON "reference_artifacts"("post_id");
CREATE UNIQUE INDEX "reference_artifacts_ai_job_id_key" ON "reference_artifacts"("ai_job_id");

ALTER TABLE "ai_jobs"
    ADD CONSTRAINT "ai_jobs_post_id_fkey"
    FOREIGN KEY ("post_id") REFERENCES "posts"("id") ON DELETE CASCADE ON UPDATE CASCADE;

ALTER TABLE "ai_jobs"
    ADD CONSTRAINT "ai_jobs_reference_post_id_fkey"
    FOREIGN KEY ("reference_post_id") REFERENCES "posts"("id") ON DELETE SET NULL ON UPDATE CASCADE;

ALTER TABLE "reference_artifacts"
    ADD CONSTRAINT "reference_artifacts_post_id_fkey"
    FOREIGN KEY ("post_id") REFERENCES "posts"("id") ON DELETE CASCADE ON UPDATE CASCADE;

ALTER TABLE "reference_artifacts"
    ADD CONSTRAINT "reference_artifacts_ai_job_id_fkey"
    FOREIGN KEY ("ai_job_id") REFERENCES "ai_jobs"("id") ON DELETE CASCADE ON UPDATE CASCADE;
